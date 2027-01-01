"""Choose the profile whose channels and recordings are shown."""

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from .horizon_lib import COUNTRY_SETTINGS, LGHorizonProfile

from .const import API, CONF_COUNTRY_CODE, CONF_PROFILE_ID, DOMAIN, entry_setting


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the profile select; with a single profile there is nothing to choose."""
    profiles = await hass.data[DOMAIN][entry.entry_id][API].get_profiles()
    if len(profiles) > 1:
        async_add_entities([LGHorizonProfileSelect(entry, profiles)])


class LGHorizonProfileSelect(SelectEntity):
    """The same setting as the profile in the options."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:account-switch"
    _attr_should_poll = False

    def __init__(
        self, entry: ConfigEntry, profiles: dict[str, LGHorizonProfile]
    ) -> None:
        """Init the select."""
        self._entry = entry
        self._ids = {profile.name: profile.id for profile in profiles.values()}
        country = COUNTRY_SETTINGS.get(entry.data[CONF_COUNTRY_CODE], {})
        provider = country.get("name", "LG Horizon")
        current = entry_setting(entry, CONF_PROFILE_ID)
        # Same fallback as the library uses
        profile = profiles.get(current) or next(iter(profiles.values()))
        self._attr_unique_id = f"{entry.entry_id}_profile"
        self._attr_name = f"{provider} profile"
        self._attr_options = list(self._ids)
        self._attr_current_option = profile.name

    async def async_select_option(self, option: str) -> None:
        """Store the profile and reload, as saving the options does."""
        if option == self.current_option:
            return
        self.hass.config_entries.async_update_entry(
            self._entry,
            options={**self._entry.options, CONF_PROFILE_ID: self._ids[option]},
        )
        self.hass.config_entries.async_schedule_reload(self._entry.entry_id)
