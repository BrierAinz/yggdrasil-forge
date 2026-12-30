# Physical sample runbook

Digital QA is not a physical sample and a physical sample is not an implicit
commercial release.

## Procedure

1. Confirm the exact design/version and approved technical specification.
2. Record supplier, garment, material, color, print method and sample date.
3. Attach the report and ordered photo artifact SHA-256 values.
4. Record observations, measured issues and a decision.
5. Classify a rejection as `artwork`, `supplier_calibration`, `garment`,
   `print_process` or `other`.
6. If approved, request the separate `physical_sample` gate decision bound to the
   exact report SHA. Do not auto-release.

## Outcomes

`pending`, `received`, `approved`, `rejected`, `needs_supplier_adjustment` and
`needs_art_revision` are operational outcomes. A supplier-calibration failure does
not reject the art master. An art revision creates a new lineage and reopens only
the dependent gates required by policy.

Required evidence is supplier, garment, method, date, photos, issues and decision.
Without it, the gate remains `PENDING`.

