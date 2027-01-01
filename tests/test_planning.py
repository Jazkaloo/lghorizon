"""Tests for planning and cancelling recordings."""

import datetime as dt
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.lghorizon.button import LGHorizonRecordButton
from custom_components.lghorizon.const import DOMAIN
from custom_components.lghorizon.horizon_lib import (
    LGHorizonApiConnectionError,
    LGHorizonChannel,
    LGHorizonDevice,
    LGHorizonRecordingList,
    LGHorizonRecordingSeason,
    LGHorizonRecordingSingle,
    LGHorizonRunningState,
    LGHorizonSourceType,
)
from custom_components.lghorizon.horizon_lib.lghorizon_models import (
    LGHorizonEpg,
    LGHorizonEpgEntry,
)

NOW = dt.datetime(2027, 1, 1, 9, 30, tzinfo=dt.UTC)


def recording(state: str = "planned") -> LGHorizonRecordingSingle:
    return LGHorizonRecordingSingle(
        {
            "id": "event-1",
            "type": "single",
            "title": "NOS Journaal",
            "channelId": "NL_1",
            "recordingState": state,
            "startTime": "2027-01-01T19:00:00.000Z",
        }
    )


@pytest.fixture
def device() -> LGHorizonDevice:
    device = LGHorizonDevice(
        {
            "deviceId": "box",
            "hashedCPEId": "hashed",
            "platformType": "EOS",
            "settings": {"deviceFriendlyName": "Mediabox"},
        },
        MagicMock(publish_message=AsyncMock(), client_id="client"),
        MagicMock(),
        MagicMock(),
        {},
    )
    device.device_state.state = LGHorizonRunningState.ONLINE_RUNNING
    device.device_state.source_type = LGHorizonSourceType.LINEAR
    device.device_state.id = "event-1"
    device.device_state.channel_id = "NL_1"
    return device


