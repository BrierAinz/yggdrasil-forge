# Taller R6

Taller es el centro operativo de Forja Atelier. Reúne proyectos, diseños,
ejecuciones, aprobaciones y artefactos sin ocultar el estado real del pipeline.
Es el área inicial de la interfaz R6; `Crear` conserva el formulario anterior
como camino compatible.

## Forja Studio · camino de dos acciones

**Crear diseños** abre el camino principal para una idea nueva. El usuario
escribe el brief y elige el número de candidatos —cinco por defecto—; proyecto
y colección quedan en un bloque avanzado. Forja genera, aísla, normaliza y
descarta las propuestas que no superan QA. El lote persiste si se abandona la
vista y reaparece en Recientes.

Cada candidato con QA técnica ofrece **Seleccionar para revisión**. Esa acción
fija el arte por SHA-256, crea el diseño inmutable e inicia `apparel-v1@2`
bloqueado. No aprueba dirección, arte, técnica, derechos, ficha de proveedor ni
muestra física. **Importar arte** conserva el formulario detallado para una
fuente externa.

## Camino crítico

1. Abrir **Taller** y elegir **Nueva orden**.
2. Seleccionar o registrar proyecto y colección.
3. Definir el diseño, versión, colorways y métodos de impresión.
4. Adjuntar fuente aprobada, fuente restaurada y guía semántica; el logo de
   colaboración es opcional.
5. Revisar el lienzo técnico y crear el diseño.
6. Iniciar la receta fija `apparel-v1@2`.
7. Cuando una compuerta humana detenga el run, crear el desafío. La vista
   congela gate, decisión, versión, SHA-256, comentario y run, y permite copiar
   la solicitud exacta para Local Relay.
8. Solicitar y decidir la orden `privileged` en un run del Relay ligado al
   workspace de Forja. Pegar `relay_run_id` y `relay_approval_id`; sólo entonces
   Atelier verifica, consume el receipt y reanuda el run si corresponde.
9. Revisar timeline, linaje y comparación sincronizada; descargar el artefacto
   desde su digest SHA-256.

El formulario propone 5316 × 5906 px a 300 PPI y calcula el tamaño físico. Es
una plantilla de producción, no una ficha del proveedor: medidas, perfil de
color, tintas, underbase y muestra física deben confirmarse externamente.

## Carga y persistencia

Los uploads aceptan PNG, WebP y JPEG de hasta 128 MiB. El backend valida la
imagen con Pillow, calcula SHA-256 y la guarda de forma inmutable dentro del
workspace Atelier. Los roles permitidos son `approved_source`,
`restored_source`, `semantic_guide` y `collaboration_logo`.

La UI recuerda el área y el último diseño seleccionado. Consulta el backend
cada cuatro segundos mientras Taller está abierto para reflejar avances sin
reemplazar una decisión local en curso.

## Revisión y liberación

Las seis tarjetas de gate reflejan decisiones persistidas; no deducen una
aprobación por apariencia. Actor, versión, SHA-256 y comentario forman parte
del registro append-only. Rechazar o revocar crea una decisión nueva y no borra
el historial.

La comparación usa dos previews registrados, zoom sincronizado de 50 % a
200 % y fondos alfa, claro u oscuro. El linaje muestra stage, digest y descarga
del artefacto asociado al run. La descarga sólo resuelve digests enlazados a
esa ejecución.

`commercial_release_authorized` permanece falso hasta que todos los gates
exigidos por `apparel-v1@2` estén aprobados. La QA digital no sustituye derechos,
especificación del proveedor ni muestra física.

## Seguridad actual

R7 protege todas las mutaciones Atelier: en local exige loopback y en LAN un
token compartido. Ambos son transporte de servicio, no identidad humana.
Uploads conservan validación de formato y tamaño; cada alta, decisión y
reanudación deja un evento en el journal HTTP. El frontend no puede declarar
quién aprobó: las rutas `reviewer_*` exigen un desafío vigente y un receipt exacto,
aprobado y no reutilizado de Local Relay. Consulta [SECURITY.md](SECURITY.md) y
ADR-007.

## Verificación

La ruta crítica tiene pruebas de API y componentes para alta, uploads,
challenge, receipt exacto, rechazo de replay, aprobación, reanudación, descarga
y zoom. La matriz está en
BASELINE_R6.md. La revisión visual interactiva debe repetirse
en cuanto exista un navegador conectado al entorno de pruebas.
