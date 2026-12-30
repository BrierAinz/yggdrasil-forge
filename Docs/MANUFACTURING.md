# Supplier and manufacturing records

Schema 16 adds an operational layer between the immutable digital master and a
future physical sample. It does not change `apparel-v1`, the canonical design
identity, or release-gate semantics.

## Records

`apparel_suppliers` stores append-only supplier identities. A supplier ID can be
replayed with exactly the same redacted payload, but changing its name, metadata,
or recorder requires a new supplier ID.

`apparel_manufacturing_specifications` binds one immutable Apparel design
revision to:

- supplier and garment model;
- fabric and garment color;
- printing process and print area;
- ink profile and required DPI;
- an existing evidence artifact SHA-256;
- operational notes and recorder identity.

The record also freezes the design fingerprint and approved art-master SHA-256
observed when it was created. Exact retries are idempotent by canonical hash.
Database triggers reject updates and deletes.

## Authority separation

Supplier and manufacturing records return:

```text
authority_scope = operational_record_only
can_satisfy_supplier_gate = false
can_satisfy_physical_sample_gate = false
art_master_mutated = false
```

Creating a specification never writes `apparel_approvals`, never changes
`supplier_specification` or `physical_sample`, and never authorizes commercial
release. A later gate decision must reference its own evidence and use the
existing append-only authority path.

## API

```text
GET  /api/v1/atelier/suppliers
POST /api/v1/atelier/suppliers
POST /api/v1/atelier/manufacturing/specifications
GET  /api/v1/atelier/designs/{project_id}/{design_id}/manufacturing-specifications
```

The design listing accepts an optional `version` query. Omitting it returns the
complete append-only manufacturing history for the design.

Physical sample outcomes are intentionally not represented by a supplier
specification.

## Physical samples

Schema 17 stores each physical result separately from the manufacturing spec.
The append-only sample record includes its date, exact design/specification,
supplier, garment and print-process snapshot, report artifact, ordered photo
artifact hashes, outcome, issue classification, explicit issues, notes and
recorder.

Outcomes are `pass` or `rejected`. A rejected result requires issues and one of
`artwork`, `supplier_calibration`, `garment`, `print_process`, or `other`.
Classification is diagnostic only: even `artwork` never creates or invalidates
an `reviewer_art_approved` decision. A supplier-calibration failure therefore stays
a supplier problem rather than becoming an art rejection.

```text
POST /api/v1/atelier/manufacturing/physical-samples
GET  /api/v1/atelier/designs/{project_id}/{design_id}/physical-samples
```

Recording `pass` still does not satisfy a gate. An explicit service decision at
`POST /api/v1/atelier/approvals` must reference the exact passing sample report
SHA. The same evidence binding applies to `supplier_specification`: its approval
must reference an exact manufacturing-specification artifact. Rejected sample
evidence is never eligible for `physical_sample` approval.
