"""Tests for the SWBNO portal client."""

from __future__ import annotations

from datetime import date
import json
from typing import Any

import pytest

from custom_components.swbno import api
from custom_components.swbno.api import (
    AccountLocked,
    ActionRequired,
    ApiError,
    InvalidAuth,
    SwbnoClient,
    UnsafeRedirect,
    UsageUnavailable,
    check_login_result,
)

LOGIN_PAGE = (
    '<form><input type="hidden" name="Token" id="Token" value="page&amp;token" />'
    "<input id='SitePrefix' type='hidden' value='' /></form>"
)
GRAPH = {"Success": True, "ComplexLabels": [], "ComplexSlidingGraphDataSets": []}


class FakeResponse:
    def __init__(
        self, body: Any = "", status: int = 200, location: str | None = None
    ) -> None:
        self._body = body
        self.status = status
        self.headers = {} if location is None else {"Location": location}

    async def __aenter__(self) -> FakeResponse:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    def raise_for_status(self) -> None:
        return None

    async def text(self) -> str:
        return self._body if isinstance(self._body, str) else json.dumps(self._body)


class FakeSession:
    """Records requests and answers broker calls from a queue."""

    def __init__(
        self,
        broker_responses: list[dict[str, Any]],
        pages=None,
        redirects: dict[str, tuple[int, str]] | None = None,
    ) -> None:
        self.broker_responses = broker_responses
        self.pages = pages or {}
        self.redirects = redirects or {}
        self.calls: list[tuple[str, str, Any]] = []

    def request(
        self, method, url, *, data=None, headers=None, timeout=None, allow_redirects=True
    ):
        assert allow_redirects is False
        path = url.removeprefix(api.BASE_URL)
        if url in self.redirects:
            self.calls.append((method, url, data))
            status, location = self.redirects[url]
            return FakeResponse(status=status, location=location)
        if method == "POST" and path.startswith(api.BROKER_PATH):
            payload = json.loads(json.loads(data)["Request"])
            self.calls.append(("BROKER", url, payload))
            assert headers["Content-Type"] == "application/json;charset=utf-8"
            return FakeResponse(self.broker_responses.pop(0))
        self.calls.append((method, url, data))
        if path == api.LOGIN_PATH:
            return FakeResponse(LOGIN_PAGE)
        return FakeResponse(self.pages.get(path, ""))

    def broker_payloads(self) -> list[dict[str, Any]]:
        return [call[2] for call in self.calls if call[0] == "BROKER"]


@pytest.fixture(autouse=True)
def _clear_sign_in_pause():
    api._sign_in_paused_until.clear()
    yield
    api._sign_in_paused_until.clear()


def login_ok(token: str = "login-token", redirect: str = "/Home") -> dict[str, Any]:
    return {
        "Validated": True,
        "Token": token,
        "VXengage_Login": {"Success": True, "RedirectUrl": redirect},
    }


def graph_ok(token: str = "graph-token", graph: dict | None = None) -> dict[str, Any]:
    return {
        "Authorized": True,
        "Validated": True,
        "Token": token,
        "VXengage_GetHourlyGraph": graph or GRAPH,
    }


async def test_login_then_hourly_request_uses_portal_sequence() -> None:
    session = FakeSession(
        [login_ok(), graph_ok("next-token"), graph_ok()],
        pages={"/Home": '<input id="Token" value="redirect-token">'},
    )
    client = SwbnoClient(session, "user", "secret")

    result = await client.async_get_hourly_graph(
        "123-456", date(2026, 11, 27), date(2026, 11, 28)
    )
    await client.async_get_hourly_graph("123-456")

    assert result == GRAPH
    assert [(method, url) for method, url, _ in session.calls] == [
        ("GET", api.BASE_URL + api.LOGIN_PATH),
        ("POST", api.BASE_URL + api.EXCEPTIONS_PATH),
        ("BROKER", api.BASE_URL + api.BROKER_PATH),
        ("POST", api.BASE_URL + "/Home"),
        ("BROKER", api.BASE_URL + api.BROKER_PATH),
        ("BROKER", api.BASE_URL + api.BROKER_PATH),
    ]
    assert session.calls[1][2] == {"token": "page&token", "sitePrefix": ""}
    assert session.calls[3][2] == {"token": "login-token"}
    login, first, second = session.broker_payloads()
    assert login["Actions"] == "VXengage_Login"
    assert (login["UserName"], login["Password"]) == ("user", "secret")
    assert (login["Token"], login["ViewName"], login["SitePrefix"]) == (
        "page&token",
        "Login",
        "",
    )
    assert first == {
        "Actions": "VXengage_GetHourlyGraph",
        "AccountNumber": "123-456",
        "Template": "RealTimeChart",
        "StartDate": "11/27/2026",
        "EndDate": "11/28/2026",
        "GroupData": True,
        "Token": "redirect-token",
        "ViewName": "UnderstandUsage",
        "SitePrefix": "",
    }
    assert (second["Token"], second["StartDate"], second["EndDate"]) == (
        "next-token",
        "",
        "",
    )


