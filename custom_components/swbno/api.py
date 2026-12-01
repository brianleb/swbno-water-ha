"""Client for the SWBNO VertexOne (VXengage) customer portal.

This module only depends on aiohttp so it can be used outside Home Assistant.
"""

from __future__ import annotations

import asyncio
from datetime import date
import html
import json
import logging
import re
import time
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiohttp

_LOGGER = logging.getLogger(__name__)

PORTAL_HOST = "myaccount.swbno.org"
BASE_URL = f"https://{PORTAL_HOST}"
LOGIN_PATH = "/Login"
USAGE_PATH = "/UnderstandUsage"
BROKER_PATH = "/api/WebApi/RequestBroker"
EXCEPTIONS_PATH = "/api/WebApi/CreateExceptionPermissions"

# The portal signs idle sessions out, so sign in again after this many seconds.
SESSION_IDLE_SECONDS = 600
# The portal locks sign-in for 15 minutes; wait longer before trying again.
SIGN_IN_PAUSE_SECONDS = 20 * 60
MAX_REDIRECTS = 5
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=90, connect=15)
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

_INPUT_RE = re.compile(r"<input\b[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

# Module-level so the pause survives the new client created on each setup retry.
_sign_in_paused_until: dict[str, float] = {}


class SwbnoError(Exception):
    """Base error for the SWBNO client."""


class CannotConnect(SwbnoError):
    """The portal could not be reached or returned an HTTP error."""


class InvalidAuth(SwbnoError):
    """The username or password was rejected."""


class AccountLocked(SwbnoError):
    """Sign-in is temporarily blocked after failed attempts."""


class ActionRequired(SwbnoError):
    """The portal requires the user to act on the website before signing in."""


class UnsafeRedirect(CannotConnect):
    """The portal redirected to a location outside its HTTPS host."""


class ApiError(SwbnoError):
    """The portal returned an unexpected or unsuccessful response."""


class UsageUnavailable(ApiError):
    """Hourly usage could not be retrieved for the account."""


def hidden_input_value(page: str, element_id: str) -> str | None:
    """Return the value of the <input> with the given id."""
    for tag in _INPUT_RE.findall(page):
        attributes = {
            match.group(1).lower(): (
                match.group(2) if match.group(2) is not None else match.group(3)
            )
            for match in _ATTR_RE.finditer(tag)
        }
        if attributes.get("id") == element_id:
            return html.unescape(attributes.get("value", ""))
    return None


def format_portal_date(value: date | None) -> str:
    """Format a date as the portal's MM/DD/YYYY, or blank for its default range."""
    if value is None:
        return ""
    return f"{value.month:02d}/{value.day:02d}/{value.year:04d}"


def _error_code(result: dict[str, Any]) -> int | None:
    try:
        return int(result.get("ErrorCode"))
    except (TypeError, ValueError):
        return None


def check_login_result(response: dict[str, Any]) -> dict[str, Any]:
    """Raise the matching error for an unsuccessful VXengage_Login response."""
    if response.get("Validated") is False:
        raise ApiError("The portal rejected the sign-in request")
    result = response.get("VXengage_Login")
    if not isinstance(result, dict):
        raise ApiError("The sign-in response did not include a result")
    if result.get("Success"):
        return result

    code = _error_code(result)
    # Order follows the portal's own sign-in page handling.
    if result.get("IPAddressBlocked"):
        raise AccountLocked("The portal blocked sign-in from this IP address")
    if result.get("EmailVerificationRequired"):
        raise ActionRequired("The portal requires email verification")
    if result.get("ProfileDisabled"):
        raise ActionRequired("The portal profile is disabled")
    if code == 1:
        raise ApiError("The portal reported a sign-in error")
    if result.get("Restricted") or code == 105:
        raise AccountLocked("Too many failed sign-ins; the portal locks for 15 minutes")
    if code == 10:
        raise ActionRequired("The portal password has expired")
    if code in (38, 39):
        raise ActionRequired(
            f"The portal requires an interactive sign-in step (error code {code})"
        )
    if code == 9:
        raise ActionRequired("The portal found no qualifying accounts (error code 9)")
    if code is not None and code > 0:
        raise ActionRequired(
            f"The portal requires action before sign-in (error code {code})"
        )
    raise InvalidAuth("The username or password was rejected")


def _session_expired(response: dict[str, Any]) -> bool:
    return bool(response.get("SessionExpired")) or response.get("Authorized") is False


def _portal_redirect_target(current_url: str, location: str) -> str:
    """Resolve an HTTP redirect, refusing anything outside the portal's HTTPS host."""
    target = urljoin(current_url, location)
    parts = urlsplit(target)
    if not location or parts.scheme != "https" or parts.hostname != PORTAL_HOST:
        raise UnsafeRedirect("The portal redirected outside its HTTPS site")
    return target


class SwbnoClient:
    """Sign in to the portal and fetch hourly usage."""

    def __init__(
        self, session: aiohttp.ClientSession, username: str, password: str
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._token: str | None = None
        self._site_prefix = ""
        self._last_activity: float | None = None
        self._lock = asyncio.Lock()

    async def async_login(self) -> None:
        """Sign in, raising an error if the credentials are rejected."""
        async with self._lock:
            await self._login()

    async def async_get_hourly_graph(
        self,
        account_number: str,
        start: date | None = None,
        end: date | None = None,
    ) -> dict[str, Any]:
        """Return the raw VXengage_GetHourlyGraph result.

        Blank dates return the portal's default range (about two years).
        Readings are returned from 00:00 on ``start`` through 00:00 on ``end``.
        """
        request = {
            "Actions": "VXengage_GetHourlyGraph",
            "AccountNumber": account_number,
            "Template": "RealTimeChart",
            "StartDate": format_portal_date(start),
            "EndDate": format_portal_date(end),
            "GroupData": True,
        }
        async with self._lock:
            response = await self._authorized_request(
                request, "UnderstandUsage", USAGE_PATH
            )
        graph = response.get("VXengage_GetHourlyGraph")
        if not isinstance(graph, dict):
            raise ApiError("The usage response did not include hourly data")
        if graph.get("Success") is False:
            raise UsageUnavailable(
                f"Hourly usage request failed (error code {graph.get('ErrorCode')})"
            )
        return graph

    def _session_idle(self) -> bool:
        return (
            self._last_activity is None
            or time.monotonic() - self._last_activity > SESSION_IDLE_SECONDS
        )

    async def _authorized_request(
        self, request: dict[str, Any], view_name: str, referer_path: str
    ) -> dict[str, Any]:
        if self._token is None or self._session_idle():
            await self._login()
        response = await self._broker(request, view_name, referer_path)
        if _session_expired(response):
            _LOGGER.debug("Portal session expired; signing in again")
            await self._login()
            response = await self._broker(request, view_name, referer_path)
            if _session_expired(response):
                raise ApiError("The portal rejected the session after signing in")
        if response.get("Validated") is False:
            raise ApiError("The portal rejected the request")
        return response

    async def _login(self) -> None:
        self._token = None
        self._last_activity = None
        pause_key = self._username.casefold()
        if time.monotonic() < _sign_in_paused_until.get(pause_key, 0.0):
            raise AccountLocked(
                "Sign-in is paused for 20 minutes after the portal locked it"
            )
        page = await self._request_text("GET", LOGIN_PATH)
        token = hidden_input_value(page, "Token")
        if not token:
            raise ApiError("The sign-in page did not include a request token")
        self._token = token
        self._site_prefix = hidden_input_value(page, "SitePrefix") or ""

        try:
            await self._request_text(
                "POST",
                EXCEPTIONS_PATH,
                form={"token": token, "sitePrefix": self._site_prefix},
                referer_path=LOGIN_PATH,
                ajax=True,
            )
        except CannotConnect as err:
            if not isinstance(err.__cause__, aiohttp.ClientResponseError):
                raise
            _LOGGER.debug("Exception-permission request failed: %s", err.__cause__.status)

        response = await self._broker(
            {
                "Actions": "VXengage_Login",
                "UserName": self._username,
                "Password": self._password,
                "ViewName": "Login",
                "Language": "",
                "ExistingMFAToken": None,
                "RedirectUrl": "",
                "AdditionalParameters": {"TargetElementId": "Login_Password"},
            },
            "Login",
            LOGIN_PATH,
        )
        try:
            result = check_login_result(response)
        except SwbnoError as err:
            self._token = None
            self._last_activity = None
            if isinstance(err, AccountLocked):
                _sign_in_paused_until[pause_key] = (
                    time.monotonic() + SIGN_IN_PAUSE_SECONDS
                )
            raise
        _sign_in_paused_until.pop(pause_key, None)
        redirect = result.get("RedirectUrl")
        if isinstance(redirect, str) and redirect:
            await self._follow_login_redirect(redirect)
        self._last_activity = time.monotonic()

    async def _follow_login_redirect(self, redirect: str) -> None:
        url = urljoin(BASE_URL + "/", redirect)
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname != PORTAL_HOST:
            _LOGGER.debug("Ignoring sign-in redirect outside the portal")
            return
        try:
            page = await self._request_text(
                "POST", url, form={"token": self._token or ""}, referer_path=LOGIN_PATH
            )
        except UnsafeRedirect:
            _LOGGER.debug("Ignoring sign-in page redirect outside the portal")
            return
        except CannotConnect as err:
            if not isinstance(err.__cause__, aiohttp.ClientResponseError):
                raise
            _LOGGER.debug("Sign-in redirect returned HTTP %s", err.__cause__.status)
            return
        token = hidden_input_value(page, "Token")
        if token:
            self._token = token

    async def _broker(
        self, request: dict[str, Any], view_name: str, referer_path: str
    ) -> dict[str, Any]:
        payload = dict(request)
        payload["Token"] = self._token or ""
        payload["ViewName"] = view_name
        payload["SitePrefix"] = self._site_prefix
        body = json.dumps({"Request": json.dumps(payload)})
        headers = {
            **self._headers(referer_path, ajax=True),
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Content-Type": "application/json;charset=utf-8",
        }
        try:
            text = await self._fetch(
                "POST", BASE_URL + BROKER_PATH, data=body, headers=headers
            )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CannotConnect(f"Portal request failed: {type(err).__name__}") from err
        try:
            data = json.loads(text)
        except ValueError as err:
            raise ApiError("The portal returned a non-JSON response") from err
        if not isinstance(data, dict):
            raise ApiError("The portal returned an unexpected response")
        token = data.get("Token")
        if isinstance(token, str) and token:
            self._token = token
        self._last_activity = time.monotonic()
        return data

    async def _request_text(
        self,
        method: str,
        path_or_url: str,
        *,
        form: dict[str, str] | None = None,
        referer_path: str | None = None,
        ajax: bool = False,
    ) -> str:
        url = path_or_url if path_or_url.startswith("https://") else BASE_URL + path_or_url
        try:
            return await self._fetch(
                method, url, data=form, headers=self._headers(referer_path, ajax=ajax)
            )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CannotConnect(f"Portal request failed: {type(err).__name__}") from err

    async def _fetch(
        self, method: str, url: str, *, data: Any, headers: dict[str, str]
    ) -> str:
        """Send a request, following redirects only within the portal's HTTPS host.

        aiohttp's own redirect handling would re-send a POST body, including the
        password, to any 307/308 target.
        """
        for _ in range(MAX_REDIRECTS + 1):
            async with self._session.request(
                method,
                url,
                data=data,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            ) as resp:
                if resp.status not in _REDIRECT_STATUSES:
                    resp.raise_for_status()
                    return await resp.text()
                status = resp.status
                location = resp.headers.get("Location", "")
            url = _portal_redirect_target(url, location)
            if status not in (307, 308):
                method, data = "GET", None
        raise CannotConnect("The portal redirected too many times")

    @staticmethod
    def _headers(referer_path: str | None, *, ajax: bool) -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
        }
        if ajax:
            headers["X-Requested-With"] = "XMLHttpRequest"
        else:
            headers["Accept"] = (
                "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
            )
        if referer_path is not None:
            headers["Origin"] = BASE_URL
            headers["Referer"] = BASE_URL + referer_path
        return headers
