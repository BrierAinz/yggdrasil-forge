from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.application.archive_imports import _stable_id
from app.domain.apparel import ApparelDesignSpec


FIXTURE = Path(__file__).parent / "fixtures" / "sky_002_golden_vertical_v1.json"
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _load() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_sky_002_inputs_preserve_exact_canonical_identity() -> None:
    fixture = _load()
    source = fixture["source"]
    canonical = fixture["canonical_ids"]
    records = fixture["records"]

    assert fixture["golden_id"] == "GOLDEN_VERTICAL_V1"
    assert source["snapshot_sha256"] == source["forja_import_sha256"]
    assert canonical["project"] == _stable_id(
        "brp", source["system"], source["project_id"]
    )
    assert canonical["design"] == _stable_id(
        "brd", source["system"], source["project_id"], source["design_id"]
    )
    assert canonical["revision"] == _stable_id(
        "brv",
        source["system"],
        source["project_id"],
        source["design_id"],
        source["revision_id"],
    )
    assert canonical["review_bundle"] == _stable_id(
        "brr",
        source["system"],
        source["project_id"],
        source["design_id"],
        "review_bundle",
        records["review_bundle_sha256"],
    )
    assert canonical["technical_verification"] == _stable_id(
        "brr",
        source["system"],
        source["project_id"],
        source["design_id"],
        "technical_verification",
        records["technical_verification_id"],
    )
    assert canonical["historical_decision"] == _stable_id(
        "brr",
        source["system"],
        source["project_id"],
        source["design_id"],
        "decision",
        records["historical_decision_id"],
    )


def test_sky_002_artifact_and_apparel_fingerprints_are_frozen() -> None:
    fixture = _load()
    artifacts = fixture["artifacts"]
    promotion = fixture["promotion"]

    assert len(artifacts) == fixture["import_counts"]["artifacts"] == 16
    assert len({item["external_id"] for item in artifacts}) == 16
    assert len({item["sha256"] for item in artifacts}) == 16
    assert all(SHA256.fullmatch(item["sha256"]) for item in artifacts)
    assert {item.get("candidate_id"): item["sha256"] for item in artifacts[:3]} == {
        "A1": "0f375a236b5c09521915c91e16a41be9708158db139895a8dbab3f8cc33b90c8",
        "A2": "1c5ecf8fc951325efbfb128ca4b6e2ba25be563474969a7cdc2c6d3112591fc5",
        "A3": "657ebb05d93657a3a233d3c5a28a24d4b8034313ff0ffdd5b4aa356abe98b7b3",
    }
    assert ApparelDesignSpec.from_dict(promotion["apparel_spec"]).fingerprint == promotion[
        "apparel_fingerprint"
    ]


def test_sky_002_remains_at_review_inbox_without_invented_authority() -> None:
    fixture = _load()
    execution = fixture["execution"]
    frontier = fixture["authority_frontier"]

    assert execution["candidate_ids"] == ["A1", "A2", "A3"]
    assert execution["native_forja_child_run_ids"] == []
    assert execution["native_child_runs_status"] == (
        "not_created_imported_historical_execution"
    )
    assert frontier == {
        "workflow_state": "Review Inbox",
        "final_art_approval_status": "pending",
        "studio_apparel_approval_count": 0,
        "studio_human_challenge_count": 0,
        "commercial_release_authorized": False,
        "supplier_handoff_authorized": False,
        "physical_sample_status": "pending",
    }
