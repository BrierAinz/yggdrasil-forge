"""Gestor de la biblioteca de personajes reutilizables."""

import re
from pathlib import Path
from typing import Any

from app.persistence.collections import load_collection, ordinal_key, save_collection

DATA_DIR = Path(__file__).resolve().parents[3] / "data"
CHARACTERS_FILE = DATA_DIR / "characters.json"


# Claves aceptadas en ``defaults`` y sus validadores tipados. Cada clave conoce
# como validar su propio valor para que ``_validate_defaults`` mantenga un
# solo punto de control y los tests sean declarativos.
_DEFAULTS_SCHEMA: dict[str, dict[str, Any]] = {
    "width": {"type": int, "check": lambda v: v > 0, "err": "must be a positive int"},
    "height": {"type": int, "check": lambda v: v > 0, "err": "must be a positive int"},
    "steps": {"type": int, "check": lambda v: v > 0, "err": "must be a positive int"},
    "cfg": {"type": float, "check": lambda v: v > 0, "err": "must be a positive float"},
    "sampler": {"type": str, "check": lambda v: v != "", "err": "must be a non-empty string"},
    "scheduler": {"type": str, "check": lambda v: v != "", "err": "must be a non-empty string"},
    "clip_skip": {
        "type": int,
        "check": lambda v: 1 <= v <= 12,
        "err": "must be an int in [1, 12]",
    },
    "vae": {"type": str, "check": lambda v: v != "", "err": "must be a non-empty string"},
    "seed": {"type": int, "check": lambda v: True, "err": "must be an int"},
}


def _generate_id(name: str) -> str:
    """Genera un id kebab-case a partir del nombre (mismo criterio que styles)."""
    base = re.sub(r"[^\w\s-]", "", name).strip().lower()
    base = re.sub(r"[-\s]+", "-", base)
    return base[:32]


def _validate_loras(loras: Any) -> list[dict[str, Any]]:
    """Valida la lista de LoRAs y la devuelve normalizada."""
    if loras is None:
        return []
    if not isinstance(loras, list):
        raise ValueError("loras must be a list")

    validated: list[dict[str, Any]] = []
    for idx, lora in enumerate(loras):
        if not isinstance(lora, dict):
            raise ValueError(f"lora at index {idx} must be a dict")
        name = lora.get("name")
        strength = lora.get("strength")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"lora at index {idx} requires a non-empty 'name'")
        if isinstance(strength, bool) or not isinstance(strength, (int, float)):
            raise ValueError(
                f"lora '{name}' requires a numeric 'strength'"
            )
        if not (0.1 <= float(strength) <= 1.5):
            raise ValueError(
                f"lora '{name}' strength must be in [0.1, 1.5], got {strength}"
            )
        validated.append({"name": name.strip(), "strength": float(strength)})
    return validated


def _validate_defaults(defaults: Any) -> dict[str, Any]:
    """Valida el diccionario de defaults y lo devuelve normalizado."""
    if defaults is None:
        return {}
    if not isinstance(defaults, dict):
        raise ValueError("defaults must be a dict")

    validated: dict[str, Any] = {}
    for key, value in defaults.items():
        if key not in _DEFAULTS_SCHEMA:
            raise ValueError(f"unknown defaults key '{key}'")
        spec = _DEFAULTS_SCHEMA[key]
        expected_type = spec["type"]
        # bool es subclase de int: rechazar bool en campos numericos.
        if expected_type is int:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"defaults['{key}'] {spec['err']}")
        elif expected_type is float:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"defaults['{key}'] {spec['err']}")
        else:
            if not isinstance(value, expected_type):
                raise ValueError(f"defaults['{key}'] {spec['err']}")
        if not spec["check"](value):
            raise ValueError(f"defaults['{key}'] {spec['err']}")
        validated[key] = value
    return validated


