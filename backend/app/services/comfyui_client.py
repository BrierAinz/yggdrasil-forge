"""Cliente async para la API REST de ComfyUI."""

from __future__ import annotations

import os
import re

import httpx
from typing import Any

from app.services import settings as settings_service

# ComfyUI solo envía los eventos executing/executed/execution_error a la sesión
# WebSocket cuyo clientId coincide con el client_id del prompt; el submit y el
# cliente de progreso deben compartir este identificador.
FORJA_CLIENT_ID = "yggdrasil-forge-backend"


class ComfyUIValidationError(Exception):
    """ComfyUI rechazó el workflow por errores de validación (p. ej. parámetros inválidos)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        return self.message


class ComfyUIUnavailable(Exception):
    """ComfyUI no responde o devolvió un error inesperado."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code

    def __str__(self) -> str:
        return self.message


class ComfyUIClient:
    """Cliente async de bajo nivel para ComfyUI."""

    def __init__(
        self,
        base_url: str | None = None,
        submit_timeout: float = 30.0,
        request_timeout: float = 10.0,
    ) -> None:
        configured_url = (
            base_url
            or settings_service.get_settings().get("comfyui_url")
            or os.getenv("FORJA_COMFYUI_URL", "http://127.0.0.1:8188")
            or "http://127.0.0.1:8188"
        )
        self.base_url = str(configured_url).rstrip("/")
        self._submit_timeout = submit_timeout
        self._request_timeout = request_timeout

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    async def submit_workflow(self, workflow: dict[str, Any], front: bool = False) -> str:
        """Envía un workflow a ComfyUI y devuelve el prompt_id.

        ``front=True`` lo encola al frente (clave ``front`` del POST /prompt,
        soportada por ComfyUI stock; la cola pendiente NO es reordenable
        después de encolar).
        """
        payload: dict[str, Any] = {"prompt": workflow, "client_id": FORJA_CLIENT_ID}
        if front:
            payload["front"] = True
        async with httpx.AsyncClient(timeout=self._submit_timeout) as client:
            try:
                response = await client.post(self._url("/prompt"), json=payload)
            except httpx.TimeoutException as exc:
                raise ComfyUIUnavailable(
                    f"Timeout al enviar workflow a ComfyUI ({self.base_url})",
                ) from exc
            except httpx.RequestError as exc:
                raise ComfyUIUnavailable(
                    f"No se pudo conectar con ComfyUI en {self.base_url}",
                ) from exc

        if response.status_code == 400:
            try:
                error_data = response.json()
            except Exception:
                error_data = {}

            node_errors = error_data.get("node_errors") or {}
            if not isinstance(node_errors, dict):
                node_errors = {}

            messages = []
            for node_id, node_error in node_errors.items():
                errors = node_error.get("errors") if isinstance(node_error, dict) else []
                if not isinstance(errors, list):
                    errors = [errors]
                for error in errors:
                    if not isinstance(error, dict):
                        continue
                    extra_info = error.get("extra_info") or {}
                    details = error.get("details")
                    message = error.get("message", "")
                    if extra_info.get("input_name") == "ckpt_name":
                        match = re.search(r"'([^']+)'", details) if isinstance(details, str) else None
                        model_name = match.group(1) if match else message
                        messages.append(
                            f"El modelo '{model_name}' no está instalado en ComfyUI — descargalo desde la pestaña Modelos"
                        )
                    else:
                        if details:
                            messages.append(f"{message}: {details}")
                        else:
                            messages.append(message)

            detail = "; ".join(messages) if messages else "ComfyUI rechazó el workflow (400)"
            raise ComfyUIValidationError(detail)

        if response.status_code != 200:
            raise ComfyUIUnavailable(
                f"ComfyUI respondió {response.status_code} al enviar workflow",
                status_code=response.status_code,
            )

        try:
            data = response.json()
        except ValueError as exc:
            # Un 200 con cuerpo no-JSON (proxy caído, HTML de error) reventaba
            # con ValueError crudo → 500. Es ComfyUI comportándose raro, no un
            # bug nuestro: lo traducimos a 503.
            raise ComfyUIUnavailable(
                "ComfyUI devolvió una respuesta no-JSON en /prompt",
            ) from exc
        if not isinstance(data, dict):
            raise ComfyUIUnavailable(
                "ComfyUI devolvió una respuesta con forma inesperada en /prompt",
            )
        prompt_id = data.get("prompt_id")
        if not prompt_id:
            raise ComfyUIUnavailable(
                "ComfyUI no devolvió prompt_id en la respuesta de /prompt",
            )
        return str(prompt_id)

    async def get_history(self, prompt_id: str) -> dict[str, Any]:
        """Consulta el historial de un prompt_id."""
        async with httpx.AsyncClient(timeout=self._request_timeout) as client:
            try:
                response = await client.get(self._url(f"/history/{prompt_id}"))
            except httpx.InvalidURL as exc:
                # El prompt_id se interpola en la URL: con caracteres no
                # permitidos (un %00 decodificado, por ejemplo) httpx no llega
                # a emitir la request. Es input inválido, no ComfyUI caído: sin
                # esto escapaba como 500 en GET /generate/{prompt_id}.
                raise ComfyUIValidationError(
                    f"prompt_id inválido: {exc}",
                ) from exc
            except httpx.TimeoutException as exc:
                raise ComfyUIUnavailable(
                    f"Timeout consultando historial en ComfyUI ({self.base_url})",
                ) from exc
            except (httpx.ConnectError, httpx.NetworkError) as exc:
                raise ComfyUIUnavailable(
                    f"No se pudo conectar con ComfyUI en {self.base_url}",
                ) from exc

        if response.status_code != 200:
            raise ComfyUIUnavailable(
                f"ComfyUI respondió {response.status_code} al consultar historial",
                status_code=response.status_code,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise ComfyUIUnavailable(
                "ComfyUI devolvió una respuesta no-JSON al consultar historial",
            ) from exc
        # Garantiza un dict: wait_result hace ``prompt_id in data``; con un body
        # ``null`` (None) o una lista eso era un TypeError crudo → 500.
        if not isinstance(data, dict):
            raise ComfyUIUnavailable(
                "ComfyUI devolvió una respuesta con forma inesperada al consultar historial",
            )
        return data

    async def upload_image(self, image_bytes: bytes, filename: str) -> str:
        """Sube una imagen a ComfyUI y devuelve el nombre asignado."""
        async with httpx.AsyncClient(timeout=self._request_timeout) as client:
            try:
                response = await client.post(
                    self._url("/upload/image"),
                    files={"image": (filename, image_bytes, "image/png")},
                    data={"overwrite": "true"},
                )
            except httpx.TimeoutException as exc:
                raise ComfyUIUnavailable(
                    f"Timeout al subir imagen a ComfyUI ({self.base_url})",
                ) from exc
            except (httpx.ConnectError, httpx.NetworkError) as exc:
                raise ComfyUIUnavailable(
                    f"No se pudo conectar con ComfyUI en {self.base_url}",
                ) from exc

        if response.status_code != 200:
            raise ComfyUIUnavailable(
                f"ComfyUI respondió {response.status_code} al subir imagen",
                status_code=response.status_code,
            )

        data = response.json()
        image_name = data.get("name")
        if not image_name:
            raise ComfyUIUnavailable(
                "ComfyUI no devolvió name en la respuesta de /upload/image",
            )
        return str(image_name)

    async def download_image(self, filename: str) -> bytes:
        """Download one generated output by filename from ComfyUI's ``/view``.

        This is the portable fallback when Forja and ComfyUI do not share the
        same output directory (separate installs, containers, or a manual
        uvicorn launch).
        """
        if (
            not filename
            or "\x00" in filename
            or "/" in filename
            or "\\" in filename
            or filename in {".", ".."}
        ):
            raise ComfyUIValidationError("filename de salida invalido")
        async with httpx.AsyncClient(timeout=self._request_timeout) as client:
            try:
                response = await client.get(
                    self._url("/view"),
                    params={"filename": filename, "type": "output"},
                )
            except httpx.TimeoutException as exc:
                raise ComfyUIUnavailable(
                    f"Timeout descargando imagen desde ComfyUI ({self.base_url})"
                ) from exc
            except httpx.RequestError as exc:
                raise ComfyUIUnavailable(
                    f"No se pudo descargar la imagen desde ComfyUI ({self.base_url})"
                ) from exc
        if response.status_code != 200:
            raise ComfyUIUnavailable(
                f"ComfyUI respondio {response.status_code} al descargar imagen",
                status_code=response.status_code,
            )
        content = bytes(response.content)
        if not content:
            raise ComfyUIUnavailable("ComfyUI devolvio una imagen vacia")
        return content

    async def cancel_pending(self, prompt_id: str) -> None:
        """Elimina un prompt de la cola pendiente de ComfyUI."""
        async with httpx.AsyncClient(timeout=self._request_timeout) as client:
            try:
                response = await client.post(self._url("/queue"), json={"delete": [prompt_id]})
            except httpx.TimeoutException as exc:
                raise ComfyUIUnavailable(
                    f"Timeout al cancelar prompt en ComfyUI ({self.base_url})",
                ) from exc
            except (httpx.ConnectError, httpx.NetworkError) as exc:
                raise ComfyUIUnavailable(
                    f"No se pudo conectar con ComfyUI en {self.base_url}",
                ) from exc

        if response.status_code != 200:
            raise ComfyUIUnavailable(
                f"ComfyUI respondió {response.status_code} al cancelar prompt",
                status_code=response.status_code,
            )

    async def cancel_pending_many(self, prompt_ids: list[str]) -> None:
        """Elimina varios prompts de la cola pendiente de ComfyUI en una sola llamada."""
        if not prompt_ids:
            return
        async with httpx.AsyncClient(timeout=self._request_timeout) as client:
            try:
                response = await client.post(self._url("/queue"), json={"delete": list(prompt_ids)})
            except httpx.TimeoutException as exc:
                raise ComfyUIUnavailable(
                    f"Timeout al cancelar prompts en ComfyUI ({self.base_url})",
                ) from exc
            except (httpx.ConnectError, httpx.NetworkError) as exc:
                raise ComfyUIUnavailable(
                    f"No se pudo conectar con ComfyUI en {self.base_url}",
                ) from exc

        if response.status_code != 200:
            raise ComfyUIUnavailable(
                f"ComfyUI respondió {response.status_code} al cancelar prompts",
                status_code=response.status_code,
            )

    async def interrupt(self) -> None:
        """Interrumpe la generación actual en ComfyUI."""
        async with httpx.AsyncClient(timeout=self._request_timeout) as client:
            try:
                response = await client.post(self._url("/interrupt"))
            except httpx.TimeoutException as exc:
                raise ComfyUIUnavailable(
                    f"Timeout al interrumpir ComfyUI ({self.base_url})",
                ) from exc
            except (httpx.ConnectError, httpx.NetworkError) as exc:
                raise ComfyUIUnavailable(
                    f"No se pudo conectar con ComfyUI en {self.base_url}",
                ) from exc

        if response.status_code != 200:
            raise ComfyUIUnavailable(
                f"ComfyUI respondió {response.status_code} al interrumpir",
                status_code=response.status_code,
            )

    async def get_queue(self) -> dict[str, Any]:
        """Consulta el estado de la cola de ComfyUI."""
        async with httpx.AsyncClient(timeout=self._request_timeout) as client:
            try:
                response = await client.get(self._url("/queue"))
            except httpx.TimeoutException as exc:
                raise ComfyUIUnavailable(
                    f"Timeout consultando cola de ComfyUI ({self.base_url})",
                ) from exc
            except (httpx.ConnectError, httpx.NetworkError) as exc:
                raise ComfyUIUnavailable(
                    f"No se pudo conectar con ComfyUI en {self.base_url}",
                ) from exc

        if response.status_code != 200:
            raise ComfyUIUnavailable(
                f"ComfyUI respondió {response.status_code} al consultar cola",
                status_code=response.status_code,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise ComfyUIUnavailable(
                "ComfyUI devolvió una respuesta no-JSON al consultar la cola",
            ) from exc
        if not isinstance(data, dict):
            raise ComfyUIUnavailable(
                "ComfyUI devolvió una respuesta con forma inesperada al consultar la cola",
            )
        return data
