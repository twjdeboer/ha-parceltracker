"""Shared fixtures."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from homeassistant.core import HomeAssistant

pytest_plugins = "pytest_homeassistant_custom_component"

FEED_URL = "https://example.claudeusercontent.com/feed.json"
FIXTURE = Path(__file__).parent / "fixtures" / "feed.json"
NOW = "2026-11-26T12:30:00+00:00"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow custom_components/ to load."""
    return


@pytest.fixture
def feed() -> dict:
    return json.loads(FIXTURE.read_text())


@pytest.fixture
async def amsterdam(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("Europe/Amsterdam")
