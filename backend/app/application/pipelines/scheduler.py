"""In-process priority scheduler with persisted recovery and GPU-aware engine."""

from __future__ import annotations

import asyncio
import itertools
from typing import Any

from app.application.pipelines.engine import PipelineEngine
from app.domain.pipelines import PipelineLeaseLostError


class PipelineScheduler:
    def __init__(self, engine: PipelineEngine, *, workers: int = 2) -> None:
        if workers < 1:
            raise ValueError('workers must be positive')
        self.engine = engine
        self.workers = workers
        self._queue: asyncio.PriorityQueue[tuple[int, int, str]] = asyncio.PriorityQueue()
        self._counter = itertools.count()
        self._queued: set[str] = set()
        self._tasks: list[asyncio.Task[None]] = []
        self._started = False

    async def start(self) -> list[str]:
        if self._started:
            return []
        recovered = self.engine.repository.recover_orphans()
        self._started = True
        self._tasks = [
            asyncio.create_task(self._worker(), name=f'forja-pipeline-worker-{index}')
            for index in range(self.workers)
        ]
        for run in self.engine.repository.queued_runs():
            await self.submit(str(run['run_id']), int(run['priority']))
        return recovered

    async def stop(self) -> None:
        tasks = list(self._tasks)
        self._tasks.clear()
        self._started = False
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def submit(self, run_id: str, priority: int | None = None) -> None:
        if not self._started:
            await self.start()
        if run_id in self._queued:
            return
        if priority is None:
            run = self.engine.repository.get_run(run_id, include_stages=False)
            priority = int(run['priority'])
        self._queued.add(run_id)
        await self._queue.put((-priority, next(self._counter), run_id))

    async def _worker(self) -> None:
        while True:
            _priority, _ordinal, run_id = await self._queue.get()
            self._queued.discard(run_id)
            try:
                await self.engine.execute_run(run_id)
            except asyncio.CancelledError:
                raise
            except PipelineLeaseLostError:
                pass
            except Exception as exc:  # noqa: BLE001
                error = {'type': type(exc).__name__, 'message': str(exc)}
                try:
                    self.engine.repository.set_run_status(
                        run_id,
                        'failed',
                        error=error,
                        event_type='scheduler_failed',
                        payload={'status': 'failed', 'error': error},
                    )
                except Exception:  # noqa: BLE001
                    pass
            finally:
                self._queue.task_done()

    async def wait_idle(self) -> None:
        await self._queue.join()

    def state(self) -> dict[str, Any]:
        return {
            'started': self._started,
            'workers': self.workers,
            'pending': self._queue.qsize(),
            'queued_run_ids': sorted(self._queued),
        }