@pytest.fixture
async def api(hass: HomeAssistant, mock_config_entry: MockConfigEntry, device):
    """The integration with one box."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    channel = LGHorizonChannel(
        {"id": "NL_1", "name": "NPO 1", "logicalChannelNumber": "1"}
    )
    api = MagicMock(
        initialize=AsyncMock(),
        disconnect=AsyncMock(),
        get_devices=AsyncMock(return_value={"box": device}),
        get_profile_channels=AsyncMock(return_value={"NL_1": channel}),
        get_replay_channels=AsyncMock(return_value=[]),
        get_epg=AsyncMock(return_value=MagicMock(entries=[])),
        get_event_detail=AsyncMock(side_effect=LGHorizonApiConnectionError),
        get_replay_duration=MagicMock(return_value=0),
        plan_recording=AsyncMock(),
        plan_series_recording=AsyncMock(),
        cancel_planned_recording=AsyncMock(),
        get_recording=AsyncMock(return_value=recording()),
        has_pvr=True,
        has_local_dvr=False,
        has_recording=True,
    )
    mock_config_entry.add_to_hass(hass)
    with (
        patch("custom_components.lghorizon.LGHorizonApi", return_value=api),
        patch("custom_components.lghorizon.PLATFORMS", ["media_player"]),
    ):
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        yield api


async def call(hass: HomeAssistant, service: str, **data) -> dict:
    (entity_id,) = hass.states.async_entity_ids("media_player")
    result = await hass.services.async_call(
        DOMAIN,
        service,
        {"entity_id": entity_id, **data},
        blocking=True,
        return_response=True,
    )
    return result[entity_id]


async def test_plan_a_programme(hass: HomeAssistant, api) -> None:
    result = await call(hass, "plan_recording", programme="NL_1|event-9")

    api.plan_recording.assert_awaited_once_with("event-9")
    api.plan_series_recording.assert_not_awaited()
    assert result == {
        "programme": "NL_1|event-9",
        "series": False,
        "title": "NOS Journaal",
        "episode": None,
        "start": "2027-01-01T19:00:00.000Z",
        "state": "planned",
    }


async def test_plan_what_is_live_on_the_box(hass: HomeAssistant, api) -> None:
    await call(hass, "plan_recording")

    api.plan_recording.assert_awaited_once_with("event-1")


async def test_plan_a_series(hass: HomeAssistant, api) -> None:
    await call(hass, "plan_recording", programme="NL_1|event-9", series=True)

    api.plan_series_recording.assert_awaited_once_with("event-9", "NL_1")
    api.plan_recording.assert_not_awaited()


async def test_planned_even_if_the_check_fails(hass: HomeAssistant, api) -> None:
    api.get_recording.side_effect = LGHorizonApiConnectionError

    result = await call(hass, "plan_recording", programme="NL_1|event-9")

    assert result == {"programme": "NL_1|event-9", "series": False}


async def test_refusal_reaches_the_user(hass: HomeAssistant, api) -> None:
    api.plan_recording.side_effect = LGHorizonApiConnectionError("HTTP 409")

    with pytest.raises(HomeAssistantError, match="HTTP 409"):
        await call(hass, "plan_recording", programme="NL_1|event-9")


@pytest.mark.parametrize("programme", ["event-9", "NL_1|", "|event-9"])
async def test_incomplete_programme(hass: HomeAssistant, api, programme: str) -> None:
    with pytest.raises(ServiceValidationError):
        await call(hass, "plan_recording", programme=programme)

    api.plan_recording.assert_not_awaited()


async def test_cancel_a_planned_recording(hass: HomeAssistant, api) -> None:
    result = await call(hass, "cancel_recording", programme="NL_1|event-1")

    api.cancel_planned_recording.assert_awaited_once_with("event-1")
    assert result["state"] == "cancelled"


@pytest.mark.parametrize("state", ["recorded", "ongoing", "something-new"])
async def test_cancel_never_touches_what_is_recorded(
    hass: HomeAssistant, api, state: str
) -> None:
    api.get_recording.return_value = recording(state)

    with pytest.raises(ServiceValidationError, match="nothing is cancelled"):
        await call(hass, "cancel_recording", programme="NL_1|event-1")

    api.cancel_planned_recording.assert_not_awaited()


async def test_cancel_what_is_not_planned(hass: HomeAssistant, api) -> None:
    api.get_recording.side_effect = LGHorizonApiConnectionError

    with pytest.raises(ServiceValidationError, match="not planned"):
        await call(hass, "cancel_recording", programme="NL_1|event-1")

    api.cancel_planned_recording.assert_not_awaited()


async def test_planned_recordings(hass: HomeAssistant, api) -> None:
    series = LGHorizonRecordingSeason(
        {
            "id": "season-1",
            "type": "season",
            "title": "Even tot hier",
            "channelId": "NL_1",
            "noOfEpisodes": 1,
        }
    )
    api.get_planned_recordings = AsyncMock(
        return_value=LGHorizonRecordingList([recording(), series])
    )

    result = await call(hass, "get_planned_recordings")

    assert [(r["title"], r["series"]) for r in result["recordings"]] == [
        ("NOS Journaal", False),
        ("Even tot hier", True),
    ]
    assert result["recordings"][0]["programme"] == "NL_1|event-1"


async def test_programmes_of_tomorrow(hass: HomeAssistant, api) -> None:
    start = dt.datetime(2027, 1, 2, 19, tzinfo=dt.UTC).timestamp()
    event = {
        "id": "event-9",
        "title": "NOS Journaal",
        "startTime": start,
        "endTime": start + 1500,
    }
    api.get_epg_segment = AsyncMock(
        return_value=LGHorizonEpg(
            [LGHorizonEpgEntry({"channelId": "NL_1", "events": [event]})]
        )
    )

    with patch("homeassistant.util.dt.utcnow", return_value=NOW):
        result = await call(hass, "get_programmes", channel="npo 1", date="2027-01-02")

    assert result == {
        "channel": "NPO 1",
        "date": "2027-01-02",
        "programmes": [
            {
                "programme": "NL_1|event-9",
                "title": "NOS Journaal",
                "episode": None,
                "start": "2027-01-02T20:00:00+01:00",
                "end": "2027-01-02T20:25:00+01:00",
                "ended": False,
            }
        ],
    }

    with pytest.raises(ServiceValidationError):
        await call(hass, "get_programmes", channel="NPO 9")


@pytest.mark.parametrize(
    ("source_type", "allowed"),
    [
        (LGHorizonSourceType.LINEAR, True),
        (LGHorizonSourceType.REVIEWBUFFER, True),
        (LGHorizonSourceType.REPLAY, False),
        (LGHorizonSourceType.NDVR, False),
    ],
)
async def test_record_button(api, device, source_type, allowed: bool) -> None:
    device.device_state.source_type = source_type
    button = LGHorizonRecordButton(api, device)

    if allowed:
        await button.async_press()
        api.plan_recording.assert_awaited_once_with("event-1")
    else:
        with pytest.raises(ServiceValidationError):
            await button.async_press()
        api.plan_recording.assert_not_awaited()
