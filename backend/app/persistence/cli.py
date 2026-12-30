"""Forja persistence maintenance CLI.

Usage: ``python -m app.persistence.cli <command>``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

from app.persistence.operations import (
    backup_database,
    export_json_mirrors,
    migrate_legacy,
    persistence_status,
    restore_database,
    run_retention,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='forja-persistence')
    subcommands = parser.add_subparsers(dest='command', required=True)
    subcommands.add_parser('migrate', help='migrate schema, legacy JSON, and gallery lineage')
    subcommands.add_parser('status', help='verify schema, counts, imports, and artifacts')
    subcommands.add_parser('export-json', help='refresh portable JSON mirrors')
    subcommands.add_parser('backup', help='create a verified SQLite backup')
    restore = subcommands.add_parser('restore', help='restore a SQLite backup')
    restore.add_argument('backup', type=Path)
    retention = subcommands.add_parser('retention', help='prune expired disposable artifacts')
    retention.add_argument('--apply', action='store_true', help='delete instead of dry-run')
    return parser


def execute(argv: Sequence[str] | None = None) -> dict[str, Any]:
    arguments = _parser().parse_args(argv)
    if arguments.command == 'migrate':
        return migrate_legacy()
    if arguments.command == 'status':
        return persistence_status()
    if arguments.command == 'export-json':
        return export_json_mirrors()
    if arguments.command == 'backup':
        return {'backup': str(backup_database())}
    if arguments.command == 'restore':
        safety = restore_database(arguments.backup)
        return {'restored': str(arguments.backup), 'safety_backup': str(safety) if safety else None}
    if arguments.command == 'retention':
        return run_retention(dry_run=not arguments.apply)
    raise AssertionError(f'unhandled command: {arguments.command}')


def main() -> None:
    print(json.dumps(execute(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
