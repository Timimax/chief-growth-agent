"""Shared fixtures. Tests never read the real .env, ledger or network."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from cga.config import Settings, load_settings

REPO = Path(__file__).resolve().parents[1]


class Clock:
    """A clock tests can move."""

    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    # Midday UTC is 13:00 in Lagos, safely inside one local calendar day.
    return Clock(datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A throwaway copy of the parts of the repo that pipelines read."""
    shutil.copytree(REPO / "brands", tmp_path / "brands")
    shutil.copytree(REPO / "config", tmp_path / "config")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    return tmp_path


def make_settings(root: Path, **env: str) -> Settings:
    return load_settings(root=root, env=env)


@pytest.fixture
def settings(project: Path) -> Settings:
    return make_settings(project)
