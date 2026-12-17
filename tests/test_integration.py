"""Integration tests: config flow, entities, action, error handling.

Run with:  pytest tests/   (needs pytest-homeassistant-custom-component)
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.dsb_vertretungsplan.api import DSBAuthError, DSBConnectionError, DSBItem
from custom_components.dsb_vertretungsplan.const import (
    ATTR_CONFIG_ENTRY,
    CONF_CLASSES,
    CONF_DAYS_AHEAD,
    CONF_POLL_PROFILE,
    CONF_PUSH_INSECURE_TLS,
    CONF_PUSH_REGISTER,
    CONF_PUSH_TOKEN,
    CONF_SCAN_INTERVAL_MINUTES,
    DOMAIN,
    EVENT_CHANGE,
    EVENT_RELAY_PUSH,
    PLAN_NEW,
    POLL_PROFILE_FIXED,
    POLL_PROFILE_SMART,
    SERVICE_GET_ENTRIES,
    SERVICE_RELAY_PUSH,
)

PLAN = "sensor.dsbmobile_123456_substitution_plan"


def _entry(
    days_ahead: int = 3,
    classes: list[str] | None = None,
    extra_options: dict[str, Any] | None = None,
) -> MockConfigEntry:
    options = {CONF_DAYS_AHEAD: days_ahead, CONF_SCAN_INTERVAL_MINUTES: 30}
    if classes is not None:
        options[CONF_CLASSES] = classes
    if extra_options:
        options.update(extra_options)
    return MockConfigEntry(
        domain=DOMAIN,
        title="DSBmobile 123456",
        unique_id="123456",
        data={CONF_USERNAME: "123456", CONF_PASSWORD: "secret"},
        options=options,
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_config_flow_success(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: " 123456 ", CONF_PASSWORD: "secret"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "DSBmobile 123456"
    assert result["data"] == {CONF_USERNAME: "123456", CONF_PASSWORD: "secret"}
    assert result["options"] == {CONF_DAYS_AHEAD: 3, CONF_SCAN_INTERVAL_MINUTES: 30}
    assert result["result"].unique_id == "123456"


@pytest.mark.parametrize(
    ("error", "expected"),
    [(DSBAuthError("nope"), "invalid_auth"), (DSBConnectionError("down"), "cannot_connect")],
)
async def test_config_flow_errors(
    hass: HomeAssistant, mock_client: AsyncMock, error: Exception, expected: str
) -> None:
    mock_client.async_login.side_effect = error
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "123456", CONF_PASSWORD: "x"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}


async def test_plan_sensor(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    await _setup(hass, _entry())
    state = hass.states.get(PLAN)
    assert state is not None
    assert state.state == "3"  # all entries of the next 3 days, whole school
    attrs = state.attributes
    assert attrs["days_ahead"] == 3
    assert "entries" not in attrs  # kept small, see websocket command
    assert attrs["classes"] == ["05a", "08a", "08b", "08c"]
    assert len(attrs["days"]) == 2
    assert attrs["days"][0]["count"] == 2
    assert attrs["days"][0]["info"] == ["Kein Mensabetrieb"]
    assert "entries" not in attrs["days"][0]
    assert attrs["days"][1]["count"] == 1

    calendar = hass.states.get("calendar.dsbmobile_123456_substitution_plan")
    assert calendar.state == "on"
    assert calendar.attributes["message"] == "08b · 3. Std · Entfall · Ma"

    assert hass.states.get("sensor.dsbmobile_123456_plans").state == "1"
    expected = dt_util.as_utc(datetime(2026, 10, 19, 7, 30, tzinfo=dt_util.get_default_time_zone()))
    assert hass.states.get("sensor.dsbmobile_123456_plan_updated").state == expected.isoformat()


async def test_days_ahead_option_limits_window(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    await _setup(hass, _entry(days_ahead=1))
    state = hass.states.get(PLAN)
    assert state.state == "2"
    assert len(state.attributes["days"]) == 1


async def test_get_entries_action(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    await _setup(hass, _entry())

    result = await hass.services.async_call(
        DOMAIN, SERVICE_GET_ENTRIES, {"class_name": "8b"}, blocking=True, return_response=True
    )
    assert result["count"] == 2  # "08b" today and "08abc" tomorrow
    assert result["entries"][1]["class_list"] == ["08a", "08b", "08c"]
    assert result["entries"][1]["changes"] == {"room": "Ph2"}
    assert [e["classes"] for e in result["entries"]] == ["08b", "08abc"]
    assert [d["count"] for d in result["days"]] == [1, 1]

    result = await hass.services.async_call(
        DOMAIN,
        SERVICE_GET_ENTRIES,
        {"class_name": "05a", "days_ahead": 1},
        blocking=True,
        return_response=True,
    )
    assert result["count"] == 1
    assert len(result["days"]) == 1

    result = await hass.services.async_call(
        DOMAIN, SERVICE_GET_ENTRIES, {}, blocking=True, return_response=True
    )
    assert result["count"] == 3


async def test_get_entries_without_entry(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    entry = _entry()
    await _setup(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, SERVICE_GET_ENTRIES, {}, blocking=True, return_response=True
        )


async def test_update_failure_keeps_data_and_marks_unavailable(
    hass: HomeAssistant, mock_client: AsyncMock, freezer: FrozenDateTimeFactory
) -> None:
    # Noon: the ticks below must not cross midnight, or today's entries drop out.
    freezer.move_to(dt_util.now().replace(hour=12, minute=0))
    await _setup(hass, _entry())
    assert hass.states.get(PLAN).state == "3"

    # Next poll fails: the sensor must NOT fall back to 0.
    mock_client.async_get_data.side_effect = DSBConnectionError("timeout")
    freezer.tick(timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(PLAN).state == STATE_UNAVAILABLE

    # Recovery. The failed poll set the doubled interval (60 min — the
    # fixed-profile error backoff), so the retry comes no earlier than
    # 12:00 + 31 min + 60 min; tick past that.
    mock_client.async_get_data.side_effect = None
    freezer.tick(timedelta(minutes=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(PLAN).state == "3"


async def test_auth_failure_starts_reauth(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    mock_client.async_get_data.side_effect = DSBAuthError("bad")
    entry = _entry()
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == "reauth"


async def test_options_reload(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    entry = _entry()
    await _setup(hass, entry)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DAYS_AHEAD: 1, CONF_SCAN_INTERVAL_MINUTES: 10}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # The options flow now persists every option (defaults included).
    assert entry.options == {
        CONF_DAYS_AHEAD: 1,
        CONF_SCAN_INTERVAL_MINUTES: 10,
        CONF_CLASSES: [],
        CONF_POLL_PROFILE: POLL_PROFILE_FIXED,
        CONF_PUSH_REGISTER: False,
        CONF_PUSH_TOKEN: "",
        CONF_PUSH_INSECURE_TLS: False,
    }
    assert hass.states.get(PLAN).state == "2"
    assert entry.runtime_data.update_interval == timedelta(minutes=10)


async def test_unload(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    entry = _entry()
    await _setup(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_card_is_served_and_registered_as_resource(
    hass: HomeAssistant, mock_client: AsyncMock, hass_client
) -> None:
    """The bundled card is served by HA and registered as a Lovelace resource."""
    from homeassistant.components.lovelace import LOVELACE_DATA

    from custom_components.dsb_vertretungsplan.const import CARD_URL

    await _setup(hass, _entry())
    resources = hass.data[LOVELACE_DATA].resources
    ours = [r for r in resources.async_items() if r["url"].startswith(CARD_URL)]
    assert len(ours) == 1
    assert ours[0]["type"] == "module"
    assert ours[0]["url"].endswith("?v=" + _manifest_version())

    client = await hass_client()
    response = await client.get(CARD_URL)
    assert response.status == 200
    assert "Cache-Control" in response.headers
    body = await response.text()
    assert "customElements.define(CARD_TAG, DsbVertretungsplanCard)" in body
    assert hass.states.get(PLAN).attributes["plan_updated"] is not None


async def test_card_resource_is_updated_not_duplicated(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    """A stale resource entry from an older version is updated in place."""
    from homeassistant.components.lovelace import LOVELACE_DATA
    from homeassistant.setup import async_setup_component

    from custom_components.dsb_vertretungsplan.const import CARD_URL

    assert await async_setup_component(hass, "lovelace", {})
    resources = hass.data[LOVELACE_DATA].resources
    await resources.async_load()
    resources.loaded = True
    await resources.async_create_item({"res_type": "module", "url": f"{CARD_URL}?v=0.0.1"})
    await resources.async_create_item({"res_type": "js", "url": f"{CARD_URL}?v=0.0.2"})
    await resources.async_create_item({"res_type": "module", "url": "/hacsfiles/other.js"})

    await _setup(hass, _entry())
    items = resources.async_items()
    ours = [r for r in items if r["url"].startswith(CARD_URL)]
    assert len(ours) == 1
    assert ours[0]["url"] == f"{CARD_URL}?v={_manifest_version()}"
    assert ours[0]["type"] == "module"
    assert any(r["url"] == "/hacsfiles/other.js" for r in items)


async def test_card_falls_back_to_extra_script_in_yaml_mode(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    """With YAML managed resources the card is loaded as an extra script."""
    from homeassistant.components.frontend import DATA_EXTRA_JS_URL_ES5, DATA_EXTRA_MODULE_URL
    from homeassistant.setup import async_setup_component

    from custom_components.dsb_vertretungsplan.const import CARD_URL

    assert await async_setup_component(hass, "lovelace", {"lovelace": {"mode": "yaml"}})
    await _setup(hass, _entry())
    urls = {u.split("?")[0] for u in hass.data[DATA_EXTRA_MODULE_URL].urls}
    legacy = {u.split("?")[0] for u in hass.data[DATA_EXTRA_JS_URL_ES5].urls}
    assert CARD_URL in urls
    assert CARD_URL in legacy


def _manifest_version() -> str:
    import json
    from pathlib import Path

    manifest = Path(__file__).parents[1] / "custom_components/dsb_vertretungsplan/manifest.json"
    return json.loads(manifest.read_text())["version"]


async def test_websocket_entries(
    hass: HomeAssistant, mock_client: AsyncMock, hass_ws_client
) -> None:
    """The card's websocket command returns filtered entries."""
    await _setup(hass, _entry(classes=["08b"]))
    ws = await hass_ws_client(hass)

    await ws.send_json(
        {"id": 1, "type": "dsb_vertretungsplan/entries", "entity_id": PLAN, "class_name": "8b"}
    )
    msg = await ws.receive_json()
    assert msg["success"]
    assert msg["result"]["count"] == 2
    assert [d["count"] for d in msg["result"]["days"]] == [1, 1]
    assert msg["result"]["classes"] == ["05a", "08a", "08b", "08c"]
    assert msg["result"]["plan_updated"] is not None

    # The card may point at a class sensor just as well.
    await ws.send_json(
        {
            "id": 2,
            "type": "dsb_vertretungsplan/entries",
            "entity_id": CLASS_08B,
            "class_name": "08b",
        }
    )
    msg = await ws.receive_json()
    assert msg["success"]
    assert msg["result"]["count"] == 2

    await ws.send_json({"id": 3, "type": "dsb_vertretungsplan/entries", "entity_id": "sensor.nope"})
    msg = await ws.receive_json()
    assert not msg["success"]
    assert msg["error"]["code"] == "not_found"


