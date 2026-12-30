"""ControlNet workflow composition kept behind the historical engine facade."""

from __future__ import annotations

from app.application.generation.types import JsonObject, Workflow
from app.domain.generation import CONTROLNET_TYPE_ALIASES, CONTROLNET_TYPE_BY_ALIAS

# Nodes that consume positive/negative conditioning and can therefore receive
# the output of ControlNetApplyAdvanced.
_CONDITIONING_CONSUMERS: frozenset[str] = frozenset({"KSampler", "CFGGuider"})


class GenerationControlMixin:
    """Compose and validate one or more ControlNet signals."""

    @staticmethod
    def _unique_node_id(workflow: Workflow, prefix: str) -> str:
        """Devuelve un id de nodo unico dentro del workflow (``prefix``, ``prefix_1``, ...)."""
        node_id = prefix
        counter = 0
        while node_id in workflow:
            counter += 1
            node_id = f"{prefix}_{counter}"
        return node_id

    def _apply_control(self, workflow: Workflow, control: JsonObject | None) -> Workflow:
        """Compat single-senal: wrapper de :meth:`_apply_controls` con una senal."""
        return self._apply_controls(workflow, [control] if control else None)

    def _apply_controls(
        self,
        workflow: Workflow,
        controls: list[JsonObject] | None,
        familia: str | None = None,
    ) -> Workflow:
        """Inserta hasta 4 senales ControlNet ENCADENADAS en el workflow."""
        if not controls:
            return workflow

        for control in controls[:4]:
            if not isinstance(control, dict):
                continue

            image_name = control.get("image_name")
            if not image_name:
                continue

            strength_raw = control.get("strength", 1.0)
            try:
                strength = float(strength_raw)
            except (TypeError, ValueError):
                strength = 1.0

            preprocess = control.get("preprocess")
            resolved_model = self._resolve_controlnet_model(
                control.get("model"),
                control.get("type"),
            )
            if familia is not None:
                self._guard_controlnet_arch(resolved_model, familia)

            ctrl_img_id = self._unique_node_id(workflow, "ctrl_img")
            workflow[ctrl_img_id] = {
                "inputs": {"image": image_name},
                "class_type": "LoadImage",
                "_meta": {"title": "Load Control Image"},
            }

            if preprocess == "canny":
                ctrl_canny_id = self._unique_node_id(workflow, "ctrl_canny")
                workflow[ctrl_canny_id] = {
                    "inputs": {
                        "image": [ctrl_img_id, 0],
                        "low_threshold": 0.4,
                        "high_threshold": 0.8,
                    },
                    "class_type": "Canny",
                    "_meta": {"title": "Canny Edge"},
                }
                apply_image = [ctrl_canny_id, 0]
            else:
                apply_image = [ctrl_img_id, 0]

            ctrl_loader_id = self._unique_node_id(workflow, "ctrl_loader")
            workflow[ctrl_loader_id] = {
                "inputs": {"control_net_name": resolved_model},
                "class_type": "ControlNetLoader",
                "_meta": {"title": "Load ControlNet"},
            }

            consumers = [
                (node_id, node)
                for node_id, node in workflow.items()
                if node.get("class_type") in _CONDITIONING_CONSUMERS
            ]

            for _consumer_id, consumer_node in consumers:
                consumer_inputs = consumer_node.get("inputs") or {}
                prev_positive = consumer_inputs.get("positive")
                prev_negative = consumer_inputs.get("negative")

                ctrl_apply_id = self._unique_node_id(workflow, "ctrl_apply")
                workflow[ctrl_apply_id] = {
                    "inputs": {
                        "strength": strength,
                        "start_percent": 0.0,
                        "end_percent": 1.0,
                        "positive": list(prev_positive)
                        if isinstance(prev_positive, list)
                        else prev_positive,
                        "negative": list(prev_negative)
                        if isinstance(prev_negative, list)
                        else prev_negative,
                        "control_net": [ctrl_loader_id, 0],
                        "image": list(apply_image),
                    },
                    "class_type": "ControlNetApplyAdvanced",
                    "_meta": {"title": "Apply ControlNet"},
                }

                consumer_inputs["positive"] = [ctrl_apply_id, 0]
                consumer_inputs["negative"] = [ctrl_apply_id, 1]

        return workflow

    @staticmethod
    def _controlnet_type_of(entry: JsonObject) -> str | None:
        """Infiere el tipo de senal de una entrada ``kind='controlnet'``."""
        tags = [str(tag).lower() for tag in (entry.get("tags") or [])]
        for type_name, aliases in CONTROLNET_TYPE_ALIASES.items():
            if any(tag in aliases for tag in tags):
                return type_name
        haystack = f"{entry.get('name', '')} {entry.get('path', '')}".lower()
        for type_name, aliases in CONTROLNET_TYPE_ALIASES.items():
            if any(alias in haystack for alias in aliases):
                return type_name
        return None

    def _controlnet_arch_of(self, resolved_model: str) -> str | None:
        """Return the installed ControlNet architecture, when known."""
        try:
            from app.services.model_registry import FAMILY_ARCH, ModelRegistry

            candidates = ModelRegistry().filter(kind="controlnet")
        except Exception:
            return None

        needle = resolved_model.replace("/", chr(92)).lower()
        for candidate in candidates:
            path = str(candidate.get("path") or "").replace("/", chr(92)).lower()
            name = str(candidate.get("name") or "").lower()
            if (path and path.endswith(needle)) or (name and name == needle):
                return FAMILY_ARCH.get(candidate.get("family") or "")
        return None

    def _guard_controlnet_arch(self, resolved_model: str, familia: str) -> None:
        """Reject a ControlNet from a different architecture than the checkpoint."""
        from app.services.model_registry import FAMILY_ARCH

        base_arch = FAMILY_ARCH.get(familia)
        control_arch = self._controlnet_arch_of(resolved_model)
        if base_arch and control_arch and control_arch != base_arch:
            raise ValueError(
                f"el ControlNet '{resolved_model}' es de arquitectura "
                f"'{control_arch}' y el checkpoint es de '{base_arch}' "
                f"(familia {familia}): no son compatibles. Instala un "
                f"ControlNet de {base_arch} desde el Model Manager."
            )

    def _controlnet_for_type(self, signal_type: str) -> str:
        """Return the installed ControlNet path for ``signal_type``."""
        normalized = CONTROLNET_TYPE_BY_ALIAS.get(signal_type.strip().lower())
        if normalized is None:
            raise ValueError(
                f"tipo de ControlNet desconocido: '{signal_type}' "
                f"(conocidos: {', '.join(sorted(CONTROLNET_TYPE_ALIASES))})"
            )
        try:
            from app.services.model_registry import ModelRegistry

            candidates = ModelRegistry().filter(kind="controlnet")
        except Exception as exc:
            raise ValueError(
                f"no se pudo leer el registry para resolver el ControlNet '{normalized}': {exc}"
            ) from exc

        for candidate in candidates:
            if self._controlnet_type_of(candidate) == normalized:
                return str(candidate.get("path") or candidate.get("name") or "").replace(
                    "/", chr(92)
                )

        raise ValueError(
            f"no hay un ControlNet de tipo '{normalized}' instalado; "
            f"descargalo desde el Model Manager (ControlNets recomendados)"
        )

    def _resolve_controlnet_model(
        self,
        requested_model: str | None,
        signal_type: str | None = None,
    ) -> str:
        """Resolve the relative ControlNet name expected by ComfyUI."""
        resolved_model: str
        if not requested_model and signal_type:
            resolved_model = self._controlnet_for_type(signal_type)
        elif requested_model:
            try:
                from app.services.model_registry import ModelRegistry

                registry = ModelRegistry()
                entry = registry.get(requested_model)
                if entry and entry.get("kind", "").lower() == "controlnet":
                    resolved_model = str(entry["path"]).replace("/", chr(92))
                else:
                    candidates = registry.filter(kind="controlnet")
                    matched = next(
                        (
                            candidate
                            for candidate in candidates
                            if candidate.get("name", "").lower() == requested_model.lower()
                        ),
                        None,
                    )
                    if matched:
                        resolved_model = str(matched["path"]).replace("/", chr(92))
                    else:
                        resolved_model = requested_model
            except Exception:
                resolved_model = requested_model
        else:
            try:
                from app.services.model_registry import ModelRegistry

                candidates = ModelRegistry().filter(kind="controlnet")
                if candidates:
                    resolved_model = str(candidates[0]["path"]).replace("/", chr(92))
                else:
                    resolved_model = "controlnet-canny-sdxl.safetensors"
            except Exception:
                resolved_model = "controlnet-canny-sdxl.safetensors"

        for prefix in ("controlnet" + chr(92), "controlnet/"):
            if resolved_model.lower().startswith(prefix):
                resolved_model = resolved_model[len(prefix) :]
                break
        return resolved_model
