"""Titles of recordings and the position to continue from."""

from homeassistant.util import dt as dt_util
from .horizon_lib import LGHorizonRecordingSingle, LGHorizonRecordingState

# Without a real episode number the provider fills in the broadcast date and two
# digits of the programme id, like 2026103044.
FIRST_MADE_UP_NUMBER = 1_000_000
RESTART_MARGIN = 60


def episode_title(recording: LGHorizonRecordingSingle) -> str:
    """Return the number, or else the broadcast date, and the name of an episode."""
    season, episode = recording.season_number, recording.episode_number
    start = dt_util.parse_datetime(recording.start_time or "")
    if start is not None:
        start = dt_util.as_local(start)
    has_number = (
        season is not None and episode is not None and episode < FIRST_MADE_UP_NUMBER
    )
    parts = []
    if recording.recording_state == LGHorizonRecordingState.PLANNED:
        parts.append(f"Gepland {start:%d-%m-%Y %H:%M}" if start else "Gepland")
    if has_number:
        parts.append(f"S{season:02d}E{episode:02d}")
    elif start is not None and not parts:
        parts.append(f"{start:%d-%m-%Y}")
    if name := recording.episode_title:
        parts.append(name)
    return " ".join(parts) or recording.title


def single_title(recording: LGHorizonRecordingSingle) -> str:
    """Return the title of a recording that does not belong to a series."""
    if recording.recording_state != LGHorizonRecordingState.PLANNED:
        return recording.title
    start = dt_util.parse_datetime(recording.start_time or "")
    if start is None:
        return f"Gepland {recording.title}"
    return f"Gepland {dt_util.as_local(start):%d-%m-%Y %H:%M} {recording.title}"


def resume_position(recording: LGHorizonRecordingSingle) -> int:
    """Return where to continue in milliseconds, 0 to start at the beginning."""
    bookmark = recording.bookmark
    if recording.view_state != "partiallyWatched" or not bookmark:
        return 0
    duration = recording.duration
    if duration and bookmark >= duration - RESTART_MARGIN:
        return 0
    return int(bookmark * 1000)
