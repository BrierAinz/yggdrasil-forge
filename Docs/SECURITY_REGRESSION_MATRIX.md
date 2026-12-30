# Security regression matrix

This matrix is the v1 security acceptance index. Every row names the runtime
boundary and at least one executable regression. The full backend job runs with
`FORJA_ENFORCE_FULL_COLLECTION=1`; deleting or silently losing parameterized
tests fails collection acceptance.

| Control | Fail-closed contract | Primary regression |
|---|---|---|
| Host allowlist | HTTP mutations reject an unlisted Host before routing. | `backend/tests/test_security_r7.py::test_default_security_is_explicit_local_and_never_uses_wildcards` |
| Origin / CSRF | A browser mutation carrying Origin must match the explicit allowlist; `null` and hostile origins are rejected. Non-browser clients may omit Origin and still require the local/LAN transport boundary. Forja has no cookie authentication. | `backend/tests/test_security_r7.py::test_browser_mutation_requires_an_allowed_origin_when_origin_is_present` |
| CORS preflight | Only configured origins receive CORS acceptance/response headers. | `backend/tests/test_security_r7.py::test_cors_preflight_only_accepts_configured_origin` |
| WebSocket Host / Origin | Progress sockets require an allowed Host and, when supplied, an allowed Origin. | `backend/tests/test_websocket_security.py::test_progress_websocket_requires_allowed_host_and_browser_origin` |
| WebSocket job identity | A progress socket uses a URL-safe durable broker ID and reports only that job's durable status. | `backend/tests/test_generation_errors.py::test_progress_websocket_reports_durable_queue_then_terminal_cancel` |
| Relay attestations | Human gates require one exact, verified, one-time Local Relay receipt; loopback/token service identity never upgrades to human. | `backend/tests/test_apparel_human_attestation.py::test_exact_local_relay_receipt_creates_verified_human_decision_once`; `backend/tests/test_apparel_human_attestation.py::test_loopback_and_lan_agent_token_do_not_become_human` |
| Attestation binding | Receipt authority, workspace, gate, revision, artifact SHA, comment, and run must match the challenge. | `backend/tests/test_apparel_human_attestation.py::test_relay_receipt_must_match_authority_and_workspace_exactly`; `backend/tests/test_apparel_human_attestation.py::test_challenge_binds_gate_decision_version_sha_comment_and_run` |
| Path traversal | Gallery, downloads, Archive imports, providers, and workspaces resolve beneath explicit roots. | `backend/tests/test_gallery_security.py::test_resolve_path_traversal_rechazado`; `backend/tests/test_download_path_traversal.py::test_filename_con_ruta_se_rechaza`; `backend/tests/test_archive_imports.py::test_snapshot_paths_cannot_escape_source_root` |
| Symlink escape | Resolved files cannot escape the configured output/import/workspace root through links or canonicalization. | `backend/tests/test_gallery_security.py::test_resolve_archivo_fuera_de_output_dir_rechazado`; `backend/tests/test_providers_r4.py::test_service_rejects_artifacts_outside_workspace` |
| Secret redaction | Nested credentials, bearer strings, provider failures, manifests, and support bundles are redacted before persistence/output. | `backend/tests/test_providers_r4.py::test_sensitive_values_are_recursively_redacted`; `backend/tests/test_providers_r4.py::test_delivery_manifest_hashes_files_and_removes_credentials` |
| Tracked-history secrets | Gitleaks scans complete fetched history with immutable container digest, default rules, narrowly scoped false-positive allowlists and 100% redaction. The release candidate depends on this job, requires an empty report and includes it in its manifest. | `backend/tests/test_ci_release_candidate.py::test_ci_secret_scan_is_full_history_pinned_redacted_and_required`; `backend/tests/test_ci_release_candidate.py::test_gitleaks_allowlists_are_narrow_and_keep_default_rules`; `backend/tests/test_release_candidate.py::test_release_candidate_fails_closed_without_green_evidence` |
| Migration integrity | Applied SQL carries immutable SHA-256, versions are contiguous, failed migration rolls back, and backup precedes upgrade. | `backend/tests/test_persistence_r2.py::test_migrations_are_versioned_and_idempotent`; `backend/tests/test_persistence_r2.py::test_failed_migration_keeps_previous_schema_and_data` |
| Artifact SHA | Content-addressed blobs deduplicate by digest; tampering and missing blobs fail integrity audit. | `backend/tests/test_persistence_r2.py::test_artifacts_are_deduplicated_and_gallery_lineage_is_honest`; `backend/tests/test_integrity_audit.py::test_integrity_audit_fails_on_content_mismatch_and_parent_cycle` |
| Idempotency reuse | Exact replay is stable; reuse with changed snapshot/identity conflicts rather than overwriting. | `backend/tests/test_archive_imports.py::test_apply_is_idempotent_and_new_key_becomes_noop`; `backend/tests/test_archive_imports.py::test_same_revision_with_changed_snapshot_conflicts_fail_closed` |
| Stale worker writes | Expired claims preserve provider identity while fencing the stale worker; GPU fencing tokens are monotonic. | `backend/tests/test_generation_broker.py::test_expired_claim_recovery_preserves_external_id_and_fences_stale_worker`; `backend/tests/test_generation_broker.py::test_gpu_lease_is_exclusive_and_fencing_token_is_monotonic` |
| Foreign provider jobs | Cancellation interrupts only Forja-owned prompts; recovered/foreign ComfyUI work is observed but never cancelled or duplicated. | `backend/tests/test_generation_broker_worker.py::test_cancel_interrupts_only_the_running_owned_prompt`; `backend/tests/test_generation_broker_worker.py::test_recovered_cancel_never_interrupts_foreign_running_prompt` |
| Commercial release authority | Release authorization snapshots all five current decisions and exact supplier/spec/PASS-sample evidence; tables are append-only and no publication occurs. | `backend/tests/test_commercial_releases.py::test_release_requires_all_current_gates_and_is_append_only`; `backend/tests/test_commercial_releases.py::test_commercial_release_http_is_local_authorization_only` |
| Framework v2 trigger authority | A known trigger name cannot open Framework v2 by configuration alone. The trigger, measured workload, v1 boundary/capacity basis, discarded v1 alternatives and every source record must be hash-bound; tampering keeps v2 closed. | `backend/tests/test_framework_v1_closure_audit.py::test_bare_v2_trigger_cannot_open_framework_v2`; `backend/tests/test_framework_v1_closure_audit.py::test_hash_locked_v2_trigger_proof_can_open_framework_v2` |

## CI gate

The backend CI job runs Ruff, strict mypy, and the complete pytest collection on
Python 3.11 and 3.12. A separate Gitleaks job scans complete tracked history with
an immutable v8.27.2 image digest and uploads only its redacted JSON report. The
release-candidate job can run only after Gitleaks, backend, frontend, Windows, and
Docker jobs succeed. Candidate generation then embeds the
OpenAPI signature, migration inventory/checksums, CycloneDX SBOM, frontend budget
report, test matrix, known limitations, and rollback point. It uploads a candidate
artifact only; it never deploys or creates a release.

Any control with a missing test reference is a matrix failure. A new provider or
adapter must add rows only when it introduces a genuinely new boundary; it may not
weaken an existing row.
