"""Tests for the SWBNO config flow."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.swbno.api import InvalidAuth
from custom_components.swbno.const import CONF_ACCOUNT_NUMBER, DOMAIN, account_key

from .conftest import ACCOUNT, make_graph

USER_INPUT = {
    "username": " user ",
    "password": "secret",
    CONF_ACCOUNT_NUMBER: f" {ACCOUNT} ",
}


@pytest.fixture
def flow_client():
    with (
        patch("custom_components.swbno.config_flow.SwbnoClient") as client_class,
        patch("custom_components.swbno.async_setup_entry", return_value=True),
    ):
        client_class.return_value.async_get_hourly_graph = AsyncMock(
            return_value=make_graph([], "")
        )
        yield client_class


async def test_user_flow_creates_entry(
    hass: HomeAssistant, flow_client
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], USER_INPUT
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "SWBNO water (…-200)"
    assert result["data"] == {
        "username": "user",
        "password": "secret",
        CONF_ACCOUNT_NUMBER: ACCOUNT,
    }
    assert result["result"].unique_id == account_key(ACCOUNT)
    assert flow_client.call_args.args[1:] == ("user", "secret")


@pytest.mark.parametrize(
    ("side_effect", "account", "errors"),
    [
        (InvalidAuth("rejected"), ACCOUNT, {"base": "invalid_auth"}),
        (None, "100 200", {CONF_ACCOUNT_NUMBER: "invalid_account_format"}),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant, flow_client, side_effect, account, errors
) -> None:
    flow_client.return_value.async_get_hourly_graph.side_effect = side_effect
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_ACCOUNT_NUMBER: account}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == errors


async def test_reauth_updates_password(
    hass: HomeAssistant, flow_client, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)

    result = await config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-secret"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data["password"] == "new-secret"
