"""Tests for Parcel Tracker against a real Home Assistant core."""

from __future__ import annotations

import copy
from datetime import timedelta
import json
from pathlib import Path

import pytest
import yaml
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.template import Template

from custom_components.parcel_tracker.const import (
    CONF_FEED_URL,
    CONF_SCAN_INTERVAL,
    DOMAIN,
    EVENT_STATUS_CHANGED,
    MAX_FEED_BYTES,
)
from custom_components.parcel_tracker.feed import FeedError, parse_body

from .conftest import FEED_URL

DASHBOARD = Path(__file__).parents[1] / "dashboard.yaml"


async def _setup(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, feed: dict) -> MockConfigEntry:
    aioclient_mock.get(FEED_URL, json=feed)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_FEED_URL: FEED_URL}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _set_feed(aioclient_mock: AiohttpClientMocker, **kwargs) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(FEED_URL, **kwargs)


# ---------- config flow ----------


async def test_user_flow_creates_entry(hass, aioclient_mock, feed, amsterdam) -> None:
    aioclient_mock.get(FEED_URL, json=feed)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"]["github_url"].startswith("https://api.github.com/repos/")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_FEED_URL: f"  {FEED_URL} "})
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_FEED_URL: FEED_URL}


@pytest.mark.parametrize(
    ("url", "mock", "error"),
    [
        ("http://example.com/feed.json", None, {CONF_FEED_URL: "not_https"}),
        (FEED_URL, {"status": 404}, {"base": "not_found"}),
        (FEED_URL, {"status": 502}, {"base": "cannot_connect"}),
        (FEED_URL, {"text": "<html><body>Sign in</body></html>"}, {"base": "invalid_feed"}),
        (FEED_URL, {"status": 401}, {"base": "invalid_auth"}),
        (FEED_URL, {"status": 403}, {"base": "invalid_auth"}),
        (FEED_URL, {"json": {"schema": 2, "parcels": []}}, {"base": "invalid_feed"}),
    ],
)
async def test_user_flow_errors(hass, aioclient_mock, url, mock, error) -> None:
    if mock:
        aioclient_mock.get(FEED_URL, **mock)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_FEED_URL: url})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == error


async def test_single_instance(hass, aioclient_mock, feed, amsterdam) -> None:
    await _setup(hass, aioclient_mock, feed)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT


async def test_options_and_reconfigure(hass, aioclient_mock, feed, amsterdam) -> None:
    entry = await _setup(hass, aioclient_mock, feed)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_SCAN_INTERVAL: 15})
    await hass.async_block_till_done()
    assert entry.options == {CONF_SCAN_INTERVAL: 15}
    assert entry.runtime_data.update_interval == timedelta(minutes=15)

    new_url = "https://other.example/feed.json"
    aioclient_mock.get(new_url, json=feed)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_FEED_URL: new_url})
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_FEED_URL] == new_url


# ---------- sensors ----------


async def test_sensors(hass, aioclient_mock, feed, amsterdam) -> None:
    entry = await _setup(hass, aioclient_mock, feed)
    assert entry.state is ConfigEntryState.LOADED

    active = hass.states.get("sensor.parcel_tracker_active_parcels")
    assert active.state == "9"
    parcels = active.attributes["parcels"]
    assert [p["status"] for p in parcels[:3]] == ["out", "out", "transit"]
    shop = next(p for p in parcels if p["sender"] == "Example Shop (thermostat)")
    assert shop["status_label"] == "Out for delivery"
    assert shop["expected_label"] == "today"
    assert shop["updated_label"] == "26 Nov 13:20"  # Amsterdam time
    assert "url" not in shop
    assert len(active.attributes["recently_delivered"]) == 8
    assert active.attributes["recently_delivered"][0]["sender"] == "Example Garden GmbH"

    # 2 out for delivery + UPS (Example Electronics) expected today
    today = hass.states.get("sensor.parcel_tracker_arriving_today")
    assert today.state == "3"
    assert "UPS (Example Electronics)" in today.attributes["senders"]

    assert hass.states.get("sensor.parcel_tracker_ready_for_pickup").state == "0"
    last = hass.states.get("sensor.parcel_tracker_last_refresh")
    assert last.state == "2026-11-26T12:20:21+00:00"
    assert "CAPTCHA" in last.attributes["problems"]


async def test_old_delivered_and_bad_rows_dropped(hass, aioclient_mock, feed, amsterdam) -> None:
    feed = copy.deepcopy(feed)
    feed["parcels"].append({"id": "x" * 12, "status": "delivered", "delivered_at": "2026-11-01T10:00:00Z"})
    feed["parcels"].append({"id": "bad id <script>", "status": "transit"})
    feed["parcels"].append("not a dict")
    feed["parcels"].append({"id": "weird", "status": "exploded", "sender": "s" * 1000, "expected": "tomorrow"})
    await _setup(hass, aioclient_mock, feed)
    state = hass.states.get("sensor.parcel_tracker_active_parcels")
    assert state.state == "10"
    weird = next(p for p in state.attributes["parcels"] if p["id"] == "weird")
    assert weird["status"] == "new"
    assert len(weird["sender"]) == 300
    assert weird["expected"] == ""
    assert len(state.attributes["recently_delivered"]) == 8


