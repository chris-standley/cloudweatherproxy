"""The web server for the CloudWeatherProxy integration."""

from __future__ import annotations

import hmac
from http import HTTPStatus
from ipaddress import ip_address
import logging
import secrets

from .aiocloudweather import CloudWeatherListener
from aiohttp import web
from aiohttp.web_exceptions import HTTPClientError

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import HomeAssistantView
from homeassistant.helpers.http import KEY_AUTHENTICATED
from homeassistant.util.network import is_local

from .const import CONF_WEBHOOK_ID, DOMAIN, WEBHOOK_PATH

_LOGGER = logging.getLogger(__name__)


def generate_webhook_id() -> str:
    """Return a new random webhook ID, as Home Assistant webhooks use."""
    return secrets.token_hex(32)


def webhook_paths(webhook_id: str) -> dict[str, str]:
    """Return the paths a forwarding HTTP server should send uploads to."""
    base = f"{WEBHOOK_PATH}/{webhook_id}"
    return {
        "wunderground_path": f"{base}/weatherstation/updateweatherstation.php",
        "weathercloud_path": f"{base}/v01/set/…",
    }


class WundergroundReceiver(HomeAssistantView):
    """Wunderground receiver."""

    name = f"api:{DOMAIN}:wunderground"
    url = "/wunderground/weatherstation/updateweatherstation.php"

    def __init__(self, listener: CloudWeatherListener) -> None:
        """Initialize the Wunderground receiver."""
        self.listener = listener

    async def get(
        self,
        request: web.Request,
    ) -> web.Response:
        """Handle Wunderground request."""

        if not request[KEY_AUTHENTICATED]:
            return web.Response(status=HTTPStatus.UNAUTHORIZED)

        try:
            return await self.listener.handler(request)
        except HTTPClientError as e:
            _LOGGER.error(e)
            return web.Response(status=HTTPStatus.BAD_REQUEST)


class WeathercloudReceiver(HomeAssistantView):
    """Weathercloud receiver."""

    name = f"api:{DOMAIN}:weathercloud"
    url = "/weathercloud/v01/set/{values:.*}"

    def __init__(self, listener: CloudWeatherListener) -> None:
        """Initialize the Weathercloud receiver."""
        self.listener = listener

    async def get(
        self,
        request: web.Request,
        values: str,
    ) -> web.Response:
        """Handle Weathercloud request."""

        if not request[KEY_AUTHENTICATED]:
            return web.Response(status=HTTPStatus.UNAUTHORIZED)

        try:
            return await self.listener.handler(request)
        except HTTPClientError as e:
            _LOGGER.error(e)
            return web.Response(status=HTTPStatus.BAD_REQUEST)


class _WebhookReceiver(HomeAssistantView):
    """Base for receivers authenticated by a webhook ID in the URL.

    Weather stations can't send an access token, so these routes need no Home
    Assistant login. Instead the URL carries the config entry's webhook ID, a
    random secret, and only requests from the local network are accepted (the
    station or the forwarding HTTP server is always on the LAN). This is the
    same model as Home Assistant's own webhooks, which can't be used directly
    because Weathercloud sends its data in the URL path.

    The listener is looked up per request, so a reloaded or reconfigured entry
    is picked up without registering the routes again.
    """

    requires_auth = False
    cors_allowed = False

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the receiver."""
        self.hass = hass

    def _listener_for(
        self, request: web.Request, webhook_id: str
    ) -> CloudWeatherListener | None:
        """Return the listener of the entry this webhook ID belongs to."""
        try:
            remote = ip_address(request.remote or "")
        except ValueError:
            return None
        if not is_local(remote):
            _LOGGER.warning(
                "Ignoring weather station upload from non-local address %s", remote
            )
            return None

        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if entry.state is not ConfigEntryState.LOADED:
                continue
            expected = entry.data.get(CONF_WEBHOOK_ID)
            if expected and hmac.compare_digest(
                expected.encode(), webhook_id.encode()
            ):
                return entry.runtime_data.listener
        return None

    async def _handle(self, request: web.Request, webhook_id: str) -> web.Response:
        """Pass the upload to the listener if the webhook ID matches."""
        listener = self._listener_for(request, webhook_id)
        if listener is None:
            # As for Home Assistant webhooks: don't reveal whether the ID exists.
            return web.Response(status=HTTPStatus.NOT_FOUND)

        try:
            return await listener.handler(request)
        except HTTPClientError as e:
            _LOGGER.error(e)
            return web.Response(status=HTTPStatus.BAD_REQUEST)


class WundergroundWebhookReceiver(_WebhookReceiver):
    """Wunderground receiver authenticated by webhook ID."""

    name = f"api:{DOMAIN}:webhook:wunderground"
    url = WEBHOOK_PATH + "/{webhook_id}/weatherstation/updateweatherstation.php"

    async def get(self, request: web.Request, webhook_id: str) -> web.Response:
        """Handle Wunderground request."""
        return await self._handle(request, webhook_id)


class WeathercloudWebhookReceiver(_WebhookReceiver):
    """Weathercloud receiver authenticated by webhook ID."""

    name = f"api:{DOMAIN}:webhook:weathercloud"
    url = WEBHOOK_PATH + "/{webhook_id}/v01/set/{values:.*}"

    async def get(
        self, request: web.Request, webhook_id: str, values: str
    ) -> web.Response:
        """Handle Weathercloud request."""
        return await self._handle(request, webhook_id)
