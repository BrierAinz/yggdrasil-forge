"""Immutable operational contracts for supplier manufacturing specifications."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from app.domain.apparel import ApparelValidationError

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')
_SHA256 = re.compile(r'^[A-Fa-f0-9]{64}$')
_HEX32 = re.compile(r'^[A-Fa-f0-9]{32}$')
_SAMPLE_OUTCOMES = {'pass', 'rejected'}
_ISSUE_CLASSIFICATIONS = {
    'none',
    'artwork',
    'supplier_calibration',
    'garment',
    'print_process',
    'other',
}


def _text(value: Any, label: str, *, maximum: int = 200) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ApparelValidationError(f'{label} must be a non-empty string')
    normalized = value.strip()
    if len(normalized) > maximum:
        raise ApparelValidationError(f'{label} exceeds {maximum} characters')
    return normalized


@dataclass(frozen=True)
class ManufacturingPrintArea:
    placement: str
    width_cm: float
    height_cm: float

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ManufacturingPrintArea:
        try:
            width = float(value['width_cm'])
            height = float(value['height_cm'])
        except (KeyError, TypeError, ValueError) as exc:
            raise ApparelValidationError('print area dimensions are missing or invalid') from exc
        if not 0 < width <= 200 or not 0 < height <= 200:
            raise ApparelValidationError('print area dimensions must be within 0-200 cm')
        return cls(
            placement=_text(value.get('placement'), 'print_area.placement', maximum=100),
            width_cm=width,
            height_cm=height,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            'placement': self.placement,
            'width_cm': self.width_cm,
            'height_cm': self.height_cm,
        }


@dataclass(frozen=True)
class ManufacturingSpecification:
    project_id: str
    design_id: str
    design_version: int
    supplier_id: str
    garment_model: str
    fabric: str
    garment_color: str
    printing_process: str
    print_area: ManufacturingPrintArea
    ink_profile: str
    required_dpi: int
    evidence_artifact_digest: str
    notes: str | None = None

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> ManufacturingSpecification:
        for key in ('project_id', 'design_id', 'supplier_id'):
            raw = value.get(key)
            if not isinstance(raw, str) or _ID.fullmatch(raw) is None:
                raise ApparelValidationError(f'{key} is invalid')
        version = value.get('design_version')
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ApparelValidationError('design_version must be a positive integer')
        dpi = value.get('required_dpi')
        if isinstance(dpi, bool) or not isinstance(dpi, int) or not 72 <= dpi <= 2400:
            raise ApparelValidationError('required_dpi must be within 72-2400')
        digest = value.get('evidence_artifact_digest')
        if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
            raise ApparelValidationError('evidence_artifact_digest must be SHA-256')
        print_area = value.get('print_area')
        if not isinstance(print_area, dict):
            raise ApparelValidationError('print_area must be an object')
        raw_notes = value.get('notes')
        notes = None if raw_notes is None else _text(raw_notes, 'notes', maximum=4000)
        return cls(
            project_id=str(value['project_id']),
            design_id=str(value['design_id']),
            design_version=version,
            supplier_id=str(value['supplier_id']),
            garment_model=_text(value.get('garment_model'), 'garment_model'),
            fabric=_text(value.get('fabric'), 'fabric'),
            garment_color=_text(value.get('garment_color'), 'garment_color'),
            printing_process=_text(value.get('printing_process'), 'printing_process'),
            print_area=ManufacturingPrintArea.from_dict(print_area),
            ink_profile=_text(value.get('ink_profile'), 'ink_profile'),
            required_dpi=dpi,
            evidence_artifact_digest=digest.lower(),
            notes=notes,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            'project_id': self.project_id,
            'design_id': self.design_id,
            'design_version': self.design_version,
            'supplier_id': self.supplier_id,
            'garment_model': self.garment_model,
            'fabric': self.fabric,
            'garment_color': self.garment_color,
            'printing_process': self.printing_process,
            'print_area': self.print_area.to_dict(),
            'ink_profile': self.ink_profile,
            'required_dpi': self.required_dpi,
            'evidence_artifact_digest': self.evidence_artifact_digest,
            'notes': self.notes,
        }


def manufacturing_canonical_sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False
    ).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class PhysicalSampleRecord:
    project_id: str
    design_id: str
    design_version: int
    specification_id: str
    sample_date: str
    outcome: str
    issue_classification: str
    issues: tuple[str, ...]
    evidence_artifact_digest: str
    photo_artifact_digests: tuple[str, ...]
    notes: str | None = None

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> PhysicalSampleRecord:
        for key in ('project_id', 'design_id'):
            raw = value.get(key)
            if not isinstance(raw, str) or _ID.fullmatch(raw) is None:
                raise ApparelValidationError(f'{key} is invalid')
        version = value.get('design_version')
        if isinstance(version, bool) or not isinstance(version, int) or version < 1:
            raise ApparelValidationError('design_version must be a positive integer')
        specification_id = value.get('specification_id')
        if not isinstance(specification_id, str) or _HEX32.fullmatch(specification_id) is None:
            raise ApparelValidationError('specification_id must be a 32-character hex ID')
        sample_date = value.get('sample_date')
        if not isinstance(sample_date, str):
            raise ApparelValidationError('sample_date must be an ISO date')
        try:
            date.fromisoformat(sample_date)
        except ValueError as exc:
            raise ApparelValidationError('sample_date must be an ISO date') from exc
        outcome = value.get('outcome')
        if outcome not in _SAMPLE_OUTCOMES:
            raise ApparelValidationError('sample outcome must be pass or rejected')
        classification = value.get('issue_classification')
        if classification not in _ISSUE_CLASSIFICATIONS:
            raise ApparelValidationError('physical sample issue classification is invalid')
        raw_issues = value.get('issues', [])
        if not isinstance(raw_issues, (list, tuple)) or len(raw_issues) > 50:
            raise ApparelValidationError('physical sample issues must be a bounded list')
        issues = tuple(_text(item, 'issue', maximum=500) for item in raw_issues)
        if outcome == 'pass' and (classification != 'none' or issues):
            raise ApparelValidationError('a passing sample cannot contain rejection issues')
        if outcome == 'rejected' and (classification == 'none' or not issues):
            raise ApparelValidationError(
                'a rejected sample requires classified, explicit issues'
            )
        evidence = value.get('evidence_artifact_digest')
        if not isinstance(evidence, str) or _SHA256.fullmatch(evidence) is None:
            raise ApparelValidationError('evidence_artifact_digest must be SHA-256')
        raw_photos = value.get('photo_artifact_digests')
        if not isinstance(raw_photos, (list, tuple)) or not 1 <= len(raw_photos) <= 20:
            raise ApparelValidationError('physical sample requires 1-20 photo artifacts')
        photos = tuple(str(item).lower() for item in raw_photos)
        if any(_SHA256.fullmatch(item) is None for item in photos):
            raise ApparelValidationError('photo_artifact_digests must contain SHA-256 values')
        if len(photos) != len(set(photos)):
            raise ApparelValidationError('physical sample photos contain duplicates')
        raw_notes = value.get('notes')
        notes = None if raw_notes is None else _text(raw_notes, 'notes', maximum=4000)
        return cls(
            project_id=str(value['project_id']),
            design_id=str(value['design_id']),
            design_version=version,
            specification_id=specification_id.lower(),
            sample_date=sample_date,
            outcome=str(outcome),
            issue_classification=str(classification),
            issues=issues,
            evidence_artifact_digest=evidence.lower(),
            photo_artifact_digests=photos,
            notes=notes,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            'project_id': self.project_id,
            'design_id': self.design_id,
            'design_version': self.design_version,
            'specification_id': self.specification_id,
            'sample_date': self.sample_date,
            'outcome': self.outcome,
            'issue_classification': self.issue_classification,
            'issues': list(self.issues),
            'evidence_artifact_digest': self.evidence_artifact_digest,
            'photo_artifact_digests': list(self.photo_artifact_digests),
            'notes': self.notes,
        }
