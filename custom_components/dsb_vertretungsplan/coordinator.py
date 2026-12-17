"""Data update coordinator for DSB Vertretungsplan."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import DSBAuthError, DSBClient, DSBData, DSBError
from .changes import detect_changes, next_interval_minutes
from .const import (
    ATTR_DATE,
    ATTR_DAY_LABEL,
    ATTR_ENTRIES,
    ATTR_INFO,
    CONF_CLASSES,
    CONF_DAYS_AHEAD,
    CONF_POLL_PROFILE,
    CONF_PUSH_REGISTER,
    CONF_SCAN_INTERVAL_MINUTES,
    DEFAULT_DAYS_AHEAD,
    DEFAULT_POLL_PROFILE,
    DEFAULT_PUSH_REGISTER,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    EVENT_CHANGE,
    EVENT_RELAY_PUSH,
    FINGERPRINT_STORAGE_VERSION,
    RELAY_DEDUPLICATE_MINUTES,
)
from .parser import SubstitutionEntry, normalize_class

_LOGGER = logging.getLogger(__name__)

type DSBConfigEntry = ConfigEntry[DSBCoordinator]


def clean_classes(values: list[str] | str) -> list[str]:
    """Return the configured classes stripped, without blanks and duplicates.

    "8b" and "08b" are the same class; the first spelling wins.
    """
    if isinstance(values, str):
        values = values.split(",")
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        value = str(value).strip()
        key = normalize_class(value)
        if value and key not in seen:
            seen.add(key)
            result.append(value)
    return result


class DSBCoordinator(DataUpdateCoordinator[DSBData]):
    """Fetch the substitution plan on a schedule.

    The plan is loaded once per DSB account; filtering by class happens on
    the dashboard or through the get_entries action. On failure the previous
    data is kept and the entities become unavailable. An empty plan
    (holidays) is valid data, not a failure.
    """

    config_entry: DSBConfigEntry

    def __init__(self, hass: HomeAssistant, entry: DSBConfigEntry, client: DSBClient) -> None:
        minutes = entry.options.get(CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=timedelta(minutes=minutes),
        )
        self.client = client
        self.days_ahead: int = int(entry.options.get(CONF_DAYS_AHEAD, DEFAULT_DAYS_AHEAD))
        self.classes: list[str] = clean_classes(entry.options.get(CONF_CLASSES, []))
        self.last_success_at: datetime | None = None

        # -- change detection (fires events for user automations) ----------
        # Keyword arguments: Store's signature is (hass, version, key);
        # keywords keep the version/key pair from swapping positions —
        # a swapped pair turns every fingerprint save into a TypeError.
        self._fingerprint_store = Store(
            hass,
            version=FINGERPRINT_STORAGE_VERSION,
            key=f"{DOMAIN}_fingerprint_{entry.entry_id}",
        )
        self._fingerprint: dict[str, Any] | None = None
        self._last_relay_key: tuple[tuple[str, str, str], datetime] | None = None
        self.last_relay_push: datetime | None = None
        self.last_change_at: datetime | None = None
        self.push_status: dict[str, Any] = {}
        self.push_register_enabled: bool = bool(
            entry.options.get(CONF_PUSH_REGISTER, DEFAULT_PUSH_REGISTER)
        )

        # -- polling profile -------------------------------------------------
        self._base_minutes = int(minutes)
        self.poll_profile: str = str(entry.options.get(CONF_POLL_PROFILE, DEFAULT_POLL_PROFILE))
        self._consecutive_errors = 0

    @property
    def entry_id(self) -> str:
        """Return the config entry id (goes into every event payload)."""
        return self.config_entry.entry_id

    async def _async_update_data(self) -> DSBData:
        try:
            data = await self.client.async_get_data()
        except DSBAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except DSBError as err:
            self._consecutive_errors += 1
            # Backoff takes effect on the reschedule after a failure.
            self.update_interval = timedelta(minutes=self._next_interval())
            _LOGGER.debug(
                "DSB-Update fehlgeschlagen (%d× in Folge): %s", self._consecutive_errors, err
            )
            raise UpdateFailed(str(err)) from err
        self._consecutive_errors = 0
        self.last_success_at = dt_util.utcnow()
        await self._async_detect_changes(data)
        # Adaptive interval: profile + backoff + jitter (jitter is smart-
        # profile only; fixed keeps exactly the configured interval).
        self.update_interval = timedelta(minutes=self._next_interval())
        return data

    async def _async_detect_changes(self, data: DSBData) -> None:
        """Diff fresh data against the stored fingerprint and fire events.

        Never fails the update cycle: detection problems are logged and
        skipped, the last good fingerprint is kept.  Delivery is left to
        the user's automations — they trigger on the events fired here;
        the integration only detects changes, the way the DSBmobile app
        learns about them through its push (with the latency of the poll
        interval).
        """
        try:
            fingerprint = await self._load_fingerprint()
            changes, fingerprint = detect_changes(
                data,
                fingerprint,
                classes=self.classes,
                today=self.today,
                days_ahead=self.days_ahead,
            )
            await self._fingerprint_store.async_save(fingerprint)
            self._fingerprint = fingerprint
            if changes:
                self.last_change_at = dt_util.now()
                for record in changes:
                    self.hass.bus.async_fire(
                        EVENT_CHANGE,
                        {"config_entry": self.entry_id, "source": "poll", **record.as_dict()},
                    )
                _LOGGER.info("%d DSB-Änderung(en) erkannt — Events gesendet", len(changes))
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Änderungserkennung fehlgeschlagen")

    async def _load_fingerprint(self) -> dict[str, Any]:
        """Load the fingerprint file once per coordinator lifetime."""
        if self._fingerprint is not None:
            return self._fingerprint
        loaded = await self._fingerprint_store.async_load()
        self._fingerprint = loaded if isinstance(loaded, dict) else {}
        return self._fingerprint

    def _next_interval(self) -> int:
        """Compute the next poll interval in minutes (profile + backoff + jitter)."""
        return next_interval_minutes(
            dt_util.now(), self._base_minutes, self.poll_profile, self._consecutive_errors
        )

    async def handle_relay_push(
        self, title: str, message: str = "", url: str = "", source: str = "relay"
    ) -> bool:
        """Record a forwarded push notification (e.g. from an Android relay).

        The DSBmobile app on a real device receives the FCM push; a relay
        can forward it here, and this integration turns it into a
        ``dsb_vertretungsplan_relay_push`` event — delivery (Gotify,
        mobile_app, …) stays with the user's automations.  Identical
        (title, message, url) triples within two minutes are dropped, so a
        flapping relay cannot spam the events.  Returns True when the
        event was fired.
        """
        self.last_relay_push = dt_util.now()
        title = (title or "").strip() or "DSB Relay-Push"
        body = (message or "").strip()
        link = (url or "").strip()
        now = dt_util.now()
        key = (title, body, link)
        if (
            self._last_relay_key is not None
            and self._last_relay_key[0] == key
            and now - self._last_relay_key[1] < timedelta(minutes=RELAY_DEDUPLICATE_MINUTES)
        ):
            _LOGGER.debug("Relay-Push dupliziert verworfen: %s", title)
            return False
        self.hass.bus.async_fire(
            EVENT_RELAY_PUSH,
            {
                "config_entry": self.entry_id,
                "source": source,
                "title": title,
                "message": body,
                "url": link,
            },
        )
        self._last_relay_key = (key, now)
        _LOGGER.info("Relay-Push (%s): Event gesendet — %s", source, title)
        return True

    # ---------------------------------------------------------------- helpers

    @property
    def today(self) -> date:
        """Return today's date in the Home Assistant time zone."""
        return dt_util.now().date()

    @property
    def plan_updated_at(self) -> datetime | None:
        """Return the upload time of the newest plan as an aware datetime."""
        if self.data is None or (stamp := self.data.plan_timestamp) is None:
            return None
        return stamp.replace(tzinfo=dt_util.get_default_time_zone())

    def window(self, days: int | None = None) -> tuple[date, date]:
        """Return (first, last) day of the preview window."""
        first = self.today
        last = first + timedelta(days=(days or self.days_ahead) - 1)
        return first, last

    def entries(self, class_filter: str = "", days: int | None = None) -> list[SubstitutionEntry]:
        """Return entries inside the preview window, optionally for one class."""
        if self.data is None:
            return []
        first, last = self.window(days)
        return [
            e
            for e in self.data.entries
            if e.day is not None
            and first <= e.day <= last
            and (not class_filter or e.matches_class(class_filter))
        ]

    def plan_days(self, days: int | None = None) -> list[date]:
        """Return the days inside the window for which a plan page exists."""
        if self.data is None:
            return []
        first, last = self.window(days)
        return [d for d in self.data.plan_days if first <= d <= last]

    def summary(self, days: int | None = None) -> list[dict[str, Any]]:
        """Return one small dict per plan day in the window (no entries)."""
        return [
            {k: v for k, v in group.items() if k != ATTR_ENTRIES}
            for group in self.grouped("", days)
        ]

    def classes_in_window(self, days: int | None = None) -> list[str]:
        """Return every class that has an entry inside the window, sorted."""
        found: set[str] = set()
        for entry in self.entries("", days):
            found.update(entry.class_list)
        return sorted(found)

    def grouped(self, class_filter: str = "", days: int | None = None) -> list[dict[str, Any]]:
        """Return the window grouped by day, including plan days without entries.

        Every plan day inside the window appears, so a dashboard can show
        "keine Vertretungen" for a day explicitly instead of hiding it.
        """
        infos = self.data.infos if self.data else []
        labels: dict[date | None, str] = {}
        if self.data is not None:
            for entry in self.data.entries:
                labels.setdefault(entry.day, entry.day_label)
            for info in infos:
                labels.setdefault(info.day, info.day_label)

        groups: dict[date, list[SubstitutionEntry]] = {d: [] for d in self.plan_days(days)}
        for entry in self.entries(class_filter, days):
            groups.setdefault(entry.day, []).append(entry)  # type: ignore[arg-type]

        return [
            {
                ATTR_DATE: day.isoformat(),
                ATTR_DAY_LABEL: labels.get(day) or day.strftime("%d.%m.%Y"),
                "count": len(items),
                ATTR_INFO: [i.text for i in infos if i.day == day],
                ATTR_ENTRIES: [e.as_dict() for e in items],
            }
            for day, items in sorted(groups.items())
        ]
