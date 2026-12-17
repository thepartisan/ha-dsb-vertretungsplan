"""Tests for the experimental push registration (push.py).

The apip.dsbmobile.de endpoints are only probed here through mocks — the
live behaviour is documented in the repository notes (cert expired since
2024-10-25, endpoints answering 500) and covered by scripts/dsb_probe.py.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from custom_components.dsb_vertretungsplan.const import (
    APIP_BASE_URL,
    PUSH_APP_ID,
    PUSH_DEVICE_TYPE_ANDROID,
)
from custom_components.dsb_vertretungsplan.push import (
    DEFAULT_FILTER_CATEGORY,
    async_register,
    build_filters_body,
)


def _coordinator(**overrides: Any) -> Any:
    options: dict[str, Any] = {
        "push_token": "token-abc",
        "push_insecure_tls": False,
    }
    options.update(overrides.pop("options", {}))
    return SimpleNamespace(
        config_entry=SimpleNamespace(data={"username": "123456", "password": "secret"}, options=options),
        classes=overrides.pop("classes", ["08b", "05a"]),
    )


def test_build_filters_body_matches_the_app_shape() -> None:
    body = build_filters_body(
        username="123456", password="secret", classes=["08b", "05a"], push_id="token-abc"
    )
    assert body == {
        "values": [
            {
                "schoolId": "123456",
                "username": "123456",
                "password": "secret",
                "filters": [
                    {"name": DEFAULT_FILTER_CATEGORY, "value": "08b"},
                    {"name": DEFAULT_FILTER_CATEGORY, "value": "05a"},
                ],
            }
        ],
        "appId": PUSH_APP_ID,
        "pushId": "token-abc",
        "deviceType": PUSH_DEVICE_TYPE_ANDROID,
    }
    assert PUSH_APP_ID == "de.heinekingmedia.dsbmobile"
    assert APIP_BASE_URL == "https://apip.dsbmobile.de"


async def test_register_without_token_makes_no_request() -> None:
    coord = _coordinator(options={"push_token": ""})
    with patch("custom_components.dsb_vertretungsplan.push.aiohttp.ClientSession") as session_cls:
        status = await async_register(coord)
    assert session_cls.call_count == 0
    assert status["pushid_set"] is False
    assert "Kein Push-Token" in (status["apip"]["message"] or "")
    assert status["filters"]["names"] == ["08b", "05a"]


async def test_register_reports_the_server_envelope() -> None:
    class _FakeResponse:
        status = 200

        async def json(self, content_type: str | None = None) -> dict[str, Any]:
            return {
                "success": False,
                "payload": False,
                "statusCode": 400,
                "errorMessage": "Error while saving filters",
            }

    # ClientSession(...) must return an async context manager synchronously,
    # so the class mock is a plain MagicMock with an AsyncMock __aenter__.
    resp_ctx = MagicMock()
    resp_ctx.__aenter__ = AsyncMock(return_value=_FakeResponse())
    session = MagicMock()
    session.post.return_value = resp_ctx
    session_cls = MagicMock()
    session_cls.return_value.__aenter__ = AsyncMock(return_value=session)

    coord = _coordinator()
    with (
        patch("custom_components.dsb_vertretungsplan.push.aiohttp.ClientSession", session_cls),
        patch("custom_components.dsb_vertretungsplan.push.aiohttp.TCPConnector"),
    ):
        status = await async_register(coord)

    assert status["pushid_set"] is True
    apip = status["apip"]
    assert apip["http_status"] == 200
    assert apip["success"] is False
    assert apip["message"] == "Error while saving filters"
    assert apip["tls"] == "verified"

    # The request went to the right place with the app's body.
    # (session.post() is called synchronously and returns an async context
    # manager, so the call is on call_args, not await_args.)
    post_args = session.post.call_args
    assert post_args.args[0] == f"{APIP_BASE_URL}/filters"
    body = post_args.kwargs["json"]
    assert body["pushId"] == "token-abc"
    assert body["deviceType"] == PUSH_DEVICE_TYPE_ANDROID


async def test_register_connection_failure_is_captured() -> None:
    import aiohttp

    session_cls = MagicMock()
    session_cls.return_value.__aenter__ = AsyncMock(
        side_effect=aiohttp.ClientConnectionError("boom")
    )

    coord = _coordinator(options={"push_insecure_tls": True})
    with (
        patch("custom_components.dsb_vertretungsplan.push.aiohttp.ClientSession", session_cls),
        patch("custom_components.dsb_vertretungsplan.push.aiohttp.TCPConnector"),
    ):
        status = await async_register(coord)

    apip = status["apip"]
    assert apip["http_status"] is None
    assert apip["success"] is None
    assert "fehlgeschlagen" in apip["message"]
    assert apip["tls"] == "insecure"
