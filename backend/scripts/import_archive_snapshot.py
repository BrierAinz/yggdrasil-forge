"""Plan or apply one Archive Creative OS snapshot into canonical Forja storage."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.application.archive_imports import (
    ArchiveImportConflictError,
    ArchiveImportService,
    ArchiveSnapshotValidationError,
)
from app.persistence.database import Database
from app.persistence.paths import database_path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument(
        "--snapshot",
        required=True,
        help="Snapshot path relative to --source-root",
    )
    parser.add_argument("--source-label", default="archive")
    parser.add_argument("--expected-sha256")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument(
        "--idempotency-key",
        help="Required with --apply; reuse only for the exact same snapshot",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.apply and not args.idempotency_key:
        raise SystemExit("--idempotency-key is required with --apply")
    database = Database(database_path())
    service = ArchiveImportService(database)
    try:
        if args.plan:
            result = service.plan(
                source_root=args.source_root,
                snapshot_path=args.snapshot,
                expected_sha256=args.expected_sha256,
                source_label=args.source_label,
            )
        else:
            result = service.apply(
                source_root=args.source_root,
                snapshot_path=args.snapshot,
                expected_sha256=args.expected_sha256,
                source_label=args.source_label,
                idempotency_key=str(args.idempotency_key),
            )
    except (ArchiveSnapshotValidationError, ArchiveImportConflictError) as exc:
        print(
            json.dumps(
                {
                    "schema": "forja-archive-import-error/1",
                    "error": type(exc).__name__,
                    "message": str(exc),
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
