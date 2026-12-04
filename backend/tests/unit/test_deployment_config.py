"""Compose and Makefile: the worker is part of the default stack (build-plan phase 1).

Reads the checked-in files only; never runs Docker and never reads an `.env` file.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((REPO / "docker-compose.yml").read_text())
    return data


def make_recipe(target: str) -> list[str]:
    """The recipe lines of `target` in the root Makefile."""
    lines = (REPO / "Makefile").read_text().splitlines()
    start = next(i for i, line in enumerate(lines) if re.match(rf"{re.escape(target)}:", line))
    recipe = []
    for line in lines[start + 1 :]:
        if not line.startswith("\t"):
            break
        recipe.append(line.strip())
    return recipe


def test_worker_runs_in_the_default_compose_up(compose: dict[str, Any]) -> None:
    services = compose["services"]
    assert "worker" in services
    assert "profiles" not in services["worker"]
    assert all("profiles" not in s for s in services.values())


def test_worker_and_api_get_the_migrations_dir_from_the_shared_app_block(
    compose: dict[str, Any],
) -> None:
    for name in ("api", "worker"):
        env = compose["services"][name]["environment"]
        assert env["PROCUREMENT_MIGRATIONS_DIR"] == "/app/db/migrations"


def test_worker_image_runs_the_worker_entry_point() -> None:
    dockerfile = (REPO / "backend" / "Dockerfile").read_text()
    assert "COPY db/migrations ./db/migrations" in dockerfile
    assert 'CMD ["python", "-m", "procurement_app.bootstrap.worker"]' in dockerfile


@pytest.mark.parametrize("target", ["up", "up-all"])
def test_make_up_targets_use_no_profile_flag(target: str) -> None:
    recipe = make_recipe(target)
    assert recipe and not any("--profile" in line for line in recipe)
