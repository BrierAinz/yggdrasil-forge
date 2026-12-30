# Instalación, actualización y despliegue R9

R9 concentra la operación soportada en `scripts/forja.ps1`. Los scripts
internos siguen separados para poder probarlos, pero el usuario no necesita
invocarlos directamente.

## Perfiles

| Perfil | Instalación y arranque nativos | Despliegue Docker |
|---|---|---|
| `minimal` | API y mantenimiento. | `api`. |
| `creator` | API + frontend; ComfyUI puede ser externo. | `api` + `frontend`. |
| `full` | ComfyUI administrado + API + frontend. | `api` + `frontend`, conectados al ComfyUI nativo del host. |

Los perfiles viven en `config/forja-profiles.json`; `creator` es el valor
predeterminado. `full` exige una instalación local de ComfyUI. Krita y ffmpeg
se diagnostican como capacidades opcionales: su ausencia degrada sólo los
operadores que los usan.

## Instalación limpia

Desde la raíz del repositorio:

```powershell
.\scripts\forja.ps1 install -Profile creator
.\scripts\forja.ps1 doctor -Profile creator
.\scripts\forja.ps1 start -Profile creator
```

El backend usa `uv sync --frozen` contra `backend/uv.lock`. Si `uv` no existe,
el instalador permite pip como recuperación y avisa que esa ruta no reproduce
el lock exacto. El frontend exige `package-lock.json`, ejecuta `npm ci` y genera
el build de producción; ya no cae silenciosamente a `npm install`.

Opciones útiles:

```powershell
.\scripts\forja.ps1 install -Profile minimal -NoShortcut
.\scripts\forja.ps1 install -Profile full -ComfyUIDir .\ComfyUI
.\scripts\forja.ps1 install -Profile creator -Dev
.\scripts\forja.ps1 install -Profile creator -DryRun
```

`-Dev` añade los extras de pruebas, Ruff y mypy. `-Force` recrea únicamente
`backend/.venv` después de verificar que la ruta física sigue dentro del
backend resuelto.

## Descubrimiento de runtime

No existe una ruta de máquina obligatoria. ComfyUI se busca, en orden, desde:

1. `-ComfyUIDir`;
2. `FORJA_COMFYUI_DIR`;
3. `data/config/runtime.json`;
4. ubicaciones relativas habituales junto a la raíz física.

El launcher resuelve junctions y enlaces antes de iniciar Python, Node o
ComfyUI. Mover la carpeta completa no invalida el editable ni las rutas de
Vite; basta con volver a ejecutar `install` y `doctor` desde la nueva ubicación.

`FORJA_RUNTIME_DIR` permite aislar manifiestos de procesos y update durante
pruebas. `FORJA_DB_PATH`, `FORJA_ARTIFACTS_DIR` y `FORJA_WORKSPACES_DIR`
continúan reubicando los datos.

## Supervisor y ownership

```powershell
.\scripts\forja.ps1 start -Profile creator
.\scripts\forja.ps1 status -Json
.\scripts\forja.ps1 restart -Profile creator
.\scripts\forja.ps1 stop
```

El supervisor registra PID inicial, PID dueño del puerto, token de comando y
hora de arranque en `data/runtime/processes.json`. `stop` sólo termina un PID si
el puerto y la firma coinciden con el manifiesto. Un proceso externo en 8000,
5173 o 8188 se muestra como `externo` y nunca se reclama por conveniencia.

Si un servicio no abre su puerto dentro del límite, el launcher revierte sólo
los procesos que inició en esa misma operación. Logs separados quedan bajo
`logs/`.

## Persistencia desde el supervisor

```powershell
.\scripts\forja.ps1 migrate
.\scripts\forja.ps1 backup
.\scripts\forja.ps1 restore -BackupPath .\data\backups\manual\forja.sqlite3
```

Los comandos reutilizan la implementación R2; no mantienen una segunda lógica
de backup. `restore` y `migrate` se niegan a trabajar mientras la API escuche en
8000. Restore valida el SQLite de entrada y conserva un safety backup del estado
reemplazado.

## Update y rollback

Primero inspecciona el plan sin mutar:

```powershell
.\scripts\forja.ps1 update -Ref origin/main -DryRun -Json
```

Un update real exige:

- worktree completamente limpio;
- rama activa, nunca HEAD detached;
- API y frontend detenidos;
- destino resoluble y descendiente fast-forward del commit actual;
- backup SQLite previo cuando existe una base.

Después avanza la rama, sincroniza lockfiles, migra y ejecuta doctor. El
manifiesto queda en `data/runtime/update-state.json`. Si una compuerta falla,
el mismo proceso devuelve el código al commit anterior, reinstala sus
dependencias y restaura la base.

Para deshacer deliberadamente el último update aplicado:

```powershell
.\scripts\forja.ps1 rollback -DryRun -Json
.\scripts\forja.ps1 rollback
```

Rollback se niega si HEAD cambió después del update; nunca borra trabajo
posterior ni intenta resolver divergencias con force-push.

## Builds y Docker

```powershell
.\scripts\forja.ps1 build -Profile creator
.\scripts\forja.ps1 deploy -Profile creator
.\scripts\forja.ps1 deploy -Profile full
```

`build` produce el wheel backend desde el lock y, en perfiles con interfaz,
reinstala con `npm ci` antes de Vite. Compose monta `data` como escritura,
define healthchecks y ofrece perfiles homónimos.

La imagen histórica de ComfyUI no está fijada ni verificada. R9 la conserva
únicamente bajo `gpu-experimental`; no forma parte de `minimal`, `creator` ni
`full`. El despliegue Docker `full` exige ComfyUI nativo ya escuchando en 8188
y lo consume mediante `host.docker.internal`. Es una limitación explícita, no
una promesa de GPU reproducible que todavía no existe.

## Compuerta de aceptación

```powershell
.\scripts\tests\Test-ForjaR9.ps1
```

La prueba no requiere Pester. Valida parser, perfiles, dry-runs, lockfiles,
Compose, migrate→backup→restore aislado, planes de update/rollback y un ciclo
real creator de start→health/status→stop. Todo dato de aceptación se crea bajo
un directorio temporal único.