async def test_pickup_point(hass, aioclient_mock, feed, amsterdam) -> None:
    feed = copy.deepcopy(feed)
    p = feed["parcels"][3]
    p.update(status="point", point_name="Example Pickup Shop", point_address="Example Street 1", point_hours="Mon-Fri: 10:00-19:00\nSat: 10:00-17:00")
    await _setup(hass, aioclient_mock, feed)
    state = hass.states.get("sensor.parcel_tracker_ready_for_pickup")
    assert state.state == "1"
    assert state.attributes["points"][0]["point_name"] == "Example Pickup Shop"
    first = hass.states.get("sensor.parcel_tracker_active_parcels").attributes["parcels"][0]
    assert first["status"] == "point"  # pickups sort first


# ---------- events and failures ----------


async def test_status_change_event(hass, aioclient_mock, feed, amsterdam, freezer) -> None:
    events = async_capture_events(hass, EVENT_STATUS_CHANGED)
    await _setup(hass, aioclient_mock, feed)
    assert events == []  # first fetch after install only sets the baseline

    changed = copy.deepcopy(feed)
    plug = next(p for p in changed["parcels"] if p["sender"] == "Example Shop (thermostat)")
    plug.update(status="delivered", delivered_at="2026-11-26T14:31:00Z")
    changed["parcels"].append({"id": "newparcel01", "sender": "Example Books", "carrier": "GLS", "status": "transit"})
    _set_feed(aioclient_mock, json=changed)
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()

    by_id = {e.data["id"]: e.data for e in events}
    assert by_id[plug["id"]]["old_status"] == "out"
    assert by_id[plug["id"]]["new_status"] == "delivered"
    assert by_id["newparcel01"]["old_status"] is None
    assert len(events) == 2
    assert hass.states.get("sensor.parcel_tracker_active_parcels").state == "9"


async def test_baseline_survives_restart(hass, aioclient_mock, feed, amsterdam, freezer) -> None:
    entry = await _setup(hass, aioclient_mock, feed)
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)  # flush the delayed store write
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id)

    changed = copy.deepcopy(feed)
    changed["parcels"][0]["status"] = "delivered"
    _set_feed(aioclient_mock, json=changed)
    events = async_capture_events(hass, EVENT_STATUS_CHANGED)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert [e.data["new_status"] for e in events] == ["delivered"]


async def test_failed_poll_keeps_last_data(hass, aioclient_mock, feed, amsterdam, freezer) -> None:
    await _setup(hass, aioclient_mock, feed)
    _set_feed(aioclient_mock, status=500)
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get("sensor.parcel_tracker_active_parcels")
    assert state.state == "9"
    assert state.attributes["feed_reachable"] is False


async def test_setup_retries_when_feed_down(hass, aioclient_mock) -> None:
    aioclient_mock.get(FEED_URL, status=503)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_FEED_URL: FEED_URL})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_unload(hass, aioclient_mock, feed, amsterdam) -> None:
    entry = await _setup(hass, aioclient_mock, feed)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


# ---------- parsing ----------


def test_parse_rejects_garbage() -> None:
    for body in ("", "{", "[]", '{"schema":1}', "<html>nothing</html>"):
        with pytest.raises(FeedError):
            parse_body(body)


async def test_oversized_feed_rejected(hass, aioclient_mock) -> None:
    aioclient_mock.get(FEED_URL, text="{" + " " * (MAX_FEED_BYTES + 10) + "}")
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_FEED_URL: FEED_URL})
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY


# ---------- dashboard templates ----------


def _markdown_cards() -> list[str]:
    dash = yaml.safe_load(DASHBOARD.read_text())
    return [
        card["content"]
        for section in dash["views"][0]["sections"]
        for card in section["cards"]
        if card["type"] == "markdown"
    ]


async def test_dashboard_templates_render(hass, aioclient_mock, feed, amsterdam) -> None:
    feed = copy.deepcopy(feed)
    feed["parcels"][3].update(status="point", point_name="Example Pickup Shop", point_address="Example Street 1", point_hours="Mon-Fri: 10:00-19:00\nSat: 10:00-17:00")
    feed["parcels"][4]["sender"] = 'Evil <img src=x onerror=alert(1)> "quoted"'
    await _setup(hass, aioclient_mock, feed)
    out = [Template(c, hass).async_render(parse_result=False) for c in _markdown_cards()]
    active, delivered, note = out
    assert "**Example Shop (thermostat)**" in active
    assert "Out for delivery · expected today · Delivery today 15:12-16:32" in active
    assert '<ha-alert alert-type="info" title="Example Pickup Shop">Example Street 1<br>Mon-Fri: 10:00-19:00<br>Sat: 10:00-17:00</ha-alert>' in active
    assert "<img" not in active and "&lt;img" in active
    assert "CAPTCHA" in active  # problems banner
    assert "could not be reached" not in active
    assert "hours ago" not in active
    assert active.count("\n---\n") == 8
    assert "**Example Garden GmbH** · 25 Nov 13:00" in delivered
    assert "Due today" in note


