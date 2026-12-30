"""Read-only audit of the real Review Inbox projection for Wave 2."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.persistence.database import Database
from app.services.review_inbox import review_inbox


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=root / "data/forja.sqlite3")
    parser.add_argument("--output", type=Path, default=root / "data/acceptance/wave2-review-projection.json")
    args = parser.parse_args()
    inbox = review_inbox(Database(args.database.resolve(strict=True)), status="review_pending")
    target_ids = {"ICE-002", "BAY-003", "OAK-003", "RAY-002", "ELM-005"}
    items = [item for item in inbox["items"] if item.get("design_id") in target_ids]
    report = {
        "schema": "forja-wave2-review-projection-audit/1",
        "status": (
            "PASS"
            if len(items) == 5 and all(item["technical_status"] == "pass" for item in items)
            else "PARTIAL" if len(items) == 5 else "FAIL"
        ),
        "authority_scope": inbox.get("authority_scope"),
        "can_satisfy_human_gate": inbox.get("can_satisfy_human_gate"),
        "pending_total_global": inbox.get("total"),
        "wave2_pending": len(items),
        "expected_frontier": "Review Inbox",
        "items": [
            {
                "design_id": item["design_id"],
                "status": item["status"],
                "technical_status": item["technical_status"],
                "source_revision_id": item["current_revision"]["source_revision_id"],
                "source_sha256": item["current_revision"]["source_sha256"],
                "review_bundle_sha256": item["current_revision"]["review_bundle_sha256"],
                "lineage_status": item["lineage"]["status"],
                "human_decisions": len(item["decisions"]),
                "release_ready": item["release_ready"],
            }
            for item in sorted(items, key=lambda value: str(value["design_id"]))
        ],
        "reconciliation": {
            "all_pending": all(item["status"] == "review_pending" for item in items),
            "all_lineage_linked": all(item["lineage"]["status"] == "linked" for item in items),
            "technical_status_pass": all(item["technical_status"] == "pass" for item in items),
            "authority_untouched": all(not item["decisions"] and not item["release_ready"] for item in items),
        },
        "blocker": (
            "technical verification is present in Wave2 preflight/execution evidence but is not "
            "linked into the promoted snapshot used by Review Inbox"
            if any(item["technical_status"] != "pass" for item in items)
            else None
        ),
    }
    args.output.resolve().parent.mkdir(parents=True, exist_ok=True)
    args.output.resolve().write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
