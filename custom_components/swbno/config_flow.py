"""Config flow for SWBNO water usage."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util

from .api import (
    AccountLocked,
    ActionRequired,
    ApiError,
    CannotConnect,
    InvalidAuth,
    SwbnoClient,
    UsageUnavailable,
)
from .const import ACCOUNT_NUMBER_RE, CONF_ACCOUNT_NUMBER, DOMAIN, account_key
from .usage import PORTAL_TZ, UsageParseError, parse_hourly_graph

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR,
        vol.Required(CONF_ACCOUNT_NUMBER): str,
    }
)
STEP_REAUTH_SCHEMA = vol.Schema({vol.Required(CONF_PASSWORD): PASSWORD_SELECTOR})


async def async_validate_input(
    hass: HomeAssistant, username: str, password: str, account_number: str
) -> str | None:
    """Sign in and read recent usage; return an error key on failure."""
    session = async_create_clientsession(hass, auto_cleanup=False)
    try:
        client = SwbnoClient(session, username, password)
        today = dt_util.utcnow().astimezone(PORTAL_TZ).date()
        graph = await client.async_get_hourly_graph(
            account_number, today - timedelta(days=2), today
        )
        parse_hourly_graph(graph, dt_util.utcnow())
    except InvalidAuth:
        return "invalid_auth"
    except ActionRequired:
        return "action_required"
    except AccountLocked:
        return "account_locked"
    except UsageUnavailable:
        return "invalid_account"
    except CannotConnect:
        return "cannot_connect"
    except (ApiError, UsageParseError):
        _LOGGER.debug("Unexpected response while validating SWBNO account", exc_info=True)
        return "unknown_response"
    except Exception:
        _LOGGER.exception("Unexpected error while validating SWBNO account")
        return "unknown"
    finally:
        session.detach()
    return None


class SwbnoConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for SWBNO water usage."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for portal credentials and the account number."""
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_USERNAME].strip()
            account_number = user_input[CONF_ACCOUNT_NUMBER].strip()
            if not ACCOUNT_NUMBER_RE.fullmatch(account_number):
                errors[CONF_ACCOUNT_NUMBER] = "invalid_account_format"
            else:
                await self.async_set_unique_id(account_key(account_number))
                self._abort_if_unique_id_configured()
                error = await async_validate_input(
                    self.hass, username, user_input[CONF_PASSWORD], account_number
                )
                if error is None:
                    return self.async_create_entry(
                        title=f"SWBNO water (…{account_number[-4:]})",
                        data={
                            CONF_USERNAME: username,
                            CONF_PASSWORD: user_input[CONF_PASSWORD],
                            CONF_ACCOUNT_NUMBER: account_number,
                        },
                    )
                errors["base"] = error

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_SCHEMA,
                {k: v for k, v in (user_input or {}).items() if k != CONF_PASSWORD},
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication after the portal rejects the stored password."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a new password."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            error = await async_validate_input(
                self.hass,
                entry.data[CONF_USERNAME],
                user_input[CONF_PASSWORD],
                entry.data[CONF_ACCOUNT_NUMBER],
            )
            if error is None:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
            errors["base"] = error

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_REAUTH_SCHEMA,
            errors=errors,
            description_placeholders={"username": entry.data[CONF_USERNAME]},
        )
