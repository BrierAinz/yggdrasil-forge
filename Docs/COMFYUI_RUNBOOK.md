# ComfyUI provider runbook

This is an operational adapter guide, not GPU authorization. Real generation is
allowed only under an explicit bounded authorization. LoRA, model downloads and
unbounded workloads are outside this runbook.

## Before operating

- Confirm the exact Forja commit, ComfyUI endpoint/version and selected workflow hash.
- Record existing foreign prompt IDs; Forja must never cancel or mutate them.
- Confirm broker health, ArtifactStore availability and GPU lease state.
- Set a small prompt, one output and a maximum runtime.
- Run the simulated provider/broker tests before a real job.

## Required lifecycle

```text
Forja job accepted
  -> provider prompt accepted
  -> external ID durable
  -> output discovered
  -> SHA-256 verified
  -> ArtifactStore persisted
  -> provider binding persisted
  -> terminal Forja state
```

Provider success alone is never Forja completion. A terminal completed job without a
resolvable ArtifactStore record is a failure requiring reconciliation.

## Cancellation and restart

Pending cancellation must prove that ComfyUI never executed the prompt. Active
cancellation may target only the exact Forja-owned external prompt. After restart,
reconcile the durable external ID before considering retry. If acceptance may have
preceded ID persistence, stop and reconcile manually; never guess.

For the six-case certification procedure, use [GPU_RUNBOOK.md](GPU_RUNBOOK.md).
Current GPU certification evidence is preserved separately and does not authorize a
new production wave.

