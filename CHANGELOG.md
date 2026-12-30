# Changelog

## Unreleased

- Require Python 3.11+ for Pillow 13 and Node 22.12+ for frontend tests.
- FastAPI 0.170 changes generated OpenAPI component names. Regenerate clients
  that reference the two LoraSpec models (app__api__schemas__characters and
  app__api__schemas__generation replace app__routers__characters and
  app__routers__generation) or DeleteResponse (now unqualified). Binary uploads
  specify application/octet-stream and validation errors document optional
  input and ctx fields. Paths, methods and request field names are unchanged.

## 1.0.0

- Added a persistent SQLite queue, cancellation, restart recovery and per-job credits.
- Added a loopback dashboard, progressive PNG previews and two CPU landscape palettes.
- Included independent workflow cost and still-image validation tools.
