"""Each adapter yields one resumable horizontal strip per credit."""

from pathlib import Path
from typing import Any
from io import BytesIO
from app.domain.providers import (
    OperationCapability,
    ProviderArtifact,
    ProviderCapabilities,
    ProviderCategory,
    ProviderHealth,
    ProviderRequestError,
    ProviderResult,
)
from app.persistence.atomic import atomic_write_bytes
from math import pi, sin
from random import Random
from typing import Protocol

from PIL import Image, ImageDraw

WIDTH, HEIGHT, STEPS = 960, 640, 20
ROWS = HEIGHT // STEPS


class Engine(Protocol):
    def strip(self, seed: int, step: int) -> Image.Image: ...


class Landscape:
    def __init__(
        self, sky: tuple[tuple[int, int, int], tuple[int, int, int]], sun: str, hills: list[str]
    ) -> None:
        self.sky, self.sun, self.hills = sky, sun, hills

    def strip(self, seed: int, step: int) -> Image.Image:
        rng = Random(seed)
        top = step * ROWS
        canvas = Image.new("RGB", (WIDTH, ROWS))
        pen = ImageDraw.Draw(canvas)
        for i in range(ROWS):
            k = min(1, (top + i) / 430)
            sky_color = tuple(round(a + (b - a) * k) for a, b in zip(*self.sky))
            pen.line((0, i, WIDTH, i), sky_color)
        for _ in range(280):
            x, y = rng.randrange(WIDTH), rng.randrange(320) - top
            pen.point((x, y), "#ffefc4")
        x, y = rng.randint(200, 760), rng.randint(140, 260) - top
        pen.ellipse((x - 84, y - 84, x + 84, y + 84), self.sun)
        for layer, color in enumerate(self.hills):
            phase = rng.random() * 2 * pi
            ridge = [
                (
                    i,
                    int(
                        307
                        + layer * 81
                        + 61 * sin(i / 150 + phase)
                        + 19 * sin(i / 42 + phase)
                        + 7 * sin(i / 12)
                        + rng.uniform(-4, 4)
                    )
                    - top,
                )
                for i in range(0, WIDTH + 1, 4)
            ]
            pen.polygon([*ridge, (WIDTH, HEIGHT), (0, HEIGHT)], color)
            if layer >= 2:
                for x, y in ridge:
                    h = rng.randint(6, 19) * (layer - 1)
                    pen.polygon([(x - 6, y + 8), (x, y - h), (x + 6, y + 8)], color)
        return canvas


ENGINES: dict[str, Engine] = {
    "twilight": Landscape(
        ((8, 18, 50), (244, 139, 105)),
        "#ffe2a1",
        ["#ae6466", "#683959", "#302543", "#11142c"],
    ),
    "glacier": Landscape(
        ((7, 38, 65), (142, 234, 212)),
        "#f4ffdf",
        ["#54999f", "#246480", "#183860", "#091934"],
    ),
}


class LandscapeProvider:
    capabilities = ProviderCapabilities(
        name="landscape",
        display_name="CPU landscape",
        adapter_version="1",
        categories=(ProviderCategory.IMAGE_PROVIDER,),
        operations=(OperationCapability("strip", True, "Draw a deterministic landscape strip."),),
        output_formats=("image/png",),
        supports_seed=True,
        cost_known=True,
        limits={"credits_per_strip": 1, "strips": STEPS},
    )

    async def health(self, *, probe: bool = False) -> ProviderHealth:
        return ProviderHealth("ready", True, True, version="1")

    async def execute(
        self, operation: str, payload: dict[str, Any], workspace: Path
    ) -> ProviderResult:
        self.capabilities.operation(operation)
        engine, seed, index = payload.get("engine"), payload.get("seed"), payload.get("index")
        if (
            not isinstance(engine, str)
            or engine not in ENGINES
            or type(seed) is not int
            or type(index) is not int
            or not 0 <= index < STEPS
        ):
            raise ProviderRequestError("Invalid landscape request")
        data = BytesIO()
        ENGINES[engine].strip(seed, index).save(data, "PNG")
        target = workspace / f"{index}.png"
        atomic_write_bytes(target, data.getvalue())
        return ProviderResult(outputs={"index": index}, artifacts=(ProviderArtifact(target),))
