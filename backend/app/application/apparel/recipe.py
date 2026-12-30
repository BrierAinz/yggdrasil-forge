"""Versioned apparel-v1 recipe starting from a selected immutable source."""

from __future__ import annotations

from app.domain.pipelines import RecipeDefinition


def _apparel_recipe(*, version: int, description: str) -> RecipeDefinition:
    return RecipeDefinition.from_dict(
        {
            'id': 'apparel-v1',
            'version': version,
            'description': description,
            'stages': [
                {'id': 'validate_design', 'operator': 'apparel_validate_design'},
                {
                    'id': 'register_checkpoints',
                    'operator': 'apparel_checkpoint',
                    'needs': ['validate_design'],
                },
                {
                    'id': 'direction_gate',
                    'operator': 'core_echo',
                    'needs': ['register_checkpoints'],
                    'gates': ['reviewer_direction_approved'],
                    'config': {'value': 'direction approved'},
                },
                {
                    'id': 'art_gate',
                    'operator': 'core_echo',
                    'needs': ['direction_gate'],
                    'gates': ['reviewer_art_approved'],
                    'config': {'value': 'art approved'},
                },
                {
                    'id': 'freeze_source',
                    'operator': 'apparel_freeze_source',
                    'needs': ['art_gate'],
                },
                {
                    'id': 'build_master',
                    'operator': 'apparel_build_master',
                    'needs': ['freeze_source'],
                },
                {
                    'id': 'create_openraster',
                    'operator': 'apparel_create_openraster',
                    'needs': ['build_master', 'freeze_source'],
                },
                {
                    'id': 'convert_krita',
                    'operator': 'apparel_convert_krita',
                    'needs': ['create_openraster'],
                },
                {
                    'id': 'validate_roundtrip',
                    'operator': 'apparel_validate_roundtrip',
                    'needs': ['build_master', 'convert_krita'],
                },
                {
                    'id': 'build_review',
                    'operator': 'apparel_build_review_board',
                    'needs': ['build_master', 'convert_krita', 'validate_roundtrip'],
                },
                {
                    'id': 'write_delivery',
                    'operator': 'apparel_write_delivery',
                    'needs': [
                        'build_master',
                        'create_openraster',
                        'convert_krita',
                        'validate_roundtrip',
                        'build_review',
                    ],
                },
                {
                    'id': 'release',
                    'operator': 'apparel_release_status',
                    'needs': ['write_delivery'],
                    'gates': [
                        'reviewer_art_approved',
                        'reviewer_technical_approved',
                        'commercial_rights',
                        'supplier_specification',
                        'physical_sample',
                    ],
                },
            ],
        }
    )


def apparel_v1_recipe() -> RecipeDefinition:
    """Return the immutable historical ``apparel-v1@2`` definition.

    The database already contains this fingerprint.  Keeping the legacy
    description here makes bootstrap idempotent and prevents silently
    rewriting an existing recipe version.
    """
    return _apparel_recipe(
        version=2,
        description=(
            'Approved-source apparel production: freeze, master assets, editable '
            'roundtrip, review, manifest, and external release gates.'
        ),
    )


def apparel_v1_selected_recipe() -> RecipeDefinition:
    """Return the selected-source semantics as a new immutable recipe version."""
    return _apparel_recipe(
        version=3,
        description=(
            'Selected-source apparel production: human gates, freeze, master assets, editable '
            'roundtrip, review, manifest, and external release gates.'
        ),
    )
