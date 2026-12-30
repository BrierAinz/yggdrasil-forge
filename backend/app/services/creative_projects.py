"""Registro y reglas de proyectos creativos externos.

Los manifiestos viven fuera del repositorio de la Forja. Esto permite que un
cliente conserve su brief, trazabilidad y estados de aprobación junto con sus
entregables, mientras la API aplica esas reglas al preparar una generación.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from app.domain.project_errors import (
    ProjectBlockedError,
    ProjectNotFoundError,
    ProjectRegistryError,
    ProjectSelectionError,
)


_PROJECT_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _default_registry_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "projects"


def _validate_scope(scope: dict[str, Any], label: str) -> None:
    """Valida campos compartidos por proyecto, colección y diseño."""

    if "generation_enabled" in scope and not isinstance(scope["generation_enabled"], bool):
        raise ProjectRegistryError(f"{label}.generation_enabled debe ser booleano")

    gate_status = scope.get("gate_status", {})
    if not isinstance(gate_status, dict):
        raise ProjectRegistryError(f"{label}.gate_status debe ser un objeto")
    for key, value in gate_status.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(value, bool):
            raise ProjectRegistryError(
                f"{label}.gate_status sólo acepta claves no vacías y valores booleanos"
            )

    policy = scope.get("prompt_policy", {})
    if not isinstance(policy, dict):
        raise ProjectRegistryError(f"{label}.prompt_policy debe ser un objeto")
    for key in ("positive_prefix", "positive_suffix", "negative_terms"):
        if key not in policy:
            continue
        value = policy[key]
        if isinstance(value, str):
            valid = bool(value.strip())
        elif isinstance(value, list):
            valid = all(isinstance(item, str) and bool(item.strip()) for item in value)
        else:
            valid = False
        if not valid:
            raise ProjectRegistryError(
                f"{label}.prompt_policy.{key} debe ser un string no vacío o lista de strings"
            )


def _validate_manifest(manifest: dict[str, Any], path: Path) -> None:
    """Rechaza manifiestos ambiguos antes de que lleguen a generación."""

    schema_version = manifest.get("schema_version", 1)
    if schema_version != 1:
        raise ProjectRegistryError(f"{path}: schema_version no soportada: {schema_version}")

    _validate_scope(manifest, str(path))

    workflow = manifest.get("workflow", {})
    if not isinstance(workflow, dict):
        raise ProjectRegistryError(f"{path}: workflow debe ser un objeto")
    gates = workflow.get("gates", {})
    if not isinstance(gates, dict):
        raise ProjectRegistryError(f"{path}: workflow.gates debe ser un objeto")
    for stage in ("concept", "production"):
        if stage not in gates:
            continue
        required = gates[stage]
        if not isinstance(required, list) or not all(
            isinstance(item, str) and bool(item.strip()) for item in required
        ):
            raise ProjectRegistryError(
                f"{path}: workflow.gates.{stage} debe ser una lista de strings no vacíos"
            )
        if len(required) != len(set(required)):
            raise ProjectRegistryError(f"{path}: workflow.gates.{stage} contiene duplicados")

    collection_ids: set[str] = set()
    design_ids: set[str] = set()
    for collection_index, collection in enumerate(manifest.get("collections", [])):
        label = f"{path}: collections[{collection_index}]"
        if not isinstance(collection, dict):
            raise ProjectRegistryError(f"{label} debe ser un objeto")
        collection_id = collection.get("id")
        if not isinstance(collection_id, str) or _PROJECT_ID.fullmatch(collection_id) is None:
            raise ProjectRegistryError(f"{label}.id es inválido")
        if collection_id in collection_ids:
            raise ProjectRegistryError(f"{path}: colección duplicada '{collection_id}'")
        collection_ids.add(collection_id)
        if not isinstance(collection.get("name"), str) or not collection["name"].strip():
            raise ProjectRegistryError(f"{label}.name debe ser un string no vacío")
        _validate_scope(collection, label)

        designs = collection.get("designs", [])
        if not isinstance(designs, list):
            raise ProjectRegistryError(f"{label}.designs debe ser una lista")
        for design_index, design in enumerate(designs):
            design_label = f"{label}.designs[{design_index}]"
            if not isinstance(design, dict):
                raise ProjectRegistryError(f"{design_label} debe ser un objeto")
            design_id = design.get("id")
            if not isinstance(design_id, str) or _PROJECT_ID.fullmatch(design_id) is None:
                raise ProjectRegistryError(f"{design_label}.id es inválido")
            if design_id in design_ids:
                raise ProjectRegistryError(f"{path}: diseño duplicado '{design_id}'")
            design_ids.add(design_id)
            if not isinstance(design.get("name"), str) or not design["name"].strip():
                raise ProjectRegistryError(f"{design_label}.name debe ser un string no vacío")
            _validate_scope(design, design_label)


def registry_dirs() -> list[Path]:
    """Directorios configurados con ``FORJA_PROJECTS_DIR``.

    Se acepta más de uno separado por ``os.pathsep`` (``;`` en Windows). Si
    no hay variable, se usa ``data/projects`` como registro local opcional.
    """

    configured = os.getenv("FORJA_PROJECTS_DIR", "").strip()
    if not configured:
        return [_default_registry_dir()]
    return [Path(item.strip()) for item in configured.split(os.pathsep) if item.strip()]


def _manifest_files() -> list[Path]:
    files: set[Path] = set()
    for root in registry_dirs():
        if root.is_file():
            files.add(root)
            continue
        if not root.is_dir():
            continue
        files.update(root.rglob("forja-project.json"))
        files.update(root.rglob("*.forja.json"))
    return sorted(files, key=lambda item: str(item).casefold())


def _load_manifest(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ProjectRegistryError(f"No se pudo leer {path}: {exc}") from exc

    if not isinstance(manifest, dict):
        raise ProjectRegistryError(f"{path} debe contener un objeto JSON")
    project_id = manifest.get("id")
    if not isinstance(project_id, str) or _PROJECT_ID.fullmatch(project_id) is None:
        raise ProjectRegistryError(f"{path} tiene un id de proyecto inválido")
    if not isinstance(manifest.get("name"), str) or not manifest["name"].strip():
        raise ProjectRegistryError(f"{path} no declara un nombre de proyecto")
    if not isinstance(manifest.get("collections", []), list):
        raise ProjectRegistryError(f"{path}: collections debe ser una lista")
    _validate_manifest(manifest, path)
    return manifest


def _load_registry() -> dict[str, dict[str, Any]]:
    projects: dict[str, dict[str, Any]] = {}
    sources: dict[str, Path] = {}
    for path in _manifest_files():
        manifest = _load_manifest(path)
        project_id = manifest["id"]
        if project_id in projects:
            raise ProjectRegistryError(
                f"Proyecto duplicado '{project_id}' en {sources[project_id]} y {path}"
            )
        projects[project_id] = manifest
        sources[project_id] = path
    return projects


def list_projects() -> list[dict[str, Any]]:
    """Lista resúmenes estables, sin volcar todo el brief en cada consulta."""

    result: list[dict[str, Any]] = []
    for project in _load_registry().values():
        collections = project.get("collections", [])
        design_count = sum(
            len(collection.get("designs", []))
            for collection in collections
            if isinstance(collection, dict) and isinstance(collection.get("designs", []), list)
        )
        result.append(
            {
                "id": project["id"],
                "name": project["name"],
                "client": project.get("client"),
                "status": project.get("status", "active"),
                "collections": len(collections),
                "designs": design_count,
            }
        )
    return sorted(result, key=lambda item: str(item["name"]).casefold())


def get_project(project_id: str) -> dict[str, Any]:
    project = _load_registry().get(project_id)
    if project is None:
        raise ProjectNotFoundError(f"Proyecto '{project_id}' no encontrado")
    return project


def _find_selection(
    project: dict[str, Any],
    collection_id: str | None,
    design_id: str | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    collection: dict[str, Any] | None = None
    design: dict[str, Any] | None = None

    if collection_id is not None:
        for candidate in project.get("collections", []):
            if isinstance(candidate, dict) and candidate.get("id") == collection_id:
                collection = candidate
                break
        if collection is None:
            raise ProjectSelectionError(
                f"La colección '{collection_id}' no pertenece a '{project['id']}'"
            )

    if design_id is not None:
        search_space = [collection] if collection is not None else project.get("collections", [])
        for candidate_collection in search_space:
            if not isinstance(candidate_collection, dict):
                continue
            for candidate in candidate_collection.get("designs", []):
                if isinstance(candidate, dict) and candidate.get("id") == design_id:
                    if design is not None:
                        raise ProjectRegistryError(
                            f"Diseño duplicado '{design_id}' en '{project['id']}'"
                        )
                    collection = candidate_collection
                    design = candidate
        if design is None:
            raise ProjectSelectionError(f"El diseño '{design_id}' no pertenece a '{project['id']}'")

    return collection, design


def _merged_gate_status(*scopes: dict[str, Any] | None) -> dict[str, bool]:
    result: dict[str, bool] = {}
    for scope in scopes:
        if not scope:
            continue
        status = scope.get("gate_status", {})
        if not isinstance(status, dict):
            continue
        for key, value in status.items():
            if isinstance(key, str) and isinstance(value, bool):
                result[key] = value
    return result


def readiness(
    project_id: str,
    *,
    stage: str = "concept",
    collection_id: str | None = None,
    design_id: str | None = None,
) -> dict[str, Any]:
    """Evalúa las compuertas sin modificar el manifiesto ni gastar créditos."""

    if stage not in {"concept", "production"}:
        raise ProjectSelectionError("stage debe ser 'concept' o 'production'")
    project = get_project(project_id)
    collection, design = _find_selection(project, collection_id, design_id)

    workflow = project.get("workflow", {})
    gates_by_stage = workflow.get("gates", {}) if isinstance(workflow, dict) else {}
    required = gates_by_stage.get(stage, []) if isinstance(gates_by_stage, dict) else []
    if not isinstance(required, list) or not all(isinstance(item, str) for item in required):
        raise ProjectRegistryError(
            f"{project_id}: workflow.gates.{stage} debe ser una lista de strings"
        )

    status = _merged_gate_status(project, collection, design)
    missing = [gate for gate in required if status.get(gate) is not True]

    generation_enabled = True
    for scope in (project, collection, design):
        if scope is not None and scope.get("generation_enabled") is False:
            generation_enabled = False
    if not generation_enabled:
        missing.insert(0, "generation_enabled")

    return {
        "project_id": project_id,
        "stage": stage,
        "collection_id": collection.get("id") if collection else None,
        "design_id": design.get("id") if design else None,
        "required_gates": required,
        "gate_status": status,
        "missing_gates": list(dict.fromkeys(missing)),
        "ready": not missing,
    }


def _policy_terms(scope: dict[str, Any] | None, key: str) -> list[str]:
    if not scope:
        return []
    policy = scope.get("prompt_policy", {})
    if not isinstance(policy, dict):
        return []
    value = policy.get(key, [])
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list):
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]
    return []


def _join_prompt(parts: list[str]) -> str:
    return ", ".join(part.strip(" ,") for part in parts if part.strip(" ,"))


def prepare_generation(
    project_id: str,
    *,
    prompt: str,
    negative_prompt: str = "",
    stage: str = "concept",
    collection_id: str | None = None,
    design_id: str | None = None,
) -> dict[str, Any]:
    """Aplica el brief y bloquea trabajos que no superan sus compuertas."""

    if not prompt.strip():
        raise ProjectSelectionError("prompt no puede estar vacío")
    project = get_project(project_id)
    collection, design = _find_selection(project, collection_id, design_id)
    state = readiness(
        project_id,
        stage=stage,
        collection_id=collection_id,
        design_id=design_id,
    )
    if not state["ready"]:
        missing = ", ".join(state["missing_gates"])
        raise ProjectBlockedError(
            f"'{project_id}' no está listo para {stage}; faltan: {missing}",
            state,
        )

    prepared_prompt = _join_prompt(
        _policy_terms(project, "positive_prefix")
        + _policy_terms(collection, "positive_prefix")
        + _policy_terms(design, "positive_prefix")
        + [prompt]
        + _policy_terms(project, "positive_suffix")
        + _policy_terms(collection, "positive_suffix")
        + _policy_terms(design, "positive_suffix")
    )
    prepared_negative = _join_prompt(
        ([negative_prompt] if negative_prompt.strip() else [])
        + _policy_terms(project, "negative_terms")
        + _policy_terms(collection, "negative_terms")
        + _policy_terms(design, "negative_terms")
    )
    rights_status = design.get("rights_status") if design else None
    if rights_status is None and collection is not None:
        rights_status = collection.get("rights_status")

    context = {
        "id": project["id"],
        "name": project["name"],
        "client": project.get("client"),
        "stage": stage,
        "collection_id": collection.get("id") if collection else None,
        "design_id": design.get("id") if design else None,
        "rights_status": rights_status,
        "gate_status": state["gate_status"],
    }
    return {
        "prompt": prepared_prompt,
        "negative_prompt": prepared_negative,
        "project": context,
        "readiness": state,
    }
