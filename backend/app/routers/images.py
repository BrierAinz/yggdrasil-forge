import io
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, Response
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from app.api.schemas.images import ExportBody, ExportResult, UpscaleBody, UpscaleResult
from app.services import gallery, history, static_gallery
from app.services.image_metadata import extraer_metadata

router = APIRouter(prefix="/images", tags=["images"])


MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


@router.get("")
async def list_images(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    search: str = Query(default="", max_length=200),
    character: str = Query(default="", max_length=200),
    project: str = Query(default="", max_length=64),
) -> list[dict[str, Any]]:
    if project.strip() and character.strip():
        raise HTTPException(
            status_code=422,
            detail="project y character no se pueden combinar en esta consulta",
        )
    if project.strip():
        return gallery.list_images_by_project(project.strip(), limit=limit, offset=offset)
    if character.strip():
        return gallery.list_images_by_character(character.strip(), limit=limit, offset=offset)
    if search.strip():
        return gallery.search_images(search, limit=limit, offset=offset)
    return gallery.list_images(limit=limit, offset=offset)


def _validate_filename(filename: str) -> str:
    if (
        os.path.sep in filename
        or ".." in filename
        or filename in ("", ".", "..")
        or (os.path.altsep is not None and os.path.altsep in filename)
    ):
        raise HTTPException(status_code=400, detail="Nombre de archivo inválido")
    return filename


@router.get("/{filename}")
async def get_image(
    filename: str,
    format: str | None = Query(default=None),
    quality: int = Query(default=90, ge=1, le=100),
) -> Response:
    _validate_filename(filename)

    target = gallery.resolve_image(filename)
    if target is None:
        raise HTTPException(status_code=404, detail="Imagen no encontrada")

    if format == "jpeg":
        buf = io.BytesIO()
        with Image.open(target) as img:
            rgb = img.convert("RGB")
            rgb.save(buf, format="JPEG", quality=quality)
        return Response(content=buf.getvalue(), media_type="image/jpeg")

    return FileResponse(
        path=target,
        media_type=MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream"),
        filename=target.name,
    )


@router.get("/{name}/metadata")
async def get_image_metadata(name: str) -> dict[str, Any]:
    _validate_filename(name)

    target = gallery.resolve_image(name)
    if target is None:
        raise HTTPException(status_code=404, detail="Imagen no encontrada")

    params = extraer_metadata(target)
    entry = history.get_entry_by_image(name)
    history_params = (entry or {}).get("params")
    if params is None:
        result: dict[str, Any] = {"available": False}
    else:
        result = {"available": True, "params": params}
    if isinstance(history_params, dict):
        result["history_params"] = history_params
    result["lineage"] = gallery.image_lineage(name)
    return result


@router.delete("/{filename}")
async def delete_image(filename: str) -> dict[str, bool]:
    _validate_filename(filename)

    target = gallery.resolve_image(filename)
    if target is None:
        raise HTTPException(status_code=404, detail="Imagen no encontrada")

    gallery.register_image(target)
    Path(target).unlink(missing_ok=True)
    gallery.mark_image_deleted(filename)
    return {"deleted": True}


@router.post("/{filename}/upscale", response_model=UpscaleResult)
async def upscale_image(filename: str, body: UpscaleBody) -> UpscaleResult:
    "Resize an image with Lanczos resampling."
    _validate_filename(filename)

    target = gallery.resolve_image(filename)
    if target is None:
        raise HTTPException(status_code=404, detail="Imagen no encontrada")

    factor = body.factor
    output_dir = gallery.get_output_dir()
    new_name = f"{target.stem}_up{factor}x.png"
    dest = output_dir / new_name
    if dest.exists():
        raise HTTPException(
            status_code=409,
            detail=f"El destino {new_name} ya existe",
        )

    with Image.open(target) as img:
        # Solo tiene sentido preservar text chunks cuando el original es PNG;
        # para otros formatos (jpg/webp) igualmente reescalamos, solo que sin
        # metadata de ComfyUI que copiar.
        text_chunks: dict[str, str] = {}
        if target.suffix.lower() == ".png":
            raw_text = getattr(img, "text", {})
            if isinstance(raw_text, dict):
                text_chunks = {str(key): str(value) for key, value in raw_text.items()}
        new_w, new_h = img.width * factor, img.height * factor
        upscaled = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

        pnginfo = PngInfo()
        for key, value in text_chunks.items():
            pnginfo.add_text(key, value)
        # `save` acepta pnginfo=None sin errores; sólo lo pasamos si hay texto.
        save_kwargs: dict[str, Any] = {"format": "PNG"}
        if text_chunks:
            save_kwargs["pnginfo"] = pnginfo
        upscaled.save(dest, **save_kwargs)

    gallery.register_image(dest)

    return UpscaleResult(filename=new_name, width=new_w, height=new_h)


@router.post("/export-static", response_model=ExportResult)
async def export_static_gallery(body: ExportBody) -> ExportResult:
    "Export the gallery as a static website."
    try:
        result = static_gallery.build_static_gallery(
            dest=body.dest,
            title=body.title,
            thumb_width=body.thumb_width,
            quality=body.quality,
        )
    except static_gallery.ExportError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ExportResult(**result)
