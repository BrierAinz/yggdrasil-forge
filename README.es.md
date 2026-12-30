<picture>
  <source media="(prefers-color-scheme: light)" srcset="assets/hero-dia.svg">
  <img src="assets/hero-noche.svg" width="100%" alt="Yggdrasil Forge">
</picture>

[English](README.md)

**Genera imágenes con IA en tu equipo y retoma el trabajo desde el último punto guardado.**

Controla el gasto y sigue la cola desde el panel. [Instala la demo local](#prueba-la-recuperación) para dibujar un paisaje en el navegador sin GPU, claves ni modelos.

<picture>
  <source media="(max-width: 540px)" srcset="assets/library-390.png">
  <img src="assets/create-1440.png" alt="Crear con la galería de paisajes. En móvil se ve la Biblioteca.">
</picture>

En **Crear** comparas resultados y en **Biblioteca** vuelves a encontrarlos. Para llenar esta galería descargamos los paisajes de **Demo CPU** y copiamos los PNG a `data/comfyui_output/`.

## Prueba la recuperación

Necesitas Python 3.12, uv y Node.js con npm. Usa la versión 22.13.0 o posterior de la serie 22.x, o la serie 24.x. Las versiones anteriores de la serie 22 pueden arrancar la demo, pero no cumplen los requisitos de las pruebas del frontend. Desde la raíz del proyecto ejecuta estas dos órdenes.

```sh
python forge.py install
python forge.py demo
```

Abre [Demo CPU](http://127.0.0.1:5173/#demo), elige la paleta y cambia la semilla. Pulsa **Crear paisaje**. Cuando veas varias franjas, pulsa **Cancelar**. Fíjate en los créditos antes de pulsar **Reanudar**. Al terminar, elige **Descargar PNG**.

![El paisaje se detiene en la novena franja y vuelve a arrancar desde ahí hasta completar el atardecer](assets/recovery.gif)

Ahora empieza otro paisaje y corta el proceso con Ctrl+C. Vuelve a ejecutar `python forge.py demo` desde la misma carpeta. El proceso retoma los trabajos interrumpidos. Los que cancelaste a mano esperan tu orden.

## Qué puedes hacer

| Si quieres… | Abre |
|---|---|
| Probar un prompt, elegir una versión y preparar la entrega | [Crear y Taller](Docs/USER_GUIDE.md) |
| Revisar los intentos de una etapa y recuperar lo ya guardado | [Flujos de trabajo](Docs/PIPELINES.md) |
| Cambiar el motor que ejecuta una etapa | [Proveedores](Docs/PROVIDERS.md) |
| Consultar la huella SHA-256 y el origen de un archivo o [exportar la galería](Docs/STATIC_GALLERY.md) | [Registro de imágenes](backend/app/persistence/artifacts.py) |
| Fijar un límite de créditos para el paisaje, cancelar y reanudar | [Cola de la demo](backend/app/application/landscape_queue.py) |
| Revisar permisos, límites de petición y accesos | [Centro de Seguridad](Docs/SECURITY.md) |
| Consultar eventos y el estado de los servicios | [Vigía del sistema](Docs/OBSERVABILITY.md) |
| Crear una copia y ensayar la restauración | [Guía de recuperación](Docs/BACKUP_RESTORE_RUNBOOK.md) |

<details>
<summary>Recorre el panel en escritorio y móvil</summary>

| Área | Escritorio | Móvil |
|---|---|---|
| Crear | [1440 px](assets/create-1440.png) | [390 px](assets/create-390.png) |
| Taller | [1440 px](assets/atelier-1440.png) | [390 px](assets/atelier-390.png) |
| Biblioteca | [1440 px](assets/library-1440.png) | [390 px](assets/library-390.png) |
| Ajustes | [1440 px](assets/settings-1440.png) | [390 px](assets/settings-390.png) |
| Demo CPU | [1440 px](assets/demo-1440.png) | [390 px](assets/demo-390.png) |

</details>

## Qué queda guardado

<picture>
  <source media="(prefers-color-scheme: light)" srcset="assets/flow-dia.svg">
  <img src="assets/flow-noche.svg" alt="El panel React envía peticiones a FastAPI, que guarda el estado en SQLite">
</picture>

El motor registra en SQLite los intentos, los puntos de guardado y las referencias a los archivos de cada etapa. En la demo, un solo proceso guarda cada franja junto con su coste en `data/landscapes.sqlite3`. Si lo cortas puedes perder la franja en curso.

## Límites

La interfaz está en español. La demo dibuja paisajes por cálculo en CPU. Cada PNG de 960 × 640 consume 20 créditos ficticios. Con menos, el trabajo se rechaza. Empieza con almacenamiento vacío y deja los puertos 5173 y 8000 accesibles solo desde tu equipo. Los resultados ocupan espacio en disco. Para generar con IA, configura aparte [ComfyUI](Docs/WORKSPACE.md) u [otro proveedor](Docs/PROVIDERS.md).

## Calidad

Detén la demo. La primera orden prueba el servidor y el panel y compila React. La prueba de reinicio corta su propio proceso, recupera el trabajo y compara el resultado píxel a píxel con [la referencia](examples/twilight.png). La última orden comprueba el tamaño de los archivos compilados.

```sh
python forge.py test
uv run --directory backend --no-sync ruff check app tests scripts
uv run --directory backend --no-sync mypy --python-version 3.12 app scripts
uv run --directory backend --no-sync python -m pytest -q -s tests/test_landscape_restart.py
npm --prefix frontend run release:budget
```

[Documentación](Docs/README.md) · [Seguridad](SECURITY.md) · [Cómo contribuir](CONTRIBUTING.md) · [MIT](LICENSE)
