"""Options flow for LGHorizon integration."""

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import OptionsFlowWithReload
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    SelectOptionDict,
)
import homeassistant.helpers.config_validation as cv

from .horizon_lib import (
    LGHorizonApi,
    LGHorizonApiError,
    LGHorizonApiUnauthorizedError,
    LGHorizonAuth,
    LGHorizonProfile,
)

from .const import (
    API,
    CHANNEL_SORTS,
    CONF_CHANNEL_SORT,
    CONF_COUNTRY_CODE,
    CONF_EXCLUDED_CHANNELS,
    CONF_PROFILE_ID,
    CONF_REFRESH_TOKEN,
    CONF_INTERRUPT_APP,
    DOMAIN,
    SORT_NUMBER,
    entry_setting,
)

_LOGGER = logging.getLogger(__name__)


class OptionsFlowHandler(OptionsFlowWithReload):
    """Handle options flow for LG Horizon integration."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage the options."""

        if user_input is not None:
            return self.async_create_entry(data=user_input)

        try:
            profiles, channels = await self._async_read_account()
        except (LGHorizonApiError, LGHorizonApiUnauthorizedError):
            _LOGGER.warning("Could not read the account", exc_info=True)
            return self.async_abort(reason="cannot_connect")

        entry = self.config_entry
        profile_id = entry_setting(entry, CONF_PROFILE_ID)
        if profile_id not in profiles:
            profile_id = next(iter(profiles), None)
        channel_selectors = [
            SelectOptionDict(value=number, label=title)
            for number, title in channels.items()
        ]
        excluded_channels = [
            str(number)
            for number in entry_setting(entry, CONF_EXCLUDED_CHANNELS) or []
            if str(number) in channels
        ]

        profile_field = {}
        if profiles:
            profile_field = {
                vol.Required(CONF_PROFILE_ID, default=profile_id): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=profile.id, label=profile.name)
                            for profile in profiles.values()
                        ],
                        mode=SelectSelectorMode.DROPDOWN,
                    ),
                )
            }

        OPTIONS_SCHEMA = vol.Schema(
            {
                **profile_field,
                vol.Required(
                    CONF_CHANNEL_SORT,
                    default=entry_setting(entry, CONF_CHANNEL_SORT, SORT_NUMBER),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=CHANNEL_SORTS,
                        translation_key="channel_sort",
                        mode=SelectSelectorMode.DROPDOWN,
                    ),
                ),
                vol.Required(
                    CONF_EXCLUDED_CHANNELS,
                    default=excluded_channels,
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=channel_selectors,
                        translation_key="excluded_channels",
                        mode=SelectSelectorMode.DROPDOWN,
                        multiple=True,
                    ),
                ),
                vol.Optional(
                    CONF_INTERRUPT_APP,
                    default=entry_setting(entry, CONF_INTERRUPT_APP, False),
                ): cv.boolean,
            }
        )

        return self.async_show_form(step_id="init", data_schema=OPTIONS_SCHEMA)

    async def _async_read_account(
        self,
    ) -> tuple[dict[str, LGHorizonProfile], dict[str, str]]:
        """Return the profiles and the names of their channels by number."""
        entry = self.config_entry
        api: LGHorizonApi | None = (
            self.hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get(API)
        )
        if api is not None:
            # Use the running connection instead of logging in again
            return await self._async_read_profiles(api)

        @callback
        def save_refresh_token(refresh_token: str) -> None:
            self.hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_REFRESH_TOKEN: refresh_token}
            )

        auth = LGHorizonAuth(
            async_get_clientsession(self.hass),
            entry.data[CONF_COUNTRY_CODE],
            entry.data.get(CONF_REFRESH_TOKEN),
            entry.data[CONF_USERNAME],
            entry.data.get(CONF_PASSWORD),
            token_refresh_callback=save_refresh_token,
        )
        api = LGHorizonApi(auth, profile_id=entry_setting(entry, CONF_PROFILE_ID))
        await api.initialize()
        try:
            return await self._async_read_profiles(api)
        finally:
            await api.disconnect()

    @staticmethod
    async def _async_read_profiles(
        api: LGHorizonApi,
    ) -> tuple[dict[str, LGHorizonProfile], dict[str, str]]:
        """Read the profiles, and the channels of all of them together."""
        profiles = await api.get_profiles()
        channels: dict[str, str] = {}
        # Without profiles the library returns all channels of the account
        for profile_id in profiles or [None]:
            for channel in (await api.get_profile_channels(profile_id)).values():
                channels[str(channel.channel_number)] = channel.title
        return profiles, dict(sorted(channels.items(), key=lambda ch: int(ch[0])))
