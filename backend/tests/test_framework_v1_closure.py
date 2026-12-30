"""Fail-closed Framework v1 production-stability and v2 trigger audit."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / 'config' / 'framework-v1-closure.json'
V2_DOC = ROOT / 'Docs' / 'FRAMEWORK_V2_TRIGGER_POLICY.md'

OPEN_REQUIRED = {
    'comfyui_gpu_certification',
    'genuine_human_decisions',
    'production_canaries',
    'ten_designs_without_core_changes',
    'live_supplier_specification',
    'live_physical_sample',
    'live_commercial_release',
    'full_collection',
}
V2_TRIGGERS = {
    'multiple_physical_machines',
    'distributed_workers',
    'multi_user_organizations',
    'remote_gpu_farms',
    'sqlite_capacity_proven_insufficient',
    'distributed_broker_requirement',
    'multi_tenant_authority',
    'cloud_deployment',
    'provider_fleet',
    'horizontal_scaling',
}


def _closure() -> dict[str, Any]:
    return json.loads(CONFIG.read_text(encoding='utf-8'))


def test_production_stability_and_maintenance_are_derived_fail_closed() -> None:
    closure = _closure()
    criteria = closure['criteria']
    ids = [item['id'] for item in criteria]
    assert len(ids) == len(set(ids))
    assert all(item['status'] in {'PASS', 'PENDING', 'NOT_RUN', 'NOT_AUTHORIZED'} for item in criteria)

    required = [item for item in criteria if item['required_for_production_stable']]
    all_required_pass = all(item['status'] == 'PASS' for item in required)
    state = closure['state']
    assert state['production_stable'] is all_required_pass
    assert state['maintenance_mode'] is False or state['production_stable'] is True
    assert state['production_stable'] is False
    assert state['maintenance_mode'] is False

    by_id = {item['id']: item for item in criteria}
    assert OPEN_REQUIRED <= by_id.keys()
    assert all(by_id[item]['status'] != 'PASS' for item in OPEN_REQUIRED)
    assert by_id['docker_dynamic_acceptance']['status'] == 'NOT_RUN'


def test_closure_preserves_baseline_authority_and_current_evidence() -> None:
    closure = _closure()
    assert not any(row.get('evidence') for row in closure['criteria'])
    assert not closure['state']['production_stable']
    assert not closure['state']['maintenance_mode']
    assert not list((ROOT / "Docs").glob("*ACCEPTANCE*.json"))


def test_framework_v2_requires_an_evidenced_trigger() -> None:
    closure = _closure()
    policy = closure['framework_v2']
    assert set(policy['allowed_triggers']) == V2_TRIGGERS
    assert set(policy['evidenced_triggers']) <= V2_TRIGGERS
    assert policy['trigger_proofs'] == {}
    assert closure['state']['framework_v2_open'] is bool(policy['evidenced_triggers'])
    assert closure['state']['framework_v2_open'] is False

    document = V2_DOC.read_text(encoding='utf-8')
    assert 'FRAMEWORK_V2 = NOT_OPEN' in document
    assert 'aesthetic preference' in document
