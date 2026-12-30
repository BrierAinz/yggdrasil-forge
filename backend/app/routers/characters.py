"""Rutas de la biblioteca de personajes reutilizables."""

from typing import Any

from fastapi import APIRouter, HTTPException, status

from app.api.schemas.characters import (
    CharacterCreate,
    CharacterDefaults as CharacterDefaults,
    CharacterOut,
    CharactersListResponse,
    CharacterUpdate,
    DeleteResponse,
    ImportRequest,
    ImportResult,
    LoraSpec,
    ThumbnailOut,
)
from app.services import characters

router = APIRouter(prefix="/characters", tags=["characters"])


def _to_out(character: dict[str, Any]) -> CharacterOut:
    """Convierte el dict del servicio al modelo de salida."""
    return CharacterOut(
        id=character["id"],
        name=character["name"],
        description=character.get("description", ""),
        model=character.get("model"),
        trigger=character.get("trigger", ""),
        loras=[LoraSpec(**lora) for lora in character.get("loras", [])],
        negative=character.get("negative", ""),
        defaults=character.get("defaults", {}),
        variants=character.get("variants", []),
    )


@router.get("", response_model=CharactersListResponse)
async def list_characters() -> CharactersListResponse:
    "List the reusable characters in the library."
    return CharactersListResponse(characters=[_to_out(c) for c in characters.list_characters()])


@router.post("/import", response_model=ImportResult)
async def import_characters(payload: ImportRequest) -> ImportResult:
    "Import a character library from an exported batch."
    try:
        return ImportResult.model_validate(
            characters.import_characters(
                payload.characters,
                overwrite=payload.overwrite,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("", response_model=CharacterOut, status_code=status.HTTP_201_CREATED)
async def create_character(payload: CharacterCreate) -> CharacterOut:
    "Create a reusable character."
    if not payload.name.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="name cannot be empty",
        )
    try:
        new_character = characters.save_character(
            name=payload.name.strip(),
            description=payload.description,
            model=payload.model,
            trigger=payload.trigger,
            loras=[lora.model_dump() for lora in payload.loras],
            negative=payload.negative,
            defaults=payload.defaults,
            variants=payload.variants,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    return _to_out(new_character)


@router.get("/{character_id}", response_model=CharacterOut)
async def get_character(character_id: str) -> CharacterOut:
    "Look up a character by ID."
    character = characters.get_character(character_id)
    if character is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"character '{character_id}' not found",
        )
    return _to_out(character)


@router.get("/{character_id}/thumbnail", response_model=ThumbnailOut)
async def character_thumbnail(character_id: str) -> ThumbnailOut:
    "Return the latest available image for this character."
    if characters.get_character(character_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"character '{character_id}' not found",
        )
    from app.services import history

    return ThumbnailOut(
        character_id=character_id,
        thumbnail=history.last_image_for_character(character_id),
    )


@router.put("/{character_id}", response_model=CharacterOut)
async def update_character(
    character_id: str,
    payload: CharacterUpdate,
) -> CharacterOut:
    "Update the supplied character fields."
    updates: dict[str, Any] = {}
    if payload.name is not None:
        # Simétrico con POST: un name en blanco ("   ") no puede pasar. Antes
        # PUT lo aceptaba con 200 y dejaba un personaje con name="" en disco.
        if not payload.name.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="name cannot be empty",
            )
        updates["name"] = payload.name.strip()
    if payload.description is not None:
        updates["description"] = payload.description
    if payload.model is not None:
        updates["model"] = payload.model
    if payload.trigger is not None:
        updates["trigger"] = payload.trigger
    if payload.loras is not None:
        updates["loras"] = [lora.model_dump() for lora in payload.loras]
    if payload.negative is not None:
        updates["negative"] = payload.negative
    if payload.defaults is not None:
        updates["defaults"] = payload.defaults
    if payload.variants is not None:
        updates["variants"] = payload.variants

    try:
        updated = characters.update_character(character_id, **updates)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"character '{character_id}' not found",
        )
    return _to_out(updated)


@router.delete("/{character_id}", response_model=DeleteResponse)
async def delete_character(character_id: str) -> DeleteResponse:
    "Remove a character by ID."
    deleted = characters.delete_character(character_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"character '{character_id}' not found",
        )
    return DeleteResponse(deleted=character_id)
