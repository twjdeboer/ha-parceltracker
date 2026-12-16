"""Fetch, validate and normalise the parcel feed."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import json
import re
from typing import Any

import aiohttp
from yarl import URL

from homeassistant.util import dt as dt_util

from .const import (
    FEED_SCHEMA_VERSION,
    MAX_FEED_BYTES,
    MAX_PARCELS,
    MAX_TEXT,
    REQUEST_TIMEOUT,
    RETENTION_DAYS,
    STATUS_ICONS,
    STATUS_LABELS,
    STATUS_ORDER,
    STATUSES,
)

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class FeedError(Exception):
    """The feed could not be fetched or is not a valid parcel feed."""


class FeedConnectionError(FeedError):
    """The feed URL could not be reached."""


class FeedAuthError(FeedError):
    """The token was refused (401/403)."""


class FeedNotFoundError(FeedError):
    """Nothing at the URL, or the token cannot see the repository (404)."""


@dataclass
class FeedData:
    """Normalised feed contents."""

    generated_at: datetime | None
    last_run: dict[str, Any]
    active: list[dict[str, Any]] = field(default_factory=list)
    recently_delivered: list[dict[str, Any]] = field(default_factory=list)

    @property
    def arriving_today(self) -> list[dict[str, Any]]:
        today = dt_util.now().date().isoformat()
        return [p for p in self.active if p["status"] == "out" or p["expected"] == today]

    @property
    def ready_for_pickup(self) -> list[dict[str, Any]]:
        return [p for p in self.active if p["status"] == "point"]

    @property
    def statuses(self) -> dict[str, str]:
        return {p["id"]: p["status"] for p in (*self.active, *self.recently_delivered)}


def validate_url(url: str) -> str:
    """Return the cleaned URL, or raise ValueError if it is not https."""
    url = url.strip()
    parsed = URL(url)
    if parsed.scheme != "https" or not parsed.host:
        raise ValueError("The feed URL must start with https://")
    return url


GITHUB_API_HOST = "api.github.com"


async def async_fetch(
    session: aiohttp.ClientSession, url: str, token: str | None = None
) -> dict[str, Any]:
    """Download the feed and return the raw JSON object."""
    headers = {"Accept": "application/json"}
    if URL(url).host == GITHUB_API_HOST:
        # Contents API: return the file itself instead of a base64 envelope.
        headers["Accept"] = "application/vnd.github.raw+json"
        headers["X-GitHub-Api-Version"] = "2022-11-28"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT):
            # Never follow a redirect with the token attached.
            async with session.get(url, headers=headers, allow_redirects=not token) as resp:
                if resp.status in (401, 403):
                    raise FeedAuthError(f"HTTP {resp.status}: token missing, expired or without access")
                if resp.status == 404:
                    raise FeedNotFoundError("HTTP 404: no file at this URL, or the token cannot see it")
                if resp.status != 200:
                    raise FeedConnectionError(f"HTTP {resp.status} from feed URL")
                body = await resp.content.read(MAX_FEED_BYTES + 1)
    except (TimeoutError, aiohttp.ClientError) as err:
        raise FeedConnectionError(str(err) or type(err).__name__) from err
    if len(body) > MAX_FEED_BYTES:
        raise FeedError("Feed is larger than 1 MiB")
    return parse_body(body.decode("utf-8", errors="replace"))


def parse_body(text: str) -> dict[str, Any]:
    """Parse and sanity-check the feed JSON."""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as err:
        raise FeedError(f"Feed is not valid JSON: {err.msg}") from err
    if not isinstance(raw, dict) or raw.get("schema") != FEED_SCHEMA_VERSION:
        raise FeedError(f"Not a parcel feed (expected schema {FEED_SCHEMA_VERSION})")
    if not isinstance(raw.get("parcels"), list):
        raise FeedError("Feed has no parcels list")
    return raw


def _text(value: Any) -> str:
    return value.strip()[:MAX_TEXT] if isinstance(value, str) else ""


def _when(value: Any) -> datetime | None:
    return dt_util.parse_datetime(value) if isinstance(value, str) and value else None


def _day_label(day: str, today: date) -> str:
    if not day:
        return ""
    try:
        d = date.fromisoformat(day)
    except ValueError:
        return ""
    if d == today:
        return "today"
    if d == today + timedelta(days=1):
        return "tomorrow"
    return f"{d:%a} {d.day} {d:%b}"


def _stamp(when: datetime | None) -> str:
    if when is None:
        return ""
    local = dt_util.as_local(when)
    return f"{local.day} {local:%b %H:%M}"


def normalise(raw: dict[str, Any]) -> FeedData:
    """Turn the raw feed into display-ready, size-limited parcel dicts."""
    now = dt_util.utcnow()
    today = dt_util.now().date()
    active: list[dict[str, Any]] = []
    delivered: list[dict[str, Any]] = []
    for item in raw["parcels"][:MAX_PARCELS]:
        if not isinstance(item, dict):
            continue
        pid = _text(item.get("id"))
        if not _ID.fullmatch(pid):
            continue
        status = item.get("status") if item.get("status") in STATUSES else "new"
        expected = _text(item.get("expected"))
        expected = expected if _DATE.fullmatch(expected) else ""
        delivered_at = _when(item.get("delivered_at"))
        updated_at = _when(item.get("updated_at"))
        if status == "delivered":
            ref = delivered_at or updated_at
            if ref is not None and now - ref > timedelta(days=RETENTION_DAYS):
                continue
        parcel = {
            "id": pid,
            "sender": _text(item.get("sender")),
            "carrier": _text(item.get("carrier")),
            "tracking_hint": _text(item.get("tracking_hint"))[:8],
            "status": status,
            "status_label": STATUS_LABELS[status],
            "icon": STATUS_ICONS[status],
            "expected": expected,
            "expected_label": _day_label(expected, today),
            "eta": _text(item.get("eta")),
            "point_name": _text(item.get("point_name")),
            "point_address": _text(item.get("point_address")),
            "point_hours": _text(item.get("point_hours")),
            "delivered_at": delivered_at.isoformat() if delivered_at else "",
            "delivered_label": _stamp(delivered_at),
            "updated_at": updated_at.isoformat() if updated_at else "",
            "updated_label": _stamp(updated_at),
        }
        (delivered if status == "delivered" else active).append(parcel)

    active.sort(key=lambda p: (STATUS_ORDER[p["status"]], p["expected"] or "9999-12-31"))
    delivered.sort(key=lambda p: p["delivered_at"], reverse=True)

    run = raw.get("last_run") if isinstance(raw.get("last_run"), dict) else {}
    last_run = {
        "at": _when(run.get("at")),
        "checked": run.get("checked") if isinstance(run.get("checked"), int) else None,
        "updated": run.get("updated") if isinstance(run.get("updated"), int) else None,
        "note": _text(run.get("note")),
        "problems": _text(run.get("problems")),
    }
    return FeedData(
        generated_at=_when(raw.get("generated_at")),
        last_run=last_run,
        active=active,
        recently_delivered=delivered,
    )
