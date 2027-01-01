"""Tests for the profile select."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from custom_components.lghorizon.horizon_lib import COUNTRY_SETTINGS, LGHorizonProfile
from pytest_homeassistant.common import MockConfigEntry

from custom_components.lghorizon.const import CONF_CHANNEL_SORT, CONF_PROFILE_ID, DOMAIN

PROFILES = {
    key: LGHorizonProfile({"profileId": key, "name": name})
    for key, name in (("profile-1", "Home"), ("profile-2", "Sport"))
}


@pytest.fixture(autouse=True)
def only_select():
    with patch("custom_components.lghorizon.PLATFORMS", ["select"]):
        yield


async def set_up(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("country", list(COUNTRY_SETTINGS))
async def test_select_is_disabled_until_the_user_wants_it(
    hass: HomeAssistant, mock_api: MagicMock, country: str
) -> None:
    mock_api.get_profiles = AsyncMock(return_value=PROFILES)
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={"username": "u", "password": "p", "country_code": country},
    )
    await set_up(hass, entry)

    (found,) = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert found.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.async_entity_ids("select") == []
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)


@pytest.mark.parametrize("count", [0, 1])
async def test_no_select_without_a_choice(
    hass: HomeAssistant, mock_api: MagicMock, mock_config_entry, count: int
) -> None:
    mock_api.get_profiles = AsyncMock(return_value=dict(list(PROFILES.items())[:count]))
    await set_up(hass, mock_config_entry)

    assert not er.async_entries_for_config_entry(
        er.async_get(hass), mock_config_entry.entry_id
    )


@pytest.mark.usefixtures("entity_registry_enabled_by_default")
async def test_choosing_a_profile_stores_it_and_reloads(
    hass: HomeAssistant, mock_api: MagicMock, mock_config_entry
) -> None:
    mock_api.get_profiles = AsyncMock(return_value=PROFILES)
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={CONF_CHANNEL_SORT: "favorites"}
    )
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    (entity_id,) = hass.states.async_entity_ids("select")
    assert hass.states.get(entity_id).state == "Home"
    assert hass.states.get(entity_id).attributes["options"] == ["Home", "Sport"]

    async def choose(option: str) -> None:
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity_id, "option": option},
            blocking=True,
        )
        await hass.async_block_till_done()

    await choose("Home")
    assert mock_api.initialize.await_count == 1

    await choose("Sport")
    assert mock_api.initialize.await_count == 2
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.options == {
        CONF_CHANNEL_SORT: "favorites",
        CONF_PROFILE_ID: "profile-2",
    }
    assert hass.states.get(entity_id).state == "Sport"
