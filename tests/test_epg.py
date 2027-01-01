"""Tests for the shared program guide."""

import datetime as dt
from unittest.mock import AsyncMock, MagicMock

import pytest
from freezegun.api import FrozenDateTimeFactory
from custom_components.lghorizon.horizon_lib import LGHorizonEpg, LGHorizonEpgEntry

from custom_components.lghorizon.epg import EpgCache

HOUR = 3600
DAY = dt.date(2027, 1, 1)


def midnight(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time(), dt.UTC).timestamp()


def event(event_id: str, start: float, end: float) -> dict:
    return {"id": event_id, "title": event_id, "startTime": start, "endTime": end}


def guide(day: dt.date, hours: range = range(24)) -> LGHorizonEpg:
    """One program an hour; the last one of the day runs on for an hour."""
    base = midnight(day)
    events = [
        event(f"{day}-{h}", base + h * HOUR, base + (h + 1) * HOUR) for h in hours
    ]
    return LGHorizonEpg([LGHorizonEpgEntry({"channelId": "npo1", "events": events})])


def make_api(**kwargs) -> MagicMock:
    return MagicMock(get_epg=AsyncMock(**(kwargs or {"side_effect": guide})))


async def test_a_day_is_downloaded_once(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2027-01-01 08:00:00+00:00")
    api, cache = make_api(), EpgCache()

    await cache.async_refresh(api)
    freezer.tick(5 * HOUR)
    assert not cache.is_due
    await cache.async_refresh(api)

    api.get_epg.assert_awaited_once_with(DAY)
    assert len(cache.events("npo1")) == 24
    assert cache.events("unknown") == []


async def test_guide_does_not_end_at_midnight_utc(
    freezer: FrozenDateTimeFactory,
) -> None:
    """The next day is there in time, and is not downloaded again at midnight."""
    freezer.move_to("2027-01-01 20:00:00+00:00")
    api, cache = make_api(), EpgCache()
    await cache.async_refresh(api)
    assert [c.args[0] for c in api.get_epg.await_args_list] == [
        DAY,
        DAY + dt.timedelta(days=1),
    ]

    freezer.move_to("2027-01-02 00:30:00+00:00")
    assert not cache.is_due
    assert "2027-01-02-0" in [e.event_id for e in cache.events("npo1")]


async def test_events_on_a_border_are_merged_and_sorted(
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2027-01-01 08:00:00+00:00")
    base = midnight(DAY)
    epg = guide(DAY)
    epg.entries[0].events.insert(0, epg.entries[0].events[7])
    cache = EpgCache()
    await cache.async_refresh(make_api(return_value=epg))

    starts = [e.start_time for e in cache.events("npo1")]
    assert starts == [base + h * HOUR for h in range(24)]


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param(LGHorizonEpg([]), id="empty"),
        pytest.param(guide(DAY, range(6, 24)), id="part-missing"),
    ],
)
async def test_incomplete_download_keeps_the_complete_guide(
    freezer: FrozenDateTimeFactory, broken: LGHorizonEpg
) -> None:
    freezer.move_to("2027-01-01 02:00:00+00:00")
    api, cache = make_api(), EpgCache()
    await cache.async_refresh(api)
    api.get_epg = AsyncMock(return_value=broken)

    freezer.tick(7 * HOUR)
    await cache.async_refresh(api)
    assert len(cache.events("npo1")) == 24

    # and the download is tried again after ten minutes, not before
    freezer.tick(9 * 60)
    assert not cache.is_due
    freezer.tick(2 * 60)
    assert cache.is_due


async def test_incomplete_guide_is_better_than_none(
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2027-01-01 08:00:00+00:00")
    cache = EpgCache()
    await cache.async_refresh(make_api(return_value=guide(DAY, range(6, 24))))

    assert len(cache.events("npo1")) == 18


async def test_failed_download_waits_before_the_next_try(
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2027-01-01 08:00:00+00:00")
    api, cache = make_api(side_effect=ValueError("down")), EpgCache()
    with pytest.raises(ValueError):
        await cache.async_refresh(api)

    assert not cache.is_due
    freezer.tick(11 * 60)
    assert cache.is_due


async def test_number_of_downloads_per_day(freezer: FrozenDateTimeFactory) -> None:
    """Each download is four requests."""
    freezer.move_to("2027-01-01 00:00:00+00:00")
    api, cache = make_api(), EpgCache()
    await cache.async_refresh(api)
    api.get_epg.reset_mock()
    for _ in range(6 * 24):
        freezer.tick(600)
        if cache.is_due:
            await cache.async_refresh(api)

    assert api.get_epg.await_count <= 5


async def test_guide_that_is_never_complete_is_asked_less_often(
    freezer: FrozenDateTimeFactory,
) -> None:
    """For example a language for which the provider has no guide."""
    freezer.move_to("2027-01-01 00:00:00+00:00")
    api, cache = make_api(return_value=LGHorizonEpg([])), EpgCache()
    for _ in range(17 * 6):
        if cache.is_due:
            await cache.async_refresh(api)
        freezer.tick(600)

    # every two hours at most, after a few quicker tries
    assert api.get_epg.await_count <= 12


async def test_events_without_an_id_are_kept(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2027-01-01 08:00:00+00:00")
    base = midnight(DAY)
    events = [
        {"startTime": base + h * HOUR, "endTime": base + (h + 1) * HOUR}
        for h in range(24)
    ]
    entry = LGHorizonEpgEntry({"channelId": "npo1", "events": events})
    cache = EpgCache()
    await cache.async_refresh(make_api(return_value=LGHorizonEpg([entry])))

    assert len(cache.events("npo1")) == 24
