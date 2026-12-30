"""R8 observability, recovery diagnostics, and redacted support bundle."""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Path
from fastapi.responses import JSONResponse, StreamingResponse

from app.application.pipelines.runtime import runtime
from app.persistence.archive_import_repository import ArchiveImportRepository
from app.services.diagnostics import capabilities, metrics, readiness, support_snapshot

router = APIRouter(tags=['observability'])
_SHA256 = re.compile(r'^[0-9a-f]{64}$')


@router.get('/readiness')
async def get_readiness() -> JSONResponse:
    payload = readiness(runtime)
    return JSONResponse(payload, status_code=200 if payload['ready'] else 503)


@router.get('/capabilities')
async def get_capabilities() -> dict[str, Any]:
    runtime.initialize()
    return await capabilities(runtime)


@router.get('/diagnostics/metrics')
async def get_metrics() -> dict[str, Any]:
    runtime.initialize()
    return metrics(runtime)


@router.get('/diagnostics/lineage/{snapshot_sha256}')
async def get_archive_lineage(
    snapshot_sha256: str = Path(..., min_length=64, max_length=64),
) -> dict[str, Any]:
    """Expose lineage without payloads, mutation, or human authority."""
    if not _SHA256.fullmatch(snapshot_sha256):
        raise HTTPException(status_code=422, detail='invalid snapshot SHA-256')
    runtime.initialize()
    lineage = ArchiveImportRepository(runtime.database).lineage_view(snapshot_sha256)
    if lineage is None:
        raise HTTPException(status_code=404, detail='Archive snapshot not found')
    return lineage


@router.get('/diagnostics/support-bundle')
async def download_support_bundle() -> StreamingResponse:
    runtime.initialize()
    payload = await support_snapshot(runtime)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr(
            'forja-support.json',
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False),
        )
        bundle.writestr(
            'README.txt',
            'Bundle de soporte Forja R8. No contiene inputs, prompts, tokens ni rutas absolutas.\n',
        )
    archive.seek(0)
    return StreamingResponse(
        archive,
        media_type='application/zip',
        headers={
            'Content-Disposition': f'attachment; filename="forja-support-{stamp}.zip"',
            'Cache-Control': 'no-store',
        },
    )
