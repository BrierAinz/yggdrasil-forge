"""Render the sample through the queue without starting a web server."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from app.application.landscape_queue import Queue

folder = Path(__file__).parents[2] / "examples"
with TemporaryDirectory() as directory:
    queue = Queue(Path(directory) / "sample.db")
    key = queue.create(**json.loads((folder / "job.json").read_text()))
    while queue.step():
        pass
    (folder / "twilight.png").write_bytes(queue.image(key))
    print(queue.list()[0]["state"], queue.list()[0]["spent"], "credits")
