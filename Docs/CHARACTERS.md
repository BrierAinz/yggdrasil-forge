# Biblioteca de personajes

> Cómo pedirle a la Forja "generá a X haciendo Y" sin replicar a mano el cableado
> del checkpoint, las LoRAs, el trigger y los defaults.

## Para qué sirve

Un personaje ata, bajo un nombre y un `id` estables, todo lo que el equipo creativo
necesita para volver a generar a esa "persona": checkpoint, lista de LoRAs con su
strength, trigger word, prompt negativo y un set de defaults de generación. Los
consumidores (aplicaciones de vídeo y clientes de la API) solo
dicen **qué** quieren ver; el **cómo** vive acá y se mejora en un solo lugar.

Es la directiva de arquitectura de la Forja hecha carne: si mañana cambia la LoRA
de un personaje, no hay que tocar ninguna pipeline. Se edita el personaje y
listo.

## Forma de un personaje

El personaje se persiste en SQLite; `data/characters.json` se conserva como
espejo portable y compatible (una lista de objetos). El
servicio (`backend/app/services/characters.py`) y el router
(`backend/app/routers/characters.py`) imponen este esquema:

| Campo         | Tipo                              | Notas                                                                 |
|---------------|-----------------------------------|-----------------------------------------------------------------------|
| `id`          | `str` (kebab-case, ≤ 32 chars)    | Derivado del `name` por `_generate_id` (mismo criterio que `styles`). |
| `name`        | `str` (no vacío)                  | Único case-insensitive. `PUT` lo puede re-etiquetar sin cambiar el id. |
| `description` | `str`                             | Libre, `""` por defecto.                                              |
| `model`       | `str` o `null`                    | Nombre del checkpoint; `null` significa "el cliente decide".          |
| `trigger`     | `str`                             | Trigger word que se antepone al prompt.                               |
| `loras`       | `list[{name: str, strength: float}]` | Strength en `[0.1, 1.5]` (bool rechazado).                         |
| `negative`    | `str`                             | Prompt negativo del personaje.                                        |
| `defaults`    | `dict`                            | Solo se aceptan las claves de `_DEFAULTS_SCHEMA`.                     |

### Claves aceptadas en `defaults` y sus validaciones

Las claves válidas y sus reglas (validadas por
`backend/app/services/characters.py::_validate_defaults`):

| Clave       | Tipo    | Regla                                              |
|-------------|---------|----------------------------------------------------|
| `width`     | `int`   | `> 0`                                              |
| `height`    | `int`   | `> 0`                                              |
| `steps`     | `int`   | `> 0`                                              |
| `cfg`       | `float` | `> 0`                                              |
| `sampler`   | `str`   | no vacío                                           |
| `scheduler` | `str`   | no vacío                                           |
| `clip_skip` | `int`   | `1 ≤ v ≤ 12`                                       |
| `vae`       | `str`   | no vacío                                           |
| `seed`      | `int`   | cualquier entero (`bool` rechazado por ser `int`)  |

Una clave no listada → `ValueError("unknown defaults key 'X'")`. Un valor del
tipo equivocado → `ValueError("defaults['X'] must be ...")` (los `bool` se
rechazan en todos los campos numéricos porque `bool` es subclase de `int` y
rompería la validación).

## Regla de precedencia (lo más importante de toda la doc)

El cliente manda lo que manda. El personaje rellena solo lo que NO vino.

Se implementa en `aplicar_personaje` con `model_fields_set` de Pydantic
(`request.model_fields_set` en el router): es el conjunto exacto de claves que
aparecieron en el body del request.

**¿Por qué no alcanza con comparar contra el valor por defecto del modelo?**
Porque `width`, `height`, `steps` y `cfg` tienen default en el `GenerationRequest`
y, por lo tanto, en el body serializado siempre aparecen esos valores aún cuando
el cliente no los mandó. Comparar `body.width == 1024` no distingue entre "el
cliente pidió 1024" y "el cliente no dijo nada". `model_fields_set` sí lo
distingue, porque Pydantic solo lo puebla con lo que vino explícito.

Reglas concretas, campo por campo:

- **`trigger`**: se antepone al prompt como `"{trigger}, {prompt}"`. Si el
  trigger ya está contenido en el prompt (case-insensitive), **no se duplica**.
- **`negative`**: si el `negative_prompt` del cliente viene vacío, queda el del
  personaje. Si ya hay uno del cliente, se concatena con `", "` solo si el del
  personaje no estaba ya (case-insensitive).
- **`model`**: el del personaje se aplica solo si el cliente no mandó `model` o
  si el valor del cliente es `null`.
- **`loras`**: el del personaje se aplica solo si el cliente no mandó `loras` o
  si mandó una lista vacía. **No se mezclan** (no se concatenan): si el cliente
  mandó LoRAs, gana el cliente aunque el personaje tuviera otras.
- **`defaults`**: cada clave (`width`, `steps`, etc.) se aplica individualmente
  solo si ESA clave no vino explícita en el body. La condición es **esa y nada
  más**: no se mira además el valor que el campo ya tenga. Mirarlo fue un bug
  real — como el body serializado trae `steps=30` y `width=1024` aunque el
  cliente no los haya mandado, un chequeo extra del tipo "aplicar solo si está
  vacío" deja afuera justo a los cuatro defaults más útiles, y en silencio: la
  imagen sale con 30 pasos y parece correcta. Se detectó generando de verdad,
  no con los tests.
