"""Sensors for DSB Vertretungsplan."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import (
    ATTR_DAYS,
    ATTR_DAYS_AHEAD,
    ATTR_DOCUMENTS,
    ATTR_ENTRIES,
    ATTR_NEWS,
    ATTR_PLAN_DAYS,
    ATTR_PLANS,
    ATTR_PUSH_STATUS,
    ATTR_ROWS,
    DOMAIN,
)
from .coordinator import DSBConfigEntry, DSBCoordinator
from .entity import DSBEntity
from .parser import SubstitutionEntry, normalize_class

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class DSBSensorDescription(SensorEntityDescription):
    """Describes a DSB sensor."""

    value_fn: Callable[[DSBCoordinator], Any]
    attributes_fn: Callable[[DSBCoordinator], dict[str, Any]] | None = None


def _plan_attributes(coordinator: DSBCoordinator) -> dict[str, Any]:
    """Attributes of the main sensor: a small summary only.

    The full entry list of a whole school easily exceeds the 16 kB that
    Home Assistant allows for state attributes, so entries are not exposed
    here. The bundled card fetches them through the websocket command
    `dsb_vertretungsplan/entries`, automations through the action
    `dsb_vertretungsplan.get_entries`.
    """
    first, last = coordinator.window()
    return {
        ATTR_DAYS_AHEAD: coordinator.days_ahead,
        "plan_updated": (
            coordinator.plan_updated_at.isoformat() if coordinator.plan_updated_at else None
        ),
        "from": first.isoformat(),
        "to": last.isoformat(),
        ATTR_PLAN_DAYS: [d.isoformat() for d in coordinator.plan_days()],
        ATTR_DAYS: coordinator.summary(),
        "classes": coordinator.classes_in_window(),
    }


def _plans_attributes(coordinator: DSBCoordinator) -> dict[str, Any]:
    data = coordinator.data
    return {
        ATTR_PLANS: [p.as_dict() for p in data.plans],
        ATTR_PLAN_DAYS: [d.isoformat() for d in data.plan_days],
        "errors": dict(data.plan_errors),
    }


def _push_state(coordinator: DSBCoordinator) -> str:
    """Short state of the experimental push registration."""
    if not coordinator.push_register_enabled:
        return "deaktiviert"
    status = coordinator.push_status or {}
    apip = status.get("apip") or {}
    if apip.get("success") is True:
        return "registriert"
    if not status.get("pushid_set"):
        return "kein_token"
    return "fehler"


def _push_attributes(coordinator: DSBCoordinator) -> dict[str, Any]:
    """Details of the last push registration attempt (see push.py)."""
    status = dict(coordinator.push_status or {})
    status.setdefault("pushid_set", coordinator.push_register_enabled)
    status.setdefault(ATTR_PUSH_STATUS, _push_state(coordinator))
    return status


SENSORS: tuple[DSBSensorDescription, ...] = (
    DSBSensorDescription(
        key="plan",
        translation_key="plan",
        icon="mdi:school-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(c.entries()),
        attributes_fn=_plan_attributes,
    ),
    DSBSensorDescription(
        key="plan_updated",
        translation_key="plan_updated",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda c: c.plan_updated_at,
    ),
    DSBSensorDescription(
        key="plans",
        translation_key="plans",
        icon="mdi:file-table-box-multiple-outline",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: len(c.data.plans),
        attributes_fn=_plans_attributes,
    ),
    DSBSensorDescription(
        key="news",
        translation_key="news",
        icon="mdi:newspaper-variant-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(c.data.news),
        attributes_fn=lambda c: {ATTR_NEWS: [n.as_dict() for n in c.data.news]},
    ),
    DSBSensorDescription(
        key="documents",
        translation_key="documents",
        icon="mdi:file-document-multiple-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda c: len(c.data.documents),
        attributes_fn=lambda c: {ATTR_DOCUMENTS: [d.as_dict() for d in c.data.documents]},
    ),
    DSBSensorDescription(
        key="last_update",
        translation_key="last_update",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.last_success_at,
    ),
    DSBSensorDescription(
        key="last_change",
        translation_key="last_change",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.last_change_at,
    ),
    DSBSensorDescription(
        key="push_status",
        translation_key="push_status",
        icon="mdi:bell-check-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_push_state,
        attributes_fn=_push_attributes,
    ),
    DSBSensorDescription(
        key="last_relay_push",
        translation_key="last_relay_push",
        icon="mdi:cellphone-arrow-down",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda c: c.last_relay_push,
    ),
)


class DSBSensor(DSBEntity, SensorEntity):
    """A DSB sensor."""

    entity_description: DSBSensorDescription

    def __init__(self, coordinator: DSBCoordinator, description: DSBSensorDescription) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the state."""
        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return additional attributes."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self.coordinator)


