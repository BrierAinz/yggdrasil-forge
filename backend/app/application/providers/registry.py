"""Provider discovery and capability registry."""

from __future__ import annotations

from app.domain.providers import ProviderAdapter, ProviderNotFoundError


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, ProviderAdapter] = {}

    def register(self, provider: ProviderAdapter) -> None:
        name = provider.capabilities.name
        if name in self._providers:
            raise ValueError(f'provider already registered: {name}')
        self._providers[name] = provider

    def get(self, name: str) -> ProviderAdapter:
        try:
            return self._providers[name]
        except KeyError as exc:
            raise ProviderNotFoundError(f'provider not found: {name}') from exc

    def all(self) -> tuple[ProviderAdapter, ...]:
        return tuple(self._providers[name] for name in sorted(self._providers))
