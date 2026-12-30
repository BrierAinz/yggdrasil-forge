# Optional ComfyUI workspace

The CPU example needs none of these settings. The PowerShell scripts resolve the variables in [the configuration](../config/comfy-workspaces/forja.json). Use absolute paths to your own installation, prepared workspace, shared models and licensed catalog.

```powershell
$env:FORJA_COMFYUI_ROOT = Join-Path $HOME 'ComfyUI'
$env:FORJA_WORKSPACE_ROOT = Join-Path $HOME 'forge-workspace'
$env:FORJA_SHARED_MODELS_ROOT = Join-Path $HOME 'models'
$env:FORJA_STYLE_CATALOG = Join-Path $HOME 'catalog.json'
$env:FORJA_COMFYUI_MODELS_DIR = $env:FORJA_SHARED_MODELS_ROOT
```

The scripts validate the workspace and its manifest. No catalog or model is included. See [the engine guide](COMFYUI_RUNBOOK.md).
