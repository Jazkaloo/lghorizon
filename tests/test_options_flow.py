"""Tests for the options of the LG Horizon integration."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from custom_components.lghorizon.horizon_lib import (
    COUNTRY_SETTINGS,
    LGHorizonApiConnectionError,
    LGHorizonChannel,
    LGHorizonProfile,
)
from pytest_homeassistant.common import MockConfigEntry

from custom_components.lghorizon import async_migrate_entry
from custom_components.lghorizon.config_flow import ConfigFlow
from custom_components.lghorizon.const import (
    API,
    CONF_CHANNEL_SORT,
    CONF_EXCLUDED_CHANNELS,
    CONF_INTERRUPT_APP,
    CONF_PROFILE_ID,
    DOMAIN,
)

FLOW_API = "custom_components.lghorizon.options_flow.LGHorizonApi"


def channel(number: int, name: str) -> LGHorizonChannel:
    return LGHorizonChannel(
        {"id": f"c{number}", "name": name, "logicalChannelNumber": str(number)}
    )


CHANNELS = {
    "profile-1": {"c1": channel(1, "NPO 1"), "c4": channel(4, "RTL 4")},
    "profile-2": {"c14": channel(14, "Ziggo Sport")},
}


@pytest.fixture
def api() -> MagicMock:
    return MagicMock(
        initialize=AsyncMock(),
        disconnect=AsyncMock(),
        get_profiles=AsyncMock(
            return_value={
                pid: LGHorizonProfile({"profileId": pid, "name": name})
                for pid, name in (("profile-1", "Home"), ("profile-2", "Sport"))
            }
        ),
        get_profile_channels=AsyncMock(side_effect=lambda pid: CHANNELS[pid]),
    )


def defaults(result) -> dict:
    return {str(k): k.default() for k in result["data_schema"].schema}


async def test_profile_and_order_can_be_changed_without_logging_in_again(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, api: MagicMock
) -> None:
    mock_config_entry.add_to_hass(hass)
    hass.data[DOMAIN] = {mock_config_entry.entry_id: {API: api}}

    with patch(FLOW_API) as login:
        result = await hass.config_entries.options.async_init(
            mock_config_entry.entry_id
        )
    login.assert_not_called()
    api.disconnect.assert_not_awaited()
    assert defaults(result) == {
        CONF_PROFILE_ID: "profile-1",
        CONF_CHANNEL_SORT: "number",
        CONF_EXCLUDED_CHANNELS: [],
        CONF_INTERRUPT_APP: False,
    }

    # Channels of the new profile can be excluded in the same step
    choice = {
        CONF_PROFILE_ID: "profile-2",
        CONF_CHANNEL_SORT: "favorites",
        CONF_EXCLUDED_CHANNELS: ["14"],
        CONF_INTERRUPT_APP: True,
    }
    with patch.object(hass.config_entries, "async_schedule_reload"):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], choice
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_config_entry.options == choice

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert defaults(result) == choice


async def test_options_log_in_when_the_integration_is_not_running(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, api: MagicMock
) -> None:
    mock_config_entry.add_to_hass(hass)
    with patch(FLOW_API, return_value=api):
        result = await hass.config_entries.options.async_init(
            mock_config_entry.entry_id
        )

    assert result["type"] is FlowResultType.FORM
    api.disconnect.assert_awaited_once()


async def test_options_report_a_connection_error(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, api: MagicMock
) -> None:
    api.initialize.side_effect = LGHorizonApiConnectionError("down")
    mock_config_entry.add_to_hass(hass)
    with patch(FLOW_API, return_value=api):
        result = await hass.config_entries.options.async_init(
            mock_config_entry.entry_id
        )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_migration_runs_once_and_keeps_the_setting(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={"country_code": "nl", CONF_INTERRUPT_APP: True},
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)
    assert entry.version == ConfigFlow.VERSION
    assert entry.data[CONF_INTERRUPT_APP] is True


async def test_options_without_profiles_still_show_the_other_settings(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, api: MagicMock
) -> None:
    api.get_profiles.return_value = {}
    api.get_profile_channels = AsyncMock(return_value=CHANNELS["profile-1"])
    mock_config_entry.add_to_hass(hass)
    hass.data[DOMAIN] = {mock_config_entry.entry_id: {API: api}}

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert CONF_PROFILE_ID not in defaults(result)

    choice = {
        CONF_CHANNEL_SORT: "alpha",
        CONF_EXCLUDED_CHANNELS: ["4"],
        CONF_INTERRUPT_APP: False,
    }
    with patch.object(hass.config_entries, "async_schedule_reload"):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], choice
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("country", list(COUNTRY_SETTINGS))
async def test_new_refresh_token_is_saved_when_options_log_in(
    hass: HomeAssistant, api: MagicMock, country: str
) -> None:
    """Most providers only have a refresh token; the old one may stop working."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={"username": "u", "country_code": country, "refresh_token": "old"},
    )
    entry.add_to_hass(hass)
    with patch(FLOW_API, return_value=api) as login:
        result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    auth = login.call_args.args[0]
    assert auth.country_code == country
    auth.token_refresh_callback("new")
    assert entry.data["refresh_token"] == "new"
