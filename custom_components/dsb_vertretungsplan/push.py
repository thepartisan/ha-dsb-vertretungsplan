"""Experimental push registration against the DSB push endpoints.

The official DSBmobile app binds its FCM registration token to the account
on every login (``GET mobileapi.dsbcontrol.de/authid?...&pushid=<token>``,
decompiled ``p213x5/a.java``) and re-registers the content filters whenever
the token changes (``POST apip.dsbmobile.de/filters``, ``p006a5/i.java`` +
``PushFilterRequest``).  Live probes on 2026-12-17 verified:

* ``authid`` accepts any ``pushid`` value — a fabricated token returned the
  same GUID as an empty one, no version gating either;
* ``apip`` validates SchoolId/Username/PushId as non-empty and answers with
  a JSON envelope, but its TLS certificate has been expired since
  2024-10-25 and the endpoints half-error (500s), so the app's own filter
  POSTs likely fail silently today as well.

What this module reproduces, best-effort:

* **mobileapi side** — the configured push token rides along with every
  ``authid`` login (:class:`api.DSBClient` takes ``push_id`); this part is
  on healthy, certificate-valid infrastructure.
* **apip side** — one ``POST /filters`` per setup in the app's shape
  (``deviceType: 1``), with an optional insecure-TLS mode because of the
  expired certificate.  The outcome is reported verbatim.

Delivery of an actual FCM message to a headless Home Assistant is *not*
possible (no Google Play services transport, and no web-push path is
visible on the DSB side) — this module registers, it does not receive.
The real push bridge is an Android device that relays its notifications
into HA via the ``dsb_vertretungsplan.relay_push`` action, which fires a
``dsb_vertretungsplan_relay_push`` event for the user's automations.

Every attempt is exposed as the diagnostic sensor ``push_status``.
"""

from __future__ import annotations

import logging
from typing import Any

import aiohttp
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.util import dt as dt_util

from .api import USER_AGENT
from .const import (
    APIP_BASE_URL,
    CONF_PUSH_INSECURE_TLS,
    CONF_PUSH_TOKEN,
    PUSH_APP_ID,
    PUSH_DEVICE_TYPE_ANDROID,
)

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20)

# Category name for the filter entries.  The app's category list is not
# directly observable (filters/getFilters currently answers 500); the app
# resources hint at plans/news/posters/ihk.  Best-effort guess, documented.
DEFAULT_FILTER_CATEGORY = "Plans"


def build_filters_body(
    *, username: str, password: str, classes: list[str], push_id: str
) -> dict[str, Any]:
    """Build the ``POST /filters`` body in the shape the Android app sends."""
    filters = [{"name": DEFAULT_FILTER_CATEGORY, "value": cls} for cls in classes]
    return {
        "values": [
            {
                "schoolId": str(username),
                "username": str(username),
                "password": password,
                "filters": filters,
            }
        ],
        "appId": PUSH_APP_ID,
        "pushId": push_id,
        "deviceType": PUSH_DEVICE_TYPE_ANDROID,
    }


async def async_register(coordinator: Any) -> dict[str, Any]:
    """Attempt the filter registration; returns the status dict for the sensor.

    Never raises: every failure mode ends up in the returned status.
    """
    entry = coordinator.config_entry
    username = str(entry.data.get(CONF_USERNAME) or "")
    password = str(entry.data.get(CONF_PASSWORD) or "")
    push_id = str(entry.options.get(CONF_PUSH_TOKEN) or "").strip()
    insecure = bool(entry.options.get(CONF_PUSH_INSECURE_TLS, False))

    status: dict[str, Any] = {
        # The authid login carries the push id when configured (api.py).
        "pushid_set": bool(push_id),
        "filters": {"count": len(coordinator.classes), "names": list(coordinator.classes)},
        "apip": None,
    }

    apip: dict[str, Any] = {
        "attempted_at": dt_util.now().isoformat(),
        "tls": "insecure" if insecure else "verified",
        "http_status": None,
        "success": None,
        "message": "",
    }
    status["apip"] = apip

    if not push_id:
        apip["message"] = (
            "Kein Push-Token konfiguriert — nur die authid-Variante ohne Token aktiv."
        )
        return status

    body = build_filters_body(
        username=username, password=password, classes=coordinator.classes, push_id=push_id
    )
    connector = aiohttp.TCPConnector(ssl=False if insecure else None)
    try:
        async with aiohttp.ClientSession(
            connector=connector,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        ) as session:
            async with session.post(f"{APIP_BASE_URL}/filters", json=body) as resp:
                apip["http_status"] = resp.status
                try:
                    payload = await resp.json(content_type=None)
                except ValueError:
                    payload = None
                if isinstance(payload, dict):
                    apip["success"] = bool(payload.get("success"))
                    apip["message"] = str(payload.get("errorMessage") or "")
                else:
                    apip["message"] = f"HTTP {resp.status} ohne JSON-Antwort"
    except aiohttp.ClientError as err:
        apip["message"] = f"Verbindung zu apip.dsbmobile.de fehlgeschlagen: {err}"

    if apip["success"] is not True and not apip["message"]:
        apip["message"] = f"HTTP {apip['http_status']}"
    if apip["success"] is not True:
        _LOGGER.info(
            "Push-Registrierung (apip): HTTP %s — %s",
            apip["http_status"],
            apip["message"] or "unbekannt",
        )
    return status