async def test_attributes_stay_small_for_big_school(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    """Even hundreds of entries must not push attributes over HA's 16 kB limit."""
    import json
    from datetime import date

    from custom_components.dsb_vertretungsplan.parser import SubstitutionEntry

    data = mock_client.async_get_data.return_value
    today = date.today()
    data.entries = [
        SubstitutionEntry(
            day=today,
            day_label="heute",
            type="Vertretung",
            classes=f"{g:02d}{c}",
            lesson=str(i % 10),
            subject="Mathematik",
            room="A123",
            substitute="Mustermann",
            teacher="Musterfrau",
            text="Aufgaben stehen in Moodle bereit",
            changes={"room": "B456", "subject": "Deutsch"},
            columns={"Art": "Vertretung", "Klasse(n)": f"{g:02d}{c}"},
            raw_text="Vertretung ...",
        )
        for i, (g, c) in enumerate(
            (g, c) for g in range(5, 13) for c in "abcdef" for _ in range(10)
        )
    ]
    await _setup(hass, _entry(classes=["08b"]))
    state = hass.states.get(PLAN)
    assert state.state == "480"
    assert len(json.dumps(dict(state.attributes))) < 4000
    state = hass.states.get(CLASS_08B)  # one class: 10 entries, all fields
    assert state.state == "10"
    assert len(json.dumps(dict(state.attributes), ensure_ascii=False)) < 8000


CLASS_08B = "sensor.dsbmobile_123456_substitutions_08b"
CLASS_05A = "sensor.dsbmobile_123456_substitutions_5a"


async def test_class_sensors(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    """One sensor per configured class, entries included (for displays)."""
    await _setup(hass, _entry(classes=["08b", "5a"]))
    today = dt_util.now().date()
    tomorrow = today + timedelta(days=1)

    state = hass.states.get(CLASS_08B)
    assert state is not None
    assert state.state == "2"  # own entry today + merged class 08abc tomorrow
    attrs = state.attributes
    assert attrs["class_name"] == "08b"
    assert attrs["rows"] == (
        f"{today.isoformat()}|3|Entfall|Ma||\n"  # date|lesson|type|subject|room|text
        f"{tomorrow.isoformat()}|6|Raum-Vtr.|Ph|Ph2 → Ph1|"
    )
    # complete entries, the same format as the action
    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_GET_ENTRIES,
        {"class_name": "08b"},
        blocking=True,
        return_response=True,
    )
    assert attrs["entries"] == response["entries"]
    assert attrs["entries"][0]["teacher"] == "Müller"
    assert attrs["entries"][1]["classes"] == "08abc"
    assert attrs["entries"][1]["changes"] == {"room": "Ph2"}
    assert [d["count"] for d in attrs["days"]] == [1, 1]
    assert attrs["days"][0]["info"] == ["Kein Mensabetrieb"]
    assert "entries" not in attrs["days"][0]
    assert attrs["plan_updated"] is not None

    state = hass.states.get(CLASS_05A)
    assert state.state == "1"
    assert state.attributes["rows"] == f"{today.isoformat()}|1|Vertretung|De||"


async def test_class_sensors_follow_options(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    """Classes added in the options get a sensor; removed ones lose it."""
    entry = _entry()
    await _setup(hass, entry)
    assert hass.states.get(CLASS_08B) is None

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_DAYS_AHEAD: 3,
            CONF_SCAN_INTERVAL_MINUTES: 30,
            CONF_CLASSES: [" 08b ", "", "8b", "5a"],
        },
    )
    await hass.async_block_till_done()
    assert entry.options[CONF_CLASSES] == ["08b", "5a"]  # trimmed, 8b = 08b
    assert hass.states.get(CLASS_08B).state == "2"
    assert hass.states.get(CLASS_05A).state == "1"

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_DAYS_AHEAD: 3, CONF_SCAN_INTERVAL_MINUTES: 30, CONF_CLASSES: ["5a"]},
    )
    await hass.async_block_till_done()
    assert hass.states.get(CLASS_08B) is None
    assert er.async_get(hass).async_get(CLASS_08B) is None
    assert hass.states.get(CLASS_05A).state == "1"


