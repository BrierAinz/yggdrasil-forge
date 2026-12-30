# Proyectos creativos externos

Forja puede cargar manifiestos `forja-project.json` o `*.forja.json` desde las
rutas indicadas en `FORJA_PROJECTS_DIR`. En Windows se separan varios
directorios con `;`; en otros sistemas se usa el separador de rutas del SO.

El registro añade cuatro endpoints:

- `GET /api/v1/projects`
- `GET /api/v1/projects/{id}`
- `GET /api/v1/projects/{id}/readiness`
- `POST /api/v1/projects/{id}/prepare`

`POST /api/v1/generate` y `POST /api/v1/agent/generate` aceptan además
`project_id`, `collection_id`, `design_id` y `project_stage`. Si la selección
está lista, Forja aplica `prompt_policy` y persiste el contexto en historial.
Si falta una compuerta, responde `409` antes de invocar ComfyUI.

## Interfaz

El formulario de generación muestra los proyectos externos disponibles y, al
elegir uno, carga sus colecciones, diseños y etapa (`concept` o `production`).
Las colecciones con `generation_enabled: false` aparecen deshabilitadas. Una
generación asociada a proyecto usa el motor local: el proveedor cloud queda
bloqueado porque actualmente no atraviesa las compuertas ni persiste la misma
trazabilidad.

Cada cambio de proyecto, colección, diseño o etapa consulta `readiness`. El
formulario muestra las compuertas faltantes con nombres legibles y mantiene
**Generar** deshabilitado mientras la comprobación está en curso, falla o
devuelve `ready: false`. La interfaz no sustituye la validación del servidor:
el endpoint de generación vuelve a comprobar el manifiesto antes de crear un
trabajo.

Galería e Historial incluyen un filtro por proyecto. Ese filtro es excluyente
con personaje porque la API evita mezclar ambas identidades en una consulta.
Las imágenes y entradas conservan el contexto desde la metadata registrada por
la generación.

El historial conserva dos versiones del texto: `prompt` es la entrada humana y
`prepared_prompt` es la expansión exacta que llegó al motor. También persiste
`project_id`, colección, diseño y etapa. Al reusar, re-ejecutar o priorizar un
trabajo, el frontend elimina la expansión anterior y envía la entrada humana
con sus ids para que el servidor vuelva a comprobar las compuertas y aplique la
política vigente una sola vez. Galería recupera el mismo contexto cruzando la
imagen con el historial.

Las entradas antiguas que sólo tengan el objeto `project` recuperan sus ids al
reusarse. Como no contienen la entrada humana separada, pueden repetir términos
de una política antigua, pero nunca se re-encolan fuera de las compuertas.

Ejemplo mínimo:

```json
{
  "schema_version": 1,
  "id": "cliente-campana",
  "name": "Cliente — Campaña",
  "prompt_policy": {
    "positive_prefix": ["original apparel graphic"],
    "positive_suffix": ["standalone artwork only"],
    "negative_terms": ["mockup", "watermark"]
  },
  "workflow": {
    "gates": {
      "concept": ["brief_approved"],
      "production": ["brief_approved", "client_approval"]
    }
  },
  "gate_status": {"brief_approved": true},
  "collections": []
}
```

Las compuertas se resuelven de forma jerárquica: proyecto, colección y diseño.
El nivel más específico puede declarar el estado de una aprobación, pero la
API nunca lo modifica ni acepta atestaciones temporales del request. La fuente
de verdad sigue siendo el manifiesto auditado.

`prompt_policy` también puede declararse en proyecto, colección y diseño. Forja
concatena términos en ese orden, conserva el prompt del usuario en el centro y
agrega los negativos de cada nivel. Esto permite mantener reglas comerciales
comunes y especializar una cápsula o pieza sin duplicar el brief completo.

## Validación del manifiesto

El registro falla de forma cerrada antes de listar o generar si encuentra:

- `schema_version` distinta de `1`;
- ids inválidos o repetidos de colección o diseño;
- nombres vacíos o listas de diseños mal formadas;
- `generation_enabled` que no sea booleano;
- estados de compuerta que no sean booleanos;
- términos de política vacíos o con un tipo incorrecto;
- compuertas de etapa vacías o duplicadas.

Los ids de diseño son únicos dentro del proyecto completo, no sólo de su
colección, porque también se guardan como claves de trazabilidad. Un prompt que
contenga sólo espacios se rechaza con `422`.
