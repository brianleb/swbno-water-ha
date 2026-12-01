"""Fixtures for Home Assistant integration tests."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import pytest_socket

from custom_components.swbno.const import CONF_ACCOUNT_NUMBER, DOMAIN, account_key

ACCOUNT = "100-200"

if sys.platform == "win32":
    # Test-only Windows shims: event loops need a loopback socket pair, which
    # pytest-socket blocks, and aiodns requires a selector loop. These tests
    # mock the portal client, so no network access is attempted.
    pytest_socket.disable_socket = lambda *args, **kwargs: None
    asyncio.get_event_loop_policy()._loop_factory = asyncio.SelectorEventLoop


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Start the recorder (a manifest dependency) before hass, then allow custom integrations."""
    return


def make_graph(rows: list[tuple[str, int, int]], last_updated: str) -> dict:
    """Build a graph from (local label, normal gallons, leak gallons) rows."""
    return {
        "Success": True,
        "LastUpdated": last_updated,
        "ComplexLabels": [label.split(" ") for label, _, _ in rows],
        "ComplexSlidingGraphDataSets": [
            {"label": "Normal Use", "data": [str(normal) for _, normal, _ in rows]},
            {"label": "Possible Leak", "data": [str(leak) for _, _, leak in rows]},
            {"label": "Data Unavailable", "data": ["0"] * len(rows)},
        ],
    }


@pytest.fixture
def config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=account_key(ACCOUNT),
        title="SWBNO water (…-200)",
        data={"username": "user", "password": "secret", CONF_ACCOUNT_NUMBER: ACCOUNT},
    )


@pytest.fixture
def mock_client() -> Generator[MagicMock]:
    with patch("custom_components.swbno.SwbnoClient", autospec=True) as client_class:
        client = client_class.return_value
        client.async_get_hourly_graph = AsyncMock()
        yield client
