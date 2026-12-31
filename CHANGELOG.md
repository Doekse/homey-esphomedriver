# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.6.2] - 2026-12-31

### Changed

- A connect error is logged when its cause is new since the last login, instead of on every retry. A rejected key or password says that retrying stopped.
- A dropped connection logs the node and the reason.
- Requires aioesphomeapi 46.37.0 or later. A node that advertises a keepalive interval longer than 60 seconds is pinged at that interval, so it is woken less often and a silent drop takes longer to notice.
- The app template and docs list only `homey-esphomedriver` in `pythonPackages`, which installs aioesphomeapi itself.

### Fixed

- A changed IP address replaces the old one instead of being added after it, so a node that has taken over the old address is no longer dialed.
- A rejected encryption key or password now stops the session, where each discovery sighting used to redial it. A new address from discovery starts it again.
- A login whose entity list fails logs the error.
- Homey no longer warns that the hue and saturation listeners were already registered.
- A name or MAC mismatch keeps being retried on the reconnect backoff instead of waiting for a discovery sighting.

## [0.6.1] - 2026-12-07

### Changed

- Requires aioesphomeapi 46.30.1 or later. With the timezone passed in, aioesphomeapi no longer loads tzlocal, which saves about 7 MB on the first connect.
- `EspHomeClient`, `probe_esphome_device` and `provision_noise_encryption_key` take an optional `timezone` argument (an IANA name).
- The line for each Homey mDNS sighting of a device is debug-only. Homey repeats sightings while the device is connected.
- `EspHomeDevice.debug` writes only when `DEBUG` is enabled in `env.json`, the same as `EspHomeDriver.debug`.
- The pairing probe and key-install connects no longer log aioesphomeapi's "Connection error occurred" warnings. Pairing logs one line when a node asks for an encryption key and logs every other failure itself.
- Pairing logs a rejected encryption key as one plain line instead of an error with a traceback.

### Fixed

- A failed connect or an unexpected disconnect no longer waits for the next Homey mDNS sighting: `ReconnectLogic` keeps retrying on its own backoff, and a sighting only speeds up a pending retry. A node whose handshake was reset no longer stays offline until the app restarts.
- A node that asks for the time gets the Homey's timezone instead of the one aioesphomeapi detected in the app container. When the Homey's timezone changes, each device reconnects once to pass on the new zone.
- Stopping a cover from Homey (`windowcoverings_state` set to `idle`) also stops its tilt when the cover moves its tilt separately (`supports_stop_tilt`).

## [0.6.0] - 2026-11-12

### Breaking

- The library no longer adds capabilities on its own. A driver declares its `capabilities` in `driver.compose.json` and binds each one to an ESPHome entity from `on_esphome_init`, the way Z-Wave and Zigbee drivers do:

  ```python
  self.register_capability("measure_co2", "sensor", "CO2")
  self.register_capability("dim.led", "light", "Status LED")
  ```

  System capability parsers per Homey capability and ESPHome domain supply the values and commands. Pass `report_parser` or `set_parser` to override them, or for an app's own capability.