def _changed(entry: SubstitutionEntry, field: str) -> str:
    """Return a field as "old → new" when the plan marks it as changed."""
    value = getattr(entry, field) or ""
    old = entry.changes.get(field)
    return f"{old} → {value}" if old and value and old != value else value


def _row(entry: SubstitutionEntry) -> str:
    """One entry as a text line: date|lesson|type|subject|room|text."""
    fields = [
        entry.day.isoformat() if entry.day else "",
        entry.lesson,
        entry.type,
        _changed(entry, "subject"),
        _changed(entry, "room"),
        entry.text,
    ]
    return "|".join(
        (f or "").replace("|", "/").replace("\r", " ").replace("\n", " ").strip() for f in fields
    )


class DSBClassSensor(DSBEntity, SensorEntity):
    """Substitutions of one class, entries included.

    Made for devices that can only read a state and its attributes, such as
    an ESPHome display: `rows` holds the entries as plain text lines
    (date|lesson|type|subject|room|text), because ESPHome receives every
    attribute as a string. `entries` has the complete entries, in the same
    format as the action `get_entries`. A single class has few of them, and
    they are not recorded, so the 16 kB limit that keeps entries out of the
    school-wide sensor does not matter here.
    """

    _attr_icon = "mdi:school"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "class_plan"
    # The entries change with every plan; keep them out of the recorder.
    _unrecorded_attributes = frozenset({ATTR_ROWS, ATTR_ENTRIES, ATTR_DAYS})

    def __init__(self, coordinator: DSBCoordinator, class_name: str) -> None:
        super().__init__(coordinator, f"class_{normalize_class(class_name)}")
        self._attr_translation_key = "class_plan"
        self._attr_translation_placeholders = {"class_name": class_name}
        self._class_name = class_name

    @property
    def native_value(self) -> int:
        """Return the number of entries for the class in the window."""
        return len(self.coordinator.entries(self._class_name))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the entries of the class."""
        entries = self.coordinator.entries(self._class_name)
        updated = self.coordinator.plan_updated_at
        return {
            "class_name": self._class_name,
            ATTR_ROWS: "\n".join(_row(e) for e in entries),
            ATTR_ENTRIES: [e.as_dict() for e in entries],
            ATTR_DAYS: [
                {k: v for k, v in day.items() if k != ATTR_ENTRIES}
                for day in self.coordinator.grouped(self._class_name)
            ],
            "plan_updated": updated.isoformat() if updated else None,
        }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DSBConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the sensors: the fixed ones plus one per configured class."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [DSBSensor(coordinator, d) for d in SENSORS]
    class_sensors = [DSBClassSensor(coordinator, c) for c in coordinator.classes]
    entities.extend(class_sensors)
    async_add_entities(entities)

    # Classes removed in the options: remove their sensors as well.
    registry = er.async_get(hass)
    keep = {s.unique_id for s in class_sensors}
    prefix = f"{entry.entry_id}_class_"
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg.domain == "sensor" and reg.platform == DOMAIN and reg.unique_id.startswith(prefix):
            if reg.unique_id not in keep:
                registry.async_remove(reg.entity_id)
