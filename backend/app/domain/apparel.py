"""Apparel design contracts and release-gate semantics."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
_SHA256 = re.compile(r'^[A-Fa-f0-9]{64}$')

DEFAULT_RELEASE_GATES = (
    'reviewer_art_approved',
    'reviewer_technical_approved',
    'commercial_rights',
    'supplier_specification',
    'physical_sample',
)
APPAREL_WORKFLOW_GATES = ('reviewer_direction_approved', *DEFAULT_RELEASE_GATES)
HUMAN_APPROVAL_GATES = (
    'reviewer_direction_approved',
    'reviewer_art_approved',
    'reviewer_technical_approved',
)
SOURCE_BOUND_APPROVAL_GATES = (
    'reviewer_direction_approved',
    'reviewer_art_approved',
)


class ApparelError(Exception):
    """Base error for apparel workflow validation."""


class ApparelValidationError(ApparelError):
    """A design specification or artifact contract is invalid."""


class ApparelConflictError(ApparelError):
    """An immutable design version already exists with different content."""


class ApparelNotFoundError(ApparelError):
    """The requested design or approval does not exist."""


class ApparelAttestationRejectedError(ApparelError):
    """A human-attestation receipt is missing, invalid, expired, or mismatched."""


class ApparelAttestationUnavailableError(ApparelError):
    """The configured human-attestation authority cannot be verified safely."""


def apparel_comment_sha256(comment: str | None) -> str:
    normalized = (comment or '').strip().encode('utf-8')
    return hashlib.sha256(normalized).hexdigest()


@dataclass(frozen=True)
class ApparelHumanDecisionBinding:
    """Canonical payload approved by the external human-decision authority."""

    challenge_id: str
    nonce: str
    project_id: str
    design_id: str
    design_version: int
    gate_name: str
    decision: str
    artifact_digest: str
    comment_sha256: str
    pipeline_run_id: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            'schema': 'forja.apparel-human-decision/1',
            'challenge_id': self.challenge_id,
            'nonce': self.nonce,
            'project_id': self.project_id,
            'design_id': self.design_id,
            'design_version': self.design_version,
            'gate_name': self.gate_name,
            'decision': self.decision,
            'artifact_sha256': self.artifact_digest.lower(),
            'comment_sha256': self.comment_sha256.lower(),
            'pipeline_run_id': self.pipeline_run_id,
        }

    @property
    def canonical_sha256(self) -> str:
        payload = json.dumps(
            self.to_dict(), sort_keys=True, separators=(',', ':'), ensure_ascii=False
        ).encode('utf-8')
        return hashlib.sha256(payload).hexdigest()

    @property
    def action(self) -> str:
        return f'forja:apparel:human-decision:v1:{self.canonical_sha256}'

    @property
    def reason(self) -> str:
        pipeline = self.pipeline_run_id or 'none'
        return (
            'Forja apparel human decision v1 | '
            f'decision={self.decision} | gate={self.gate_name} | '
            f'design={self.project_id}/{self.design_id}@{self.design_version} | '
            f'artifact_sha256={self.artifact_digest.lower()} | '
            f'pipeline_run_id={pipeline} | challenge_id={self.challenge_id} | '
            f'nonce={self.nonce}'
        )


@dataclass(frozen=True)
class ApparelCanvas:
    width_px: int
    height_px: int
    dpi: int
    maximum_dimension_cm: float
    artwork_maximum_cm: float

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ApparelCanvas:
        try:
            canvas = cls(
                width_px=int(value['width_px']),
                height_px=int(value['height_px']),
                dpi=int(value['dpi']),
                maximum_dimension_cm=float(value['maximum_dimension_cm']),
                artwork_maximum_cm=float(value['artwork_maximum_cm']),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ApparelValidationError('canvas fields are missing or invalid') from exc
        if min(canvas.width_px, canvas.height_px, canvas.dpi) <= 0:
            raise ApparelValidationError('canvas dimensions and dpi must be positive')
        if max(canvas.width_px, canvas.height_px) > 20_000 or canvas.dpi > 2_400:
            raise ApparelValidationError('canvas dimensions or dpi exceed apparel-v1 limits')
        if canvas.width_px * canvas.height_px > 100_000_000:
            raise ApparelValidationError('canvas exceeds the 100 megapixel safety limit')
        if canvas.maximum_dimension_cm <= 0 or canvas.artwork_maximum_cm <= 0:
            raise ApparelValidationError('physical dimensions must be positive')
        if canvas.maximum_dimension_cm > 200:
            raise ApparelValidationError('canvas physical size exceeds apparel-v1 limits')
        if canvas.artwork_maximum_cm > canvas.maximum_dimension_cm:
            raise ApparelValidationError('artwork maximum cannot exceed canvas maximum')
        actual_max = max(canvas.width_px, canvas.height_px) / canvas.dpi * 2.54
        if abs(actual_max - canvas.maximum_dimension_cm) > 0.05:
            raise ApparelValidationError(
                f'canvas pixels imply {actual_max:.4f} cm, not '
                f'{canvas.maximum_dimension_cm:.4f} cm'
            )
        return canvas

    def to_dict(self) -> dict[str, Any]:
        return {
            'width_px': self.width_px,
            'height_px': self.height_px,
            'dpi': self.dpi,
            'maximum_dimension_cm': self.maximum_dimension_cm,
            'artwork_maximum_cm': self.artwork_maximum_cm,
        }


@dataclass(frozen=True)
class ApparelDesignSpec:
    project_id: str
    collection_id: str
    design_id: str
    version: int
    name: str
    approved_source_sha256: str
    canvas: ApparelCanvas
    colorways: tuple[str, ...]
    print_methods: tuple[str, ...]
    gate_status: dict[str, bool]
    release_gates: tuple[str, ...] = DEFAULT_RELEASE_GATES

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ApparelDesignSpec:
        identifiers = ('project_id', 'collection_id', 'design_id')
        for key in identifiers:
            raw = value.get(key)
            if not isinstance(raw, str) or _ID.fullmatch(raw) is None:
                raise ApparelValidationError(f'{key} is invalid')
        name = value.get('name')
        if not isinstance(name, str) or not name.strip():
            raise ApparelValidationError('name must be a non-empty string')
        if len(name.strip()) > 200:
            raise ApparelValidationError('name exceeds 200 characters')
        source_digest = value.get('approved_source_sha256')
        if not isinstance(source_digest, str) or _SHA256.fullmatch(source_digest) is None:
            raise ApparelValidationError('approved_source_sha256 must be SHA-256')
        version = value.get('version', 1)
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ApparelValidationError('version must be a positive integer')
        canvas_value = value.get('canvas')
        if not isinstance(canvas_value, dict):
            raise ApparelValidationError('canvas must be an object')
        colorways = cls._strings(value.get('colorways'), 'colorways')
        methods = cls._strings(value.get('print_methods'), 'print_methods')
        gates = value.get('gate_status', {})
        if not isinstance(gates, dict) or not all(
            isinstance(key, str) and key and isinstance(item, bool)
            for key, item in gates.items()
        ):
            raise ApparelValidationError('gate_status must contain boolean values')
        if gates:
            raise ApparelValidationError(
                'gate_status is append-only runtime state and must not be embedded in a design'
            )
        raw_release = value.get('release_gates', DEFAULT_RELEASE_GATES)
        release_gates = cls._strings(raw_release, 'release_gates')
        if release_gates != DEFAULT_RELEASE_GATES:
            raise ApparelValidationError(
                'release_gates must preserve the mandatory apparel-v1 safety gates'
            )
        return cls(
            project_id=str(value['project_id']),
            collection_id=str(value['collection_id']),
            design_id=str(value['design_id']),
            version=version,
            name=name.strip(),
            approved_source_sha256=source_digest.lower(),
            canvas=ApparelCanvas.from_dict(canvas_value),
            colorways=colorways,
            print_methods=methods,
            gate_status={str(key): bool(item) for key, item in gates.items()},
            release_gates=release_gates,
        )

    @staticmethod
    def _strings(value: Any, label: str) -> tuple[str, ...]:
        if not isinstance(value, (list, tuple)) or not value:
            raise ApparelValidationError(f'{label} must be a non-empty list')
        items = tuple(str(item).strip() for item in value if isinstance(item, str))
        if len(items) != len(value) or any(not item for item in items):
            raise ApparelValidationError(f'{label} contains an invalid value')
        if len(items) != len(set(items)):
            raise ApparelValidationError(f'{label} contains duplicates')
        if len(items) > 32 or any(len(item) > 100 for item in items):
            raise ApparelValidationError(f'{label} exceeds apparel-v1 limits')
        return items

    def to_dict(self) -> dict[str, Any]:
        return {
            'project_id': self.project_id,
            'collection_id': self.collection_id,
            'design_id': self.design_id,
            'version': self.version,
            'name': self.name,
            'approved_source_sha256': self.approved_source_sha256,
            'canvas': self.canvas.to_dict(),
            'colorways': list(self.colorways),
            'print_methods': list(self.print_methods),
            'gate_status': self.gate_status,
            'release_gates': list(self.release_gates),
        }

    @property
    def fingerprint(self) -> str:
        payload = json.dumps(
            self.to_dict(), sort_keys=True, separators=(',', ':'), ensure_ascii=False
        ).encode('utf-8')
        return hashlib.sha256(payload).hexdigest()

    def readiness(self, approvals: dict[str, bool] | None = None) -> dict[str, Any]:
        status = dict(self.gate_status)
        status.update(approvals or {})
        missing = [gate for gate in self.release_gates if status.get(gate) is not True]
        return {
            'project_id': self.project_id,
            'design_id': self.design_id,
            'design_version': self.version,
            'required_gates': list(self.release_gates),
            'gate_status': status,
            'missing_gates': missing,
            'release_ready': not missing,
        }
