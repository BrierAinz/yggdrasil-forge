# ADR-007: atestaciones humanas verificadas mediante Local Relay

- Estado: aceptado
- Fecha: 2026-08-09
- Sustituye la identidad humana implícita descrita provisionalmente en ADR-006

## Contexto

ADR-006 eliminó `authority` del cliente y separó selección de aprobación. Sin
embargo, los endpoints humanos todavía convertían al actor de transporte
(`local:loopback`, `local:proxy:*` o `lan:token`) en `actor_type=human` por el
solo hecho de invocar una ruta dedicada. Un agente local autorizado podía, por
tanto, satisfacer una compuerta `reviewer_*` sin demostrar una decisión humana.

## Decisión

La seguridad de Forja distingue dos identidades:

1. **Principal de transporte**: autentica que una solicitud puede mutar Forja.
   Loopback, proxy confiable y token LAN son principals de tipo `service`, con
   assurance `transport`. Nunca reciben el rol `apparel_human_approver`.
2. **Principal humano**: sólo existe después de verificar un receipt durable de
   Local Relay. Tiene tipo `human`, rol `apparel_human_approver`, método
   `local_relay_approval` y assurance `verified`.

Forja no emite receipts ni expone un endpoint para autoaprobarlos. Crea un
desafío de un solo uso ligado exactamente a:

- gate;
- proyecto, diseño y versión;
- decisión `approved` o `rejected`;
- SHA-256 del artefacto;
- SHA-256 del comentario;
- run de pipeline, cuando existe;
- `challenge_id`, nonce y expiración.

El payload canónico produce una acción:

```text
forja:apparel:human-decision:v1:<sha256-canónico>
```

El usuario solicita en Local Relay una aprobación `privileged` con la acción,
razón y `requested_by` exactos. Forja abre el journal SQLite del Relay en modo
`ro` y `query_only`, verifica el receipt y consume atómicamente el desafío junto
con la aprobación canónica.

## Validaciones obligatorias

El receipt debe:

- existir en el run indicado;
- pertenecer a un run cuyo `workspace_root` coincide con Forja;
- tener `status=approved` y `risk=privileged`;
- coincidir byte por byte en `action`, `reason` y `requested_by`;
- haber sido solicitado después de crear el desafío;
- haber sido decidido antes de expirar el desafío;
- seguir vigente al consumirse;
- identificar un decisor incluido en la allowlist humana;
- no haber sido consumido antes.

Readiness y gates del pipeline sólo proyectan decisiones que además tienen un
desafío consumido enlazado al mismo `approval_id`, `relay_run_id` y
`relay_approval_id`. Una fila histórica o fabricada con `actor_type=human` no
cuenta aunque declare assurance `verified`.

## Configuración

```text
FORJA_LOCAL_RELAY_DB=<ruta absoluta a relay.sqlite3>
FORJA_LOCAL_RELAY_WORKSPACE_ROOT=<workspace_root esperado del run del Relay>
FORJA_LOCAL_RELAY_HUMAN_DECIDERS=user
```

`FORJA_LOCAL_RELAY_DB` es obligatorio para consumir decisiones humanas. Su
ausencia o inaccesibilidad produce `503` y mantiene las compuertas bloqueadas.
En Docker debe montarse el journal explícitamente como read-only; no se incorpora
ninguna ruta específica de una máquina al Compose versionado.

## Consecuencias

- Loopback, proxy y token LAN ya no pueden convertirse en autoridad humana.
- La UI usa dos pasos: crear desafío y consumir receipt.
- Replay, cambio de gate, versión, SHA, decisión, comentario o run fallan.
- Las aprobaciones previas sin atestación permanecen auditables, pero no cuentan
  para readiness.
- Los scripts de aceptación no pueden fabricar `human:fixture`; sólo preparan
  desafíos y dejan el run bloqueado.
- La confianza sigue incluyendo al usuario del sistema operativo que controla
  ambos archivos SQLite. Proteger contra un administrador local que reescribe
  ambos journals requiere firma asimétrica o un host de atestación aislado y no
  forma parte de este corte.
