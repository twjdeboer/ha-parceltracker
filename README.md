# Parcel Tracker for Home Assistant

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories/)
[![Validate](https://github.com/twjdeboer/ha-parceltracker/actions/workflows/validate.yml/badge.svg)](https://github.com/twjdeboer/ha-parceltracker/actions/workflows/validate.yml)

Shows the parcels Claude tracks for you (DPD, UPS, PostNL, DHL, Cainiao, ECMS and others) on a Home Assistant dashboard. Read-only.

```
carrier sites ──▶ Claude hourly task ──▶ Claude parcels dashboard
                          │
                          └─▶ feed.json in a private GitHub repo
                                          ▲
           Home Assistant reads it (HTTPS GET, read-only token) every 10 min
```

Home Assistant only makes outbound HTTPS requests to the feed URL (api.github.com for a GitHub repo). Nothing connects to Home Assistant. The task force-pushes a single commit each run, so the repo keeps no history of your parcels.

## What the feed contains, and what it leaves out

The feed holds only display fields: sender or description, carrier, the last 4 characters of the tracking number, status, expected date and time window, pickup-point name, address and hours, and timestamps.

It leaves out:

- tracking links;
- full tracking numbers (with your postcode, those reveal your name and address on carrier sites);
- your postcode and street.

The repo is private, and Home Assistant's token can only read that one repo.

## Install

Requires Home Assistant 2025.2 or later and [HACS](https://hacs.xyz/). Brand icons show from Home Assistant 2026.3.

Copied `custom_components/parcel_tracker` by hand before? Follow [Moving from a manual copy](#moving-from-a-manual-copy) instead.

1. **Add the repository to HACS**

   [![Open your Home Assistant instance and open this repository inside HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=twjdeboer&repository=ha-parceltracker&category=integration)

   Or by hand: HACS → ⋮ → Custom repositories → repository `https://github.com/twjdeboer/ha-parceltracker`, type **Integration**.
2. **Download** *Parcel Tracker* in HACS, then restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Parcel Tracker**.
4. Fill in the two fields:
   - **Feed URL:** `https://api.github.com/repos/OWNER/REPO/contents/feed.json`
   - **Access token:** a fine-grained personal access token, created at GitHub → Settings → Developer settings → Fine-grained tokens:
     - **Repository access:** only the feed repo.
     - **Repository permissions → Contents:** Read-only.
     - **Expiry:** at most 1 year. When it expires, Home Assistant asks for a new one: a repair notice appears, and you paste the new token there.
5. Optional: under **Configure**, change the polling interval (5–60 min, default 10).
6. To change the URL or the token later, use **Reconfigure** on the integration.

### Moving from a manual copy

The HACS version has the same domain (`parcel_tracker`), config entry, entity IDs, attributes and event, so your setup, dashboard and automations keep working. There is nothing to remove or set up again.

1. Add the repository to HACS and download *Parcel Tracker*, as in steps 1 and 2 above. HACS writes over the files in `/config/custom_components/parcel_tracker/`.
2. Restart Home Assistant.

From then on, HACS shows updates. Don't copy files into that folder by hand anymore: HACS would overwrite them on the next update.

## Dashboard

Create a new dashboard: **Settings → Dashboards → Add dashboard → New dashboard from scratch**. Open it, then choose **pencil → ⋮ → Raw configuration editor**. Paste `dashboard.yaml` there and save.

It uses core cards only:

- **Tiles:** arriving today, ready for pickup, on the way, last refresh.
- **Parcel list:** status, expected date and window, carrier, and the pickup point with its opening hours.
- **Delivered, last 7 days.**
- **Warnings** appear when the feed is unreachable, when it hasn't refreshed for 2 hours during the day, or when the hourly run reported a problem.

## Entities

| Entity | State | Attributes |
|---|---|---|
| `sensor.parcel_tracker_active_parcels` | number of parcels not yet delivered | `parcels`, `recently_delivered` (full details) |
| `sensor.parcel_tracker_arriving_today` | out for delivery, or expected today | `senders` |
| `sensor.parcel_tracker_ready_for_pickup` | parcels waiting at a pickup point | `senders`, `points` |
| `sensor.parcel_tracker_last_refresh` | time of Claude's last hourly run | `note`, `problems`, `checked`, `updated` |

Each item in `parcels` has these fields:

- `id`, `sender`, `carrier`, `tracking_hint`
- `status` (`new`, `info`, `transit`, `out`, `point`, `problem`, `delivered`), plus `status_label` and `icon`
- `expected` and `expected_label` (today, tomorrow, or a date), and `eta`
- `point_name`, `point_address`, `point_hours`
- `updated_at` and `updated_label`; `delivered_at` and `delivered_label`

The parcel lists are excluded from the recorder, so they don't bloat the database.

## Notifications

The integration fires `parcel_tracker_status_changed` when a parcel appears or its status changes. The event data holds:

- `sender`, `carrier`
- `old_status`, `new_status`, and their labels
- `expected`, `eta`
- `point_name`, `point_address`

Example automation (replace the notify action with your phone's):

```yaml
alias: Parcel ready for pickup or out for delivery
triggers:
  - trigger: event
    event_type: parcel_tracker_status_changed
conditions:
  - condition: template
    value_template: "{{ trigger.event.data.new_status in ['point', 'out', 'problem'] }}"
actions:
  - action: notify.notify
    data:
      title: "{{ trigger.event.data.sender or trigger.event.data.carrier }}"
      message: >-
        {{ trigger.event.data.new_status_label }}
        {%- if trigger.event.data.point_name %} at {{ trigger.event.data.point_name }}, {{ trigger.event.data.point_address }}{% endif %}
        {%- if trigger.event.data.eta %} ({{ trigger.event.data.eta }}){% endif %}
mode: queued
```

## Limits

- **Freshness:** data is as fresh as Claude's hourly run, from 07:00 to 21:00.
- **Adding parcels:** you can't add parcels from Home Assistant. Keep sending links to Claude.
- **Tested against:** Home Assistant 2026.2. It uses only stable core APIs.

## Development

```bash
pip install -r requirements_test.txt
pytest
```

The tests run the integration in Home Assistant's test harness ([pytest-homeassistant-custom-component](https://github.com/MatthewFlamm/pytest-homeassistant-custom-component)) and render the dashboard templates. CI also runs HACS validation and hassfest.

## License

[MIT](LICENSE)