- **No muta el input**: `aplicar_personaje` devuelve un dict nuevo.

`PUT` re-etiqueta el `name` sin re-slug: si cambiás `name` y el id generado
cambia, se preserva el id viejo para no romper URLs existentes. Si el nombre
nuevo colisiona con el de OTRO personaje → `400`.

### Comportamiento de error

Un `character` que no existe → `422 Unprocessable Content` con el detalle
incluyendo la lista de ids disponibles:

```
character 'lobo-de-runas' no existe. Disponibles: ash-ketchum, ...
```

(o `"Biblioteca vacía"` si todavía no se cargó ninguno).

## Los 5 endpoints

Prefijo: `/api/v1/characters`. Todos los ejemplos asumen que la API corre en
`127.0.0.1:8000`.

### `GET /api/v1/characters`

Lista todos los personajes.

```bash
curl http://127.0.0.1:8000/api/v1/characters
```

**200**: `{"characters": [CharacterOut, ...]}`.

### `POST /api/v1/characters`

Crea un personaje. **`201 Created`** en éxito.

```bash
curl -X POST http://127.0.0.1:8000/api/v1/characters \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Lobo de Runas",
    "description": "Antagonista principal de la saga.",
    "model": "example-9b-bf16",
    "trigger": "rune_wolf_001",
    "loras": [
      {"name": "rune_wolf_lora", "strength": 0.6}
    ],
    "negative": "blurry, lowres, deformed",
    "defaults": {
      "width": 1024,
      "height": 1024,
      "steps": 25,
      "cfg": 7.0,
      "sampler": "dpmpp_2m",
      "scheduler": "karras",
      "clip_skip": 2
    }
  }'
```

- `400` si el `name` ya existe (mismo `name` o mismo id generado).
- `400` si un LoRA tiene `strength` fuera de `[0.1, 1.5]`, `name` vacío o
  `strength` no numérico.
- `400` si `defaults` tiene una clave no listada o un valor del tipo equivocado.
- `422` si `name` viene vacío.

### `GET /api/v1/characters/{character_id}`

Devuelve un personaje.

```bash
curl http://127.0.0.1:8000/api/v1/characters/lobo-de-runas
```

- `200`: `CharacterOut`.
- `404`: `{"detail": "character 'lobo-de-runas' not found"}`.

### `PUT /api/v1/characters/{character_id}`

Actualiza campos parciales. **Todos los campos son opcionales** (`null` = no
tocar). Enviá solo lo que cambia. Mantiene el id estable aunque cambies el
`name`.

```bash
curl -X PUT http://127.0.0.1:8000/api/v1/characters/lobo-de-runas \
  -H "Content-Type: application/json" \
  -d '{"description": "Antagonista de la saga, rediseño v2."}'
```

- `200`: `CharacterOut` con el personaje actualizado.
- `400` si el `name` nuevo colisiona con otro personaje.
- `400` si un LoRA/defaults nuevo no valida (mismas reglas que POST).
- `404` si el id no existe.

### `DELETE /api/v1/characters/{character_id}`

Elimina un personaje.

```bash
curl -X DELETE http://127.0.0.1:8000/api/v1/characters/lobo-de-runas
```

- `200`: `{"deleted": "lobo-de-runas"}`.
- `404` si el id no existe.

## Cómo se usa en una generación

Se cablea en `POST /api/v1/generate` y en `POST /api/v1/agent/generate` (la API
de agentes). Agregá un campo `character` al body con el id del personaje:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/generate \
  -H "Content-Type: application/json" \
  -d '{
    "prompt": "camina por un bosque de runas antiguas",
    "character": "lobo-de-runas"
  }'
```

Si el cliente también manda campos propios (`model`, `loras`, `width`, etc.) se
resuelven con la regla de precedencia de arriba: lo que vino gana, el personaje
rellena el resto.

Si el id no existe:

```
HTTP/1.1 422 Unprocessable Content
{
  "detail": "character 'lobo-de-runas' no existe. Disponibles: ash-ketchum, ..."
}
```

> Ver también: `Docs/AGENT_API.md` para el comportamiento del campo `character`
> en el endpoint `POST /api/v1/agent/generate` (mismo flujo, distinto header de
> autenticación).

## Nota para quien use la UI

El `GenerationForm` **siempre** envía `width`, `height`, `steps` y `cfg`
explícitamente (esos cuatro campos son obligatorios en el form). Por eso los
`defaults` del personaje **no se aplican por el backend** cuando el request
viene de la UI: ya hay valores del cliente para esos campos.

Lo que hace la UI es **precargar el formulario al elegir un personaje en el
`<CharacterPicker>`**: el picker rellena el form con los `defaults` del
personaje antes del primer submit. Así, cuando el usuario toca "Generar", los
defaults ya son los que el personaje quiere, y el backend ve explícitos los
cuatro campos (igual que si el usuario los hubiera tecleado a mano).

Los defaults del personaje siguen vivos para dos casos: (1) herramientas que
llaman a la API de forma programática y omiten esos campos, y (2) si en el
futuro el form pasa a tenerlos como opcionales.