- Auto-mapping, Refresh, the firmware entity sync and its timeline notification, the diagnostics/configuration toggles and the `device_class` setting are gone from the library; the generic ESPHome app (io.esphome) now carries them. `esphome-defaults` keeps only the device information settings.
- `esphome-homey sync` no longer copies the `esphome_*` and extra `measure_*` capabilities, their icons or the 56 Flow cards. An app that used them adds its own. Sync never deletes, so remove the old copies from `.homeycompose/capabilities`, `.homeycompose/flow` and `assets/capabilities` yourself.
- The `esphome` compose object accepts only `clientInfo`, `projects` and `nativeApps`. A prefix is now a `projects` entry ending in `*`, such as `Brand.*`, so `projectPrefix` is gone and `BrandProfile` has no `project_prefix`. `hiddenEntities`, `deviceEntities`, `capabilityOverrides` and `deviceClassOverrides` are logged and ignored: a device only shows the capabilities its driver declares. The snake_case aliases are gone too.
- `BrandProfile` has no `skip_entity`, `capability_id_for`, `device_class_for`, `after_map` or `replace`; use `dataclasses.replace` for a copy. A class-level `brand_profile = BrandProfile(...)` on a driver raises `TypeError` on init: move its data to the `esphome` object in `driver.compose.json`.
- The pair payload has no `capabilities`, so Homey gives a new device the driver's own. Override `EspHomeDriver.on_pair_device(device, device_info, entities)` to set them from what the node has.
- `EspHomeDevice.on_esphome_init(client)` now runs before the API session starts; the session starts when the hook returns. Use `on_esphome_connected` for anything that needs a connection.
- `units.convert_units(device, capability_id, value)` is now `convert_unit(capability_id, unit, value)`: the unit comes from the entity, not from stored capability options. `esphome_util.format_uptime`, `format_date`, `format_timestamp` and `format_event_type` moved to io.esphome.
- A `binary_sensor` no longer reads `garagedoor_closed` or `locked`, and `sensor`, `binary_sensor`, `text_sensor` and `event` entities do not bind to a Homey capability the user can set, such as `onoff` or `target_temperature`, without a parser. Homey showed a control for them that failed. Use a capability that only shows a value, such as `alarm_contact`, or pass a `report_parser` and set `"setable": false` in `capabilitiesOptions`.

### Added

- `EspHomeDevice.register_capability(capability_id, domain, name, *, device_id=0, set_parser=None, report_parser=None)`, like Z-Wave's `registerCapability`. An entity is named by its domain and name (and sub-device), not by `object_id`, which ESPHome plans to remove. A suffixed id such as `dim.led` uses the parsers of `dim`. `sensor`, `binary_sensor`, `text_sensor`, `number`, `select`, `switch`, `text`, `button` and `event` entities bind to any capability without a parser. Hue and saturation are sent in one command, as `ZwaveLightDevice` does. [CAPABILITIES.md](CAPABILITIES.md) lists every capability per domain and what is not supported.
- System capabilities `windowcoverings_closed` on `cover`, `oscillating` on `fan`, `onoff` on `media_player`, and `alarm_generic` on `alarm_control_panel` (on while triggered).
- `EspHomeDevice.register_state_listener(domain, name, listener)`, like Z-Wave's `registerReportListener`, for what no capability shows, such as firing an app's own Flow card on an event.
- `EspHomeDevice.on_esphome_ready(client)`, a hook that runs once the session accepts commands after each login.
- `EspHomeDevice.unregister_capability(capability_id)` and `EspHomeDevice.entity(domain, name)`, for an app that adds capabilities at runtime or sends a command itself.
- Back a settings-page field with an ESPHome `number`, `select` or `switch` entity by adding `"esphome": {"domain": "number", "name": "Temperature offset"}` to the setting (`domain` follows from the setting type when left out). Saving writes the entity, the setting follows what the node reports, and a save while a deep-sleep node is asleep is applied when it wakes. Convert values per setting with `register_setting(setting_id, to_entity=..., to_setting=...)` from `on_esphome_init`, like Z-Wave's `registerSetting`. Based on the idea in #9 by SoundGoof (Markus Häll).
- A setting template for the device information group, so a driver can declare its own `settings` and keep it with `$extends`. A driver whose own `settings` leave it out fails on init with an error naming the template to add.
- `esphome-homey driver <id>` adds a driver for one product: it syncs, then writes a `driver.compose.json` that accepts the product's ESPHome project and a `device.py` that binds an example capability with `register_capability`. `--project`, `--name` and `--class` set the project, driver name and device class. The driver files were in the package before but no command wrote them.

### Changed

- Each connection lists the node's entities along with its device info, in one request, and binds every capability and linked setting before the state dump starts. Bindings no longer live in the device store.
- Commands to an entity on a sub-device carry its `device_id`.

