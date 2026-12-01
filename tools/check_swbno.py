"""Check SWBNO portal sign-in and hourly usage without Home Assistant.

Prompts for credentials, signs in with the integration's client, and prints
summaries only. Tokens, cookies, passwords, and the account number are never
printed or saved.

Requires aiohttp (and tzdata on Windows):
    python tools/check_swbno.py
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import getpass
from pathlib import Path
import sys
import types

PACKAGE = "custom_components.swbno"
PACKAGE_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "swbno"

# Load api/usage/const without the Home Assistant-dependent __init__.
if PACKAGE not in sys.modules:
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(PACKAGE_DIR)]
    sys.modules[PACKAGE] = package

import aiohttp  # noqa: E402

from custom_components.swbno.api import SwbnoClient, SwbnoError  # noqa: E402
from custom_components.swbno.const import ACCOUNT_NUMBER_RE  # noqa: E402
from custom_components.swbno.usage import (  # noqa: E402
    PORTAL_TZ,
    UsageData,
    UsageParseError,
    latest_complete_day,
    parse_hourly_graph,
    trim_leading_zero_hours,
)


def local(value: datetime | None) -> str:
    if value is None:
        return "unknown"
    return value.astimezone(PORTAL_TZ).strftime("%Y-%m-%d %H:%M %Z")


def summarize(title: str, graph: dict, usage: UsageData) -> None:
    hours = usage.hours
    metered = trim_leading_zero_hours(hours)
    labels = graph.get("ComplexLabels") or []
    print(f"\n{title}")
    print(f"  labels returned:       {len(labels)}")
    print(f"  published hours:       {len(hours)}")
    print(f"  portal LastUpdated:    {local(usage.last_updated)}")
    if hours:
        print(f"  first hour:            {local(hours[0].start)}")
        print(f"  last published hour:   {local(hours[-1].start)}")
    if metered:
        print(f"  first nonzero hour:    {local(metered[0].start)}")
        print(f"  gallons after that:    {sum(h.gallons for h in metered):,.0f}")
    print(f"  hours with leak flag:  {sum(1 for h in hours if h.leak > 0)}")
    print(f"  hours 'unavailable':   {sum(1 for h in hours if h.unavailable > 0)}")
    if (day := latest_complete_day(hours)) is not None:
        print(f"  latest complete day:   {day[0]} = {day[1]:,.0f} gal")


async def main() -> int:
    username = input("SWBNO username/email: ").strip()
    password = getpass.getpass("SWBNO password (hidden): ")
    account_number = input("Account number (as shown in the portal): ").strip()
    if not ACCOUNT_NUMBER_RE.fullmatch(account_number):
        print("The account number should contain only digits and hyphens.")
        return 2

    now = datetime.now(UTC)
    today = now.astimezone(PORTAL_TZ).date()
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar()) as session:
        client = SwbnoClient(session, username, password)
        try:
            await client.async_login()
            print("Sign-in: OK")
            recent = await client.async_get_hourly_graph(
                account_number, today - timedelta(days=3), today + timedelta(days=1)
            )
            recent_usage = parse_hourly_graph(recent, now)
            summarize("Last 3 days (explicit dates)", recent, recent_usage)
            history = await client.async_get_hourly_graph(account_number)
            history_usage = parse_hourly_graph(history, now)
            summarize("Default range (what the first import uses)", history, history_usage)
        except (SwbnoError, UsageParseError) as err:
            print(f"Failed: {type(err).__name__}: {err}")
            return 1

    full = {hour.start: hour.gallons for hour in history_usage.hours}
    overlap = [hour for hour in recent_usage.hours if hour.start in full]
    mismatched = sum(1 for hour in overlap if full[hour.start] != hour.gallons)
    print(f"\nOverlapping hours: {len(overlap)}, differing values: {mismatched}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