async def test_dashboard_warns_when_stale(hass, aioclient_mock, feed, amsterdam, freezer) -> None:
    await _setup(hass, aioclient_mock, feed)
    _set_feed(aioclient_mock, status=500)
    freezer.tick(timedelta(hours=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    active = Template(_markdown_cards()[0], hass).async_render(parse_result=False)
    assert "could not be reached" in active
    assert "hours ago" in active


async def test_dashboard_empty(hass, aioclient_mock, feed, amsterdam) -> None:
    feed = copy.deepcopy(feed)
    feed["parcels"] = []
    feed["last_run"]["problems"] = ""
    await _setup(hass, aioclient_mock, feed)
    active, delivered, _ = [Template(c, hass).async_render(parse_result=False) for c in _markdown_cards()]
    assert active.strip() == "Nothing on the way."
    assert delivered.strip() == "None."


async def test_readme_automation_example(hass) -> None:
    from pytest_homeassistant_custom_component.common import async_mock_service
    from homeassistant.setup import async_setup_component
    import re as _re

    block = _re.search(r"```yaml\n(alias: Parcel.*?)```", Path(DASHBOARD.parent / "README.md").read_text(), _re.S).group(1)
    calls = async_mock_service(hass, "notify", "notify")
    assert await async_setup_component(hass, "automation", {"automation": [yaml.safe_load(block)]})
    hass.bus.async_fire(EVENT_STATUS_CHANGED, {"sender": "Example Garden", "carrier": "DPD", "new_status": "point", "new_status_label": "Ready for pickup", "point_name": "Example Pickup Shop", "point_address": "Example Street 1", "eta": ""})
    hass.bus.async_fire(EVENT_STATUS_CHANGED, {"sender": "X", "carrier": "UPS", "new_status": "transit", "new_status_label": "In transit"})
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data == {"title": "Example Garden", "message": "Ready for pickup at Example Pickup Shop, Example Street 1"}


GH_URL = "https://api.github.com/repos/example/feed-repo/contents/feed.json"


async def test_github_flow_sends_token_and_raw_headers(hass, aioclient_mock, feed, amsterdam) -> None:
    aioclient_mock.get(GH_URL, json=feed)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_FEED_URL: GH_URL, "access_token": " github_pat_abc "}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {CONF_FEED_URL: GH_URL, "access_token": "github_pat_abc"}
    _, url, _, headers = aioclient_mock.mock_calls[0]
    assert headers["Authorization"] == "Bearer github_pat_abc"
    assert headers["Accept"] == "application/vnd.github.raw+json"
    assert headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert hass.states.get("sensor.parcel_tracker_active_parcels").state == "9"


async def test_no_token_header_without_token(hass, aioclient_mock, feed, amsterdam) -> None:
    await _setup(hass, aioclient_mock, feed)
    _, _, _, headers = aioclient_mock.mock_calls[0]
    assert "Authorization" not in headers
    assert headers["Accept"] == "application/json"


async def test_expired_token_starts_reauth(hass, aioclient_mock, feed, amsterdam, freezer) -> None:
    aioclient_mock.get(GH_URL, json=feed)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_FEED_URL: GH_URL, "access_token": "old"}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    aioclient_mock.get(GH_URL, status=401)
    freezer.tick(timedelta(minutes=11))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == ["reauth"]

    aioclient_mock.clear_requests()
    aioclient_mock.get(GH_URL, json=feed)
    result = await hass.config_entries.flow.async_configure(flows[0]["flow_id"], {"access_token": "new"})
    await hass.async_block_till_done()
    assert result["reason"] == "reauth_successful"
    assert entry.data["access_token"] == "new"
    assert entry.state is ConfigEntryState.LOADED


async def test_reconfigure_keeps_token_when_blank(hass, aioclient_mock, feed, amsterdam) -> None:
    aioclient_mock.get(GH_URL, json=feed)
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_FEED_URL: GH_URL, "access_token": "keep"}, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    other = "https://api.github.com/repos/example/other-repo/contents/feed.json"
    aioclient_mock.get(other, json=feed)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_FEED_URL: other})
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_FEED_URL: other, "access_token": "keep"}


EXPECTED_IDS = {
    "sensor.parcel_tracker_active_parcels",
    "sensor.parcel_tracker_arriving_today",
    "sensor.parcel_tracker_ready_for_pickup",
    "sensor.parcel_tracker_last_refresh",
}


async def test_entity_ids_without_translations(hass, aioclient_mock, feed, amsterdam) -> None:
    """A copy without translations/en.json must still produce the dashboard's entity IDs."""
    tr = Path(__file__).parents[1] / "custom_components" / "parcel_tracker" / "translations" / "en.json"
    hidden = tr.with_suffix(".hidden")
    tr.rename(hidden)
    try:
        await _setup(hass, aioclient_mock, feed)
        ids = {s.entity_id for s in hass.states.async_all("sensor")}
    finally:
        hidden.rename(tr)
    assert ids == EXPECTED_IDS
    assert hass.states.get("sensor.parcel_tracker_active_parcels").attributes["friendly_name"] == "Parcel Tracker Active parcels"
