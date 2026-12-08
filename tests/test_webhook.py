"""Tests for the webhook (no access token) receivers."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest  # type: ignore[import-not-found]
from aiohttp.test_utils import make_mocked_request
from homeassistant.config_entries import ConfigEntryState

from cloudweatherproxy.aiocloudweather.server import CloudWeatherListener
from cloudweatherproxy.const import CONF_WEBHOOK_ID, DOMAIN
from cloudweatherproxy.web import (
    WeathercloudWebhookReceiver,
    WundergroundWebhookReceiver,
    generate_webhook_id,
    webhook_paths,
)

WEBHOOK_ID = "a" * 64
WU_QUERY = "ID=12345&PASSWORD=12345&tempf=53.2&humidity=97&baromin=29.95"
WC_VALUES = "wid/12345/key/12345/bar/10101/temp/149/hum/95"


def _hass(listener, state=ConfigEntryState.LOADED, webhook_id=WEBHOOK_ID):
    entry = SimpleNamespace(
        domain=DOMAIN,
        state=state,
        data={CONF_WEBHOOK_ID: webhook_id},
        runtime_data=SimpleNamespace(listener=listener),
    )
    config_entries = MagicMock()
    config_entries.async_entries.side_effect = (
        lambda domain: [entry] if domain == DOMAIN else []
    )
    return SimpleNamespace(config_entries=config_entries)


def _request(path, remote="192.168.1.20"):
    transport = MagicMock()
    transport.get_extra_info.side_effect = (
        lambda name, default=None: (remote, 40000) if name == "peername" else default
    )
    return make_mocked_request("GET", path, transport=transport)


@pytest.fixture
def listener():
    listener = CloudWeatherListener()
    listener.received = []

    async def _cb(dataset):
        listener.received.append(dataset)

    listener.new_dataset_cb.append(_cb)
    return listener


async def test_wunderground_upload(listener):
    view = WundergroundWebhookReceiver(_hass(listener))
    path = f"/api/cloudweatherproxy/{WEBHOOK_ID}/weatherstation/updateweatherstation.php?{WU_QUERY}"
    response = await view.get(_request(path), WEBHOOK_ID)
    assert response.status == 200
    assert response.text == "OK"
    assert len(listener.received) == 1
    assert listener.received[0].station_id == "12345"


async def test_weathercloud_upload(listener):
    view = WeathercloudWebhookReceiver(_hass(listener))
    path = f"/api/cloudweatherproxy/{WEBHOOK_ID}/v01/set/{WC_VALUES}"
    response = await view.get(_request(path), WEBHOOK_ID, WC_VALUES)
    assert response.status == 200
    assert len(listener.received) == 1
    assert listener.received[0].station_id == "12345"


async def test_wrong_webhook_id_is_not_found(listener):
    view = WundergroundWebhookReceiver(_hass(listener))
    wrong = "b" * 64
    path = f"/api/cloudweatherproxy/{wrong}/weatherstation/updateweatherstation.php?{WU_QUERY}"
    response = await view.get(_request(path), wrong)
    assert response.status == 404
    assert listener.received == []


async def test_non_local_address_is_refused(listener):
    view = WundergroundWebhookReceiver(_hass(listener))
    path = f"/api/cloudweatherproxy/{WEBHOOK_ID}/weatherstation/updateweatherstation.php?{WU_QUERY}"
    response = await view.get(_request(path, remote="8.8.8.8"), WEBHOOK_ID)
    assert response.status == 404
    assert listener.received == []


async def test_entry_not_loaded_is_not_found(listener):
    view = WundergroundWebhookReceiver(
        _hass(listener, state=ConfigEntryState.NOT_LOADED))
    path = f"/api/cloudweatherproxy/{WEBHOOK_ID}/weatherstation/updateweatherstation.php?{WU_QUERY}"
    response = await view.get(_request(path), WEBHOOK_ID)
    assert response.status == 404


async def test_entry_without_webhook_id_is_not_found(listener):
    view = WundergroundWebhookReceiver(_hass(listener, webhook_id=None))
    path = f"/api/cloudweatherproxy/{WEBHOOK_ID}/weatherstation/updateweatherstation.php?{WU_QUERY}"
    response = await view.get(_request(path), WEBHOOK_ID)
    assert response.status == 404


def test_views_need_no_login():
    assert WundergroundWebhookReceiver.requires_auth is False
    assert WeathercloudWebhookReceiver.requires_auth is False


def test_generated_ids_are_long_and_unique():
    first, second = generate_webhook_id(), generate_webhook_id()
    assert len(first) == 64
    assert first != second


def test_webhook_paths():
    paths = webhook_paths("abc")
    assert paths["wunderground_path"] == (
        "/api/cloudweatherproxy/abc/weatherstation/updateweatherstation.php"
    )
    assert paths["weathercloud_path"].startswith(
        "/api/cloudweatherproxy/abc/v01/set/")
