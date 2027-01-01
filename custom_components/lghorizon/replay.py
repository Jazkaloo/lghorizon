"""Browse programmes that were on TV."""

import asyncio
import datetime as dt
import logging

from homeassistant.components.media_player import (
    BrowseError,
    BrowseMedia,
    MediaClass,
)
from homeassistant.util import dt as dt_util
from .horizon_lib import (
    LGHorizonApi,
    LGHorizonApiError,
    LGHorizonChannel,
    LGHorizonEpgEvent,
)

_LOGGER = logging.getLogger(__name__)

# Media types of the folders, and of a programme itself
REPLAY = "replay"
REPLAY_CHANNELS = "replay_channels"
REPLAY_CHANNEL = "replay_channel"
REPLAY_DAY = "replay_day"

SEGMENT = dt.timedelta(hours=6)
# The guide of a part that is not over yet can still change
REFRESH_INTERVAL = dt.timedelta(hours=1)
KEEP = dt.timedelta(days=9)
WEEKDAYS = ("ma", "di", "wo", "do", "vr", "za", "zo")


class ReplayGuide:
    """The guide of the past days, downloaded in parts when a day is opened."""

    def __init__(self, api: LGHorizonApi) -> None:
        """Init the guide."""
        self._api = api
        self._lock = asyncio.Lock()
        self._segments: dict[
            dt.datetime, tuple[dt.datetime, dict[str, list[LGHorizonEpgEvent]]]
        ] = {}

    async def _segment(self, start: dt.datetime) -> dict[str, list[LGHorizonEpgEvent]]:
        """Return one part of the guide per channel."""
        now = dt_util.utcnow()
        if (known := self._segments.get(start)) is not None:
            fetched, events = known
            if fetched >= start + SEGMENT or now - fetched < REFRESH_INTERVAL:
                return events
        epg = await self._api.get_epg_segment(start)
        events = {entry.channel_id: entry.events for entry in epg.entries}
        self._segments = {
            key: value for key, value in self._segments.items() if key > now - KEEP
        }
        self._segments[start] = (now, events)
        return events

    async def programmes(
        self, channel_id: str, start: dt.datetime, end: dt.datetime
    ) -> list[LGHorizonEpgEvent]:
        """Return the programmes that started in this period, oldest first."""
        segment = dt_util.as_utc(start)
        segment = segment.replace(
            hour=segment.hour // 6 * 6, minute=0, second=0, microsecond=0
        )
        found: dict[str, LGHorizonEpgEvent] = {}
        error: LGHorizonApiError | None = None
        async with self._lock:
            while segment < end:
                try:
                    events = (await self._segment(segment)).get(channel_id, [])
                except LGHorizonApiError as err:
                    _LOGGER.debug("No guide for %s: %s", segment, err)
                    error, events = err, []
                found.update({event.event_id: event for event in events})
                segment += SEGMENT
        if error is not None and not found:
            raise BrowseError("The guide is not available") from error
        return sorted(
            (
                event
                for event in found.values()
                if event.event_id
                and event.start_time is not None
                and start.timestamp() <= event.start_time < end.timestamp()
            ),
            key=lambda event: event.start_time,
        )


def replay_channels(
    api: LGHorizonApi, channels: list[LGHorizonChannel]
) -> list[LGHorizonChannel]:
    """Return the channels with programmes that can be watched later."""
    return [channel for channel in channels if api.get_replay_duration(channel) > 0]


def _is_available(event: LGHorizonEpgEvent, now: float, running: bool) -> bool:
    """Return whether the broadcaster allows watching this programme now."""
    if not (event.has_start_over if running else event.has_replay):
        return False
    first, last = event.replay_available_from, event.replay_available_until
    return (first is None or first <= now) and (last is None or now <= last)


def _folder(
    title: str, media_type: str, media_id: str, children: list[BrowseMedia] | None
) -> BrowseMedia:
    """Return a folder."""
    return BrowseMedia(
        title=title,
        media_class=MediaClass.DIRECTORY,
        media_content_type=media_type,
        media_content_id=media_id,
        can_play=False,
        can_expand=True,
        children=children,
        children_media_class=MediaClass.DIRECTORY,
    )


def browse_channels(channels: list[LGHorizonChannel]) -> BrowseMedia:
    """Return the folder with the channels."""
    folder = _folder(
        "Terugkijken",
        REPLAY_CHANNELS,
        REPLAY_CHANNELS,
        [
            BrowseMedia(
                title=channel.title,
                # Like the channels to watch live: "app" shows the whole logo
                media_class=MediaClass.APP,
                media_content_type=REPLAY_CHANNEL,
                media_content_id=channel.id,
                can_play=False,
                can_expand=True,
                thumbnail=channel.logo_image or None,
            )
            for channel in channels
        ],
    )
    folder.children_media_class = MediaClass.APP
    return folder


def _day_title(day: dt.date, today: dt.date) -> str:
    """Return the name of a day."""
    if day == today:
        return "Vandaag"
    if day == today - dt.timedelta(days=1):
        return "Gisteren"
    return f"{WEEKDAYS[day.weekday()]} {day:%d-%m}"


def browse_days(api: LGHorizonApi, channel: LGHorizonChannel) -> BrowseMedia:
    """Return the days of a channel, newest first."""
    now = dt_util.as_local(dt_util.utcnow())
    first = (now - dt.timedelta(seconds=api.get_replay_duration(channel))).date()
    today = now.date()
    return _folder(
        channel.title,
        REPLAY_CHANNEL,
        channel.id,
        [
            _folder(
                _day_title(day, today), REPLAY_DAY, f"{channel.id}|{day:%Y-%m-%d}", None
            )
            for day in (
                today - dt.timedelta(days=back)
                for back in range((today - first).days + 1)
            )
        ],
    )


async def browse_programmes(
    api: LGHorizonApi, guide: ReplayGuide, channel: LGHorizonChannel, day: dt.date
) -> BrowseMedia:
    """Return the programmes of a channel on a day that can be watched now."""
    now = dt_util.as_local(dt_util.utcnow())
    oldest = now - dt.timedelta(seconds=api.get_replay_duration(channel))
    start = dt_util.start_of_local_day(day)
    end = dt_util.start_of_local_day(day + dt.timedelta(days=1))
    children = []
    for event in await guide.programmes(
        channel.id, max(start, oldest), min(end, now)
    ):
        running = event.end_time is not None and event.end_time > now.timestamp()
        if not _is_available(event, now.timestamp(), running) or (
            running and not api.allows_start_over(channel)
        ):
            continue
        title = f"{dt_util.as_local(dt_util.utc_from_timestamp(event.start_time)):%H:%M} {event.title}"
        if event.episode_name and event.episode_name != event.title:
            title += f" - {event.episode_name}"
        if running:
            title += " (nu bezig)"
        children.append(
            BrowseMedia(
                title=title,
                media_class=MediaClass.EPISODE,
                media_content_type=REPLAY,
                # The box needs the channel as well
                media_content_id=f"{channel.id}|{event.event_id}",
                can_play=True,
                can_expand=False,
            )
        )
    folder = _folder(
        f"{channel.title} - {_day_title(day, now.date())}",
        REPLAY_DAY,
        f"{channel.id}|{day:%Y-%m-%d}",
        children,
    )
    folder.children_media_class = MediaClass.EPISODE
    return folder
