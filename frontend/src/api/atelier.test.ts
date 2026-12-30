import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  createAtelierHumanChallenge,
  createAtelierStudioBatch,
  fetchAtelierCollections,
  fetchAtelierReviewInbox,
  fetchAtelierStudioBatch,
  recordAtelierHumanApproval,
  selectAtelierStudioCandidate,
  uploadAtelierAsset,
} from './atelier';

describe('api/atelier', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('codifica el proyecto al listar colecciones', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify([]), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);

    await fetchAtelierCollections('studio uno');

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/atelier/collections?project_id=studio%20uno',
      { method: 'GET' },
    );
  });

  it('envía filtros codificados al Review Inbox read-only', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      schema: 'forja-review-inbox/1',
      authority_scope: 'audit_only',
      can_satisfy_human_gate: false,
      filters: {},
      total: 0,
      returned: 0,
      items: [],
    }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);

    await fetchAtelierReviewInbox({
      collection: 'SKY wave 1',
      status: 'review_pending',
      revision: 'rev 2',
      limit: 25,
    });

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v1/atelier/review-inbox?collection=SKY+wave+1&status=review_pending&revision=rev+2&limit=25',
      { method: 'GET' },
    );
  });

  it('sube un insumo como multipart sin fijar Content-Type manualmente', async () => {
    const response = {
      project_id: 'studio',
      design_id: 'SKY-004',
      role: 'approved_source',
      original_name: 'source.png',
      workspace: 'atelier/studio/SKY-004',
      path: 'inputs/approved.png',
      sha256: 'a'.repeat(64),
      size_bytes: 4,
    };
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(response), {
      status: 201,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);

    await uploadAtelierAsset(
      'studio',
      'SKY-004',
      'approved_source',
      new File(['data'], 'source.png', { type: 'image/png' }),
    );

    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/v1/atelier/uploads');
    expect(init.method).toBe('POST');
    expect(init.body).toBeInstanceOf(FormData);
    expect((init.body as FormData).get('role')).toBe('approved_source');
    expect(init.headers).toBeUndefined();
  });

  it('separa el desafío humano de la consumación de la atestación', async () => {
    const fetchMock = vi.fn(async (url: string) => new Response(JSON.stringify(
      url.endsWith('/challenges')
        ? { provider: 'local_relay', challenge_id: 'c'.repeat(32) }
        : { approval_id: 'approval' },
    ), {
      status: 201,
      headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);
    const decision = {
      project_id: 'studio',
      design_id: 'SKY-004',
      design_version: 1,
      decision: 'approved' as const,
      artifact_digest: 'b'.repeat(64),
      pipeline_run_id: 'a'.repeat(32),
    };

    await createAtelierHumanChallenge('art', decision);
    await recordAtelierHumanApproval('art', {
      ...decision,
      attestation: {
        provider: 'local_relay',
        challenge_id: 'c'.repeat(32),
        relay_run_id: `relay_${'d'.repeat(16)}`,
        relay_approval_id: `approval_${'e'.repeat(16)}`,
      },
    });

    const [challengeUrl, challengeInit] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const challengeBody = JSON.parse(String(challengeInit.body));
    expect(challengeUrl).toBe('/api/v1/atelier/approvals/human/challenges');
    expect(challengeBody.gate_name).toBe('reviewer_art_approved');
    expect(challengeBody.artifact_digest).toBe('b'.repeat(64));
    expect(challengeBody).not.toHaveProperty('authority');
    expect(challengeBody).not.toHaveProperty('attestation');

    const [approvalUrl, approvalInit] = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    const approvalBody = JSON.parse(String(approvalInit.body));
    expect(approvalUrl).toBe('/api/v1/atelier/approvals/art');
    expect(approvalBody.pipeline_run_id).toBe('a'.repeat(32));
    expect(approvalBody.attestation).toEqual({
      provider: 'local_relay',
      challenge_id: 'c'.repeat(32),
      relay_run_id: `relay_${'d'.repeat(16)}`,
      relay_approval_id: `approval_${'e'.repeat(16)}`,
    });
    expect(approvalBody).not.toHaveProperty('authority');
    expect(approvalBody).not.toHaveProperty('gate_name');
    expect(approvalBody).not.toHaveProperty('evidence');
  });

  it('crea, consulta y selecciona lotes del Studio con rutas estables', async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => new Response(
      JSON.stringify(url.endsWith('/select') ? { design: {}, run: {} } : {}),
      { status: url.endsWith('/select') ? 201 : url.endsWith('/batches') ? 202 : 200 },
    ));
    vi.stubGlobal('fetch', fetchMock);

    await createAtelierStudioBatch({ brief: 'frost raven', count: 4 });
    await fetchAtelierStudioBatch('run uno');
    await selectAtelierStudioCandidate('run uno', 2);

    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/atelier/studio/batches');
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
      brief: 'frost raven',
      count: 4,
    });
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/atelier/studio/batches/run%20uno');
    expect(fetchMock.mock.calls[2][0]).toBe(
      '/api/v1/atelier/studio/batches/run%20uno/candidates/2/select',
    );
    expect(JSON.parse(String(fetchMock.mock.calls[2][1]?.body))).toEqual({});
  });
});
