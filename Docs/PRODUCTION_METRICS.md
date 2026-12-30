# Production metrics

Forja projects production metrics from persisted evidence without adding tables,
changing pipeline semantics, using GPU, or writing authority decisions.

```powershell
backend\.venv\Scripts\python.exe backend\scripts\report_production_metrics.py `
  --config config\production-wave-1.json `
  --output data\acceptance\production-wave-1-metrics.json
```

The report records, per design:

- `time_to_first_candidate`, `time_to_review`, and `human_review_time` in seconds;
- candidate, retry, provider failure, QA failure, cancellation, and recovery counts;
- linked artifact count and bytes;
- durable generation-broker GPU occupancy in seconds;
- generation cost only when every correlated adapter job supplies a non-negative
  `generation_cost` and one `generation_cost_currency` in metadata;
- the consecutive-design core-stability streak only when apparel run inputs carry
  `production_evidence.framework_baseline` and
  `production_evidence.core_contract_changed = false`.

Every field has a quality marker. Missing candidate events, missing verified Local
Relay human decisions, unclassified historical failures, absent cost metadata, or
absent framework evidence remain `unavailable`/`partial`; they are never replaced
with invented values. `candidate_count` is the total processed by Forja and is split
into `native_candidate_count` and `imported_candidate_count`. Imported work is never
reported as native generation; it requires a hash-locked durable child run.

`MEASUREMENT_READY` means the projection can measure the selected persisted runs.
It does not mean the production wave has been executed or approved. The reporter
opens SQLite in read-only mode and always records that it wrote no human decision,
commercial release, or GPU work.