async def test_last_class_can_be_removed(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    """The frontend omits an emptied list; the old classes must not come back."""
    entry = _entry(classes=["08b"])
    await _setup(hass, entry)
    assert hass.states.get(CLASS_08B) is not None

    result = await hass.config_entries.options.async_init(entry.entry_id)
    key = next(k for k in result["data_schema"].schema if k == CONF_CLASSES)
    assert key.description == {"suggested_value": ["08b"]}  # still shown in the form
    await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_DAYS_AHEAD: 3, CONF_SCAN_INTERVAL_MINUTES: 30}
    )
    await hass.async_block_till_done()
    assert entry.options[CONF_CLASSES] == []
    assert er.async_get(hass).async_get(CLASS_08B) is None


# ------------------------------------ change detection + relay push + push status


def _state_for(hass: HomeAssistant, entry: MockConfigEntry, suffix: str) -> Any | None:
    """Return the state of the entry's sensor whose unique_id ends with suffix."""
    reg = er.async_get(hass)
    for reg_entry in er.async_entries_for_config_entry(reg, entry.entry_id):
        if str(reg_entry.unique_id).endswith(suffix):
            return hass.states.get(reg_entry.entity_id)
    return None


async def test_options_reach_the_coordinator(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    entry = _entry(classes=["08b"], extra_options={CONF_POLL_PROFILE: POLL_PROFILE_SMART})
    await _setup(hass, entry)
    coordinator = entry.runtime_data
    assert coordinator.classes == ["08b"]
    assert coordinator.poll_profile == POLL_PROFILE_SMART
    assert coordinator.push_register_enabled is False
    # Change detection is always on; the first cycle seeds the fingerprint
    # silently, so there is no change timestamp — and no pending attribute.
    assert coordinator.last_change_at is None
    assert "pending_notifications" not in hass.states.get(PLAN).attributes
    # The smart profile never exceeds the configured interval (+ jitter margin).
    minutes = coordinator.update_interval.total_seconds() / 60
    assert 1 <= minutes <= 33


async def test_change_event_fires_on_a_new_plan(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    """A plan that was not in the fingerprint fires exactly one event."""
    entry = _entry()
    await _setup(hass, entry)  # seeds the sample data silently

    events: list[Any] = []
    hass.bus.async_listen(EVENT_CHANGE, lambda event: events.append(event))

    data = mock_client.async_get_data.return_value
    data.plans.append(
        DSBItem(
            id="99",
            title="subst_099.htm",
            date=datetime(2026, 12, 17, 10, 37),
            date_raw="17.12.2026 10:37",
            url="https://light.dsbcontrol.de/x/subst_099.htm",
            is_html=True,
            content_hash="hash-neu",
        )
    )
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert len(events) == 1
    payload = events[0].data
    assert payload["kind"] == PLAN_NEW
    assert payload["item_id"] == "99"
    assert payload["config_entry"] == entry.entry_id
    assert payload["source"] == "poll"
    assert entry.runtime_data.last_change_at is not None
    state = _state_for(hass, entry, "last_change")
    assert state is not None
    assert state.state not in (STATE_UNAVAILABLE, "unknown")


async def test_relay_push_fires_an_event_and_deduplicates(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    entry = _entry()
    await _setup(hass, entry)

    events: list[Any] = []
    hass.bus.async_listen(EVENT_RELAY_PUSH, lambda event: events.append(event))

    first = {
        "title": "Neue Vertretungen 08b",
        "message": "1. Std: Mathe → Entfall",
        "url": "https://light.dsbcontrol.de/x.htm",
    }
    await hass.services.async_call(DOMAIN, SERVICE_RELAY_PUSH, first, blocking=True)
    await hass.async_block_till_done()
    assert len(events) == 1
    payload = events[0].data
    assert payload["title"] == "Neue Vertretungen 08b"
    assert payload["message"] == "1. Std: Mathe → Entfall"
    assert payload["url"] == "https://light.dsbcontrol.de/x.htm"
    assert payload["source"] == "relay"
    assert payload["config_entry"] == entry.entry_id
    # The coordinator attribute is set immediately; the diagnostic sensor
    # re-renders with the next poll (its lag is not asserted here).
    assert entry.runtime_data.last_relay_push is not None

    # Identical title+message+link within two minutes → dropped.
    await hass.services.async_call(DOMAIN, SERVICE_RELAY_PUSH, first, blocking=True)
    await hass.async_block_till_done()
    assert len(events) == 1

    # Different content goes through.
    await hass.services.async_call(
        DOMAIN,
        SERVICE_RELAY_PUSH,
        {"title": "Neue Vertretungen 08b", "message": "2. Std: Kunst → Verlegung"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert len(events) == 2


async def test_relay_push_unknown_entry(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    await _setup(hass, _entry())
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RELAY_PUSH,
            {"title": "x", ATTR_CONFIG_ENTRY: "nonexistent"},
            blocking=True,
        )


def _push_status(
    *, http_status: int | None, success: bool | None, message: str, pushid_set: bool
) -> dict[str, Any]:
    """Build the status dict that push.async_register returns."""
    return {
        "pushid_set": pushid_set,
        "filters": {"count": 0, "names": []},
        "apip": {
            "attempted_at": "2026-12-17T12:00:00+00:00",
            "tls": "verified",
            "http_status": http_status,
            "success": success,
            "message": message,
        },
    }


async def test_push_status_sensor_registriert(
    hass: HomeAssistant, mock_client: AsyncMock
) -> None:
    entry = _entry(extra_options={CONF_PUSH_REGISTER: True, CONF_PUSH_TOKEN: "token-abc"})
    status = _push_status(http_status=200, success=True, message="", pushid_set=True)
    with patch(
        "custom_components.dsb_vertretungsplan.push.async_register",
        new=AsyncMock(return_value=status),
    ):
        await _setup(hass, entry)
    state = _state_for(hass, entry, "push_status")
    assert state is not None
    assert state.state == "registriert"
    assert state.attributes["pushid_set"] is True
    assert state.attributes["apip"]["http_status"] == 200


async def test_push_status_sensor_ohne_token(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    entry = _entry(extra_options={CONF_PUSH_REGISTER: True})
    status = _push_status(
        http_status=None,
        success=None,
        pushid_set=False,
        message="Kein Push-Token konfiguriert — nur die authid-Variante ohne Token aktiv.",
    )
    with patch(
        "custom_components.dsb_vertretungsplan.push.async_register",
        new=AsyncMock(return_value=status),
    ):
        await _setup(hass, entry)
    state = _state_for(hass, entry, "push_status")
    assert state is not None
    assert state.state == "kein_token"


async def test_push_status_sensor_deaktiviert(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    entry = _entry()
    await _setup(hass, entry)
    state = _state_for(hass, entry, "push_status")
    assert state is not None
    assert state.state == "deaktiviert"
    assert state.attributes["pushid_set"] is False
