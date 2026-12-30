"""Validate a fail-closed replacement input for production Wave 1 Case C.

This adapter validates identity, provenance, hash and current CPU QA only. It never
executes a pipeline, writes human authority, uses a provider or credits a canary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, cast

from PIL import Image

from app.application.design_batches import validate_isolated_artwork
from app.persistence.atomic import atomic_write_json
from scripts.preflight_production_wave import (
    ProductionWaveValidationError,
    SHA256,
    _asset_path,
    _case_result,
    _relative_path,
    _sha256,
    _trusted_asset_roots,
)


SCHEMA = 'forja-wave-replacement-intake/1'
EVIDENCE_SCHEMA = 'forja-wave-replacement-intake-evidence/1'
PROVENANCE_SCHEMA = 'forja-wave-replacement-source/1'
EXPECTED_WAVE = 'production-ramp-wave-1'
EXPECTED_CASE = 'C_revision'
EXPECTED_PROJECT = 'anime-capsules'
EXPECTED_DESIGN = 'SEA-004'


class WaveReplacementIntakeError(ValueError):
    """Replacement input is absent from, or violates, its fail-closed contract."""


def _load_object(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError) as exc:
        raise WaveReplacementIntakeError(f'invalid JSON document: {path}') from exc
    if not isinstance(raw, dict):
        raise WaveReplacementIntakeError(f'JSON root must be an object: {path}')
    return raw


def _workspace_document(workspace: Path, raw: object, *, field: str) -> Path:
    relative = _relative_path(raw, field=field)
    try:
        path = (workspace / relative).resolve(strict=True)
    except OSError as exc:
        raise WaveReplacementIntakeError(f'{field} does not exist') from exc
    if not path.is_relative_to(workspace) or not path.is_file():
        raise WaveReplacementIntakeError(f'{field} must be a workspace file')
    return path


def _required_text(raw: object, *, field: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise WaveReplacementIntakeError(f'{field} must be a non-empty string')
    return raw


def _sha_list(raw: object, *, field: str) -> tuple[str, ...]:
    if not isinstance(raw, list) or not raw:
        raise WaveReplacementIntakeError(f'{field} must be a non-empty list')
    values: list[str] = []
    for value in raw:
        if not isinstance(value, str) or SHA256.fullmatch(value) is None:
            raise WaveReplacementIntakeError(f'{field} must contain lowercase SHA-256 values')
        values.append(value)
    if len(values) != len(set(values)):
        raise WaveReplacementIntakeError(f'{field} contains duplicates')
    return tuple(values)


def _identity(config: dict[str, Any]) -> None:
    expected = {
        'schema': SCHEMA,
        'wave_id': EXPECTED_WAVE,
        'case': EXPECTED_CASE,
        'project_id': EXPECTED_PROJECT,
        'design_id': EXPECTED_DESIGN,
    }
    observed = {key: config.get(key) for key in expected}
    if observed != expected:
        raise WaveReplacementIntakeError('replacement intake identity is not Wave 1 Case C')
    if config.get('production_canaries_credited') != 0:
        raise WaveReplacementIntakeError('replacement intake cannot credit production canaries')
    authority = config.get('authority')
    required_authority = {
        'human_decisions_written': False,
        'commercial_release_authorized': False,
        'gpu_authorized': False,
    }
    if authority != required_authority:
        raise WaveReplacementIntakeError('replacement intake authority boundary is invalid')


def _current_frontier(
    workspace: Path, config: dict[str, Any], rejected_hashes: tuple[str, ...]
) -> tuple[dict[str, Any], tuple[Path, ...], int, str]:
    wave_path = _workspace_document(
        workspace, config.get('wave_config_path'), field='wave_config_path'
    )
    admission_path = _workspace_document(
        workspace, config.get('wave_admission_path'), field='wave_admission_path'
    )
    wave = _load_object(wave_path)
    if wave.get('schema') != 'forja-production-wave/1' or wave.get('wave_id') != EXPECTED_WAVE:
        raise WaveReplacementIntakeError('current production Wave 1 config is invalid')
    cases = wave.get('cases')
    if not isinstance(cases, list):
        raise WaveReplacementIntakeError('current production Wave 1 cases are invalid')
    matches = [
        item
        for item in cases
        if isinstance(item, dict) and item.get('case') == EXPECTED_CASE
    ]
    if len(matches) != 1:
        raise WaveReplacementIntakeError('current Wave 1 Case C identity is ambiguous')
    current = matches[0]
    if (
        current.get('project_id') != EXPECTED_PROJECT
        or current.get('design_id') != EXPECTED_DESIGN
        or current.get('expected_result') != 'fail'
    ):
        raise WaveReplacementIntakeError('current Wave 1 Case C contract drifted')
    current_version = current.get('design_version')
    current_sha = current.get('asset_sha256')
    if not isinstance(current_version, int) or current_version < 1:
        raise WaveReplacementIntakeError('current Case C design version is invalid')
    if not isinstance(current_sha, str) or current_sha not in rejected_hashes:
        raise WaveReplacementIntakeError('current Case C source is not in rejected lineage')

    roots = _trusted_asset_roots(workspace, wave.get('asset_roots'))
    current_qa = _case_result(workspace, current, roots)
    if (
        current_qa.get('status') != 'PASS'
        or current_qa.get('actual_result') != 'fail'
        or current_qa.get('asset_sha256') != current_sha
    ):
        raise WaveReplacementIntakeError('current Case C rejection is no longer reproducible')

    admission = _load_object(admission_path)
    admission_cases = admission.get('cases')
    admission_match = []
    if isinstance(admission_cases, list):
        admission_match = [
            item
            for item in admission_cases
            if isinstance(item, dict) and item.get('case') == EXPECTED_CASE
        ]
    if (
        admission.get('status') != 'PASS'
        or admission.get('gate') != 'WAVE1_ADMISSION_LOCKED'
        or admission.get('selection_state') != 'SELECTED_NOT_PROCESSED'
        or admission.get('production_canaries_credited') != 0
        or len(admission_match) != 1
        or admission_match[0].get('pins', {}).get('source_sha256') != current_sha
        or admission_match[0].get('observed', {}).get('strict_qa_result') != 'fail'
    ):
        raise WaveReplacementIntakeError('locked Wave 1 admission no longer matches Case C')

    return current_qa, roots, current_version, current_sha


def _rejection_context(config: dict[str, Any], rejected_hashes: tuple[str, ...]) -> dict[str, Any]:
    rejection = config.get('rejection')
    if not isinstance(rejection, dict):
        raise WaveReplacementIntakeError('rejection must be an object')
    revision_id = _required_text(
        rejection.get('source_revision_id'), field='rejection.source_revision_id'
    )
    revision_sha = rejection.get('source_revision_sha256')
    decision_sha = rejection.get('decision_record_sha256')
    if rejection.get('decision') != 'changes_requested':
        raise WaveReplacementIntakeError('Case C requires a genuine changes_requested decision')
    if not isinstance(revision_sha, str) or revision_sha not in rejected_hashes:
        raise WaveReplacementIntakeError('rejected source revision SHA is not pinned')
    if not isinstance(decision_sha, str) or SHA256.fullmatch(decision_sha) is None:
        raise WaveReplacementIntakeError('decision record SHA-256 is invalid')
    request = config.get('replacement_request')
    if not isinstance(request, dict):
        raise WaveReplacementIntakeError('replacement_request must be an object')
    if request.get('status') != 'pending_reviewer_authorization':
        raise WaveReplacementIntakeError('replacement request status must remain fail-closed')
    request_sha = request.get('request_record_sha256')
    if not isinstance(request_sha, str) or SHA256.fullmatch(request_sha) is None:
        raise WaveReplacementIntakeError('replacement request record SHA-256 is invalid')
    return {
        'source_revision_id': revision_id,
        'source_revision_sha256': revision_sha,
        'decision': 'changes_requested',
        'decision_record_sha256': decision_sha,
        'replacement_scope_id': _required_text(
            request.get('scope_id'), field='replacement_request.scope_id'
        ),
        'replacement_request_status': 'pending_reviewer_authorization',
        'replacement_request_record_sha256': request_sha,
    }


def _candidate_requirements(config: dict[str, Any]) -> dict[str, Any]:
    raw = config.get('candidate_requirements')
    if not isinstance(raw, dict):
        raise WaveReplacementIntakeError('candidate_requirements must be an object')
    width = raw.get('width_px')
    height = raw.get('height_px')
    dpi = raw.get('dpi')
    if not isinstance(width, int) or width < 1:
        raise WaveReplacementIntakeError('candidate width_px must be a positive integer')
    if not isinstance(height, int) or height < 1:
        raise WaveReplacementIntakeError('candidate height_px must be a positive integer')
    if not isinstance(dpi, int) or dpi < 72:
        raise WaveReplacementIntakeError('candidate dpi must be at least 72')
    if raw.get('mode') != 'RGBA':
        raise WaveReplacementIntakeError('candidate mode must be RGBA')
    if raw.get('strict_surrounding_shape_qa') is not True:
        raise WaveReplacementIntakeError('candidate must require strict surrounding-shape QA')
    return {
        'width_px': width,
        'height_px': height,
        'dpi': dpi,
        'mode': 'RGBA',
        'strict_surrounding_shape_qa': True,
    }


def _candidate(
    workspace: Path,
    raw: dict[str, Any],
    roots: tuple[Path, ...],
    current_version: int,
    rejected_hashes: tuple[str, ...],
    rejected_revision_id: str,
    rejected_revision_sha: str,
    requirements: dict[str, Any],
) -> dict[str, Any]:
    version = raw.get('design_version')
    if not isinstance(version, int) or version <= current_version:
        raise WaveReplacementIntakeError('replacement design_version must advance Case C')
    source_revision_id = _required_text(
        raw.get('source_revision_id'), field='candidate.source_revision_id'
    )
    if source_revision_id == rejected_revision_id:
        raise WaveReplacementIntakeError('replacement source revision must be new')
    expected_sha = raw.get('asset_sha256')
    if not isinstance(expected_sha, str) or SHA256.fullmatch(expected_sha) is None:
        raise WaveReplacementIntakeError('candidate.asset_sha256 must be lowercase SHA-256')
    if expected_sha in rejected_hashes:
        raise WaveReplacementIntakeError('candidate reuses a rejected source-lineage hash')
    asset = _asset_path(workspace, raw.get('asset_path'), roots)
    if _sha256(asset) != expected_sha:
        raise WaveReplacementIntakeError('candidate asset hash mismatch')

    provenance = _asset_path(workspace, raw.get('provenance_manifest_path'), roots)
    provenance_sha = raw.get('provenance_manifest_sha256')
    if not isinstance(provenance_sha, str) or SHA256.fullmatch(provenance_sha) is None:
        raise WaveReplacementIntakeError('candidate provenance SHA-256 is invalid')
    if _sha256(provenance) != provenance_sha:
        raise WaveReplacementIntakeError('candidate provenance manifest hash mismatch')
    manifest = _load_object(provenance)
    expected_manifest = {
        'schema': PROVENANCE_SCHEMA,
        'wave_id': EXPECTED_WAVE,
        'case': EXPECTED_CASE,
        'project_id': EXPECTED_PROJECT,
        'design_id': EXPECTED_DESIGN,
        'design_version': version,
        'source_revision_id': source_revision_id,
        'asset_path': Path(str(raw.get('asset_path'))).as_posix(),
        'asset_sha256': expected_sha,
    }
    if {key: manifest.get(key) for key in expected_manifest} != expected_manifest:
        raise WaveReplacementIntakeError('candidate provenance identity does not match intake')
    origin = manifest.get('origin')
    if not isinstance(origin, dict):
        raise WaveReplacementIntakeError('candidate provenance origin must be an object')
    _required_text(origin.get('method'), field='provenance.origin.method')
    _required_text(origin.get('producer'), field='provenance.origin.producer')
    _required_text(origin.get('change_summary'), field='provenance.origin.change_summary')
    if origin.get('gpu_used') is not False:
        raise WaveReplacementIntakeError('candidate provenance must explicitly be non-GPU')
    if (
        origin.get('parent_revision_id') != rejected_revision_id
        or origin.get('parent_revision_sha256') != rejected_revision_sha
    ):
        raise WaveReplacementIntakeError('candidate provenance parent revision is invalid')
    expected_canvas = {
        key: requirements[key] for key in ('width_px', 'height_px', 'dpi', 'mode')
    }
    if manifest.get('canvas') != expected_canvas:
        raise WaveReplacementIntakeError('candidate provenance canvas is invalid')

    try:
        with Image.open(asset) as image:
            image.load()
            if [image.width, image.height] != [
                requirements['width_px'],
                requirements['height_px'],
            ]:
                raise ValueError('el master no tiene el canvas requerido')
            if image.mode != requirements['mode']:
                raise ValueError('el master no es RGBA')
            alpha = image.getchannel('A')
            corners = (
                cast(int, alpha.getpixel((0, 0))),
                cast(int, alpha.getpixel((image.width - 1, 0))),
                cast(int, alpha.getpixel((0, image.height - 1))),
                cast(int, alpha.getpixel((image.width - 1, image.height - 1))),
            )
            if any(value > 8 for value in corners):
                raise ValueError('el master no conserva las esquinas transparentes')
            raw_dpi = image.info.get('dpi')
            if (
                not isinstance(raw_dpi, tuple)
                or len(raw_dpi) < 2
                or any(abs(float(value) - requirements['dpi']) > 1 for value in raw_dpi[:2])
            ):
                raise ValueError('el master no conserva el DPI requerido')
            metrics = validate_isolated_artwork(image, forbid_surrounding_shapes=True)
            dimensions = [image.width, image.height]
            mode = image.mode
    except (OSError, ValueError) as exc:
        raise WaveReplacementIntakeError(f'candidate strict technical QA failed: {exc}') from exc
    return {
        'design_version': version,
        'source_revision_id': source_revision_id,
        'asset_path': Path(str(raw.get('asset_path'))).as_posix(),
        'asset_sha256': expected_sha,
        'provenance_manifest_path': Path(
            str(raw.get('provenance_manifest_path'))
        ).as_posix(),
        'provenance_manifest_sha256': provenance_sha,
        'dimensions': dimensions,
        'mode': mode,
        'dpi': requirements['dpi'],
        'alpha_corners_clear': True,
        'strict_qa_result': 'pass',
        'strict_qa_metrics': metrics,
    }


def validate_replacement_intake(
    workspace: Path, config: dict[str, Any]
) -> dict[str, Any]:
    """Return waiting or validated evidence without mutating production state."""
    workspace = workspace.expanduser().resolve(strict=True)
    _identity(config)
    rejected_hashes = _sha_list(
        config.get('rejected_source_sha256s'), field='rejected_source_sha256s'
    )
    rejection = _rejection_context(config, rejected_hashes)
    requirements = _candidate_requirements(config)
    current_qa, roots, current_version, current_sha = _current_frontier(
        workspace, config, rejected_hashes
    )
    fingerprint = hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(',', ':')).encode('utf-8')
    ).hexdigest()
    base = {
        'schema': EVIDENCE_SCHEMA,
        'wave_id': EXPECTED_WAVE,
        'case': EXPECTED_CASE,
        'project_id': EXPECTED_PROJECT,
        'design_id': EXPECTED_DESIGN,
        'intake_fingerprint': fingerprint,
        'current_rejection': {
            **rejection,
            'design_version': current_version,
            'asset_sha256': current_sha,
            'strict_qa_result': current_qa['actual_result'],
            'strict_qa_error': current_qa['qa_error'],
        },
        'rejected_source_sha256s': list(rejected_hashes),
        'candidate_requirements': requirements,
        'production_canaries_credited': 0,
        'authority': {
            'pipeline_executed': False,
            'artifact_store_written': False,
            'gpu_used': False,
            'human_decisions_written': False,
            'commercial_release_authorized': False,
        },
    }
    raw_candidate = config.get('candidate')
    if raw_candidate is None:
        return {
            **base,
            'status': 'REPLACEMENT_INPUT_REQUIRED',
            'gate': None,
            'candidate': None,
            'next_required_action': (
                'SUPPLY_NEW_HASH_PINNED_SEA_004_REVISION_WITH_PROVENANCE'
            ),
        }
    if not isinstance(raw_candidate, dict):
        raise WaveReplacementIntakeError('candidate must be null or an object')
    accepted = _candidate(
        workspace,
        raw_candidate,
        roots,
        current_version,
        rejected_hashes,
        rejection['source_revision_id'],
        rejection['source_revision_sha256'],
        requirements,
    )
    return {
        **base,
        'status': 'VALIDATED_NOT_EXECUTED',
        'gate': 'WAVE1_C_REPLACEMENT_INPUT_VALIDATED',
        'candidate': accepted,
        'next_required_action': 'EXPLICIT_ADMIN_EXECUTION_WITH_FRESH_SNAPSHOT',
    }


def _path(workspace: Path, raw: Path) -> Path:
    return raw if raw.is_absolute() else workspace / raw


def main() -> int:
    workspace_default = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, default=workspace_default)
    parser.add_argument(
        '--config',
        type=Path,
        default=Path('config/production-wave-1-c-replacement.json'),
    )
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    workspace = args.workspace.expanduser().resolve(strict=True)
    try:
        config = _load_object(_path(workspace, args.config))
        report = validate_replacement_intake(workspace, config)
        exit_code = 0
    except (WaveReplacementIntakeError, ProductionWaveValidationError) as exc:
        report = {
            'schema': EVIDENCE_SCHEMA,
            'status': 'REJECTED',
            'gate': None,
            'production_canaries_credited': 0,
            'error': str(exc),
            'authority': {
                'pipeline_executed': False,
                'artifact_store_written': False,
                'gpu_used': False,
                'human_decisions_written': False,
                'commercial_release_authorized': False,
            },
        }
        exit_code = 1
    if args.output is not None:
        atomic_write_json(_path(workspace, args.output), report)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
