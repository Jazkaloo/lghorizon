"""Button to start the current programme from the beginning."""

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from .horizon_lib import (
    LGHorizonApi,
    LGHorizonChannel,
    LGHorizonDevice,
    LGHorizonRunningState,
    LGHorizonSourceType,
)

from .const import API, CONF_SELECTED_DEVICES, DOMAIN, signal_device_state


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add a button for every selected box, when the subscription has replay."""
    api: LGHorizonApi = hass.data[DOMAIN][entry.entry_id][API]
    channels = await api.get_profile_channels()
    if not any(api.allows_start_over(channel) for channel in channels.values()):
        return
    devices = await api.get_devices()
    selected_devices = entry.data.get(CONF_SELECTED_DEVICES, [])
    async_add_entities(
        LGHorizonStartOverButton(api, device, channels)
        for device in devices.values()
        if not selected_devices or device.device_id in selected_devices
    )


class LGHorizonStartOverButton(ButtonEntity):
    """Start what is on TV from the beginning."""

    _attr_has_entity_name = True
    _attr_translation_key = "start_over"
    _attr_icon = "mdi:skip-backward"
    _attr_should_poll = False

    def __init__(
        self,
        api: LGHorizonApi,
        device: LGHorizonDevice,
        channels: dict[str, LGHorizonChannel],
    ) -> None:
        """Init the button."""
        self._api = api
        self._device = device
        self._channels = channels
        self._attr_unique_id = f"{device.device_id}_start_over"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.device_id)},
            name=device.device_friendly_name,
            manufacturer=device.manufacturer or "unknown",
            model=device.model or "unknown",
        )

    @property
    def available(self) -> bool:
        """Return True if the box is running."""
        return self._device.device_state.state == LGHorizonRunningState.ONLINE_RUNNING

    async def async_added_to_hass(self) -> None:
        """Follow the state updates the media player receives from the box."""
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                signal_device_state(self._device.device_id),
                self.async_write_ha_state,
            )
        )

    async def async_press(self) -> None:
        """Start the programme or recording from the beginning."""
        state = self._device.device_state
        match state.source_type:
            case LGHorizonSourceType.NDVR if state.id:
                await self._device.play_recording(state.id)
                return
            case LGHorizonSourceType.REPLAY if state.id and state.channel_id:
                await self._device.play_replay(state.id, state.channel_id)
                return
            case LGHorizonSourceType.LINEAR | LGHorizonSourceType.REVIEWBUFFER if (
                state.id
            ):
                channel = self._channels.get(state.channel_id)
                if channel is not None and self._api.allows_start_over(channel):
                    await self._device.play_replay(state.id, state.channel_id)
                    return
        raise ServiceValidationError("This programme cannot be started over")