### Fixed

- A climate or water heater in °F reported its target temperatures to Homey in °F; they are now converted to °C, as the commands already expected.
- Suffixed capabilities such as `dim.x` or `target_temperature.x` got no command listener.

## [0.5.0] - 2026-11-05

### Added

- Post a timeline notification when an automatic firmware sync adds or removes entities, so you can check your Flows. Devices paired before the checkbox existed stay opted in, and a manual Refresh does not notify.
- Sync Homey capabilities when a node reconnects with different firmware: add capabilities for new entities and remove capabilities for entities that are gone, without pressing Refresh. A reconnect with the same firmware does not list entities.
- Provision a Noise encryption key over the zero-PSK handshake during pair/repair when the node is unprovisioned, instead of asking the user to paste one.
- Repair starts on a Maintenance page: Repair Device (existing IP/key flow) or Show Key (copy the stored Noise PSK).
- Accept shell-style patterns in `hiddenEntities`, so a family of entities can be hidden by `debug_*` rather than enumerated.

### Changed

- Fetch only DeviceInfo when the Native API session connects, instead of also listing every entity on each reconnect and deep-sleep wake; initial states arrive sooner because the firmware no longer finishes a listing first.
- Only write the Device Information settings on login when a value changed, instead of a Homey settings round-trip on every reconnect and deep-sleep wake.
- Only write the address, port and hostname to the device store and settings when discovery reports a different value, instead of four Homey round-trips per device on every app start.
- Feed newly discovered IPs into the running Native API client instead of tearing down the session on every mDNS address change.
- Apply each ESPHome entity state inline instead of scheduling an asyncio task per state, so states for hidden entities cost a dict lookup and mapped states skip a task hop. Entity state handlers' `handle()` is now synchronous; start a task for any awaited work.
- After a failed dial or an unexpected drop, wait for Homey discovery to see the node again instead of retrying the last stored IP, and log the failure as one line.
- Require aioesphomeapi 46.25.0. Each device no longer starts its own zeroconf (mDNS) stack after a failed connect; Homey's discovery events now kick a pending connect via `notify_device_seen()`, which also stops each sighting from resetting the reconnect backoff.

### Removed

- `bootstrap.profile_constant()`, which nothing called.

### Fixed

