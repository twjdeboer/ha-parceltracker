"""Constants for Parcel Tracker."""

from __future__ import annotations

DOMAIN = "parcel_tracker"
NAME = "Parcel Tracker"

CONF_FEED_URL = "feed_url"
CONF_SCAN_INTERVAL = "scan_interval"  # minutes

DEFAULT_SCAN_INTERVAL = 10
MIN_SCAN_INTERVAL = 5
MAX_SCAN_INTERVAL = 60

FEED_SCHEMA_VERSION = 1
REQUEST_TIMEOUT = 30  # seconds
MAX_FEED_BYTES = 1_048_576  # refuse anything larger than 1 MiB
MAX_PARCELS = 200
MAX_TEXT = 300

STORAGE_VERSION = 1

# Fired when a parcel appears or its status changes between two refreshes.
EVENT_STATUS_CHANGED = f"{DOMAIN}_status_changed"

# Delivered parcels stay listed for this many days (same as the claude.ai dashboard).
RETENTION_DAYS = 7

STATUSES = ("new", "info", "transit", "out", "point", "problem", "delivered")

STATUS_LABELS: dict[str, str] = {
    "new": "Added",
    "info": "Label created",
    "transit": "In transit",
    "out": "Out for delivery",
    "point": "Ready for pickup",
    "problem": "Problem",
    "delivered": "Delivered",
}

STATUS_ICONS: dict[str, str] = {
    "new": "mdi:package-variant-plus",
    "info": "mdi:file-document-outline",
    "transit": "mdi:truck-fast-outline",
    "out": "mdi:truck-delivery-outline",
    "point": "mdi:store-marker-outline",
    "problem": "mdi:alert-circle-outline",
    "delivered": "mdi:package-variant-closed-check",
}

# Most actionable first.
STATUS_ORDER: dict[str, int] = {
    "point": 0,
    "out": 1,
    "problem": 2,
    "transit": 3,
    "info": 4,
    "new": 5,
    "delivered": 9,
}
