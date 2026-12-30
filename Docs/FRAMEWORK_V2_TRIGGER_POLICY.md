# Framework v2 trigger policy

Framework v2 is not open. Refactoring taste, aesthetic preference or a desire to
replace SQLite are not triggers.

A v2 proposal requires measured evidence for at least one of:

```text
multiple physical machines
distributed workers
multi-user organizations
remote GPU farms
SQLite capacity proven insufficient
distributed broker requirement
multi-tenant authority
cloud deployment
provider fleet
horizontal scaling
```

The evidence must identify the violated v1 contract or measured capacity limit,
the production workload that caused it, and why a BUGFIX, ADAPTER, CONFIG change
or behavior-preserving v1.1 refactor cannot resolve it.

A trigger name in configuration is never evidence. Every entry in
`evidenced_triggers` requires a matching `trigger_proofs` binding with the
workspace-relative path and SHA-256 of a
`forja-framework-v2-trigger-proof/1` record. That record must bind the trigger,
the `FRAMEWORK_V2_TRIGGER_EVIDENCED` gate, hash-locked source records, the measured
production workload, the violated v1 contract or exceeded capacity limit, and an
`INSUFFICIENT` assessment with reasons for `BUGFIX`, `ADAPTER`, `CONFIG` and
`REFACTOR_V1_1`. Missing, orphaned, malformed or hash-mismatched proof fails the
closure audit and keeps `framework_v2_open=false`.

At this audit there are no evidenced triggers:

```text
FRAMEWORK_V2 = NOT_OPEN
```

Until that changes, broker, lease, persistence, canonical identity, human
authority and gate semantics remain Framework v1 maintenance contracts.
