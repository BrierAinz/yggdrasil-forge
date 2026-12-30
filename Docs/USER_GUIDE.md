# Guía de usuario · Forja 1.0

## Inicio

```powershell
.\scripts\forja.ps1 install -Profile creator
.\scripts\forja.ps1 doctor -Profile creator
.\scripts\forja.ps1 start -Profile creator
```

Abre `http://127.0.0.1:5173`. `creator` inicia API y frontend; ComfyUI sigue
siendo una herramienta local independiente y puede arrancarse después.

## Las cinco áreas

1. **Crear** concentra prompt, modelos, estilos, personajes, Canvas y
   resultados. `Ctrl+Enter` genera cuando el formulario está listo.
2. **Taller** registra proyectos, diseños, versiones, compuertas, ejecuciones y
   entregables. Una orden cancelada antes de enviarse no modifica datos.
3. **Biblioteca** agrupa galería, historial, modelos y workflows. `/` enfoca
   la búsqueda de galería.
4. **Operaciones** muestra la cola y Vigía. Si ComfyUI está apagado, la cola
   lo indica y reintenta sin bloquear el resto de la aplicación.
5. **Ajustes** contiene postura local/LAN, rutas y herramientas.

Las teclas `1`–`5` cambian de área, `Ctrl+K` abre comandos, `?` muestra todos
los atajos y `Esc` cierra diálogos o visores.

## Regla de aprobación

Forja distingue un maestro digital validado de una autorización comercial.
Dirección, arte, técnica, derechos, proveedor y muestra física son decisiones
separadas. La aplicación nunca las deduce de un archivo o de una ejecución.

## Apagado y ayuda

```powershell
.\scripts\forja.ps1 status -Profile creator
.\scripts\forja.ps1 stop
```

Ante un fallo, abre Operaciones, actualiza Vigía y descarga el bundle de
soporte. No contiene prompts, imágenes, tokens ni rutas absolutas. Operación
avanzada: [DEPLOYMENT.md](DEPLOYMENT.md). Taller: [ATELIER_UI.md](ATELIER_UI.md).
