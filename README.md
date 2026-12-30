<picture>
  <source media="(prefers-color-scheme: light)" srcset="assets/hero-dia.svg">
  <img src="assets/hero-noche.svg" width="100%" alt="Yggdrasil Forge">
</picture>

[Español](README.es.md)

**Create AI images locally and pick up interrupted jobs from a checkpoint.**

Track costs and results in the Spanish React dashboard. [Install the local CPU demo](#try-the-cpu-demo) to draw a landscape in your browser without a GPU, keys or models.

<picture>
  <source media="(max-width: 540px)" srcset="assets/library-390.png">
  <img src="assets/create-1440.png" alt="Create with a gallery of CPU landscapes. On mobile, the Library shows the same files.">
</picture>

*Crear* means Create, *Taller* Workshop, *Biblioteca* Library, *Operaciones* Operations and *Ajustes* Settings. For this gallery, we copied downloaded demo PNGs into `data/comfyui_output/`.

## Try the CPU demo

Install Python 3.12, uv and Node.js with npm. Use Node.js 22.13.0 or later in the 22.x series, or 24.x. Earlier 22.x releases can start the demo but don’t meet the frontend test requirements. Run both commands from the repository root.

```sh
python forge.py install
python forge.py demo
```

Open [Demo CPU](http://127.0.0.1:5173/#demo). Choose a palette and seed. Click **Crear paisaje** (create). After a few strips, click **Cancelar** (cancel), then **Reanudar** (resume). Click **Descargar PNG** to save the image.

![The job stops at nine strips, resumes at nine and finishes with a downloadable sunset](assets/recovery.gif)

Try a harder stop. Start another job, press Ctrl+C mid-render and run `python forge.py demo` again in the same folder. The worker picks up unfinished work. Jobs you explicitly cancelled wait for you.

## What you can do

| Task | Where to look |
|---|---|
| Write a prompt, compare versions and prepare a deliverable. | [Create and Workshop](Docs/USER_GUIDE.md) |
| Check a run’s stages, retry a failure and reuse saved artifacts. | [Pipelines](Docs/PIPELINES.md) |
| Switch the provider for a stage without rewriting the recipe engine. | [Provider adapters](Docs/PROVIDERS.md) |
| Look up a gallery file’s SHA-256 digest and lineage. Export a [static gallery](Docs/STATIC_GALLERY.md). | [Image records](backend/app/persistence/artifacts.py) |
| Cap demo credits, cancel a job and resume from its last saved strip. | [Queue](backend/app/application/landscape_queue.py) |
| Review access rules, request limits and audit events. | [Security Center](Docs/SECURITY.md) |
| Inspect probes and events in Operations. | [Observability](Docs/OBSERVABILITY.md) |
| Back up the workspace and rehearse a restore. | [Recovery runbook](Docs/BACKUP_RESTORE_RUNBOOK.md) |

<details>
<summary>Open five dashboard views at desktop and phone widths</summary>

| Panel | Desktop | Mobile |
|---|---|---|
| Create | [1440 px](assets/create-1440.png) | [390 px](assets/create-390.png) |
| Workshop | [1440 px](assets/atelier-1440.png) | [390 px](assets/atelier-390.png) |
| Library | [1440 px](assets/library-1440.png) | [390 px](assets/library-390.png) |
| Settings | [1440 px](assets/settings-1440.png) | [390 px](assets/settings-390.png) |
| CPU demo | [1440 px](assets/demo-1440.png) | [390 px](assets/demo-390.png) |

</details>

## How it works

<picture>
  <source media="(prefers-color-scheme: light)" srcset="assets/flow-dia.svg">
  <img src="assets/flow-noche.svg" alt="React dashboard to FastAPI to SQLite">
</picture>

React sends requests to FastAPI. The pipeline engine records stage attempts, checkpoints and artifact references in SQLite. In the demo, one CPU worker writes each strip and its credit charge together in `data/landscapes.sqlite3`. You can lose the strip in progress.

## Limits

The interface and most technical guides are in Spanish. The CPU demo draws procedural landscapes. Each 960 × 640 PNG takes 20 demo credits. Lower budgets are rejected. Keep ports 5173 and 8000 on loopback and use fresh storage. Files accumulate locally. Configure [ComfyUI](Docs/WORKSPACE.md) or another [external engine](Docs/PROVIDERS.md) separately for AI generation.

## Quality

Stop the demo first. The first command runs backend tests, React tests and the production build. The restart test kills its own worker, resumes the job and compares every pixel with [the reference PNG](examples/twilight.png). The last command checks bundle sizes.

```sh
python forge.py test
uv run --directory backend --no-sync ruff check app tests scripts
uv run --directory backend --no-sync mypy --python-version 3.12 app scripts
uv run --directory backend --no-sync python -m pytest -q -s tests/test_landscape_restart.py
npm --prefix frontend run release:budget
```

[Documentation](Docs/README.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [MIT](LICENSE)
