"""Per-device Native API session used by pairing and runtime.

Homey keeps one ESPHome node per device. Pairing uses the free function
:func:`probe_esphome_device`. A runtime device keeps redialing after a
failure or drop, and a Homey discovery sighting only brings the next
attempt forward.

Commands are gated on :attr:`SessionState.READY` so Homey defaults cannot
reach the node before the initial state dump has been applied.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import secrets
from collections.abc import Awaitable, Callable
from enum import Enum, auto
from typing import Any

from aioesphomeapi import (
    ZERO_NOISE_PSK,
    APIClient,
    APIConnectionError,
    ConnectionClosedEvent,
    DeviceInfo,
    EntityInfo,
    EntityState,
    ReconnectLogic,
    RequiresEncryptionAPIError,
    UserService,
)

from homey_esphomedriver.esphome_util import (
    normalize_mac,
    should_stop_reconnect,
)
from homey_esphomedriver.profile import DEFAULT_CLIENT_INFO

_LOGGER = logging.getLogger(__name__)

DEFAULT_API_PORT = 6053
"""ESPHome native API port used when discovery omits it."""

StateCallback = Callable[[EntityState], None]
EntitiesCallback = Callable[[list[EntityInfo]], None]
DebugCallback = Callable[..., None]


class SessionState(Enum):
    """Lifecycle of a runtime Native API session."""

    DISCONNECTED = auto()
    CONNECTED = auto()
    READY = auto()


class EspHomeClient:
    """Native API session for one ESPHome node.

    Runtime devices call :meth:`start` once and the session reconnects on its
    own; :meth:`request_connect` skips the wait. Commands stay gated until
    ``on_connected`` returns so Homey ``set_settings`` / ``set_available``
    cannot race native API writes.
    """

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_API_PORT,
        *,
        name: str | None = None,
        noise_psk: str | None = None,
        expected_mac: str | None = None,
        client_info: str = DEFAULT_CLIENT_INFO,
        timezone: str | None = None,
        deep_sleep: bool = False,
        on_entities: EntitiesCallback | None = None,
        on_connected: Callable[[DeviceInfo], Awaitable[None]] | None = None,
        on_disconnected: Callable[[bool], Awaitable[None]] | None = None,
        on_connect_error: Callable[[Exception], Awaitable[None]] | None = None,
        on_ready: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """Create a session for one ESPHome node.

        Args:
            host: Node address from discovery or settings.
            port: Native API port.
            name: Hostname used by ReconnectLogic logs.
            noise_psk: Noise encryption key, or ``None`` for plaintext.
            expected_mac: Paired MAC; a node with another MAC is rejected.
            client_info: Name shown on the node for this Homey client.
            timezone: IANA timezone sent to a node that asks for the time;
                ``None`` lets aioesphomeapi detect one.
            deep_sleep: Treat disconnects as expected while the node is sleeping.
            on_entities: Gets the node's entities on each login, before the
                session subscribes to states.
        """
        if not host:
            raise ValueError("ESPHome host is required")

        self._host = host
        self._port = int(port) if port else DEFAULT_API_PORT
        self._name = name or None
        self._noise_psk = noise_psk or None
        self._expected_mac = normalize_mac(expected_mac) if expected_mac else None
        self._client_info = client_info
        self._timezone = timezone or None
        self._deep_sleep = deep_sleep
        self._on_entities = on_entities
        self._on_connected = on_connected
        self._on_disconnected = on_disconnected
        self._on_connect_error = on_connect_error
        self._on_ready = on_ready
        self._ready_task: asyncio.Task[None] | None = None

        self._on_state: StateCallback | None = None
        self._cli: APIClient | None = None
        self._reconnect: ReconnectLogic | None = None
        self._device_info: DeviceInfo | None = None
        self._state = SessionState.DISCONNECTED

    @property
    def host(self) -> str:
        return self._host

    @property
    def port(self) -> int:
        return self._port

    @property
    def state(self) -> SessionState:
        """Current session gate: disconnected, connected, or ready for commands."""
        return self._state

    @property
    def available(self) -> bool:
        """Whether the session is ready for commands."""
        return self._state is SessionState.READY

    @property
    def device_info(self) -> DeviceInfo | None:
        return self._device_info

    @property
    def deep_sleep(self) -> bool:
        """Settings hint until the first login, then ``DeviceInfo.has_deep_sleep``."""
        return self._deep_sleep

    @property
    def api(self) -> APIClient:
        """Underlying aioesphomeapi client.

        Raises:
            APIConnectionError: If the client has not been constructed yet.
        """
        if self._cli is None:
            raise APIConnectionError("ESPHome client has not been created yet")
        return self._cli

    async def start(self, on_state: StateCallback) -> None:
        """Start ReconnectLogic and keep the node connected at runtime.

        Args:
            on_state: Sync callback for subscribed entity states. It runs in
                the Native API read callback, so it must not block.
        """
        if self._reconnect is not None:
            return

        await self._ensure_stopped()
        self._on_state = on_state
        cli = self._cli = self._create_client()

        def log_drop(event: ConnectionClosedEvent) -> None:
            # ReconnectLogic turns off the library's own line for this.
            if event.error is not None and not event.expected_disconnect:
                _LOGGER.warning("%s: Connection lost: %s", cli.log_name, event.error)

        cli.add_connection_closed_callback(log_drop)
        self._reconnect = ReconnectLogic(
            client=self._cli,
            on_connect=self._handle_connect,
            on_disconnect=self._handle_disconnect,
            name=self._name,
            on_connect_error=self._handle_connect_error,
            # Homey runs mDNS discovery; its sightings reach request_connect().
            zeroconf_wake=False,
            # A sighting while connected pings now, so a node that rebooted
            # without a goodbye drops on its TCP reset, not the pong timeout.
            probe_on_announce=True,
        )
        self._reconnect.deep_sleep = self._deep_sleep
        await self._reconnect.start()

    async def stop(self) -> None:
        """Stop reconnect attempts and close the API session."""
        self._on_state = None
        await self._ensure_stopped()
        self._device_info = None

    async def update_endpoint(self, *, host: str, port: int) -> None:
        """Rebuild the session at a new address.

        The old address is dropped: another node may hold it by now.
        """
        self._host = host
        self._port = port
        await self._ensure_stopped()
        # Read after the await: stop() may have run in the meantime.
        if self._on_state is not None:
            await self.start(self._on_state)

    async def request_connect(self) -> None:
        """Homey saw the node: kick a pending connect now, or ping."""
        if self._reconnect is None:
            return
        self._reconnect.notify_device_seen()

    def command(self, name: str, *args: Any, **kwargs: Any) -> None:
        """Forward a native API command.

        Args:
            name: ``APIClient`` method such as ``light_command``.

        Raises:
            APIConnectionError: If the session is not :attr:`SessionState.READY`.
        """
        if self._state is not SessionState.READY:
            raise APIConnectionError("ESPHome session is not ready for commands")
        getattr(self.api, name)(*args, **kwargs)

    async def list_entities_services(
        self,
    ) -> tuple[list[EntityInfo], list[UserService]]:
        """List entities on the current connection."""
        return await self.api.list_entities_services()

    def _create_client(self) -> APIClient:
        """Build a fresh APIClient from the current endpoint settings."""
        return APIClient(
            self._host,
            self._port,
            client_info=self._client_info,
            noise_psk=self._noise_psk,
            expected_mac=self._expected_mac,
            timezone=self._timezone,
        )

    def _mark_ready(self) -> None:
        """Leave commands blocked if the session dropped during ``on_connected``."""
        if self._state is not SessionState.CONNECTED:
            return
        self._state = SessionState.READY
        on_ready = self._on_ready
        if on_ready is None:
            return
        task = self._ready_task
        if task is not None and not task.done():
            task.cancel()
        self._ready_task = asyncio.create_task(self._emit_ready(on_ready))

    async def _emit_ready(self, on_ready: Callable[[], Awaitable[None]]) -> None:
        """Log ``on_ready`` failures so they are not unretrieved task exceptions."""
        try:
            await on_ready()
        except Exception:
            _LOGGER.exception("Error handling ESPHome session ready")

    def _dispatch_state(self, state: EntityState) -> None:
        """Call ``on_state`` inline; handlers start their own Homey write tasks."""
        on_state = self._on_state
        if on_state is None:
            return
        try:
            on_state(state)
        except Exception:
            _LOGGER.exception("Error handling ESPHome entity state")

    async def _ensure_stopped(self) -> None:
        """Tear down ReconnectLogic and any open socket."""
        reconnect = self._reconnect
        self._reconnect = None
        self._state = SessionState.DISCONNECTED
        ready = self._ready_task
        self._ready_task = None
        if ready is not None and not ready.done():
            ready.cancel()

        if reconnect is not None:
            await reconnect.stop()
        if ready is not None:
            await asyncio.gather(ready, return_exceptions=True)

        # Cleared before the await, so an overlapping call cannot drop a newer one.
        cli, self._cli = self._cli, None
        if cli is not None:
            await cli.disconnect(force=True)

    async def _handle_connect(self) -> None:
        """List entities and re-subscribe whenever ReconnectLogic logs in."""
        cli = self.api
        try:
            device_info, entities, _services = await cli.device_info_and_list_entities()
            self._device_info = device_info
            self._name = device_info.name
            self._deep_sleep = device_info.has_deep_sleep
            reconnect = self._reconnect
            if self._on_state is None or reconnect is None:
                return
            reconnect.name = self._name
            reconnect.deep_sleep = self._deep_sleep
            if self._on_entities is not None:
                # Bindings resolve before the state dump starts.
                self._on_entities(entities)
            cli.subscribe_states(self._dispatch_state)
            self._state = SessionState.CONNECTED
        except APIConnectionError as error:
            # The disconnect below counts as expected, so nothing else says why.
            if self._on_state is not None:
                _LOGGER.warning("%s: Could not read entities: %s", cli.log_name, error)
            self._state = SessionState.DISCONNECTED
            # ReconnectLogic only schedules another attempt after on_stop.
            await cli.disconnect()
            return

        if self._on_connected is not None:
            await self._on_connected(device_info)
        self._mark_ready()

    async def _handle_disconnect(self, expected_disconnect: bool) -> None:
        self._state = SessionState.DISCONNECTED
        task = self._ready_task
        if task is not None and not task.done():
            task.cancel()
        # Stopping the session closes the socket; that is not a Homey unavailable.
        if self._on_state is None:
            return
        if self._on_disconnected is not None:
            await self._on_disconnected(expected_disconnect)

    async def _handle_connect_error(self, error: Exception) -> None:
        self._state = SessionState.DISCONNECTED
        if self._on_state is None:
            return
        if self._on_connect_error is not None:
            await self._on_connect_error(error)
        if self._reconnect is None:
            return
        if should_stop_reconnect(error):
            # Keep _on_state so a new address can start over. Clear the
            # reference first: stop() cancels the connect task running this.
            reconnect, self._reconnect = self._reconnect, None
            await reconnect.stop()


async def probe_esphome_device(
    host: str,
    port: int = DEFAULT_API_PORT,
    *,
    noise_psk: str | None = None,
    client_info: str = DEFAULT_CLIENT_INFO,
    timezone: str | None = None,
    debug: DebugCallback | None = None,
) -> tuple[DeviceInfo, list[EntityInfo], list[UserService]]:
    """One-shot probe for the pairing loading view.

    aioesphomeapi does not log connect errors here; the caller decides how a
    failure is logged and shown.
    """
    if not host:
        raise ValueError("ESPHome host is required")

    resolved_port = int(port) if port else DEFAULT_API_PORT
    if debug is not None:
        debug(
            f"Connecting once to {host}:{resolved_port} "
            f"encrypted={noise_psk is not None}"
        )

    cli = APIClient(
        host,
        resolved_port,
        client_info=client_info,
        noise_psk=noise_psk or None,
        timezone=timezone or None,
    )
    try:
        await cli.connect(login=True, log_errors=False)
        device_info, entities, services = await cli.device_info_and_list_entities()
        if debug is not None:
            debug(
                f"Listed {len(entities)} entities / {len(services)} services "
                f"from {device_info.name}"
            )
        return device_info, entities, services
    finally:
        await cli.disconnect(force=True)


async def provision_noise_encryption_key(
    host: str,
    port: int = DEFAULT_API_PORT,
    *,
    client_info: str = DEFAULT_CLIENT_INFO,
    timezone: str | None = None,
    debug: DebugCallback | None = None,
) -> str:
    """Install a generated Noise PSK over ZERO_NOISE_PSK; never persist the zero key.

    A node that already has a key rejects the zero key. aioesphomeapi does not
    log that here; the caller decides how a failure is logged and shown.
    """
    if not host:
        raise ValueError("ESPHome host is required")

    resolved_port = int(port) if port else DEFAULT_API_PORT
    if debug is not None:
        debug(f"Provisioning encryption key on {host}:{resolved_port}")

    cli = APIClient(
        host,
        resolved_port,
        client_info=client_info,
        noise_psk=ZERO_NOISE_PSK,
        timezone=timezone or None,
    )
    try:
        await cli.connect(login=True, log_errors=False)
        device_info = await cli.device_info()
        if not device_info.api_encryption_provisionable:
            raise RequiresEncryptionAPIError(
                "Device cannot provision an encryption key"
            )
        psk = base64.b64encode(secrets.token_bytes(32)).decode()
        if not await cli.noise_encryption_set_key(psk.encode()):
            raise RequiresEncryptionAPIError("Device rejected the encryption key")
        return psk
    finally:
        await cli.disconnect(force=True)
