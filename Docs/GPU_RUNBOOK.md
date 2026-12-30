# ComfyUI and GPU certification runbook

Current status: **NOT EXECUTED — EXPLICIT GPU AUTHORIZATION REQUIRED**.

Reading health, inspecting queues and running simulated tests do not authorize a GPU
job. This runbook never authorizes LoRA training, model downloads, cloud spend or a
long-running generation. Certification begins only after the operator gives explicit
permission for the bounded test.

## Preflight without generation

1. Record the Forja commit, schema version, ComfyUI version/base URL, GPU identity,
   driver, selected tiny workflow hash and an explicit maximum runtime.
2. Confirm no unrelated maintenance or training owns the GPU.
3. Inspect provider health and the ComfyUI queue. Record all foreign prompt IDs before
   the test; Forja must leave them unchanged.
4. Run the simulated contract suite:

```powershell
Set-Location backend
uv run pytest -q tests/test_generation_broker.py `
  tests/test_generation_broker_worker.py `
  tests/test_p1b_cancellation.py
```

Any simulated failure blocks the real test.

## Bounded real certification

Use one small prompt and one output. Capture the Forja job ID, pipeline/child run ID,
external ComfyUI prompt ID, `gpu:0` lease/fencing token and output SHA-256.

### 1. Minimal path

```text
small prompt -> broker accepts -> ComfyUI accepts -> artifact registered -> job terminal
```

PASS requires one provider submission, one terminal Forja job and a registered
artifact whose bytes match its SHA-256. A file only in a ComfyUI output folder is not
registered evidence.

### 2. Pending cancellation

Hold the job queued behind controlled capacity, request cancellation, then release the
queue. PASS requires terminal `cancelled` and proof that ComfyUI never executed that
prompt.

### 3. Active cancellation

Start a bounded owned prompt, wait until its exact external ID is durable, then cancel
the Forja job. PASS requires provider stop/cleanup and terminal broker `cancelled`.

### 4. Foreign prompt protection

Keep a known non-Forja prompt visible during cancellation/recovery. PASS requires its
state and ID to remain untouched. Abort immediately if Forja targets it.

### 5. Restart reconciliation

Submit one bounded prompt, confirm its external ID is persisted, stop Forja, restart
it and observe reconciliation. PASS requires the same provider prompt to be monitored
without a second submit and exactly one artifact registration.

The acceptance-before-ID-persistence crash window is intentionally not forced on a
production queue. If encountered, classify it as ambiguous and reconcile manually;
do not resubmit automatically.

### 6. GPU fencing

Start two controlled workers that share the same SQLite authority and compete for
`gpu:0`. PASS requires one active owner, monotonically increasing fences and rejection
of all writes from an expired/stale owner.

## Certification record

Record each case as `PASS`, `FAIL` or `NOT_RUN`, with timestamps, exact IDs, event
sequence, artifact hashes and redacted logs. The overall result may be
`COMFYUI_GPU_ADAPTER_CERTIFIED` only when all six cases pass in the same declared
environment. A partial run remains partial.

Abort on an ownership ambiguity, foreign-prompt mutation, duplicate submission,
unregistered output, stale-owner write or uncontrolled runtime/cost. Preserve all
evidence and follow [RECOVERY_RUNBOOK.md](RECOVERY_RUNBOOK.md).

