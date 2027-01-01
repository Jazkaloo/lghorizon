"""Shared cache of the electronic program guide."""

import asyncio
import datetime as dt
import logging

from homeassistant.util import dt as dt_util
from .horizon_lib import LGHorizonApi, LGHorizonEpgEvent

_LOGGER = logging.getLogger(__name__)

REFRESH_INTERVAL = 6 * 3600
# After a failed or incomplete download, doubled each time up to the maximum. Some
# providers may never have a complete guide for a language; do not keep asking.
RETRY_INTERVAL = 600
MAX_RETRY_INTERVAL = 2 * 3600
SEGMENT = 6 * 3600
# From this hour (UTC) the next day is needed to know what is on after midnight.
TOMORROW_FROM_HOUR = 18


class EpgCache:
    """Keep the guide per day, so a day is not downloaded more than needed.

    The provider cuts the guide in days that start at midnight UTC. A failed or
    incomplete download never replaces a guide that was complete.
    """

    def __init__(self) -> None:
        """Init the cache."""
        self._days: dict[dt.date, dict[str, list[LGHorizonEpgEvent]]] = {}
        self._next_fetch: dict[dt.date, float] = {}
        self._retry_interval = RETRY_INTERVAL
        self._events: dict[str, list[LGHorizonEpgEvent]] = {}
        self._lock = asyncio.Lock()

    def events(self, channel_id: str) -> list[LGHorizonEpgEvent]:
        """Return the events of a channel in chronological order."""
        return self._events.get(channel_id, [])

    def _due_days(self) -> list[dt.date]:
        """Return the days that have to be downloaded now."""
        now = dt_util.utcnow()
        days = [now.date()]
        if now.hour >= TOMORROW_FROM_HOUR:
            days.append(now.date() + dt.timedelta(days=1))
        return [d for d in days if self._next_fetch.get(d, 0) <= now.timestamp()]

    @property
    def is_due(self) -> bool:
        """Return True if a refresh would download anything."""
        return not self._lock.locked() and bool(self._due_days())

    async def async_refresh(self, api: LGHorizonApi) -> None:
        """Download the days that are missing or outdated."""
        async with self._lock:
            for day in self._due_days():
                # Set first: a failing download also has to wait for its retry.
                now = dt_util.utcnow().timestamp()
                self._next_fetch[day] = now + self._retry_interval
                self._retry_interval = min(
                    self._retry_interval * 2, MAX_RETRY_INTERVAL
                )
                epg = await api.get_epg(day)
                channels = {entry.channel_id: entry.events for entry in epg.entries}
                if _is_complete(day, channels):
                    self._next_fetch[day] = now + REFRESH_INTERVAL
                    self._retry_interval = RETRY_INTERVAL
                else:
                    _LOGGER.debug("EPG of %s is incomplete, retrying later", day)
                    if day in self._days:
                        continue
                self._days[day] = channels
                self._merge()

    def _merge(self) -> None:
        """Combine the days, without the events that are in two parts of the guide."""
        today = dt_util.utcnow().date()
        self._days = {day: c for day, c in self._days.items() if day >= today}
        self._next_fetch = {d: t for d, t in self._next_fetch.items() if d >= today}
        merged: dict[str, dict[str | float, LGHorizonEpgEvent]] = {}
        for day in sorted(self._days):
            for channel_id, events in self._days[day].items():
                merged.setdefault(channel_id, {}).update(
                    {
                        e.event_id or e.start_time: e
                        for e in events
                        if e.start_time is not None
                    }
                )
        self._events = {
            channel_id: sorted(events.values(), key=lambda e: e.start_time)
            for channel_id, events in merged.items()
        }


def _is_complete(day: dt.date, channels: dict[str, list[LGHorizonEpgEvent]]) -> bool:
    """Return True if something starts in each of the four parts of the day."""
    midnight = dt.datetime.combine(day, dt.time(), dt.UTC).timestamp()
    found = {
        int((event.start_time - midnight) // SEGMENT)
        for events in channels.values()
        for event in events
        if event.start_time is not None
    }
    return found >= {0, 1, 2, 3}
