"""Change detection and polling intervals for DSB Vertretungsplan.

The integration used to republish identical data on every poll and left
notifications to user automations (README: "Notification about new
substitutions").  This module makes the *detection* built-in, in the same
spirit as the official app: DSBMobile learns about changes through its
FCM push and notifies per account and filter.  A headless Home Assistant
cannot receive that FCM push itself (no Google Play services transport),
but it can reproduce the *effect* with cheap polling and content hashing:

* every fetched plan/news/document is hashed (SHA-256 over the raw plan
  HTML resp. the news text) and stored in a fingerprint file per config
  entry (Home Assistant storage);
* the next poll compares the fresh data against the fingerprint and turns
  real changes — new plan, changed plan, withdrawn plan, new/changed news,
  new document — into change records;
* the coordinator fires one ``dsb_vertretungsplan_change`` event per
  record (plus the ``dsb_vertretungsplan.relay_push`` service feeds the
  true-push path in as ``dsb_vertretungsplan_relay_push`` events).

**Delivery is deliberately not part of the integration.** Home Assistant's
own automations and notification helpers decide when and where a change is
announced (Gotify, mobile_app, …) — trigger on the events below.  The
repository notes (01/02) hold the reverse-engineering report and the
design matrix; ``push.py`` covers the experimental push registration.

The comparison logic is plain synchronous code so the tests can exercise
it without Home Assistant; the interval helpers are used by the coordinator.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from .api import DSBData, DSBItem, _parse_dsb_datetime
from .const import (
    BACKOFF_FACTOR,
    BACKOFF_MAX_FACTOR,
    DOCUMENT_NEW,
    FINGERPRINT_STORAGE_VERSION,
    NEWS_NEW,
    NEWS_UPDATED,
    PLAN_NEW,
    PLAN_REMOVED,
    PLAN_UPDATED,
    POLL_PROFILE_SMART,
    REMOVED_PLAN_RECENT_DAYS,
    SMART_ACTIVE_END_HOUR,
    SMART_ACTIVE_INTERVAL_MINUTES,
    SMART_ACTIVE_START_HOUR,
    SMART_JITTER,
    SMART_NIGHT_INTERVAL_MINUTES,
    SMART_WEEKEND_INTERVAL_MINUTES,
)
from .parser import SubstitutionEntry

# Upper bound for the error backoff, so a long outage cannot push the poll
# interval beyond a day.
MAX_INTERVAL_CAP_MINUTES = 24 * 60


# ----------------------------------------------------------------- change model


@dataclass
class ChangeRecord:
    """One detected change between two poll cycles — fires as one event."""

    kind: str
    item_id: str
    title: str
    url: str = ""
    date_raw: str = ""
    text: str = ""
    entry_count: int | None = None
    entries: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable representation (event payload)."""
        return {
            "kind": self.kind,
            "item_id": self.item_id,
            "title": self.title,
            "url": self.url,
            "date_raw": self.date_raw,
            "text": self.text,
            "entry_count": self.entry_count,
            "entries": self.entries,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChangeRecord:
        """Rebuild a record from its dict form (event payload)."""
        return cls(
            kind=str(data.get("kind", "")),
            item_id=str(data.get("item_id", "")),
            title=str(data.get("title", "")),
            url=str(data.get("url", "")),
            date_raw=str(data.get("date_raw", "")),
            text=str(data.get("text", "")),
            entry_count=data.get("entry_count"),
            entries=list(data.get("entries") or []),
        )


# --------------------------------------------------------------- change detection


def detect_changes(
    data: DSBData,
    fingerprint: dict[str, Any],
    *,
    classes: list[str],
    today: date,
    days_ahead: int,
) -> tuple[list[ChangeRecord], dict[str, Any]]:
    """Compare fresh :class:`DSBData` against the stored fingerprint.

    Returns ``(changes, new_fingerprint)``.  On the very first cycle the
    fingerprint is not seeded yet, so existing items are recorded silently
    — a fresh install must not fire events for everything that is already
    published.
    """
    old_plans: dict[str, dict[str, Any]] = dict(fingerprint.get("plans") or {})
    old_news: dict[str, dict[str, Any]] = dict(fingerprint.get("news") or {})
    old_docs: dict[str, dict[str, Any]] = dict(fingerprint.get("documents") or {})
    seeded = bool(fingerprint.get("seeded"))

    new_fingerprint: dict[str, Any] = {
        "version": FINGERPRINT_STORAGE_VERSION,
        "seeded": True,
        "plans": {},
        "news": {},
        "documents": {},
    }
    changes: list[ChangeRecord] = []

    first, last = today, today + timedelta(days=max(days_ahead, 1) - 1)

    # ------------------------------------------------------------------ plans
    for item in data.plans:
        old = old_plans.pop(item.id, None)
        new_hash = item.content_hash or None
        windowed, affected = _plan_entries(data, item, first, last, classes)

        entry: dict[str, Any] = {
            "date": item.date_raw,
            "title": item.title,
            "url": item.url,
            # Keep the last known hash when this cycle's fetch failed.
            "hash": new_hash or (old or {}).get("hash"),
        }
        if old is None:
            if seeded and _plan_worth_report(item, windowed, affected, classes):
                changes.append(_plan_record(PLAN_NEW, item, windowed, affected))
        elif new_hash and old.get("hash") and new_hash != old["hash"]:
            changes.append(_plan_record(PLAN_UPDATED, item, windowed, affected))

        new_fingerprint["plans"][item.id] = entry

    # Withdrawn plans: only report ones published recently — older plan
    # pages rotate out of the DSB list on their own.
    recent_cutoff = today - timedelta(days=REMOVED_PLAN_RECENT_DAYS)
    for item_id, old in old_plans.items():
        published = _parse_dsb_datetime(str(old.get("date") or ""))
        published_date = published.date() if published else None
        if published_date is None or published_date < recent_cutoff:
            continue
        changes.append(
            ChangeRecord(
                kind=PLAN_REMOVED,
                item_id=item_id,
                title=str(old.get("title") or item_id),
                url=str(old.get("url") or ""),
                date_raw=str(old.get("date") or ""),
            )
        )

    # ------------------------------------------------------------------- news
    for item in data.news:
        old = old_news.pop(item.id, None)
        new_hash = item.content_hash or None
        entry: dict[str, Any] = {
            "date": item.date_raw,
            "hash": new_hash or (old or {}).get("hash"),
        }
        if old is None:
            if seeded:
                changes.append(
                    ChangeRecord(
                        kind=NEWS_NEW,
                        item_id=item.id,
                        title=item.title,
                        date_raw=item.date_raw,
                        text=item.text or "",
                    )
                )
        elif new_hash and old.get("hash") and new_hash != old["hash"]:
            changes.append(
                ChangeRecord(
                    kind=NEWS_UPDATED,
                    item_id=item.id,
                    title=item.title,
                    date_raw=item.date_raw,
                    text=item.text or "",
                )
            )
        new_fingerprint["news"][item.id] = entry

    # -------------------------------------------------------------- documents
    for item in data.documents:
        old = old_docs.pop(item.id, None)
        entry: dict[str, Any] = {"date": item.date_raw}
        if old is None:
            if seeded:
                changes.append(
                    ChangeRecord(
                        kind=DOCUMENT_NEW,
                        item_id=item.id,
                        title=item.title,
                        url=item.url,
                        date_raw=item.date_raw,
                    )
                )
        new_fingerprint["documents"][item.id] = entry

    return changes, new_fingerprint


def _plan_worth_report(
    item: DSBItem,
    windowed: list[SubstitutionEntry] | None,
    affected: list[SubstitutionEntry],
    classes: list[str],
) -> bool:
    """Decide whether a newly published plan earns a change event.

    Limitation: plans published further ahead than the preview window
    become visible only when their page changes afterwards; the window
    slides past them silently.  Schools publish a few days ahead, which
    the default ``days_ahead`` covers.
    """
    if not item.is_html and classes:
        # Non-HTML plan (e.g. PDF) with class filtering: no way to attribute.
        return False
    if windowed is None:
        # HTML plan whose content could not be loaded this cycle: report
        # with title and link so the change is not lost.
        return True
    if classes:
        return bool(affected)
    return bool(windowed)


def _plan_record(
    kind: str,
    item: DSBItem,
    windowed: list[SubstitutionEntry] | None,
    affected: list[SubstitutionEntry],
) -> ChangeRecord:
    """Build a plan change record; entry count refers to the configured classes."""
    return ChangeRecord(
        kind=kind,
        item_id=item.id,
        title=item.title,
        url=item.url,
        date_raw=item.date_raw,
        entry_count=len(affected) if windowed is not None else None,
        entries=[e.as_dict() for e in affected],
    )


def _plan_entries(
    data: DSBData,
    item: DSBItem,
    first: date,
    last: date,
    classes: list[str],
) -> tuple[list[SubstitutionEntry] | None, list[SubstitutionEntry]]:
    """Window entries of one plan item + the subset affecting the classes.

    ``None`` as first element means: the plan was published but its HTML
    could not be loaded or parsed this cycle.
    """
    parsed = data.plan_results.get(item.id)
    if parsed is None:
        return None, []
    windowed = [e for e in parsed.entries if e.day is not None and first <= e.day <= last]
    if not classes:
        return windowed, windowed
    affected = [e for e in windowed if any(e.matches_class(c) for c in classes)]
    return windowed, affected


# ------------------------------------------------------------ interval helpers


def smart_interval_minutes(now: datetime, base_minutes: int) -> int:
    """Poll interval in minutes for the smart profile at a given local time.

    School hours (Mon–Fri, ``SMART_ACTIVE_START_HOUR``..``SMART_ACTIVE_END_HOUR``)
    poll often, nights and weekends rarely.  The configured interval acts
    as a cap, so a user polling every 10 minutes is never slowed down.
    """
    if now.weekday() >= 5:  # Saturday, Sunday
        candidate = SMART_WEEKEND_INTERVAL_MINUTES
    elif SMART_ACTIVE_START_HOUR <= now.hour < SMART_ACTIVE_END_HOUR:
        candidate = SMART_ACTIVE_INTERVAL_MINUTES
    else:
        candidate = SMART_NIGHT_INTERVAL_MINUTES
    if base_minutes > 0:
        candidate = min(candidate, base_minutes)
    return max(1, candidate)


def next_interval_minutes(
    now: datetime,
    base_minutes: int,
    profile: str,
    consecutive_errors: int,
    jitter: float | None = None,
    rng: Any = None,
) -> int:
    """Full interval computation: profile + error backoff + jitter.

    ``jitter`` is the relative spread (``None`` → :data:`SMART_JITTER`);
    ``rng`` is injectable for tests.  The backoff doubles per consecutive
    error and is capped; a successful poll resets the error counter.
    Jitter applies to the smart profile only — a fixed-profile user chose
    their interval deliberately.
    """
    if profile == POLL_PROFILE_SMART:
        minutes = smart_interval_minutes(now, base_minutes)
        spread = SMART_JITTER if jitter is None else jitter
        if spread > 0 and minutes > 1:
            minutes = minutes * (rng or random.Random()).uniform(1 - spread, 1 + spread)
    else:
        minutes = max(1, base_minutes)

    if consecutive_errors > 0:
        factor = min(float(BACKOFF_FACTOR) ** consecutive_errors, float(BACKOFF_MAX_FACTOR))
        minutes = min(minutes * factor, float(MAX_INTERVAL_CAP_MINUTES))

    return max(1, int(round(minutes)))
