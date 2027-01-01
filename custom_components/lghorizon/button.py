"""Buttons for the programme that is on now."""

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
from .planning import current_programme, plan_recording


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add a button for every selected box, when the subscription has replay."""
    api: LGHorizonApi = hass.data[DOMAIN][entry.entry_id][API]
    channels = await api.get_profile_channels()
    start_over = any(api.allows_start_over(channel) for channel in channels.values())
    devices = await api.get_devices()
    selected_devices = entry.data.get(CONF_SELECTED_DEVICES, [])
    buttons: list[LGHorizonButton] = []
    for device in devices.values():
        if selected_devices and device.device_id not in selected_devices:
            continue
        if start_over:
            buttons.append(
                LGHorizonStartOverButton(entry.entry_id, api, device, channels)
            )
        if api.has_recording:
            buttons.append(LGHorizonRecordButton(api, device))
    async_add_entities(buttons)


class LGHorizonButton(ButtonEntity):
    """A button that is available while the box is running."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, api: LGHorizonApi, device: LGHorizonDevice) -> None:
        """Init the button."""
        self._api = api
        self._device = device
        self._attr_unique_id = f"{device.device_id}_{self._attr_translation_key}"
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


class LGHorizonRecordButton(LGHorizonButton):
    """Record the programme that is live on the box, without a question on TV."""

    _attr_translation_key = "record"
    _attr_icon = "mdi:record-rec"

    async def async_press(self) -> None:
        """Plan the recording in the cloud."""
        channel_id, event_id = current_programme(self._device)
        await plan_recording(self._api, channel_id, event_id, series=False)


class LGHorizonStartOverButton(LGHorizonButton):
    """Start what is on TV from the beginning."""

    _attr_translation_key = "start_over"
    _attr_icon = "mdi:skip-backward"

    def __init__(
        self,
        entry_id: str,
        api: LGHorizonApi,
        device: LGHorizonDevice,
        channels: dict[str, LGHorizonChannel],
    ) -> None:
        """Init the button."""
        super().__init__(api, device)
        self._entry_id = entry_id
        self._channels = channels

    def _guide_allows(self, channel_id: str, event_id: str) -> bool:
        """Return False if the guide says that this cannot be started over."""
        guide = self.hass.data[DOMAIN][self._entry_id].get("epg")
        if guide is None:
            return True
        return all(
            event.has_start_over
            for event in guide.events(channel_id)
            if event.event_id == event_id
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
                if (
                    channel is not None
                    and self._api.allows_start_over(channel)
                    and self._guide_allows(state.channel_id, state.id)
                ):
                    await self._device.play_replay(state.id, state.channel_id)
                    return
        raise ServiceValidationError("This programme cannot be started over")
