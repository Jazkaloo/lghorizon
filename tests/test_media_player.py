"""Tests for the best-effort data fetches of the LG Horizon media player."""

import logging
from unittest.mock import AsyncMock, MagicMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from custom_components.lghorizon.horizon_lib import (
    LGHorizonApiConnectionError,
    LGHorizonApiUnauthorizedError,
    LGHorizonRunningState,
    LGHorizonSourceType,
)
from pytest_homeassistant.common import MockConfigEntry

from custom_components.lghorizon.const import DOMAIN
from custom_components.lghorizon.media_player import LGHorizonMediaPlayer

API_ERRORS = [
    pytest.param(LGHorizonApiConnectionError("down"), id="connection-error"),
    pytest.param(LGHorizonApiUnauthorizedError("revoked"), id="unauthorized"),
    pytest.param(KeyError("id"), id="malformed-payload-key"),
    pytest.param(TypeError("bad"), id="malformed-payload-type"),
    pytest.param(ValueError("bad"), id="malformed-payload-value"),
]


@pytest.fixture
def player(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> tuple[LGHorizonMediaPlayer, dict, MagicMock]:
    api = MagicMock()
    store: dict = {}
    hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = store
    entity = LGHorizonMediaPlayer(MagicMock(), api, hass, mock_config_entry)
    return entity, store, api


@pytest.mark.parametrize("error", API_ERRORS)
async def test_replay_channel_api_errors_are_logged(
    player, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    entity, store, api = player
    api.get_replay_channels = AsyncMock(side_effect=error)

    with caplog.at_level(logging.WARNING):
        await entity._refresh_replay_channels()

    assert store["replay_channel_ids"] == set()
    assert "Failed to fetch replay channels" in caplog.text


async def test_replay_channel_bugs_are_not_hidden(player) -> None:
    entity, _, api = player
    api.get_replay_channels = AsyncMock(side_effect=AttributeError("bug"))

    with pytest.raises(AttributeError):
        await entity._refresh_replay_channels()


@pytest.mark.parametrize("error", API_ERRORS)
async def test_epg_api_errors_are_logged_and_retried_later(
    player, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    entity, store, api = player
    api.get_epg = AsyncMock(side_effect=error)

    with caplog.at_level(logging.WARNING):
        await entity._refresh_epg()

    assert "epg_fetched_at" not in store
    assert "Failed to refresh EPG data" in caplog.text


async def test_epg_bugs_are_not_hidden(player) -> None:
    entity, _, api = player
    api.get_epg = AsyncMock(side_effect=AttributeError("bug"))

    with pytest.raises(AttributeError):
        await entity._refresh_epg()


@pytest.mark.parametrize("error", API_ERRORS)
async def test_event_detail_api_errors_return_none(
    player, caplog: pytest.LogCaptureFixture, error: Exception
) -> None:
    entity, _, api = player
    api.get_event_detail = AsyncMock(side_effect=error)

    with caplog.at_level(logging.WARNING):
        detail = await entity._get_event_detail("event-1")

    assert detail is None
    assert "Failed to fetch event detail for event-1" in caplog.text


async def test_event_detail_bugs_are_not_hidden(player) -> None:
    entity, _, api = player
    api.get_event_detail = AsyncMock(side_effect=AttributeError("bug"))

    with pytest.raises(AttributeError):
        await entity._get_event_detail("event-1")


async def test_event_detail_is_cached(player) -> None:
    entity, _, api = player
    api.get_event_detail = AsyncMock(return_value="detail")

    assert await entity._get_event_detail("event-1") == "detail"
    assert await entity._get_event_detail("event-1") == "detail"

    api.get_event_detail.assert_awaited_once()


async def test_failed_event_detail_is_not_requested_every_update(
    player, freezer: FrozenDateTimeFactory
) -> None:
    entity, _, api = player
    api.get_event_detail = AsyncMock(side_effect=LGHorizonApiConnectionError("down"))

    for _ in range(30):
        await entity._get_event_detail("event-1")
        freezer.tick(10)
    api.get_event_detail.assert_awaited_once()

    freezer.tick(600)
    await entity._get_event_detail("event-1")
    assert api.get_event_detail.await_count == 2


async def test_only_the_live_picture_is_loaded_again(
    player, freezer: FrozenDateTimeFactory
) -> None:
    entity, _, _ = player
    state = entity._device.device_state
    state.state = LGHorizonRunningState.ONLINE_RUNNING
    state.image = "https://img.example.com/a?x=1"

    state.source_type = LGHorizonSourceType.LINEAR
    first = entity.media_image_url
    assert first.startswith("https://img.example.com/a?x=1&")
    assert entity.media_image_url == first
    freezer.tick(31)
    assert entity.media_image_url != first

    state.source_type = LGHorizonSourceType.NDVR
    assert entity.media_image_url == "https://img.example.com/a?x=1"
