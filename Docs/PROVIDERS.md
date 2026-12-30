# Proveedores y herramientas creativas

R4 separa las recetas y el dominio de los SDK, procesos y formatos concretos.
Una etapa de pipeline puede usar `provider_execute@1` y seleccionar `provider`,
`operation` y `payload` desde los inputs del run; cambiar de proveedor no exige
crear otra clase de etapa ni modificar el motor.

## Contratos

El módulo `app.domain.providers` define cinco roles:

- `ImageProvider`: generación o importación de imágenes;
- `Upscaler`: aumento de resolución;
- `RasterOperator`: transformaciones de mapa de bits;
- `EditableExporter`: maestros editables;
- `DeliveryExporter`: paquetes y manifests de entrega.

Todos los adaptadores registrados publican `ProviderCapabilities`, implementan
un health check y ejecutan una operación mediante el contrato común
`ProviderAdapter`. Las capacidades declaran formatos, tamaños, transparencia,
semillas, referencias, límites conocidos y si una operación es idempotente.

## Adaptadores iniciales

| Nombre | Rol | Operación | Observación |
|---|---|---|---|
| `comfyui` | ImageProvider | `submit_workflow` | Devuelve el ID durable del broker con estado `queued`; el ID externo de ComfyUI se correlaciona después. |
| `seedream` | ImageProvider | `generate` | Envuelve el servicio cloud probado y registra el PNG descargado. |
| `manual-import` | ImageProvider | `import_image` | Sólo lee desde raíces permitidas; puede exigir SHA-256 y congela bytes atómicamente. |
| `pillow` | Upscaler, RasterOperator | `upscale`, `convert_png` | LANCZOS 2×/4× y normalización RGBA; no pretende ser upscale IA. |
| `openraster` | EditableExporter | `export_editable` | ORA válido y reproducible, compatible con Krita, inicialmente de una capa. |
| `manifest-delivery` | DeliveryExporter | `export_delivery` | `MANIFEST.json` portable con SHA-256 y metadata saneada. |

El ORA de una sola capa es el límite honesto de R4. La separación semántica de
personaje, efectos, tipografía, logos y máscaras pertenece a `apparel-v1` en R5.

## Persistencia y trazabilidad

La migración `0004_provider_executions.sql` agrega:

- `provider_executions`: proveedor, operación, request saneada, resultado,
  error, id externo, workspace y timestamps;
- `provider_execution_artifacts`: SHA-256, rol, path relativo y metadata de
  cada salida.

La ejecución se registra como `running` antes de tocar el proveedor. Sólo pasa
a `completed` después de validar que cada artefacto existe dentro del workspace
y fue incorporado al almacén inmutable. Todo fallo termina como `failed` con un
diagnóstico persistente.

La importación manual copia de forma atómica a un nombre derivado del hash. Una
segunda importación de los mismos bytes produce el mismo path y el almacén de
contenido reutiliza el blob existente.

## Seguridad de rutas y secretos

Configura las raíces permitidas para importación con rutas separadas por `;` en
Windows:

```powershell
$env:FORJA_IMPORT_ROOTS = 'D:\Referencias;D:\EntregasProveedor'
```

- las fuentes fuera de esas raíces se rechazan;
- workspaces y artefactos se resuelven bajo `FORJA_WORKSPACES_DIR`;
- paths absolutos o con escape `..` se rechazan en herramientas locales;
- claves como `api_key`, `token`, `authorization`, `password`, cookies y
  credenciales se reemplazan por `[REDACTED]` antes de persistir;
- valores `Bearer ...` también se sanean en texto libre;
- ninguna API key se incluye en capacidades, manifests ni respuestas.

`ARK_API_KEY` sigue entrando únicamente por el entorno. El catálogo sólo indica
si Seedream está configurado, nunca devuelve el valor.

## Resiliencia

Cada ejecución tiene preflight de salud, timeout y circuit breaker. Tres fallos
transitorios consecutivos abren el circuito durante 30 segundos. Los reintentos
automáticos se permiten únicamente para operaciones declaradas idempotentes.

En particular, `comfyui.submit_workflow` y `seedream.generate` no se reintentan
automáticamente desde la capa de providers. ComfyUI delega al broker durable:
si ya existe `external_prompt_id`, la recuperación observa ese prompt sin
reenviar. Persiste una ventana ambigua si el proceso muere después de que
ComfyUI acepta `/prompt` pero antes de devolver y registrar su ID; ADR-008
documenta ese límite sin presentarlo como idempotencia garantizada.

P1-B separa esta idempotencia de la política de retry del pipeline. Un fallo
persistido puede ser `invalid_request`, `transient_provider`, `timeout`,
`resource_lost`, `qa_rejected`, `invalid_output`, `execution_failure`,
`cancelled` o `unknown`; sólo los que declaran `safe_to_retry=true` pueden
entrar por `retry-safe`. La cancelación también es provider-aware: ComfyUI puede
traducirla a cancelación dura del broker job poseído, mientras que otros
providers permanecen `hard_cancel=false` hasta tener un contrato equivalente
probado. Véase ADR-009.

Los health checks no producen imágenes:

- ComfyUI consulta su cola sólo cuando se solicita `probe=true` o antes de una
  ejecución;
- Seedream comprueba la configuración local, porque su API no ofrece un probe
  inocuo independiente de generación;
- las herramientas locales verifican sus dependencias y roots.

## API

```text
GET  /api/v1/providers
GET  /api/v1/providers/{provider_name}/health?probe=false
GET  /api/v1/providers/executions
GET  /api/v1/providers/executions/{execution_id}
POST /api/v1/providers/imports
```

La API pública sólo permite ejecutar la importación, que no consume nube ni
GPU. Las operaciones genéricas se usan desde pipelines confiables; no existe un
endpoint HTTP que permita enviar arbitrariamente un workflow o generar con un
proveedor costoso.

Ejemplo de importación:

```json
{
  "source_path": "D:\\Referencias\\candidato.png",
  "workspace": "studio/sky-004"
}
```

Ejemplo de etapa neutral:

```json
{
  "id": "source",
  "operator": "provider_execute",
  "operator_version": "1"
}
```

Los inputs del run seleccionan la implementación:

```json
{
  "provider": "manual-import",
  "operation": "import_image",
  "payload": {"source_path": "D:\\Referencias\\candidato.png"}
}
```

## Límites actuales

- el adaptador ComfyUI registra el submit; una receta posterior deberá esperar
  y materializar su resultado sin usar a ComfyUI como autoridad de estado;
- no se ejecutan costos cloud desde el endpoint genérico porque éste no se
  expone públicamente;
- Pillow ofrece un baseline técnico, no reemplaza Real-ESRGAN ni Magnific;
- la conversión ORA → KRA y su roundtrip validado se implementan en R5;
- los costos se declaran desconocidos cuando no existe telemetría confiable.
