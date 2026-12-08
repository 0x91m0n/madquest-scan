"""Reconstruction presets shared by the Windows window and its worker."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    label: str
    splat_steps: int
    splat_resolution: int
    splat_limit: int
    splat_interval: int
    mesh_size: int
    mesh_sources: int
    mesh_iterations: int
    mesh_window_step: int
    mesh_geometric: bool
    alignment_pair_limit: int | None = None
    alignment_max_features: int = 8192


PROFILES = {
    "preview": Profile("Быстрый просмотр", 3_000, 960, 450_000, 1_000, 768, 8, 2, 2, False,
                       alignment_pair_limit=180, alignment_max_features=4096),
    "balanced": Profile("Баланс", 10_000, 1200, 900_000, 2_000, 1024, 12, 3, 1, True),
    "quality": Profile("Детальный", 30_000, 1728, 1_500_000, 5_000, 1728, 20, 5, 1, True),
}
