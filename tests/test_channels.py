"""Tests for selecting and browsing channels."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.media_player import MediaClass, MediaType
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from custom_components.lghorizon.horizon_lib import (
    COUNTRY_SETTINGS,
    LGHorizonChannel,
    LGHorizonProfile,
    LGHorizonSourceType,
)
from pytest_homeassistant.common import MockConfigEntry

from custom_components.lghorizon.const import (
    CONF_CHANNEL_SORT,
    CONF_EXCLUDED_CHANNELS,
    CONF_PROFILE_ID,
    DOMAIN,
)
from custom_components.lghorizon.media_player import LGHorizonMediaPlayer


def make_channel(number: int, name: str) -> LGHorizonChannel:
    return LGHorizonChannel(
        {
            "id": f"NL_{number:06d}",
            "name": name,
            "logicalChannelNumber": str(number),
            "logo": {"focused": f"https://logos.example.com/{number}.png"},
        }
    )


LINEUP = [
    make_channel(401, "Ziggo Sport 1"),
    make_channel(14, "Ziggo Sport 1"),
    make_channel(2, "NPO 2"),
    make_channel(1, "NPO 1"),
    make_channel(18, "ESPN"),
]


@pytest.fixture
def player(hass: HomeAssistant, mock_config_entry: MockConfigEntry):
    mock_config_entry.add_to_hass(hass)
    hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = {}
    device = MagicMock()
    device.send_key_to_box = AsyncMock()
    device.set_channel_by_number = AsyncMock()
    device.device_state.source_type = LGHorizonSourceType.LINEAR
    api = MagicMock()
    api.get_replay_duration = MagicMock(return_value=0)
    entity = LGHorizonMediaPlayer(device, api, hass, mock_config_entry)
    entity._channels = {channel.id: channel for channel in LINEUP}
    return entity


async def test_source_list_keeps_the_lowest_number_per_name(player) -> None:
    assert player.source_list == ["NPO 1", "NPO 2", "Ziggo Sport 1", "ESPN"]


async def test_source_list_can_be_sorted_by_name(
    hass: HomeAssistant, player, mock_config_entry: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_CHANNEL_SORT: "name"}
    )

    assert player.source_list == ["ESPN", "NPO 1", "NPO 2", "Ziggo Sport 1"]


async def test_root_has_a_folder_for_recordings_and_one_for_channels(player) -> None:
    root = await player.async_browse_media()

    assert root.title == "LG Horizon"
    assert [(c.title, c.media_content_type) for c in root.children] == [
        ("Opnames", "recordings"),
        ("Kanalen", "channels"),
    ]
    assert all(c.can_expand and not c.can_play for c in root.children)


async def test_channel_folder_lists_every_channel_including_duplicate_names(
    player,
) -> None:
    folder = await player.async_browse_media("channels", "channels")

    assert [c.title for c in folder.children] == [
        "1 · NPO 1",
        "2 · NPO 2",
        "14 · Ziggo Sport 1",
        "18 · ESPN",
        "401 · Ziggo Sport 1",
    ]
    second_sport = folder.children[-1]
    assert second_sport.media_content_id == "NL_000401"
    assert second_sport.media_content_type == MediaType.CHANNEL
    assert second_sport.media_class == MediaClass.APP
    assert second_sport.can_play and not second_sport.can_expand
    assert second_sport.thumbnail == "https://logos.example.com/401.png"


async def test_channel_folder_follows_the_sort_and_exclude_options(
    hass: HomeAssistant, player, mock_config_entry: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data={**mock_config_entry.data, CONF_EXCLUDED_CHANNELS: ["14", 18]},
        options={CONF_CHANNEL_SORT: "name"},
    )

    folder = await player.async_browse_media("channels", "channels")

    assert [c.title for c in folder.children] == [
        "1 · NPO 1",
        "2 · NPO 2",
        "401 · Ziggo Sport 1",
    ]


async def test_recordings_folder_is_unchanged(player) -> None:
    player.api.get_all_recordings = AsyncMock(return_value=MagicMock(recordings=[]))

    folder = await player.async_browse_media("recordings", "recordings")

    assert folder.title == "Opnames"
    assert folder.media_content_type == "recordings"
    assert folder.children == []


async def test_play_channel_number_presses_its_digits(player) -> None:
    await player.async_play_media(MediaType.CHANNEL, "14")

    keys = [c.args[0] for c in player._device.send_key_to_box.await_args_list]
    assert keys == ["1", "4"]
    player._device.set_channel_by_number.assert_not_awaited()


@pytest.mark.parametrize(
    "source_type", [LGHorizonSourceType.LINEAR, LGHorizonSourceType.NDVR]
)
async def test_play_channel_id_tunes_directly_without_digits(
    player, source_type: LGHorizonSourceType
) -> None:
    """The box reads digits as a place in the favorites, so 401 is not channel 401."""
    player._device.device_state.source_type = source_type

    await player.async_play_media(MediaType.CHANNEL, "NL_000401")

    player._device.set_channel_by_number.assert_awaited_once()
    (number,) = player._device.set_channel_by_number.await_args.args
    assert str(number) == "401"
    player._device.send_key_to_box.assert_not_awaited()


@pytest.mark.parametrize("media_id", ["NL_999999", "not-a-channel", "-3"])
async def test_play_unknown_channel_does_nothing_and_logs(
    player, caplog: pytest.LogCaptureFixture, media_id: str
) -> None:
    with caplog.at_level(logging.ERROR):
        await player.async_play_media(MediaType.CHANNEL, media_id)

    player._device.send_key_to_box.assert_not_awaited()
    player._device.set_channel_by_number.assert_not_awaited()
    assert "not a channel number or the id of a known channel" in caplog.text


async def test_play_channel_switches_to_tv_first_when_not_watching_live_tv(
    player,
) -> None:
    player._device.device_state.source_type = LGHorizonSourceType.NDVR

    with patch("custom_components.lghorizon.media_player.asyncio.sleep", AsyncMock()):
        await player.async_play_media(MediaType.CHANNEL, "2")

    keys = [c.args[0] for c in player._device.send_key_to_box.await_args_list]
    assert keys == ["TV", "2"]


def set_profiles(player, favorites: dict[str, list[str]]) -> None:
    player.api.get_profiles = AsyncMock(
        return_value={
            profile_id: LGHorizonProfile(
                {"profileId": profile_id, "favoriteChannels": channels}
            )
            for profile_id, channels in favorites.items()
        }
    )


async def test_source_list_follows_the_order_of_the_favorites(
    hass: HomeAssistant, player, mock_config_entry: MockConfigEntry
) -> None:
    set_profiles(
        player,
        {
            "profile-2": ["NL_000001"],
            "profile-1": ["NL_000018", "NL_000002", "NL_000014", "NL_000001"],
        },
    )
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_CHANNEL_SORT: "favorites"}
    )
    await player._load_favorite_order()

    assert player.source_list == ["ESPN", "NPO 2", "Ziggo Sport 1", "NPO 1"]
    folder = await player.async_browse_media("channels", "channels")
    assert [c.title for c in folder.children][:2] == ["18 · ESPN", "2 · NPO 2"]

    # Another profile has its own order; channels outside it follow by number
    hass.config_entries.async_update_entry(
        mock_config_entry,
        options={CONF_CHANNEL_SORT: "favorites", CONF_PROFILE_ID: "profile-2"},
    )
    await player._load_favorite_order()
    assert player.source_list == ["NPO 1", "NPO 2", "Ziggo Sport 1", "ESPN"]


@pytest.mark.parametrize("favorites", [{}, {"profile-1": []}])
async def test_profile_without_favorites_is_sorted_by_number(
    hass: HomeAssistant, player, mock_config_entry: MockConfigEntry, favorites: dict
) -> None:
    set_profiles(player, favorites)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_CHANNEL_SORT: "favorites"}
    )
    await player._load_favorite_order()

    assert player.source_list == ["NPO 1", "NPO 2", "Ziggo Sport 1", "ESPN"]


async def test_excluded_channels_can_be_changed_in_the_options(
    hass: HomeAssistant, player, mock_config_entry: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        mock_config_entry,
        data={**mock_config_entry.data, CONF_EXCLUDED_CHANNELS: ["1"]},
        options={CONF_EXCLUDED_CHANNELS: ["2"]},
    )

    assert player.source_list == ["NPO 1", "Ziggo Sport 1", "ESPN"]


@pytest.mark.parametrize("country", list(COUNTRY_SETTINGS))
@pytest.mark.parametrize("sort", [None, "number", "alpha"])
async def test_favorites_order_is_only_used_when_chosen(
    hass: HomeAssistant, country: str, sort: str | None
) -> None:
    """Existing users of every provider keep their order, without extra calls."""
    data = {"country_code": country, CONF_PROFILE_ID: "profile-1"}
    entry = MockConfigEntry(
        domain=DOMAIN, data=data | ({CONF_CHANNEL_SORT: sort} if sort else {})
    )
    entry.add_to_hass(hass)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {"replay_channel_ids": set()}
    api = MagicMock()
    api.get_replay_duration = MagicMock(return_value=0)
    api.get_profile_channels = AsyncMock(return_value={ch.id: ch for ch in LINEUP})
    device = MagicMock(set_callback=AsyncMock())
    entity = LGHorizonMediaPlayer(device, api, hass, entry)

    await entity.async_added_to_hass()

    api.get_profiles.assert_not_called()
    assert entity.source_list == (
        ["ESPN", "NPO 1", "NPO 2", "Ziggo Sport 1"]
        if sort == "alpha"
        else ["NPO 1", "NPO 2", "Ziggo Sport 1", "ESPN"]
    )


async def test_get_favorites_returns_the_order_and_the_hidden_channels(player) -> None:
    """Channels that left the lineup are skipped."""
    lineup = {ch.id: ch for ch in LINEUP}
    lineup["NL_000018"] = LGHorizonChannel(
        lineup["NL_000018"].channel_json | {"isHidden": True}
    )
    player.api.get_profile_channels = AsyncMock(return_value=lineup)
    set_profiles(
        player, {"profile-1": ["NL_000018", "NL_999999", "NL_000002", "NL_000001"]}
    )

    response = await player.async_get_favorites()

    assert response["profile"] == "profile-1"
    assert response["channels"][0] == {
        "id": "NL_000018",
        "name": "ESPN",
        "channel_number": 18,
        "hidden": True,
    }
    assert [(c["name"], c["hidden"]) for c in response["channels"][1:]] == [
        ("NPO 2", False),
        ("NPO 1", False),
    ]


async def test_get_favorites_of_another_profile(player) -> None:
    """By name, whatever the capitals, or by id; the own list is left alone."""
    player.api.get_profiles = AsyncMock(
        return_value={
            key: LGHorizonProfile(
                {"profileId": key, "name": name, "favoriteChannels": favorites}
            )
            for key, name, favorites in (
                ("profile-1", "Home", ["NL_000001"]),
                ("profile-2", "Sport", ["NL_000018", "NL_000014"]),
                ("profile-3", "Empty", []),
            )
        }
    )
    player.api.get_profile_channels = AsyncMock(return_value={ch.id: ch for ch in LINEUP})
    before = player.source_list

    for wanted in ("sport", "profile-2"):
        response = await player.async_get_favorites(wanted)
        assert response["profile"] == "Sport"
        assert [c["name"] for c in response["channels"]] == ["ESPN", "Ziggo Sport 1"]
    player.api.get_profile_channels.assert_awaited_with("profile-2")
    assert await player.async_get_favorites("Empty") == {
        "profile": "Empty",
        "channels": [],
    }
    assert player.source_list == before

    with pytest.raises(ServiceValidationError, match="Home, Sport, Empty"):
        await player.async_get_favorites("Kids")


async def test_get_favorites_without_profiles_is_empty(player) -> None:
    set_profiles(player, {})

    assert await player.async_get_favorites() == {"profile": None, "channels": []}
