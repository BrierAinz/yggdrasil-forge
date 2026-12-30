# Extender Forja 1.0

Forja 1.0 no carga plugins de terceros de forma dinámica. Las extensiones se
registran deliberadamente en código y pasan la misma matriz que el núcleo. Esto
evita ejecutar paquetes no auditados dentro del proceso que maneja archivos y
credenciales.

## Superficies estables

- **Proveedor**: implementa capacidades, `health()` y `execute()` según
  `app.domain.providers`; regístralo en `ProviderRegistry`.
- **Operador**: declara un `OperatorSpec` y devuelve `OperatorResult`; usa
  `OperatorContext.resolve_path()` para toda ruta.
- **Receta**: crea un `RecipeDefinition` versionado con un DAG acíclico,
  contratos de entrada/salida y compuertas explícitas.
- **API/agente**: consume `/api/v1` o el contrato autenticado descrito en
  [AGENT_API.md](AGENT_API.md), sin importar servicios internos.

## Contrato mínimo de una extensión

1. Ninguna ruta absoluta o secreto entra en manifests, logs o metadata.
2. Los artefactos producidos permanecen dentro del workspace y tienen hash.
3. `health()` no ejecuta trabajo caro ni muta estado.
4. Los reintentos solo se habilitan para operaciones declaradas idempotentes.
5. Ausencia, timeout o respuesta corrupta generan un error accionable y
   persistido, nunca una aprobación implícita.
6. GPU o cloud se declaran como capacidades; ningún entrenamiento se inicia
   desde una sonda o importación.

## Verificación

Añade contract tests siguiendo `backend/tests/test_providers_r4.py`, property
tests para paths/manifests y una receta sintética que cubra plan, ejecución,
timeout, retry y recuperación. Luego ejecuta:

```powershell
cd backend
uv run ruff check app tests scripts
uv run mypy app scripts
uv run pytest -q
```

Los contratos existentes se describen en [PROVIDERS.md](PROVIDERS.md) y
[PIPELINES.md](PIPELINES.md).
