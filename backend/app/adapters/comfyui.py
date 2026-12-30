"""ComfyUI adapter compatibility boundary.

The implementation remains at its historical import path during R1. New code
may depend on this adapter module while older tests and integrations keep
patching ``app.services.comfyui_client``.
"""

from app.services.comfyui_client import (
    ComfyUIClient as ComfyUIClient,
    ComfyUIUnavailable as ComfyUIUnavailable,
    ComfyUIValidationError as ComfyUIValidationError,
)

__all__ = ["ComfyUIClient", "ComfyUIUnavailable", "ComfyUIValidationError"]
