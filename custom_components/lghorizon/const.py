"""Constants for the arrisdcx960 integration."""

from typing import Any

from homeassistant.config_entries import ConfigEntry

DOMAIN = "lghorizon"
API = "lghorizon_api"
CONF_COUNTRY_CODE = "country_code"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_REMOTE_KEY = "remote_key"
CONF_MESSAGE = "message"
CONF_PROFILE_ID = "profile_id"
CONF_PROFILE = "profile"
CONF_CHANNEL_SORT = "channel_sort"
CONF_EXCLUDED_CHANNELS = "excluded_channels"
CONF_INTERRUPT_APP = "interrupt_app"
CONF_SELECTED_DEVICES = "selected_devices"
CONF_DEVICE_NAMES = "device_names"

SORT_NUMBER = "number"
SORT_ALPHA = "alpha"
SORT_FAVORITES = "favorites"
CHANNEL_SORTS = [SORT_NUMBER, SORT_ALPHA, SORT_FAVORITES]


RECORD = "record"
REWIND = "rewind"
FAST_FORWARD = "fast_forward"
REMOTE_KEY_PRESS = "remote_key_press"
SKIP_AD_BREAK = "skip_ad_break"
GET_FAVORITES = "get_favorites"
GET_PROGRAMMES = "get_programmes"
GET_PLANNED_RECORDINGS = "get_planned_recordings"
PLAN_RECORDING = "plan_recording"
CANCEL_RECORDING = "cancel_recording"
CONF_CHANNEL = "channel"
CONF_DATE = "date"
CONF_PROGRAMME = "programme"
CONF_SERIES = "series"


def entry_setting(entry: ConfigEntry, key: str, default: Any = None) -> Any:
    """Return a setting: the options when changed there, else the initial setup."""
    return entry.options.get(key, entry.data.get(key, default))


def signal_device_state(device_id: str) -> str:
    """Return the dispatcher signal sent when a box reports a new state."""
    return f"{DOMAIN}_device_state_{device_id}"
