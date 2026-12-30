# Seguridad operativa R7

R7 separa explícitamente el uso local confiable de una exposición deliberada a
LAN. La política se aplica en middleware antes de los routers: no depende de
que cada endpoint recuerde añadir autenticación o límites por separado.

## Modos

### `local` — predeterminado

- las mutaciones bajo `/api/v1` sólo aceptan clientes loopback;
- el launcher soportado ya inicia Uvicorn en `127.0.0.1`;
- los hosts y origins permitidos son locales y explícitos;
- no se necesita token para operar desde la misma máquina;
- una petición remota que intente mutar recibe `403`.

### `lan` — opt-in y fail-closed

- toda petición `POST`, `PUT`, `PATCH` o `DELETE` bajo `/api/v1` exige token;
- sin token de servidor configurado las mutaciones reciben `503`;
- token ausente o incorrecto recibe `401` y `WWW-Authenticate: Bearer`;
- el token puede viajar como `Authorization: Bearer ...` o `X-Forja-Token`;
- el frontend lo conserva sólo en `sessionStorage`, nunca en settings,
  `localStorage`, commits ni journal.

Configuración mínima de ejemplo —el valor real del token se crea y conserva
fuera del repositorio—:

```text
FORJA_SECURITY_MODE=lan
FORJA_ALLOWED_ORIGINS=http://panel.example.org:5173
FORJA_ALLOWED_HOSTS=panel.example.org,forja.lan
FORJA_AGENT_TOKEN=<secreto-aleatorio-fuera-del-repositorio>
```

Los valores se leen al arrancar el proceso. Reinicia Forja después de cambiar
modo, origins u hosts. CORS se construye en el arranque para no cambiar de
política silenciosamente durante una ejecución.

## Atestaciones humanas

La autenticación de transporte no equivale a identidad humana. Loopback, proxy
confiable y token LAN producen principals `service` con assurance `transport`.
Las rutas `/atelier/approvals/direction`, `/art` y `/technical` exigen además un
receipt aprobado de Local Relay, ligado a un desafío de un solo uso.

```text
FORJA_LOCAL_RELAY_DB=<ruta absoluta a relay.sqlite3>
FORJA_LOCAL_RELAY_WORKSPACE_ROOT=<workspace_root esperado del run del Relay>
FORJA_LOCAL_RELAY_HUMAN_DECIDERS=user
```

Forja abre el journal con SQLite `mode=ro` y `query_only`. Si la ruta falta, el
journal no puede abrirse, el workspace no coincide, el decisor no pertenece a
la allowlist o el receipt no coincide exactamente, la aprobación recibe `403`
o `503` y el gate permanece bloqueado. El receipt no puede reutilizarse.

En Docker, el journal debe montarse deliberadamente como archivo read-only y
las tres variables deben declararse en el despliegue local. El Compose
versionado no incorpora rutas específicas de la workstation. Véase
ADR-007.

## Límites

| Variable | Predeterminado | Rango aceptado |
|---|---:|---:|
| `FORJA_MAX_JSON_BYTES` | 2 MiB | 64 KiB–32 MiB |
| `FORJA_MAX_UPLOAD_BYTES` | 132 MiB | 1–512 MiB |

El techo multipart incluye el envelope del formulario. Cada archivo Atelier
mantiene además su límite estricto de 128 MiB y validación Pillow. Los cuerpos
comprimidos se rechazan para impedir que el tamaño real eluda el límite.

## Allowlisting y rutas

- `FORJA_ALLOWED_ORIGINS` no admite `*`;
- `FORJA_ALLOWED_HOSTS` no admite `*`; acepta nombres exactos y subdominios
  explícitos como `*.forja.lan`;
- toda mutación de navegador que incluya `Origin` debe coincidir exactamente
  con la allowlist; `null` y origins hostiles reciben `403` antes del router;
- los clientes no navegador pueden omitir `Origin`, pero siguen sujetos a
  loopback/proxy o token LAN. Forja no usa cookies de autenticación;
- los WebSockets de progreso aplican la misma allowlist de Host/Origin antes de
  aceptar el socket;
- workspaces de pipeline siguen resolviéndose con `resolve_path` y no pueden
  escapar de su raíz registrada;
- importaciones manuales están limitadas por `FORJA_IMPORT_ROOTS`;
- uploads declaran extensiones y roles permitidos y validan contenido;
- herramientas externas se descubren desde configuración controlada, no desde
  un ejecutable arbitrario enviado por la petición.

Los origins protegen navegadores, no clientes de terminal. En LAN la defensa
de mutaciones es el token; si también se requiere confidencialidad para todos
los `GET`, usa una VPN o reverse proxy autenticado delante de Forja.

## Journal y headers

Toda mutación HTTP produce un evento append-only en
`security_audit_events`, con actor, método, ruta, resultado, status y
`request_id`. No persiste cuerpos, prompts ni headers de autorización. El
redactor compartido se aplica también a detalles futuros.

- `GET /api/v1/security/status` es público y sólo devuelve postura saneada;
- `GET /api/v1/security/audit` exige loopback local o token LAN;
- `X-Request-ID` acepta hasta 64 caracteres seguros o se genera de nuevo;
- las respuestas incluyen `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: no-referrer` y una `Permissions-Policy` restrictiva.

El Centro de Seguridad muestra esta información, permite filtrar el journal y
conectar o retirar el token de la pestaña actual.

## SBOM

El inventario CycloneDX se genera exclusivamente desde los lockfiles
comprometidos:

```powershell
cd backend
uv run python scripts/build_sbom.py `
  --output D:\ruta-segura\forja.cdx.json
```

El script se niega a sobrescribir salvo `--force`, deduplica componentes npm y
no incluye URLs de registry, campos `integrity` ni credenciales.

## Escaneo de secretos versionados

CI ejecuta Gitleaks v8.27.2 mediante una imagen fijada por digest sobre todo el
historial descargado (`--log-opts=--all`). El reporte JSON usa redacción al 100 %
y el candidato de release depende de este gate, valida que el reporte esté vacío
y lo incorpora a su manifest. `.gitleaks.toml` extiende las
reglas predeterminadas y sólo permite cinco formas exactas no secretas: hashes
OpenAPI documentados, el marcador fijo de ownership del smoke de leases y un
placeholder histórico de tutorial ya retirado del árbol actual. No se permiten
commits ni rutas completas, por lo que una credencial nueva en esos archivos
sigue fallando.

## Recuperación

La migración `0008_security_audit.sql` es aditiva y el motor crea backup antes
de migrar una base existente. Para volver a operación estrictamente local,
define `FORJA_SECURITY_MODE=local`, elimina la exposición de red y reinicia. No
borres el journal: es evidencia y no interviene en la ejecución de pipelines.
