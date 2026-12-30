from __future__ import annotations

import inspect
from pathlib import Path
import httpx
from PIL import Image

from scripts.prepare_anime_collection import (
    COLLECTIONS,
    _recover_selected_run,
    build_review_boards,
)
from scripts.finalize_anime_collection import finalize

def test_anime_repertoire_has_nine_collections_and_five_unique_designs_each() -> None:
    assert len(COLLECTIONS) == 9
    assert all(len(collection.designs) == 5 for collection in COLLECTIONS)
    design_ids = [
        f"{collection.collection_id}-{index:03d}"
        for collection in COLLECTIONS
        for index, _design in enumerate(collection.designs, start=1)
    ]
    assert len(design_ids) == 45
    assert len(set(design_ids)) == 45


def test_review_boards_cover_every_collection(tmp_path: Path) -> None:
    for collection in COLLECTIONS:
        for design in collection.designs:
            path = tmp_path / collection.slug / design.slug / "candidate-normalized.png"
            path.parent.mkdir(parents=True)
            Image.new("RGBA", (24, 32), "#a51d2d").save(path)

    review = build_review_boards(tmp_path)

    assert (tmp_path / review["overall"]["path"]).is_file()
    assert len(review["collections"]) == 9
    assert all((tmp_path / item["path"]).is_file() for item in review["collections"])


def test_recovery_never_records_art_gates_and_only_retries_failed_run() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"status": "failed", "stages": []})
        return httpx.Response(201, json={"status": "queued"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        run_id = _recover_selected_run(
            client,
            "https://forja.test/api/v1",
            {"run_id": "run-1"},
        )

    assert run_id == "run-1"
    assert not any("approvals" in request.url.path for request in requests)
    assert [request.method for request in requests] == ["GET", "POST"]
    assert requests[-1].url.path.endswith("/pipelines/runs/run-1/retry")


def test_release_block_is_not_resumed_by_import_recovery() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "status": "blocked",
                "stages": [{"stage_id": "release", "status": "blocked"}],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        _recover_selected_run(
            client,
            "https://forja.test/api/v1",
            {"run_id": "run-2"},
        )

    assert [request.method for request in requests] == ["GET"]


def test_finalize_audit_cannot_emit_or_resume_human_decisions() -> None:
    source = inspect.getsource(finalize)

    assert ".post(" not in source
    assert "/approvals" not in source
    assert "/resume" not in source