- Drop and reconnect the Native API session right away when Homey rediscovers a node that rebooted without a goodbye, instead of showing it available until the keepalive times out.
- Treat unpublished ESPHome switch, climate, and water-heater state as unknown Homey values instead of off / 0 °C.
- Write NaN and Infinity as unknown for every capability instead of sending them to Homey, where a climate entity reporting NaN before its first reading could crash the Homey SHS main process (#15).
- Skip Flow triggers when an entity state goes unknown, instead of firing "turned false", sending "None", or raising on `float(None)`.
- Mark a deep-sleep node unavailable after a failed dial or an unexpected drop; only a goodbye before sleep keeps it available.

## [0.4.1] - 2026-08-28

### Fixed

- Enable Continue on the encryption-key and Wi-Fi pair views after typing or autofill on iOS (do not use the HTML ``disabled`` attribute).
- List discovered devices during pairing without raising ``NameError: DiscoveryStrategy is not defined``.
- Close the repair session from the view after a successful repair; awaiting ``session.done()`` inside a custom emit handler deadlocks Homey's pair client, which 0.4.0 fixed for ``show_view`` but not for ``done``.

## [0.4.0] - 2026-08-22

### Added

- Map ESPHome lock ``supports_open`` to an ``open`` button that sends ``LockCommand.OPEN`` (door strike / unlatch).
- Offer a generic Press Flow card for suffixed ``button.*`` capabilities.
- Add missing custom capability icons.
- Add ``on_esphome_connected`` so brand devices can run setup after each Native API login.

### Changed

- Map lock ``JAMMED`` to Homey ``alarm_door_fault`` instead of ``alarm_stuck``.

### Fixed

- Pair and repair custom views navigate after their emit resolves, instead of awaiting ``show_view`` from inside the handler (Homey pair-client deadlock on Continue).
- Enable Continue on the encryption-key and Wi-Fi pair views when the field is already filled (autofill / load).
- Fill diagnostic and configuration capabilities from last known states when they are added.
- Offer generic Flow cards for suffixed custom capabilities by adding a hidden bare id Homey's ``$filter`` can match.
- Refresh capabilities installs and drops pair-time Flow-filter markers the same way pairing does.
- Reject capability commands until the Native API session is READY, so Homey cannot write default values on pair or reconnect.
- Register hue/saturation command listeners once so Homey's grouped listener does not log already-registered.
- Derive the ``in/d`` speed divisor from ``in/h`` instead of a standalone constant.
- Treat stored ``None`` capability options as empty so Refresh and init do not raise.

## [0.3.0] - 2026-08-19

### Added

- Maintenance action **Refresh capabilities** remaps the live node: unchanged entities keep their Homey ids, new ones are added, gone or remapped ones are removed.

### Fixed

- Keep Homey's system titles on bare climate capabilities instead of repeating the ESPHome entity name on every row.
- Skip climate ``fan_mode`` updates that are not in the device's picker values.
- Do not mark a Homey device unavailable when the Native API session is stopped on purpose (delete, unload, repair).

## [0.2.0] - 2026-08-19

### Added

- Declare `energy.batteries` as `INTERNAL` so Homey publish validation accepts `alarm_battery` / `measure_battery`.
- Map ESPHome climate presets onto a `thermostat_preset` picker, with Flow cards to react to and set the preset.

### Changed

- Stop setting a pairing icon from Homey device class. Devices keep the driver icon; users can pick Homey's icon override.
- Show "Repair the device" with a subtitle on the first repair view.
- Expose climate fan speeds and custom fan modes on `fan_mode` instead of collapsing them to auto/on/off.
- Use Homey's system `fan_mode` and `fan_speed` instead of custom capability copies.

### Fixed

- Log Homey connect/disconnect callback failures instead of leaving them as unhandled task exceptions.
- Map climate Dry and Fan-only onto `thermostat_mode` instead of treating them as off.

## [0.1.0] - 2026-08-18

### Added

- `EspHomeDriver` and `EspHomeDevice` for Homey Apps SDK v3.
- Mapping of ESPHome entities to Homey capabilities (light, switch, sensor, binary sensor, cover, climate, fan, lock, button, number, select, media player, valve, siren, event, alarm panel, water heater).
- Pairing over mDNS, IP, encryption key, and BLE Improv.
- Brand product filters via the driver compose `esphome` object.
- `esphome-homey sync` to copy Homey Compose templates into the app.

[unreleased]: https://github.com/Doekse/homey-esphomedriver/compare/v0.6.2...HEAD
[0.6.2]: https://github.com/Doekse/homey-esphomedriver/releases/tag/v0.6.2
[0.6.1]: https://github.com/Doekse/homey-esphomedriver/releases/tag/v0.6.1
[0.6.0]: https://github.com/Doekse/homey-esphomedriver/releases/tag/v0.6.0
[0.5.0]: https://github.com/Doekse/homey-esphomedriver/releases/tag/v0.5.0
[0.4.1]: https://github.com/Doekse/homey-esphomedriver/releases/tag/v0.4.1
[0.4.0]: https://github.com/Doekse/homey-esphomedriver/releases/tag/v0.4.0
[0.3.0]: https://github.com/Doekse/homey-esphomedriver/releases/tag/v0.3.0
[0.2.0]: https://github.com/Doekse/homey-esphomedriver/releases/tag/v0.2.0
[0.1.0]: https://github.com/Doekse/homey-esphomedriver/releases/tag/v0.1.0