def _validate_variants(variants: Any) -> list[dict[str, Any]]:
    """Valida la lista de variantes (outfit/estilo) y la normaliza.

    Una variante modifica la base con ``prompt_add`` (texto que se suma al
    prompt) y ``loras`` propias (se encadenan con las de la base). El id se
    deriva del ``label`` (kebab-case); no puede haber dos variantes con el
    mismo id dentro del personaje.
    """
    if variants is None:
        return []
    if not isinstance(variants, list):
        raise ValueError("variants must be a list")

    validated: list[dict[str, Any]] = []
    seen: set[str] = set()
    for idx, variant in enumerate(variants):
        if not isinstance(variant, dict):
            raise ValueError(f"variant at index {idx} must be a dict")
        label = variant.get("label")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"variant at index {idx} requires a non-empty 'label'")
        vid = _generate_id(label)
        if not vid:
            raise ValueError(f"cannot generate id for variant '{label}'")
        if vid in seen:
            raise ValueError(f"duplicate variant id '{vid}'")
        seen.add(vid)
        prompt_add = variant.get("prompt_add", "")
        if not isinstance(prompt_add, str):
            raise ValueError(f"variant '{label}' prompt_add must be a string")
        validated.append(
            {
                "id": vid,
                "label": label.strip(),
                "prompt_add": prompt_add.strip(),
                "loras": _validate_loras(variant.get("loras")),
            }
        )
    return validated


def _load_characters() -> list[dict[str, Any]]:
    """Carga los personajes desde disco. Sin builtin: si no hay archivo, []."""
    return load_collection(
        CHARACTERS_FILE,
        'characters',
        default=[],
        key=ordinal_key,
        rewrite_invalid=False,
        write_default_if_absent=False,
    )


def _save_characters(characters: list[dict[str, Any]]) -> None:
    """Persiste la lista de personajes en JSON."""
    save_collection(
        CHARACTERS_FILE,
        'characters',
        characters,
        key=ordinal_key,
    )


def list_characters() -> list[dict[str, Any]]:
    """Devuelve todos los personajes de la biblioteca."""
    return _load_characters()


def get_character(character_id: str) -> dict[str, Any] | None:
    """Devuelve un personaje por id o None si no existe."""
    for character in _load_characters():
        if character["id"] == character_id:
            return character
    return None


