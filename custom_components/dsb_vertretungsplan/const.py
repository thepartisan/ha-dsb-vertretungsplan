"""Constants for the DSB Vertretungsplan integration."""

from __future__ import annotations

DOMAIN = "dsb_vertretungsplan"

CONF_DAYS_AHEAD = "days_ahead"
CONF_SCAN_INTERVAL_MINUTES = "scan_interval_minutes"
CONF_CLASSES = "classes"

DEFAULT_DAYS_AHEAD = 3
MIN_DAYS_AHEAD = 1
MAX_DAYS_AHEAD = 14
DEFAULT_SCAN_INTERVAL_MINUTES = 30
MIN_SCAN_INTERVAL_MINUTES = 5
MAX_SCAN_INTERVAL_MINUTES = 24 * 60

ATTR_DATE = "date"
ATTR_DAY_LABEL = "day_label"
ATTR_DAYS = "days"
ATTR_DAYS_AHEAD = "days_ahead"
ATTR_ENTRIES = "entries"
ATTR_INFO = "info"
ATTR_PLAN_DAYS = "plan_days"
ATTR_PLANS = "plans"
ATTR_NEWS = "news"
ATTR_DOCUMENTS = "documents"
ATTR_ROWS = "rows"
ATTR_PUSH_STATUS = "push_status"

SERVICE_GET_ENTRIES = "get_entries"
SERVICE_RELAY_PUSH = "relay_push"
ATTR_CLASS = "class_name"
ATTR_CONFIG_ENTRY = "config_entry"

CARD_FILENAME = "dsb-vertretungsplan-card.js"
CARD_URL = f"/{DOMAIN}/{CARD_FILENAME}"

MANUFACTURER = "heinekingmedia GmbH"
MODEL_ACCOUNT = "DSBmobile Zugang"

# ---------------------------------------------------------------- change detection

# Change kinds detected between two poll cycles (changes.py); each one
# fires a dsb_vertretungsplan_change event.
PLAN_NEW = "plan_new"
PLAN_UPDATED = "plan_updated"
PLAN_REMOVED = "plan_removed"
NEWS_NEW = "news_new"
NEWS_UPDATED = "news_updated"
DOCUMENT_NEW = "document_new"

# A withdrawn plan is only reported when it was published recently; older
# plan pages rotate out of the list on their own.
REMOVED_PLAN_RECENT_DAYS = 1

# Identical relay pushes (title, message, url) within this window are
# dropped, so a flapping relay cannot spam the events.
RELAY_DEDUPLICATE_MINUTES = 2

# Storage version of the change-detection fingerprint file.  Version 2
# drops the notification-shaping fields (cooldown timestamps, quiet-hours
# queue); an outdated file is discarded and re-seeded silently.
FINGERPRINT_STORAGE_VERSION = 2

# ---------------------------------------------------------------- polling profiles

CONF_POLL_PROFILE = "poll_profile"

POLL_PROFILE_FIXED = "fixed"
POLL_PROFILE_SMART = "smart"
DEFAULT_POLL_PROFILE = POLL_PROFILE_FIXED

SMART_ACTIVE_START_HOUR = 6
SMART_ACTIVE_END_HOUR = 22
SMART_ACTIVE_INTERVAL_MINUTES = 5
SMART_NIGHT_INTERVAL_MINUTES = 30
SMART_WEEKEND_INTERVAL_MINUTES = 60
# +-10 % so that several accounts do not hit DSB at the same second.
SMART_JITTER = 0.10
BACKOFF_FACTOR = 2
BACKOFF_MAX_FACTOR = 8

# ---------------------------------------------------------------- push registration (experimental)

CONF_PUSH_REGISTER = "push_register"
CONF_PUSH_TOKEN = "push_token"
CONF_PUSH_INSECURE_TLS = "push_insecure_tls"

DEFAULT_PUSH_REGISTER = False

APIP_BASE_URL = "https://apip.dsbmobile.de"
PUSH_APP_ID = "de.heinekingmedia.dsbmobile"
# The Android app sends deviceType 1 with every filter registration
# (decompiled PushFilterRequest constructor masks).
PUSH_DEVICE_TYPE_ANDROID = 1

# ---------------------------------------------------------------- events

EVENT_CHANGE = "dsb_vertretungsplan_change"
EVENT_RELAY_PUSH = "dsb_vertretungsplan_relay_push"
