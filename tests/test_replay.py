"""Tests for watching programmes that were on TV."""

import datetime as dt
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.components.media_player import BrowseError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.lghorizon.button import LGHorizonStartOverButton
from custom_components.lghorizon.const import DOMAIN
from custom_components.lghorizon.horizon_lib import (
    LGHorizonApiConnectionError,
    LGHorizonChannel,
    LGHorizonSourceType,
)
from custom_components.lghorizon.horizon_lib.lghorizon_models import (
    LGHorizonEpg,
    LGHorizonEpgEntry,
    LGHorizonEpgEvent,
)
from custom_components.lghorizon.media_player import LGHorizonMediaPlayer

WEEK = 7 * 24 * 3600
# 10:30 in Amsterdam
NOW = dt.datetime(2027, 1, 1, 9, 30, tzinfo=dt.UTC)


def channel(number: int, name: str) -> LGHorizonChannel:
    return LGHorizonChannel(
        {"id": f"NL_{number}", "name": name, "logicalChannelNumber": str(number)}
    )


@pytest.fixture
def now():
    with patch("homeassistant.util.dt.utcnow", return_value=NOW) as utcnow:
        yield utcnow


@pytest.fixture
async def player(hass: HomeAssistant, mock_config_entry: MockConfigEntry, now):
    """A player whose guide has a programme every hour, across the parts."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    mock_config_entry.add_to_hass(hass)
    hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {}

    async def segment(start: dt.datetime) -> LGHorizonEpg:
        # The programme that runs at the start is also in the part before it
        events = [
            {
                "id": f"event-{begin:%d%H}",
                "title": f"Show {begin:%d%H}",
                "startTime": int(begin.timestamp()),
                "endTime": int(begin.timestamp()) + 3600,
            }
            for begin in (start + dt.timedelta(hours=h) for h in range(-1, 6))
        ]
        return LGHorizonEpg([LGHorizonEpgEntry({"channelId": "NL_1", "events": events})])

    api = MagicMock()
    api.get_replay_duration = lambda ch: WEEK if ch.id == "NL_1" else 0
    api.allows_start_over = MagicMock(return_value=True)
    api.get_epg_segment = AsyncMock(side_effect=segment)
    device = MagicMock(play_replay=AsyncMock(), play_recording=AsyncMock())
    entity = LGHorizonMediaPlayer(device, api, hass, mock_config_entry)
    entity._channels = {
        ch.id: ch for ch in (channel(1, "NPO 1"), channel(61, "BBC One"))
    }
    return entity


async def test_folder_is_only_there_with_replay(player) -> None:
    root = await player.async_browse_media()
    assert [child.title for child in root.children] == [
        "Opnames",
        "Kanalen",
        "Terugkijken",
    ]

    player.api.get_replay_duration = lambda ch: 0
    root = await player.async_browse_media()
    assert [child.title for child in root.children] == ["Opnames", "Kanalen"]


async def test_only_channels_with_replay(player) -> None:
    folder = await player.async_browse_media("replay_channels", "replay_channels")

    (npo,) = folder.children
    assert (npo.title, npo.can_play, npo.can_expand) == ("NPO 1", False, True)


async def test_days(player) -> None:
    folder = await player.async_browse_media("replay_channel", "NL_1")

    assert [child.title for child in folder.children] == [
        "Vandaag",
        "Gisteren",
        "wo 30-12",
        "di 29-12",
        "ma 28-12",
        "zo 27-12",
        "za 26-12",
        "vr 25-12",
    ]
    assert folder.children[1].media_content_id == "NL_1|2026-12-31"
    player.api.get_epg_segment.assert_not_awaited()


async def test_yesterday_is_a_whole_local_day(player) -> None:
    folder = await player.async_browse_media("replay_day", "NL_1|2026-12-31")

    assert folder.title == "NPO 1 - Gisteren"
    assert len(folder.children) == 24
    assert folder.children[0].title == "00:00 Show 3023"
    assert folder.children[-1].title == "23:00 Show 3122"
    assert folder.children[-1].media_content_id == "NL_1|event-3122"
    assert folder.children[-1].media_content_type == "replay"
    assert player.api.get_epg_segment.await_count == 5


async def test_today_stops_at_the_current_programme(player) -> None:
    folder = await player.async_browse_media("replay_day", "NL_1|2027-01-01")

    assert folder.children[-1].title == "10:00 Show 0109 (nu bezig)"
    assert folder.children[-2].title == "09:00 Show 0108"

    player.api.allows_start_over.return_value = False
    folder = await player.async_browse_media("replay_day", "NL_1|2027-01-01")
    assert folder.children[-1].title == "09:00 Show 0108"


async def test_oldest_day_stops_at_what_is_still_available(player) -> None:
    folder = await player.async_browse_media("replay_day", "NL_1|2026-12-25")

    assert folder.children[0].title == "11:00 Show 2510"


async def test_past_parts_are_downloaded_once(player, now) -> None:
    await player.async_browse_media("replay_day", "NL_1|2026-12-31")
    player.api.get_epg_segment.reset_mock()
    now.return_value = NOW + dt.timedelta(hours=2)
    await player.async_browse_media("replay_day", "NL_1|2026-12-31")
    player.api.get_epg_segment.assert_not_awaited()


async def test_current_part_is_refreshed_every_hour(player, now) -> None:
    await player.async_browse_media("replay_day", "NL_1|2027-01-01")
    player.api.get_epg_segment.reset_mock()
    await player.async_browse_media("replay_day", "NL_1|2027-01-01")
    player.api.get_epg_segment.assert_not_awaited()
    now.return_value = NOW + dt.timedelta(hours=1, minutes=1)
    await player.async_browse_media("replay_day", "NL_1|2027-01-01")
    player.api.get_epg_segment.assert_awaited_once_with(
        dt.datetime(2027, 1, 1, 6, tzinfo=dt.UTC)
    )


async def test_day_with_an_extra_hour(player, now) -> None:
    """The clock goes back in the night of 25 October 2026."""
    now.return_value = dt.datetime(2026, 10, 26, 12, tzinfo=dt.UTC)

    folder = await player.async_browse_media("replay_day", "NL_1|2026-10-25")

    assert len(folder.children) == 25


async def test_missing_part_shows_the_rest(player) -> None:
    working = player.api.get_epg_segment.side_effect

    async def segment(start: dt.datetime):
        if start.hour == 12:
            raise LGHorizonApiConnectionError
        return await working(start)

    player.api.get_epg_segment.side_effect = segment
    folder = await player.async_browse_media("replay_day", "NL_1|2026-12-31")
    # 12:00 UTC itself is missing too; 17:00 UTC is also in the next part
    assert len(folder.children) == 19


async def test_no_guide_is_an_error(player) -> None:
    player.api.get_epg_segment.side_effect = LGHorizonApiConnectionError

    with pytest.raises(BrowseError):
        await player.async_browse_media("replay_day", "NL_1|2026-12-31")


async def test_unknown_channel_is_an_error(player) -> None:
    with pytest.raises(BrowseError):
        await player.async_browse_media("replay_channel", "NL_999")


async def test_play(player) -> None:
    await player.async_play_media("replay", "NL_1|event-3122")

    player._device.play_replay.assert_awaited_once_with("event-3122", "NL_1")


async def test_play_needs_the_channel(player) -> None:
    with pytest.raises(ServiceValidationError):
        await player.async_play_media("replay", "event-3122")

    player._device.play_replay.assert_not_awaited()


@pytest.mark.parametrize(
    ("source_type", "allowed", "replay", "recording"),
    [
        (LGHorizonSourceType.LINEAR, True, True, False),
        (LGHorizonSourceType.REVIEWBUFFER, True, True, False),
        (LGHorizonSourceType.LINEAR, False, False, False),
        (LGHorizonSourceType.REPLAY, False, True, False),
        (LGHorizonSourceType.NDVR, False, False, True),
        (LGHorizonSourceType.VOD, True, False, False),
    ],
)
async def test_start_over(
    player, source_type, allowed: bool, replay: bool, recording: bool
) -> None:
    device, api = player._device, player.api
    api.allows_start_over.return_value = allowed
    device.device_state = MagicMock(
        source_type=source_type, id="event-1", channel_id="NL_1"
    )
    button = LGHorizonStartOverButton(
        player.entry.entry_id, api, device, player._channels
    )
    button.hass = player.hass

    if replay or recording:
        await button.async_press()
    else:
        with pytest.raises(ServiceValidationError):
            await button.async_press()

    assert device.play_replay.await_args_list == (
        [(("event-1", "NL_1"),)] if replay else []
    )
    assert device.play_recording.await_args_list == (
        [(("event-1",),)] if recording else []
    )


@pytest.mark.parametrize("has_replay", [True, False])
async def test_button_is_only_added_with_replay(
    hass: HomeAssistant, mock_api: MagicMock, mock_config_entry, has_replay: bool
) -> None:
    mock_api.get_devices = AsyncMock(
        return_value={
            "box": MagicMock(
                device_id="box",
                device_friendly_name="Mediabox",
                manufacturer="m",
                model="m",
            )
        }
    )
    mock_api.get_profile_channels = AsyncMock(return_value={"NL_1": channel(1, "NPO 1")})
    mock_api.allows_start_over = MagicMock(return_value=has_replay)
    mock_api.has_recording = False
    mock_config_entry.add_to_hass(hass)
    with patch("custom_components.lghorizon.PLATFORMS", ["button"]):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert len(hass.states.async_entity_ids("button")) == int(has_replay)


HOUR = 3600


@pytest.mark.parametrize(
    ("flags", "ended", "running"),
    [
        ({}, True, True),
        ({"hasReplayTV": False}, False, True),
        ({"hasStartOver": False}, True, False),
        ({"replayAvailabilityEnd": NOW.timestamp() - HOUR}, False, False),
        ({"replayAvailabilityEnd": NOW.timestamp() + HOUR}, True, True),
        ({"replayAvailabilityStart": NOW.timestamp() + HOUR}, False, False),
    ],
)
async def test_broadcaster_decides_per_programme(
    player, flags: dict, ended: bool, running: bool
) -> None:
    now = NOW.timestamp()
    events = [
        {"id": "ended", "title": "A", "startTime": now - 7200, "endTime": now - 3600},
        {"id": "running", "title": "B", "startTime": now - 600, "endTime": now + 600},
    ]
    player.api.get_epg_segment = AsyncMock(
        return_value=LGHorizonEpg(
            [
                LGHorizonEpgEntry(
                    {"channelId": "NL_1", "events": [{**e, **flags} for e in events]}
                )
            ]
        )
    )

    folder = await player.async_browse_media("replay_day", "NL_1|2027-01-01")

    assert [child.media_content_id for child in folder.children] == [
        f"NL_1|{name}" for name, shown in (("ended", ended), ("running", running)) if shown
    ]


@pytest.mark.parametrize("allowed", [True, False])
async def test_start_over_follows_the_guide(player, allowed: bool) -> None:
    device = player._device
    device.device_state = MagicMock(
        source_type=LGHorizonSourceType.LINEAR, id="event-1", channel_id="NL_1"
    )
    event = LGHorizonEpgEvent({"id": "event-1", "hasStartOver": allowed}, "NL_1")
    player.hass.data[DOMAIN][player.entry.entry_id]["epg"] = MagicMock(
        events=lambda channel_id: [event]
    )
    button = LGHorizonStartOverButton(
        player.entry.entry_id, player.api, device, player._channels
    )
    button.hass = player.hass

    if allowed:
        await button.async_press()
        device.play_replay.assert_awaited_once_with("event-1", "NL_1")
    else:
        with pytest.raises(ServiceValidationError):
            await button.async_press()
        device.play_replay.assert_not_awaited()
