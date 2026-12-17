"""Change-detection and polling-interval tests (no Home Assistant needed).

Run with:  pytest tests/test_changes.py
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest

from custom_components.dsb_vertretungsplan.api import DSBData, DSBItem
from custom_components.dsb_vertretungsplan.changes import (
    MAX_INTERVAL_CAP_MINUTES,
    ChangeRecord,
    detect_changes,
    next_interval_minutes,
)
from custom_components.dsb_vertretungsplan.const import (
    DOCUMENT_NEW,
    FINGERPRINT_STORAGE_VERSION,
    NEWS_NEW,
    NEWS_UPDATED,
    PLAN_NEW,
    PLAN_REMOVED,
    PLAN_UPDATED,
    POLL_PROFILE_FIXED,
    POLL_PROFILE_SMART,
    SMART_ACTIVE_INTERVAL_MINUTES,
    SMART_NIGHT_INTERVAL_MINUTES,
    SMART_WEEKEND_INTERVAL_MINUTES,
)
from custom_components.dsb_vertretungsplan.parser import ParsedPlan, SubstitutionEntry

TODAY = date(2026, 12, 17)  # a Thursday
PLAN_URL = "https://light.dsbcontrol.de/x/subst_001.htm"


# --------------------------------------------------------------------- helpers


def _plan(
    item_id: str = "p1",
    *,
    date_raw: str = "17.12.2026 10:36",
    url: str = PLAN_URL,
    content_hash: str = "h1",
    is_html: bool = True,
    text: str = "",
    ticks: str = "",
) -> DSBItem:
    return DSBItem(
        id=item_id,
        title=f"subst_{item_id}.htm",
        date=datetime(2026, 12, 17, 10, 36),
        date_raw=date_raw,
        url=url,
        is_html=is_html,
        content_hash=content_hash,
        text=text,
        ticks=ticks,
    )


def _entry(
    day: date = TODAY,
    *,
    lesson: str = "1",
    subject: str = "Ma",
    room: str = "",
    classes: str = "08b",
) -> SubstitutionEntry:
    return SubstitutionEntry(
        day=day,
        day_label=day.strftime("%d.%m.%Y"),
        type="Entfall",
        classes=classes,
        lesson=lesson,
        subject=subject,
        room=room,
        raw_text=f"{day.isoformat()}|{lesson}|Entfall|{subject}",
    )


def _data(
    *,
    plans: list[DSBItem] | None = None,
    plan_results: dict[str, ParsedPlan] | None = None,
    news: list[DSBItem] | None = None,
    documents: list[DSBItem] | None = None,
) -> DSBData:
    data = DSBData()
    data.plans = list(plans or [])
    data.plan_results = dict(plan_results or {})
    data.news = list(news or [])
    data.documents = list(documents or [])
    data.plan_days = [TODAY]
    return data


def _detect(
    data: DSBData,
    fingerprint: dict[str, Any] | None = None,
    *,
    classes: list[str] | None = None,
    days_ahead: int = 3,
) -> tuple[list[ChangeRecord], dict[str, Any]]:
    return detect_changes(
        data,
        fingerprint if fingerprint is not None else {},
        classes=classes or [],
        today=TODAY,
        days_ahead=days_ahead,
    )


def _seed(data: DSBData, **kwargs: Any) -> dict[str, Any]:
    """Run the first (seeding) cycle and return the resulting fingerprint."""
    changes, fingerprint = _detect(data, **kwargs)
    assert changes == []
    assert fingerprint["seeded"] is True
    return fingerprint


class _Rng:
    """Injectable RNG for the jitter tests: uniform(lo, hi) scaled by value."""

    def __init__(self, value: float) -> None:
        self._value = value

    def uniform(self, lo: float, hi: float) -> float:
        return lo + (hi - lo) * self._value


# -------------------------------------------------------------- change detection


def test_first_cycle_seeds_silently() -> None:
    data = _data(
        plans=[_plan()],
        plan_results={"p1": ParsedPlan(entries=[_entry()])},
        news=[_plan("n1", content_hash="nh1", text="Schulferien ab Freitag")],
        documents=[_plan("d1", url="https://light.dsbcontrol.de/x/doc.pdf", is_html=False)],
    )
    changes, fingerprint = _detect(data)
    assert changes == []
    assert fingerprint["seeded"] is True
    assert fingerprint["version"] == FINGERPRINT_STORAGE_VERSION
    assert fingerprint["plans"]["p1"]["hash"] == "h1"
    assert fingerprint["news"]["n1"]["hash"] == "nh1"
    assert fingerprint["documents"]["d1"]["date"] == "17.12.2026 10:36"


def test_unchanged_data_is_silent() -> None:
    data = _data(plans=[_plan()], plan_results={"p1": ParsedPlan(entries=[_entry()])})
    fingerprint = _seed(data)
    changes, fingerprint2 = _detect(data, fingerprint)
    assert changes == []
    assert fingerprint2 == fingerprint


def test_new_plan_fires_with_class_filtered_entries() -> None:
    base = _data(plans=[_plan("p1")], plan_results={"p1": ParsedPlan(entries=[_entry()])})
    fingerprint = _seed(base, classes=["08b"])
    data = _data(
        plans=[_plan("p1"), _plan("p2", date_raw="17.12.2026 14:37", content_hash="h2",
                       url="https://light.dsbcontrol.de/x/subst_002.htm")],
        plan_results={
            "p1": ParsedPlan(entries=[_entry()]),
            "p2": ParsedPlan(
                entries=[_entry(classes="05a"), _entry(lesson="5", subject="En", room="1Ku")]
            ),
        },
    )
    changes, fingerprint2 = _detect(data, fingerprint, classes=["08b"])
    assert [c.kind for c in changes] == [PLAN_NEW]
    record = changes[0]
    assert record.item_id == "p2"
    assert record.entry_count == 1
    assert [e["class_list"] for e in record.entries] == [["08b"]]
    assert fingerprint2["plans"]["p2"]["hash"] == "h2"


def test_changed_plan_hash_fires() -> None:
    data = _data(plans=[_plan("p1", content_hash="h1")],
                 plan_results={"p1": ParsedPlan(entries=[_entry()])})
    fingerprint = _seed(data, classes=["08b"])
    updated = _data(
        plans=[_plan("p1", content_hash="h2", date_raw="17.12.2026 15:02")],
        plan_results={"p1": ParsedPlan(entries=[_entry(lesson="2", subject="En")])},
    )
    changes, fingerprint2 = _detect(updated, fingerprint, classes=["08b"])
    assert [c.kind for c in changes] == [PLAN_UPDATED]
    assert changes[0].item_id == "p1"
    assert changes[0].entry_count == 1
    assert fingerprint2["plans"]["p1"]["hash"] == "h2"


def test_ticks_and_date_noise_alone_stay_silent() -> None:
    """The verified production pattern: URL/ticks and stamp drift, bytes stay."""
    data = _data(
        plans=[_plan("p1", content_hash="h1", date_raw="17.12.2026 10:36", ticks="150")],
        plan_results={"p1": ParsedPlan(entries=[_entry()])},
    )
    fingerprint = _seed(data)
    noisy = _data(
        plans=[_plan("p1", content_hash="h1", date_raw="17.12.2026 10:51", ticks="157")],
        plan_results={"p1": ParsedPlan(entries=[_entry()])},
    )
    changes, _ = _detect(noisy, fingerprint)
    assert changes == []


def test_failed_plan_fetch_keeps_the_last_known_hash() -> None:
    data = _data(plans=[_plan("p1", content_hash="h1")],
                 plan_results={"p1": ParsedPlan(entries=[_entry()])})
    fingerprint = _seed(data, classes=["08b"])
    # Fetch failed this cycle: no hash delivered → keep the old one, no event.
    broken = _data(plans=[_plan("p1", content_hash="")], plan_results={})
    changes, fp2 = _detect(broken, fingerprint, classes=["08b"])
    assert changes == []
    assert fp2["plans"]["p1"]["hash"] == "h1"
    # Same content afterwards → still silent.
    changes, _ = _detect(data, fp2, classes=["08b"])
    assert changes == []
    # A real change now arrives → event.
    updated = _data(
        plans=[_plan("p1", content_hash="h2")],
        plan_results={"p1": ParsedPlan(entries=[_entry(lesson="2")])},
    )
    changes, _ = _detect(updated, fp2, classes=["08b"])
    assert [c.kind for c in changes] == [PLAN_UPDATED]


def test_class_filtering_suppresses_unrelated_plans() -> None:
    base = _data(
        plans=[_plan("p1")],
        plan_results={"p1": ParsedPlan(entries=[_entry(classes="08b")])},
    )
    fingerprint = _seed(base, classes=["08b"])
    unrelated = _data(
        plans=[_plan("p1"), _plan("p2", url="https://light.dsbcontrol.de/x/subst_002.htm",
                                   content_hash="h2")],
        plan_results={
            "p1": ParsedPlan(entries=[_entry(classes="08b")]),
            "p2": ParsedPlan(entries=[_entry(classes="05a")]),
        },
    )
    changes, _ = _detect(unrelated, fingerprint, classes=["08b"])
    assert changes == []  # p2 only lists 05a


def test_preview_window_filters_far_future_plans() -> None:
    far = TODAY + timedelta(days=10)
    base = _data(plans=[_plan("p1")], plan_results={"p1": ParsedPlan(entries=[_entry()])})
    fingerprint = _seed(base, classes=["08b"], days_ahead=3)
    data = _data(
        plans=[_plan("p1"), _plan("p2", date_raw="17.12.2026 14:37", content_hash="h2")],
        plan_results={
            "p1": ParsedPlan(entries=[_entry()]),
            "p2": ParsedPlan(entries=[_entry(day=far)]),
        },
    )
    changes, _ = _detect(data, fingerprint, classes=["08b"], days_ahead=3)
    assert changes == []


def test_withdrawn_plan_fires_only_when_recent() -> None:
    recent = _plan("r1", date_raw="17.12.2026 08:00", content_hash="hr")
    old = _plan("o1", date_raw="07.12.2026 08:00", content_hash="ho")
    fingerprint = _seed(_data(plans=[recent, old]))
    changes, _ = _detect(_data(), fingerprint)
    assert [c.kind for c in changes] == [PLAN_REMOVED]
    assert changes[0].item_id == "r1"
    assert changes[0].title == "subst_r1.htm"
    assert changes[0].date_raw == "17.12.2026 08:00"


def test_news_new_and_updated_fire() -> None:
    n1 = _plan("n1", content_hash="nh1", text="Erste Nachricht")
    fingerprint = _seed(_data(news=[n1]))

    n2 = _plan("n2", content_hash="nh2", text="Zweite Nachricht")
    changes, fp2 = _detect(_data(news=[n1, n2]), fingerprint)
    assert [(c.kind, c.item_id) for c in changes] == [(NEWS_NEW, "n2")]
    assert changes[0].text == "Zweite Nachricht"

    # Unchanged → silent.
    changes, fp3 = _detect(_data(news=[n1, _plan("n2", content_hash="nh2",
                                                  text="Zweite Nachricht")]), fp2)
    assert changes == []

    # Edited news item.
    changes, fp4 = _detect(
        _data(news=[n1, _plan("n2", content_hash="nh3", text="Zweite Nachricht (korrigiert)")]),
        fp3,
    )
    assert [(c.kind, c.item_id) for c in changes] == [(NEWS_UPDATED, "n2")]
    assert changes[0].text == "Zweite Nachricht (korrigiert)"
    assert fp4["news"]["n2"]["hash"] == "nh3"


def test_document_new_fires() -> None:
    fingerprint = _seed(_data())
    doc = _plan("d1", url="https://light.dsbcontrol.de/x/halbjahr.pdf", is_html=False)
    changes, fp2 = _detect(_data(documents=[doc]), fingerprint)
    assert [(c.kind, c.item_id, c.url) for c in changes] == [(DOCUMENT_NEW, "d1", doc.url)]
    # Documents have no hash comparison: the same item stays silent.
    changes, _ = _detect(_data(documents=[doc]), fp2)
    assert changes == []


def test_non_html_plan_with_class_filtering_stays_silent() -> None:
    """A PDF plan cannot be attributed to classes → stays quiet when filtered."""
    fingerprint = _seed(_data())
    pdf = _plan("p9", url="https://light.dsbcontrol.de/x/subst_009.pdf",
                is_html=False, content_hash="h9")
    changes, _ = _detect(_data(plans=[pdf]), fingerprint, classes=["08b"])
    assert changes == []
    # Without class filtering, title and link are still reported.
    changes, _ = _detect(_data(plans=[pdf]), fingerprint)
    assert [(c.kind, c.item_id) for c in changes] == [(PLAN_NEW, "p9")]


def test_change_record_roundtrip() -> None:
    record = ChangeRecord(
        kind=PLAN_UPDATED,
        item_id="p1",
        title="subst_001.htm",
        url=PLAN_URL,
        date_raw="17.12.2026 15:02",
        entry_count=1,
        entries=[_entry(lesson="2", subject="En").as_dict()],
    )
    assert ChangeRecord.from_dict(record.as_dict()) == record
    assert record.as_dict()["kind"] == PLAN_UPDATED


# ----------------------------------------------------------------- intervals


@pytest.mark.parametrize(
    ("now", "base", "expected"),
    [
        # Wednesday, school hours → active.
        (datetime(2026, 12, 16, 12, 0), 30, SMART_ACTIVE_INTERVAL_MINUTES),
        # Thursday: before, at and after the active window, late night.
        (datetime(2026, 12, 17, 5, 59), 30, SMART_NIGHT_INTERVAL_MINUTES),
        (datetime(2026, 12, 17, 6, 0), 30, SMART_ACTIVE_INTERVAL_MINUTES),
        (datetime(2026, 12, 17, 21, 59), 30, SMART_ACTIVE_INTERVAL_MINUTES),
        (datetime(2026, 12, 17, 22, 0), 30, SMART_NIGHT_INTERVAL_MINUTES),
        (datetime(2026, 12, 17, 23, 0), 30, SMART_NIGHT_INTERVAL_MINUTES),
        # Weekend wins over the night (base 120 keeps the cap out of the way;
        # the cap itself is shown by the two rows below).
        (datetime(2026, 12, 19, 12, 0), 120, SMART_WEEKEND_INTERVAL_MINUTES),
        (datetime(2026, 12, 20, 3, 0), 120, SMART_WEEKEND_INTERVAL_MINUTES),
        # The configured interval caps the profile — also on weekends.
        (datetime(2026, 12, 19, 12, 0), 30, 30),
        # The configured interval caps the profile.
        (datetime(2026, 12, 17, 12, 0), 3, 3),
        (datetime(2026, 12, 19, 12, 0), 10, 10),
        (datetime(2026, 12, 17, 12, 0), 60, SMART_ACTIVE_INTERVAL_MINUTES),
    ],
)
def test_smart_profile_by_time(now: datetime, base: int, expected: int) -> None:
    # rng pinned to the middle of the jitter band: this matrix asserts exact
    # values; the jitter bounds are tested separately below.
    assert next_interval_minutes(now, base, POLL_PROFILE_SMART, 0, rng=_Rng(0.5)) == expected


def test_fixed_profile_ignores_time_and_jitter() -> None:
    for now in (datetime(2026, 12, 17, 12, 0), datetime(2026, 12, 19, 3, 0)):
        assert next_interval_minutes(now, 30, POLL_PROFILE_FIXED, 0) == 30
        assert next_interval_minutes(now, 30, POLL_PROFILE_FIXED, 0, rng=_Rng(0.0)) == 30


def test_backoff_doubles_and_caps() -> None:
    now = datetime(2026, 12, 17, 12, 0)
    assert next_interval_minutes(now, 30, POLL_PROFILE_FIXED, 0) == 30
    assert next_interval_minutes(now, 30, POLL_PROFILE_FIXED, 1) == 60
    assert next_interval_minutes(now, 30, POLL_PROFILE_FIXED, 2) == 120
    assert next_interval_minutes(now, 30, POLL_PROFILE_FIXED, 3) == 240
    # The factor is capped at ×8 …
    assert next_interval_minutes(now, 30, POLL_PROFILE_FIXED, 9) == 240
    # … and the result at 24 h.
    assert next_interval_minutes(now, 300, POLL_PROFILE_FIXED, 4) == MAX_INTERVAL_CAP_MINUTES


def test_backoff_applies_after_jitter() -> None:
    now = datetime(2026, 12, 17, 12, 0)  # school hours: 5 min base
    assert next_interval_minutes(now, 30, POLL_PROFILE_SMART, 1, rng=_Rng(0.5)) == 10


@pytest.mark.parametrize("value", [0.0, 0.25, 0.5, 0.75, 1.0])
def test_smart_jitter_stays_within_bounds(value: float) -> None:
    now = datetime(2026, 12, 17, 12, 0)  # 5 min base, ±10 % → 4.5 .. 5.5 min
    minutes = next_interval_minutes(now, 30, POLL_PROFILE_SMART, 0, rng=_Rng(value))
    assert 4 <= minutes <= 6
