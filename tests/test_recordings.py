"""Tests for the titles of recordings and for playing them."""

from unittest.mock import AsyncMock, MagicMock

from homeassistant.components.media_player import MediaType
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
import pytest


from custom_components.lghorizon.const import DOMAIN
from custom_components.lghorizon.horizon_lib import (
    LGHorizonApiConnectionError,
    LGHorizonRecordingList,
    LGHorizonRecordingSingle,
    LGHorizonShowRecordingList,
)
from custom_components.lghorizon.media_player import LGHorizonMediaPlayer

EPISODE = {
    "id": "rec-1",
    "type": "single",
    "episodeId": "rec-1",
    "title": "Even tot hier",
    "showTitle": "Even tot hier",
    "channelId": "NL_000001",
    "recordingState": "recorded",
    "seasonNumber": 16,
    "episodeNumber": 7,
    "episodeTitle": "Aflevering 7",
    "startTime": "2027-01-02T21:20:00.000Z",
    "duration": 3300,
    "viewState": "notWatched",
    "bookmark": 0,
}


def recording(**changes) -> LGHorizonRecordingSingle:
    return LGHorizonRecordingSingle({**EPISODE, **changes})


@pytest.fixture
async def player(hass: HomeAssistant, mock_config_entry: MockConfigEntry):
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    mock_config_entry.add_to_hass(hass)
    hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {}
    device = MagicMock(play_recording=AsyncMock())
    return LGHorizonMediaPlayer(device, MagicMock(), hass, mock_config_entry)


@pytest.mark.parametrize(
    ("changes", "title", "can_play"),
    [
        pytest.param({}, "S16E07 Aflevering 7", True, id="episode-number"),
        pytest.param({"episodeTitle": None}, "S16E07", True, id="no-episode-title"),
        pytest.param(
            {"episodeNumber": 2027010217, "episodeTitle": "Compilatie"},
            "02-01-2027 Compilatie",
            True,
            id="made-up-number",
        ),
        pytest.param(
            {"episodeNumber": None}, "02-01-2027 Aflevering 7", True, id="no-number"
        ),
        pytest.param(
            {
                "episodeNumber": 2027010217,
                "episodeTitle": "Compilatie",
                "recordingState": "planned",
            },
            "Gepland 02-01-2027 22:20 Compilatie",
            False,
            id="planned",
        ),
        pytest.param(
            {"recordingState": "planned"},
            "Gepland 02-01-2027 22:20 S16E07 Aflevering 7",
            False,
            id="planned-with-number",
        ),
        pytest.param(
            {"recordingState": "ongoing"}, "🔴 S16E07 Aflevering 7", True, id="ongoing"
        ),
        pytest.param(
            {"episodeNumber": None, "episodeTitle": None, "startTime": None},
            "Even tot hier",
            True,
            id="nothing-known",
        ),
    ],
)
async def test_episodes(player, changes: dict, title: str, can_play: bool) -> None:
    player.api.get_show_recordings = AsyncMock(
        return_value=LGHorizonShowRecordingList(
            "Even tot hier", None, [recording(**changes)]
        )
    )

    folder = await player.async_browse_media(MediaType.TVSHOW, "show|NL_000001")

    assert [(c.title, c.can_play) for c in folder.children] == [(title, can_play)]


@pytest.mark.parametrize(
    ("state", "title", "can_play"),
    [
        ("recorded", "Even tot hier", True),
        ("planned", "Gepland 02-01-2027 22:20 Even tot hier", False),
    ],
)
async def test_single_recording(
    player, state: str, title: str, can_play: bool
) -> None:
    player.api.get_all_recordings = AsyncMock(
        return_value=LGHorizonRecordingList([recording(recordingState=state)])
    )

    folder = await player.async_browse_media("recordings", "recordings")

    assert [(c.title, c.can_play) for c in folder.children] == [(title, can_play)]


@pytest.mark.parametrize(
    ("changes", "position"),
    [
        pytest.param({}, 0, id="not-watched"),
        pytest.param(
            {"viewState": "partiallyWatched", "bookmark": 331}, 331000, id="partly"
        ),
        pytest.param(
            {"viewState": "alreadyWatched", "bookmark": 3299}, 0, id="finished"
        ),
        pytest.param(
            {"viewState": "partiallyWatched", "bookmark": 3290}, 0, id="at-the-end"
        ),
        pytest.param(
            {"viewState": "partiallyWatched", "bookmark": None}, 0, id="no-bookmark"
        ),
    ],
)
async def test_play_continues_where_watching_stopped(
    player, changes: dict, position: int
) -> None:
    player.api.get_recording = AsyncMock(return_value=recording(**changes))

    await player.async_play_media(MediaType.EPISODE, "rec-1")

    player._device.play_recording.assert_awaited_once_with("rec-1", position)


async def test_play_starts_at_the_beginning_without_details(player) -> None:
    player.api.get_recording = AsyncMock(side_effect=LGHorizonApiConnectionError)

    await player.async_play_media(MediaType.EPISODE, "rec-1")

    player._device.play_recording.assert_awaited_once_with("rec-1", 0)


async def test_planned_recording_cannot_be_played(player) -> None:
    player.api.get_recording = AsyncMock(
        return_value=recording(recordingState="planned")
    )

    with pytest.raises(ServiceValidationError, match="Even tot hier is planned"):
        await player.async_play_media(MediaType.EPISODE, "rec-1")

    player._device.play_recording.assert_not_awaited()
