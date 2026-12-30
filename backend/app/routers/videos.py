"""Sirve los clips y frames de las secuencias visuales generadas por la Forja."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from starlette import status

from app.services import sequences

router = APIRouter(prefix='/videos', tags=['videos'])


@router.get('/{filename}')
async def get_video(filename: str) -> FileResponse:
    "Download a sequence video by filename."
    ruta = sequences.resolve_video(filename)
    if ruta is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f'no existe el video {filename}')
    return FileResponse(ruta, media_type='video/mp4', filename=filename)


@router.get('/frames/{clave}/{huella}/{filename}')
async def get_frame(clave: str, huella: str, filename: str) -> FileResponse:
    "Return one cached sequence frame."
    ruta = sequences.resolve_frame(clave, huella, filename)
    if ruta is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail='frame no encontrado')
    return FileResponse(ruta, media_type='image/png')
