"""Immutable commercial-release request contracts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.domain.apparel import ApparelValidationError

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
_HEX32 = re.compile(r'^[A-Fa-f0-9]{32}$')
_ROLE = re.compile(r'^[a-z][a-z0-9_]{0,63}$')
_SHA256 = re.compile(r'^[A-Fa-f0-9]{64}$')


@dataclass(frozen=True)
class CommercialReleaseArtifact:
    role: str
    artifact_digest: str

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> CommercialReleaseArtifact:
        role = value.get('role')
        digest = value.get('artifact_digest')
        if not isinstance(role, str) or _ROLE.fullmatch(role) is None:
            raise ApparelValidationError('commercial release artifact role is invalid')
        if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
            raise ApparelValidationError(
                'commercial release artifact_digest must be SHA-256'
            )
        return cls(role=role, artifact_digest=digest.lower())

    def to_dict(self) -> dict[str, str]:
        return {'role': self.role, 'artifact_digest': self.artifact_digest}


@dataclass(frozen=True)
class CommercialReleaseRequest:
    project_id: str
    design_id: str
    design_version: int
    supplier_id: str
    specification_id: str
    sample_id: str
    artifacts: tuple[CommercialReleaseArtifact, ...]
    notes: str | None = None

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> CommercialReleaseRequest:
        for key in ('project_id', 'design_id', 'supplier_id'):
            raw = value.get(key)
            if not isinstance(raw, str) or _ID.fullmatch(raw) is None:
                raise ApparelValidationError(f'{key} is invalid')
        version = value.get('design_version')
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ApparelValidationError('design_version must be a positive integer')
        for key in ('specification_id', 'sample_id'):
            raw = value.get(key)
            if not isinstance(raw, str) or _HEX32.fullmatch(raw) is None:
                raise ApparelValidationError(f'{key} must be a 32-character hex ID')
        raw_artifacts = value.get('artifacts')
        if not isinstance(raw_artifacts, (list, tuple)) or not 1 <= len(raw_artifacts) <= 50:
            raise ApparelValidationError('commercial release requires 1-50 artifacts')
        artifacts = tuple(
            CommercialReleaseArtifact.from_dict(item)
            if isinstance(item, dict)
            else (_raise_invalid_artifact())
            for item in raw_artifacts
        )
        roles = [item.role for item in artifacts]
        digests = [item.artifact_digest for item in artifacts]
        if len(roles) != len(set(roles)):
            raise ApparelValidationError('commercial release artifact roles contain duplicates')
        if len(digests) != len(set(digests)):
            raise ApparelValidationError('commercial release artifact hashes contain duplicates')
        raw_notes = value.get('notes')
        if raw_notes is not None and (
            not isinstance(raw_notes, str)
            or not raw_notes.strip()
            or len(raw_notes.strip()) > 4000
        ):
            raise ApparelValidationError('commercial release notes are invalid')
        return cls(
            project_id=str(value['project_id']),
            design_id=str(value['design_id']),
            design_version=version,
            supplier_id=str(value['supplier_id']),
            specification_id=str(value['specification_id']).lower(),
            sample_id=str(value['sample_id']).lower(),
            artifacts=tuple(sorted(artifacts, key=lambda item: item.role)),
            notes=None if raw_notes is None else raw_notes.strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            'project_id': self.project_id,
            'design_id': self.design_id,
            'design_version': self.design_version,
            'supplier_id': self.supplier_id,
            'specification_id': self.specification_id,
            'sample_id': self.sample_id,
            'artifacts': [item.to_dict() for item in self.artifacts],
            'notes': self.notes,
        }


def _raise_invalid_artifact() -> CommercialReleaseArtifact:
    raise ApparelValidationError('commercial release artifacts must be objects')