def save_character(
    name: str,
    *,
    description: str = "",
    model: str | None = None,
    trigger: str = "",
    loras: list[dict[str, Any]] | None = None,
    negative: str = "",
    defaults: dict[str, Any] | None = None,
    variants: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Crea un personaje y lo persiste."""
    characters = _load_characters()
    character_id = _generate_id(name)

    if not character_id:
        raise ValueError(
            f"cannot generate character id from name '{name}' "
            "(needs at least one alphanumeric, underscore, hyphen or space)"
        )

    if any(
        c["id"] == character_id or c["name"].lower() == name.lower()
        for c in characters
    ):
        raise ValueError(f"Character '{name}' already exists")

    validated_loras = _validate_loras(loras)
    validated_defaults = _validate_defaults(defaults)
    validated_variants = _validate_variants(variants)

    new_character = {
        "id": character_id,
        "name": name.strip(),
        "description": description.strip(),
        "model": model,
        "trigger": trigger.strip(),
        "loras": validated_loras,
        "negative": negative.strip(),
        "defaults": validated_defaults,
        "variants": validated_variants,
    }
    characters.append(new_character)
    _save_characters(characters)
    return new_character


def update_character(character_id: str, **campos: Any) -> dict[str, Any] | None:
    """Actualiza campos de un personaje existente. Devuelve None si no existe.

    Solo se actualizan los campos provistos. Si el ``name`` cambia y produce
    un id distinto, se respeta el id viejo para no romper URLs existentes
    (PUT re-etiqueta, no re-slug).
    """
    characters = _load_characters()
    for idx, character in enumerate(characters):
        if character["id"] != character_id:
            continue

        if "loras" in campos:
            campos["loras"] = _validate_loras(campos["loras"])
        if "defaults" in campos:
            campos["defaults"] = _validate_defaults(campos["defaults"])
        if "variants" in campos:
            campos["variants"] = _validate_variants(campos["variants"])

        # ``name`` se puede re-etiquetar, pero el id se preserva. Si el nombre
        # nuevo colisiona con OTRO personaje existente, lo rechazamos.
        if "name" in campos and campos["name"].strip().lower() != character["name"].lower():
            for other in characters:
                if other["id"] == character_id:
                    continue
                if (
                    other["id"] == _generate_id(campos["name"])
                    or other["name"].lower() == campos["name"].strip().lower()
                ):
                    raise ValueError(f"Character '{campos['name']}' already exists")

        for key, value in campos.items():
            if key == "name":
                character["name"] = value.strip()
            elif key == "description":
                character["description"] = value.strip()
            elif key == "model":
                character["model"] = value
            elif key == "trigger":
                character["trigger"] = value.strip()
            elif key == "negative":
                character["negative"] = value.strip()
            elif key in ("loras", "defaults", "variants"):
                character[key] = value
            # Cualquier otra clave se ignora silenciosamente: PUT no rechaza
            # campos desconocidos para mantener compatibilidad con clientes
            # que envien keys viejas.

        characters[idx] = character
        _save_characters(characters)
        return character
    return None


def delete_character(character_id: str) -> bool:
    """Elimina un personaje por id. Devuelve True si se elimino."""
    characters = _load_characters()
    for idx, character in enumerate(characters):
        if character["id"] == character_id:
            characters.pop(idx)
            _save_characters(characters)
            return True
    return False


def import_characters(
    items: Any, *, overwrite: bool = False
) -> dict[str, Any]:
    """Importa una lista de personajes desde un export JSON.

    Cada item usa el mismo formato que ``list_characters`` (name, description,
    model, trigger, loras, negative, defaults). El id se re-deriva del name (no
    se confia en el id del archivo, que podria colisionar). Duplicados: por
    defecto se SALTAN; con ``overwrite=True`` se actualizan. Cada personaje se
    valida con save_character/update_character, asi que loras/defaults invalidos
    caen en ``errors`` sin abortar el resto del lote. Devuelve un resumen
    ``{imported, skipped, errors}``.
    """
    if not isinstance(items, list):
        raise ValueError("se esperaba una lista de personajes")

    imported: list[str] = []
    skipped: list[str] = []
    errors: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            errors.append({"name": str(item)[:40], "error": "cada personaje debe ser un objeto"})
            continue
        name = (item.get("name") or "").strip()
        if not name:
            errors.append({"name": "", "error": "name requerido"})
            continue
        cid = _generate_id(name)
        campos = {
            "description": item.get("description", ""),
            "model": item.get("model"),
            "trigger": item.get("trigger", ""),
            "loras": item.get("loras", []),
            "negative": item.get("negative", ""),
            "defaults": item.get("defaults", {}),
            "variants": item.get("variants", []),
        }
        existe = get_character(cid) is not None
        try:
            if existe:
                if not overwrite:
                    skipped.append(cid)
                    continue
                update_character(cid, name=name, **campos)
            else:
                save_character(name=name, **campos)
            imported.append(cid)
        except ValueError as exc:
            errors.append({"name": name, "error": str(exc)})
    return {"imported": imported, "skipped": skipped, "errors": errors}


def aplicar_personaje(
    valores: dict[str, Any],
    provistos: set[str],
    character_id: str,
    variant_id: str | None = None,
) -> dict[str, Any]:
    """Devuelve ``valores`` con los datos del personaje rellenados.

    ``provistos`` son los campos que el cliente mando EXPLICITAMENTE en el
    body (pydantic: ``request.model_fields_set``). Lo explicito del cliente
    SIEMPRE gana: el personaje solo rellena lo que no vino.

    Reglas:
      * ``character_id`` desconocido -> ``ValueError`` listando los ids.
      * ``trigger``: si el personaje tiene trigger no vacio y el prompt NO
        lo contiene ya (case-insensitive), el prompt pasa a
        ``f"{trigger}, {prompt}"``. Si ya esta contenido, no se duplica.
      * ``negative``: si el personaje tiene negative no vacio y no esta
        contenido en ``negative_prompt``: si el negative_prompt viene
        vacio queda el del personaje, si no se concatena con ``", "``.
      * ``model``: se aplica solo si ``model`` no esta en ``provistos``
        o el valor es ``None``.
      * ``loras``: se aplican solo si ``loras`` no esta en ``provistos``
        o la lista esta vacia (no se mezclan).
      * ``defaults``: cada clave se aplica solo si esa clave no esta
        en ``provistos``.
      * NO muta el dict de entrada: devuelve uno nuevo.
    """
    character = get_character(character_id)
    if character is None:
        disponibles = ", ".join(sorted(c["id"] for c in _load_characters()))
        if disponibles:
            raise ValueError(
                f"character '{character_id}' no existe. Disponibles: {disponibles}"
            )
        raise ValueError(f"character '{character_id}' no existe. Biblioteca vacia")

    # --- variante (outfit/estilo): opcional; modifica prompt y loras ---
    variante: dict[str, Any] | None = None
    if variant_id:
        variantes = character.get("variants") or []
        variante = next((v for v in variantes if v.get("id") == variant_id), None)
        if variante is None:
            disp = ", ".join(v.get("id", "") for v in variantes)
            raise ValueError(
                f"variant '{variant_id}' no existe en '{character_id}'. "
                f"Disponibles: {disp or '(ninguna)'}"
            )

    # Defensa: no mutar el input. Construimos un dict nuevo y re-tocamos
    # solo lo que la regla indica.
    resultado = dict(valores)

    # --- trigger: prefijo al prompt, pero solo si no esta ya contenido ---
    trigger = (character.get("trigger") or "").strip()
    if trigger:
        prompt_actual = resultado.get("prompt") or ""
        if trigger.lower() not in prompt_actual.lower():
            resultado["prompt"] = f"{trigger}, {prompt_actual}"

    # --- prompt_add de la variante: se suma al FINAL del prompt (modificador
    # de look sobre la identidad base), sin duplicar si ya esta contenido ---
    if variante:
        prompt_add = (variante.get("prompt_add") or "").strip()
        if prompt_add:
            prompt_actual = resultado.get("prompt") or ""
            if prompt_add.lower() not in prompt_actual.lower():
                resultado["prompt"] = (
                    f"{prompt_actual}, {prompt_add}" if prompt_actual else prompt_add
                )

    # --- negative: concatena solo lo que no este ya ---
    negative = (character.get("negative") or "").strip()
    if negative:
        neg_actual = resultado.get("negative_prompt") or ""
        if negative.lower() not in neg_actual.lower():
            if neg_actual:
                resultado["negative_prompt"] = f"{neg_actual}, {negative}"
            else:
                resultado["negative_prompt"] = negative

    # --- model: gana el cliente si lo mando (o si ya tiene valor) ---
    if "model" not in provistos or resultado.get("model") is None:
        modelo_personaje = character.get("model")
        if modelo_personaje:
            resultado["model"] = modelo_personaje

    # --- loras: gana el cliente si mando una lista no vacia; si no, la base
    # aporta las suyas y la variante ENCADENA las propias (base + variante) ---
    if "loras" not in provistos or not resultado.get("loras"):
        loras_personaje = list(character.get("loras") or [])
        if variante:
            loras_personaje += list(variante.get("loras") or [])
        if loras_personaje:
            resultado["loras"] = loras_personaje

    # --- defaults: cada clave se aplica si no fue provista ---
    #
    # La condicion es SOLO ``key in provistos``. NO mirar tambien el valor
    # actual: ``valores`` viene de ``request.model_dump()``, que trae TODOS
    # los campos con el default del modelo pydantic (width/height=1024,
    # steps=30, cfg=7.0). Un chequeo extra del tipo "aplicar solo si el
    # actual es None o vacio" deja fuera justo a esos cuatro —los defaults
    # mas utiles de un personaje— y lo hace en SILENCIO: la imagen sale con
    # 30 pasos y parece que funciono. Se detecto generando de verdad; los
    # tests unitarios no lo veian porque llamaban con un dict minimo
    # ({"prompt": "x"}) donde 'steps' directamente no estaba.
    #
    # Distinguir "el cliente pidio 30" de "el cliente no dijo nada" es
    # exactamente para lo que esta ``provistos`` (``model_fields_set``), y ya
    # lo distingue por si solo.
    for key, value in (character.get("defaults") or {}).items():
        if key in provistos:
            continue
        resultado[key] = value

    return resultado