async def test_expired_session_signs_in_again_once() -> None:
    session = FakeSession(
        [
            login_ok(redirect=""),
            {"SessionExpired": True, "Token": "stale"},
            login_ok(redirect=""),
            graph_ok(),
        ]
    )
    client = SwbnoClient(session, "user", "secret")

    assert await client.async_get_hourly_graph("123-456") == GRAPH
    assert [p["Actions"] for p in session.broker_payloads()] == [
        "VXengage_Login",
        "VXengage_GetHourlyGraph",
        "VXengage_Login",
        "VXengage_GetHourlyGraph",
    ]


async def test_offsite_login_redirect_is_not_followed() -> None:
    session = FakeSession([login_ok(redirect="https://example.com/x"), graph_ok()])
    client = SwbnoClient(session, "user", "secret")

    await client.async_get_hourly_graph("123-456")

    assert not any("example.com" in url for _, url, _ in session.calls)
    assert session.broker_payloads()[1]["Token"] == "login-token"


BROKER_URL = api.BASE_URL + api.BROKER_PATH


@pytest.mark.parametrize(
    "location",
    [
        "https://example.com/steal",
        "http://myaccount.swbno.org/api/WebApi/RequestBroker",
        "//example.com/steal",
        "",
    ],
)
async def test_unsafe_http_redirect_does_not_resend_credentials(location) -> None:
    session = FakeSession([], redirects={BROKER_URL: (307, location)})
    client = SwbnoClient(session, "user", "secret")

    with pytest.raises(UnsafeRedirect):
        await client.async_login()

    assert [url for _, url, _ in session.calls][-1] == BROKER_URL
    assert not any(
        "example.com" in url or url.startswith("http:") for _, url, _ in session.calls
    )


async def test_same_site_redirects_are_followed_with_http_semantics() -> None:
    session = FakeSession(
        [login_ok()],
        pages={"/Dashboard": '<input id="Token" value="dashboard-token">'},
        redirects={
            BROKER_URL: (307, api.BROKER_PATH + "?v=2"),
            api.BASE_URL + "/Home": (302, "/Dashboard"),
        },
    )
    client = SwbnoClient(session, "user", "secret")

    await client.async_login()

    # 307 keeps the POST body on the same site; 302 switches to a GET without one.
    assert session.broker_payloads()[0]["Password"] == "secret"
    assert session.calls[-1] == ("GET", api.BASE_URL + "/Dashboard", None)
    assert client._token == "dashboard-token"


async def test_offsite_http_redirect_after_sign_in_is_ignored() -> None:
    session = FakeSession(
        [login_ok(), graph_ok()],
        redirects={api.BASE_URL + "/Home": (302, "https://example.com/x")},
    )
    client = SwbnoClient(session, "user", "secret")

    await client.async_get_hourly_graph("123-456")

    assert not any("example.com" in url for _, url, _ in session.calls)
    assert session.broker_payloads()[1]["Token"] == "login-token"


async def test_lockout_pauses_sign_in_across_clients() -> None:
    locked = {
        "Validated": True,
        "VXengage_Login": {"Success": False, "Restricted": True},
    }
    with pytest.raises(AccountLocked):
        await SwbnoClient(FakeSession([locked]), "User", "secret").async_login()

    retry = FakeSession([])
    with pytest.raises(AccountLocked):
        await SwbnoClient(retry, "user", "secret").async_login()
    assert retry.calls == []

    api._sign_in_paused_until["user"] -= api.SIGN_IN_PAUSE_SECONDS + 1
    later = FakeSession([login_ok(redirect="")])
    await SwbnoClient(later, "user", "secret").async_login()
    assert later.broker_payloads()[0]["Actions"] == "VXengage_Login"
    assert api._sign_in_paused_until == {}


async def test_unsuccessful_graph_raises_usage_unavailable() -> None:
    session = FakeSession(
        [login_ok(redirect=""), graph_ok(graph={"Success": False, "ErrorCode": 7})]
    )
    client = SwbnoClient(session, "user", "secret")

    with pytest.raises(UsageUnavailable):
        await client.async_get_hourly_graph("123-456")


@pytest.mark.parametrize(
    ("result", "error"),
    [
        ({"Success": False, "ErrorCode": 0}, InvalidAuth),
        ({"Success": False, "ErrorCode": 1}, ApiError),
        ({"Success": False, "Restricted": True}, AccountLocked),
        ({"Success": False, "ErrorCode": 105}, AccountLocked),
        ({"Success": False, "IPAddressBlocked": True}, AccountLocked),
        ({"Success": False, "ErrorCode": 10}, ActionRequired),
        ({"Success": False, "ErrorCode": 9}, ActionRequired),
        ({"Success": False, "EmailVerificationRequired": True}, ActionRequired),
    ],
)
def test_login_errors_follow_portal_handling(result, error) -> None:
    with pytest.raises(error):
        check_login_result({"Validated": True, "VXengage_Login": result})
