"""Plan and cancel cloud recordings."""

import logging
from typing import Any

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from .horizon_lib import (
    LGHorizonApi,
    LGHorizonApiError,
    LGHorizonApiUnauthorizedError,
    LGHorizonDevice,
    LGHorizonRecordingState,
    LGHorizonSourceType,
)

_LOGGER = logging.getLogger(__name__)
_ERRORS = (LGHorizonApiError, LGHorizonApiUnauthorizedError)


def current_programme(device: LGHorizonDevice) -> tuple[str, str]:
    """Return the channel and the programme that is live on the box."""
    state = device.device_state
    if (
        state.source_type
        not in (LGHorizonSourceType.LINEAR, LGHorizonSourceType.REVIEWBUFFER)
        or not state.id
        or not state.channel_id
    ):
        raise ServiceValidationError("There is no live programme on the box")
    return state.channel_id, state.id


def split_programme(programme: str) -> tuple[str, str]:
    """Return the channel and the programme of the id used in the guide."""
    channel_id, _, event_id = programme.partition("|")
    if not channel_id or not event_id:
        raise ServiceValidationError(
            "Use the id of the channel and the programme: channel|programme"
        )
    return channel_id, event_id


async def _details(api: LGHorizonApi, event_id: str) -> dict[str, Any]:
    """Return what the provider knows about a recording."""
    recording = await api.get_recording(event_id)
    return {
        "title": recording.show_title or recording.title,
        "episode": recording.episode_title,
        "start": recording.start_time,
        "state": recording.recording_state.value,
    }


async def plan_recording(
    api: LGHorizonApi, channel_id: str, event_id: str, series: bool
) -> dict[str, Any]:
    """Plan a recording and return it as the provider stored it."""
    if not api.has_recording:
        raise ServiceValidationError("Your subscription has no recordings")
    try:
        if series:
            await api.plan_series_recording(event_id, channel_id)
        else:
            await api.plan_recording(event_id)
    except _ERRORS as err:
        raise HomeAssistantError(f"The recording is not planned: {err}") from err
    result = {"programme": f"{channel_id}|{event_id}", "series": series}
    try:
        return result | await _details(api, event_id)
    except (*_ERRORS, KeyError, TypeError) as err:
        # It is planned; only the check failed
        _LOGGER.debug("No details of the planned recording: %s", err)
        return result


async def cancel_recording(api: LGHorizonApi, event_id: str) -> dict[str, Any]:
    """Cancel a recording that did not start yet; never delete a recorded one."""
    try:
        details = await _details(api, event_id)
    except (*_ERRORS, KeyError, TypeError) as err:
        raise ServiceValidationError("This programme is not planned") from err
    if details["state"] != LGHorizonRecordingState.PLANNED.value:
        raise ServiceValidationError(
            f"{details['title']} is not a planned recording, nothing is cancelled"
        )
    try:
        await api.cancel_planned_recording(event_id)
    except _ERRORS as err:
        raise HomeAssistantError(f"The recording is not cancelled: {err}") from err
    return details | {"state": "cancelled"}
