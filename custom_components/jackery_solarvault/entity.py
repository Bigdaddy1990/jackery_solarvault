"""Shared entity base class."""

from collections.abc import Mapping
from copy import deepcopy
import logging
from typing import TYPE_CHECKING, Any, NoReturn, cast

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo

try:
    from homeassistant.helpers.device_registry import ChildDeviceInfo
except ImportError:
    if not TYPE_CHECKING:
        ChildDeviceInfo = DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DEFAULT_DEVICE_MODEL_FALLBACK,
    DOMAIN,
    FIELD_CURRENT_VERSION,
    FIELD_DEVICE_NAME,
    FIELD_DEVICE_SN,
    FIELD_DEV_MODEL,
    FIELD_MAC,
    FIELD_MODEL,
    FIELD_MODEL_NAME,
    FIELD_ONLINE_STATE,
    FIELD_ONLINE_STATUS,
    FIELD_SCAN_NAME,
    FIELD_TYPE_NAME,
    FIELD_VERSION,
    FIELD_WNAME,
    MANUFACTURER,
    PAYLOAD_ALARM,
    PAYLOAD_BATTERY_TRENDS,
    PAYLOAD_CT_METER,
    PAYLOAD_DEVICE,
    PAYLOAD_DEVICE_STATISTIC,
    PAYLOAD_DISCOVERY,
    PAYLOAD_HOME_TRENDS,
    PAYLOAD_HTTP_PROPERTIES,
    PAYLOAD_LOCATION,
    PAYLOAD_OTA,
    PAYLOAD_PRICE,
    PAYLOAD_PROPERTIES,
    PAYLOAD_PV_TRENDS,
    PAYLOAD_SOCKET_STAT,
    PAYLOAD_STATISTIC,
    PAYLOAD_SYMMETRY_STAT,
    PAYLOAD_SYSTEM,
    PAYLOAD_TASK_PLAN,
    PAYLOAD_WEATHER_PLAN,
)
from .coordinator import JackerySolarVaultCoordinator
from .ingest import is_blank
from .util import (
    first_nonblank_text,
    jackery_online_state,
    nonblank_text,
    normalize_mac_address,
    smart_meter_identity,
    smart_plug_serial,
    stable_subdevice_key,
    subdevice_branding,
)

_LOGGER = logging.getLogger(__name__)

HTTP_DATA_SOURCES = ("http",)
LAYER5_DATA_SOURCES = ("cloud_mqtt", "local_mqtt", "ble")
ALL_LIVE_DATA_SOURCES = (*HTTP_DATA_SOURCES, *LAYER5_DATA_SOURCES)
LAYER5_COMMAND_SOURCES = ("ble", "cloud_mqtt")
HTTP_COMMAND_SOURCES = ("http",)
HTTP_AND_LAYER5_COMMAND_SOURCES = (*HTTP_COMMAND_SOURCES, *LAYER5_COMMAND_SOURCES)
_SOURCE_FIELD_SEQUENCE_ATTRIBUTES = (
    "app_fields",
    "source_keys",
    "required_property_keys",
    "aliases",
    "negative_aliases",
    "sum_fields",
    "negative_sum_fields",
    "fallback_fields",
)
_SOURCE_FIELD_SCALAR_ATTRIBUTES = ("field", "smali_field", "stat_key")
_FALLBACK_SOURCE_FIELD_INDEX = 1


def property_data_sources(
    *fields: str,
    layer5_proven: bool = False,
) -> tuple[str, ...]:
    """Return the App-proven source family for property-model fields.

    HomeBody, SystemBody, PortableBody and decoded subdevice property models
    are available through the documented HTTP property/shadow reads and the
    decoded Layer-5 observation pipeline. A description with no property field
    stays HTTP-only; this is the safe default for statistics, plans, price,
    discovery and other REST-owned sections.
    """
    return ALL_LIVE_DATA_SOURCES if layer5_proven and any(fields) else HTTP_DATA_SOURCES


def payload_properties_for_sources(
    payload: dict[str, Any],
    data_sources: tuple[str, ...] = ALL_LIVE_DATA_SOURCES,
) -> dict[str, Any]:
    """Return the transport-neutral coordinator-resolved live properties.

    ``data_sources`` remains part of the entity-description interface, but it
    must never filter already-decoded live values. HTTP, cloud MQTT, local MQTT
    and BLE all contribute to the same non-blank property snapshot.
    """
    del data_sources
    http_props = payload.get(PAYLOAD_HTTP_PROPERTIES) or {}
    resolved = dict(http_props) if isinstance(http_props, dict) else {}
    props = payload.get(PAYLOAD_PROPERTIES) or {}
    if isinstance(props, dict):
        for key, value in props.items():
            if key not in resolved or not is_blank(value):
                resolved[key] = value
    return resolved


def raise_entity_action_error(
    entity_key: str, device_id: str, error: object
) -> NoReturn:
    """Raise the shared translated action failure with its original context."""
    raise HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="entity_action_failed",
        translation_placeholders={
            "entity": entity_key,
            "device_id": device_id,
            "error": str(error),
        },
    )


def _state_attributes_without_receipt_times(
    attributes: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Compare sensor evidence without generating events for receipt clocks alone.

    The original attributes and source receipts remain complete. Only the
    comparison omits these two bookkeeping fields inside field observations.
    Alarm times, reset boundaries, values and source selection stay significant.
    """
    if not isinstance(attributes, Mapping):
        return attributes
    layers = attributes.get("layer_source_fields")
    if not isinstance(layers, Mapping):
        return attributes
    return {
        **attributes,
        "layer_source_fields": {
            source: {
                **receipt,
                "field_observations": [
                    {
                        key: value
                        for key, value in observation.items()
                        if key not in {"observed_at", "received_at_monotonic"}
                    }
                    if isinstance(observation, Mapping)
                    else observation
                    for observation in receipt.get("field_observations", [])
                ],
            }
            if isinstance(receipt, Mapping)
            else receipt
            for source, receipt in layers.items()
        },
    }


def _set_device_info_value(info: object, field: str, value: object) -> None:
    """Set one DeviceInfo field across the pre-2026.11 dict and dataclass APIs."""
    if isinstance(info, dict):
        cast("dict[str, object]", info)[field] = value
        return
    setattr(info, field, value)


class JackeryEntity(CoordinatorEntity[JackerySolarVaultCoordinator]):
    """Jackery entity."""

    _attr_has_entity_name = True
    data_sources: tuple[str, ...] = HTTP_DATA_SOURCES
    command_sources: tuple[str, ...] = ()
    app_fields: tuple[str, ...] = ()
    availability_uses_supervisor = False
    device_registry_role = "head"

    def __init__(
        self,
        coordinator: JackerySolarVaultCoordinator,
        device_id: str,
        key_suffix: str,
    ) -> None:
        """Initialise the entity from the coordinator and description."""
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_unique_id = f"{device_id}_{key_suffix}"
        self._availability_cache_active = False
        self._cached_available = False

    def _apply_via_device(self, info: DeviceInfo) -> None:
        """Link a subdevice DeviceInfo to its parent main device.

        HA 2026.9 removed ``DeviceInfo["via_device"]`` (an identifier tuple) in
        favour of ``via_device_id``, which must be a real device-registry id.
        ``_async_register_main_devices`` registers every main device during
        setup, before any entity is added, so this lookup resolves. If it ever
        misses, the link is omitted rather than guessed — an invented id would
        be rejected by the registry.
        """
        # `self.hass` is only bound once the platform adds the entity, while
        # `device_info` is read earlier, so resolve through the coordinator.
        # Both attributes are read defensively: `device_info` must stay a pure,
        # always-callable property, and an unresolvable parent only costs the
        # hierarchy link, never the device itself.
        hass = getattr(self.coordinator, "hass", None)
        config_entry = getattr(self.coordinator, "config_entry", None)
        if hass is None or config_entry is None:
            return
        registry = dr.async_get(hass)
        parent = (
            registry.async_get_device_by_identifier(
                (DOMAIN, self._device_id),
                config_entry.entry_id,
            )
            if hasattr(registry, "async_get_device_by_identifier")
            else registry.async_get_device(identifiers={(DOMAIN, self._device_id)})
        )
        if parent is not None:
            _set_device_info_value(info, "via_device_id", parent.id)

    def _pack_child_device_info(
        self, *, name: str | None = None
    ) -> ChildDeviceInfo | None:
        """Use one parent-bound child identity for every battery-pack entity.

        HA 2026.11 distinguishes ChildDeviceInfo from DeviceInfo. An identifier
        already owned by a child must not be registered as a full device.
        Earlier HA versions keep the existing DeviceInfo compatibility path.
        """
        if not hasattr(dr, "ChildDeviceInfo"):
            return None
        hass = getattr(self.coordinator, "hass", None)
        entry = getattr(self.coordinator, "config_entry", None)
        pack_key = getattr(self, "_pack_key", None)
        if hass is None or entry is None or not isinstance(pack_key, str):
            return None
        registry = dr.async_get(hass)
        parent_identifier = (DOMAIN, self._device_id)
        parent = (
            registry.async_get_device_by_identifier(parent_identifier, entry.entry_id)
            if hasattr(registry, "async_get_device_by_identifier")
            else registry.async_get_device(identifiers={parent_identifier})
        )
        if parent is None or parent.config_entry_id != entry.entry_id:
            return None
        identifier = (DOMAIN, f"{self._device_id}_{pack_key}")
        if name is not None:
            return ChildDeviceInfo(
                identifiers={identifier}, name=name, parent_device_id=parent.id
            )
        return ChildDeviceInfo(identifiers={identifier}, parent_device_id=parent.id)

    @property
    def _payload(self) -> dict[str, Any]:
        return (self.coordinator.data or {}).get(self._device_id, {}) or {}

    @property
    def device_id(self) -> str:
        """The coordinator device identifier for this entity."""
        return self._device_id

    @property
    def payload(self) -> dict[str, Any]:
        """This entity's complete coordinator payload."""
        return self._payload

    @property
    def merged_properties(self) -> dict[str, Any]:
        """The transport-merged device properties."""
        return self._properties

    @property
    def http_properties(self) -> dict[str, Any]:
        """The HTTP-only device properties."""
        return self._http_properties

    @property
    def device_meta(self) -> dict[str, Any]:
        """The device metadata section."""
        return self._device_meta

    def payload_section_for_sources(
        self,
        section: str,
        data_sources: tuple[str, ...] = ALL_LIVE_DATA_SOURCES,
    ) -> dict[str, Any]:
        """Return one payload section resolved for the requested sources."""
        return self._payload_section_for_sources(section, data_sources)

    def layer_source_attributes(
        self,
        section: str,
        *fields: str,
        identity: str = "",
        receipts: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Bind one native identity to own-layer candidates and selected fields."""
        reader = getattr(self.coordinator, "layer_source_payloads", None)
        if not callable(reader):
            return {}
        layers = (
            receipts
            if receipts is not None
            else reader(self._device_id, section, identity, fields=fields)
        )
        if not isinstance(layers, dict) or not layers:
            return {}
        if section == PAYLOAD_PROPERTIES:
            provenance = getattr(self.coordinator, "_property_source_state", {}).get(
                self._device_id, {}
            )
        else:
            selected = getattr(self.coordinator, "_accessory_source_state", {}).get((
                self._device_id,
                section,
                identity,
            ))
            provenance = selected.provenance if selected is not None else {}
        return {
            "source_unique_id": self.unique_id,
            "layer_source_fields": {
                source: {
                    "values": {field: receipt["values"].get(field) for field in fields},
                    "field_observations": [
                        item
                        for item in receipt["field_observations"]
                        if item["path"] and item["path"][0] in fields
                    ],
                }
                for source, receipt in layers.items()
            },
            "selected_field_sources": {
                "/".join(path) if isinstance(path, tuple) else path: info.source.value
                for path, info in provenance.items()
                if (path[0] if isinstance(path, tuple) else path) in fields
            },
        }

    @property
    def _properties(self) -> dict[str, Any]:
        return self._source_properties(ALL_LIVE_DATA_SOURCES)

    @property
    def _merged_properties(self) -> dict[str, Any]:
        props = self._payload.get(PAYLOAD_PROPERTIES) or {}
        return props if isinstance(props, dict) else {}

    @property
    def _http_properties(self) -> dict[str, Any]:
        props = self._payload.get(PAYLOAD_HTTP_PROPERTIES) or {}
        return props if isinstance(props, dict) else {}

    def _source_properties(
        self,
        data_sources: tuple[str, ...],
    ) -> dict[str, Any]:
        """Return live properties without reapplying transport priority."""
        return payload_properties_for_sources(self._payload, data_sources)

    def _payload_section_for_sources(
        self,
        section: str,
        data_sources: tuple[str, ...] = ALL_LIVE_DATA_SOURCES,
    ) -> dict[str, Any]:
        if section == PAYLOAD_PROPERTIES:
            return self._source_properties(data_sources)
        source = self._payload.get(section) or {}
        return source if isinstance(source, dict) else {}

    def _payload_for_sources(
        self,
        data_sources: tuple[str, ...] = ALL_LIVE_DATA_SOURCES,
    ) -> dict[str, Any]:
        payload = dict(self._payload)
        payload[PAYLOAD_PROPERTIES] = self._source_properties(data_sources)
        return payload

    @property
    def _device_meta(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_DEVICE) or {}

    @property
    def _discovery(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_DISCOVERY) or {}

    @property
    def _system(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_SYSTEM) or {}

    @property
    def _statistic(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_STATISTIC) or {}

    @property
    def _price(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_PRICE) or {}

    @property
    def _pv_trends(self) -> dict[str, Any]:
        """Photovoltaic trends section from the device payload.

        Returns:
            dict[str, Any]: PV trends data from the device payload, or an empty dict if
            not present.
        """
        return self._payload.get(PAYLOAD_PV_TRENDS) or {}

    @property
    def _alarm(self) -> object:
        """Alarm payload for the device.

        Returns:
            The alarm payload object from the device payload, or None if no alarm data
            is present.
        """
        return self._payload.get(PAYLOAD_ALARM)

    @property
    def _device_statistic(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_DEVICE_STATISTIC) or {}

    @property
    def _ota(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_OTA) or {}

    @property
    def _location(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_LOCATION) or {}

    @property
    def _home_trends(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_HOME_TRENDS) or {}

    @property
    def _battery_trends(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_BATTERY_TRENDS) or {}

    @property
    def _weather_plan(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_WEATHER_PLAN) or {}

    @property
    def _task_plan(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_TASK_PLAN) or {}

    @property
    def _symmetry_stat(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_SYMMETRY_STAT) or {}

    @property
    def _socket_stat(self) -> dict[str, Any]:
        return self._payload.get(PAYLOAD_SOCKET_STAT) or {}

    @property
    def device_info(self) -> DeviceInfo | ChildDeviceInfo:
        """Constructs the DeviceInfo for the parent SolarVault device.

        The result includes the parent identifier, manufacturer, display name,
        model, and optional serial and software versions. Names and models use
        deterministic payload fallbacks so temporary source loss cannot change
        registry identity.

        Returns:
            DeviceInfo: DeviceInfo populated for the parent SolarVault device.
        """
        name = first_nonblank_text(
            self._system.get(FIELD_DEVICE_NAME),
            self._discovery.get(FIELD_DEVICE_NAME),
            self._device_meta.get(FIELD_DEVICE_NAME),
            self._properties.get(FIELD_WNAME),
            fallback=f"Jackery {self._device_id}",
        )

        model = first_nonblank_text(
            self._discovery.get(FIELD_DEV_MODEL),
            self._device_meta.get(FIELD_MODEL_NAME),
            fallback=DEFAULT_DEVICE_MODEL_FALLBACK,
        )
        sw_version = nonblank_text(self._ota.get(FIELD_CURRENT_VERSION))
        sn = first_nonblank_text(
            self._device_meta.get(FIELD_DEVICE_SN),
            self._discovery.get(FIELD_DEVICE_SN),
        )

        info = DeviceInfo(
            identifiers={(DOMAIN, self._device_id)},
            manufacturer=MANUFACTURER,
            name=str(name),
            model=str(model),
            serial_number=sn,
            sw_version=sw_version,
        )
        parent_mac = normalize_mac_address(
            first_nonblank_text(
                self._properties.get(FIELD_MAC),
                self._system.get(FIELD_MAC),
                self._discovery.get(FIELD_MAC),
                self._device_meta.get(FIELD_MAC),
            )
        )
        if parent_mac is not None:
            _set_device_info_value(
                info, "connections", {(dr.CONNECTION_NETWORK_MAC, parent_mac)}
            )
        return self._group_device_info(str(name)) or info

    def _group_device_info(self, name: str) -> DeviceInfo | ChildDeviceInfo | None:
        """Group existing entities without changing their unique IDs."""
        role = getattr(
            getattr(self, "entity_description", None),
            "device_registry_role",
            self.device_registry_role,
        )
        if role == "main_battery":
            hass = getattr(self.coordinator, "hass", None)
            entry = getattr(self.coordinator, "config_entry", None)
            if hass is not None and entry is not None:
                registry = dr.async_get(hass)
                parent = (
                    registry.async_get_device_by_identifier(
                        (DOMAIN, self._device_id), entry.entry_id
                    )
                    if hasattr(registry, "async_get_device_by_identifier")
                    else registry.async_get_device(
                        identifiers={(DOMAIN, self._device_id)}
                    )
                )
                if parent is not None:
                    language = getattr(getattr(hass, "config", None), "language", "en")
                    battery_name = (
                        "Hauptbatterie" if language.startswith("de") else "Main battery"
                    )
                    return ChildDeviceInfo(
                        identifiers={(DOMAIN, f"{self._device_id}_main_battery")},
                        name=f"{name} {battery_name}",
                        parent_device_id=parent.id,
                    )
        if role == "smart_meter":
            ct = self._payload.get(PAYLOAD_CT_METER)
            if isinstance(ct, dict) and ct:
                key = stable_subdevice_key("smart_meter", smart_meter_identity(ct), 1)
                meter = DeviceInfo(
                    identifiers={(DOMAIN, f"{self._device_id}_{key}")},
                    name=f"{name} Smart Meter",
                )
                self._apply_via_device(meter)
                return meter
            return self._registered_smart_meter_info()
        if role in {"pv_input_1", "pv_input_2", "pv_input_3", "pv_input_4"}:
            channel = role[-1]
            hass = getattr(self.coordinator, "hass", None)
            entry = getattr(self.coordinator, "config_entry", None)
            if hass is not None and entry is not None:
                registry = dr.async_get(hass)
                identifier = (DOMAIN, f"{self._device_id}_{role}")
                existing = (
                    registry.async_get_child_device_by_identifier(
                        identifier, entry.entry_id
                    )
                    if hasattr(registry, "async_get_child_device_by_identifier")
                    else registry.async_get_device(identifiers={identifier})
                )
                if isinstance(self._properties.get(f"pv{channel}"), dict) or existing:
                    parent = (
                        registry.async_get_device_by_identifier(
                            (DOMAIN, self._device_id), entry.entry_id
                        )
                        if hasattr(registry, "async_get_device_by_identifier")
                        else registry.async_get_device(
                            identifiers={(DOMAIN, self._device_id)}
                        )
                    )
                    if parent is not None:
                        return ChildDeviceInfo(
                            identifiers={identifier},
                            name=f"{name} PV {channel}",
                            parent_device_id=parent.id,
                        )
        return None

    def _registered_smart_meter_info(self) -> DeviceInfo | None:
        """Keep an existing CT device link through a missing payload."""
        hass = getattr(self.coordinator, "hass", None)
        if hass is None or self.unique_id is None:
            return None
        entities = er.async_get(hass)
        entity_id = entities.async_get_entity_id("sensor", DOMAIN, self.unique_id)
        registered = entities.async_get(entity_id) if entity_id else None
        if registered is None or registered.device_id is None:
            return None
        device = dr.async_get(hass).async_get(registered.device_id)
        if device is None:
            return None
        matching = {
            identifier
            for identifier in device.identifiers
            if identifier[0] == DOMAIN
            and identifier[1].startswith(f"{self._device_id}_smart_meter_")
        }
        if not matching:
            return None
        meter = DeviceInfo(identifiers=matching)
        self._apply_via_device(meter)
        return meter

    def _build_smart_plug_device_info(
        self,
        plug_index: int,
        plug: dict[str, Any],
        plug_key: str | None = None,
    ) -> DeviceInfo:
        """Construct DeviceInfo for a smart-plug subdevice.

        The subdevice remains attached to the parent SolarVault.

        Parameters:
            plug_index (int): 1-based index used to form the subdevice identifier and
            fallback display name.
            plug (dict[str, Any]): Smart-plug payload containing fields such as serial
            numbers, model/type names, scan name, device name, and version.

        Returns:
            DeviceInfo: Device registry metadata for the smart-plug including
            identifiers, manufacturer, name, model, serial_number, sw_version, and
            via_device.
        """
        base_name = first_nonblank_text(
            self._system.get(FIELD_DEVICE_NAME),
            self._discovery.get(FIELD_DEVICE_NAME),
            self._properties.get(FIELD_WNAME),
            fallback=f"Jackery {self._device_id}",
        )
        sn = smart_plug_serial(plug)
        stable_key = plug_key or stable_subdevice_key("smart_plug", sn, plug_index)
        # Branding lookup against the documented accessory catalog so the
        # UI shows "Shelly Plus Plug S" instead of the raw "shellyplusplugs"
        # wire identifier (PROTOCOL §3 + source-of-truth scanName table).
        manufacturer_brand, model_label = subdevice_branding(plug.get(FIELD_SCAN_NAME))
        display_name = first_nonblank_text(
            plug.get(FIELD_DEVICE_NAME),
            model_label,
            plug.get(FIELD_SCAN_NAME),
            fallback=f"Smart Plug {plug_index}",
        )
        model = first_nonblank_text(
            model_label,
            plug.get(FIELD_MODEL),
            plug.get(FIELD_MODEL_NAME),
            plug.get(FIELD_TYPE_NAME),
            fallback="Smart Plug",
        )
        version = first_nonblank_text(
            plug.get(FIELD_VERSION),
            plug.get(FIELD_CURRENT_VERSION),
        )
        info = DeviceInfo(
            identifiers={(DOMAIN, f"{self._device_id}_{stable_key}")},
            manufacturer=manufacturer_brand or MANUFACTURER,
            name=f"{base_name} {display_name}",
            model=str(model),
            serial_number=str(sn) if sn else None,
            sw_version=str(version) if version else None,
        )
        self._apply_via_device(info)
        if mac := normalize_mac_address(plug.get(FIELD_MAC)):
            _set_device_info_value(
                info, "connections", {(dr.CONNECTION_NETWORK_MAC, mac)}
            )
        return info

    def _source_capability_contract(
        self,
        *,
        command_fields_only: bool = False,
    ) -> tuple[
        bool,
        tuple[str, ...],
        tuple[str, ...],
        tuple[str, ...],
        bool,
    ]:
        """Return product support, source declarations and referenced App fields."""
        description = getattr(self, "entity_description", None)
        if description is None:
            description = getattr(self, "_query_description", None)
        product_support = getattr(description, "product_support", None)
        if product_support is None:
            product_support = getattr(self, "product_support", None)
        supported = not callable(product_support) or bool(
            product_support(self._payload),
        )
        data_sources = tuple(
            getattr(description, "data_sources", self.data_sources)
            or HTTP_DATA_SOURCES,
        )
        command_sources = tuple(
            getattr(description, "command_sources", self.command_sources) or (),
        )
        supervisor_only = bool(
            getattr(
                description,
                "availability_uses_supervisor",
                self.availability_uses_supervisor,
            )
        )
        if command_fields_only and not command_sources and not supervisor_only:
            # Passive sensors use transport-neutral observations. Availability
            # needs product support and reachability, with no command-field scan.
            return supported, data_sources, command_sources, (), supervisor_only
        field_candidates: list[str] = []
        for owner in (description, self):
            if owner is None:
                continue
            for attribute in _SOURCE_FIELD_SEQUENCE_ATTRIBUTES:
                values = getattr(owner, attribute, ())
                if isinstance(values, str):
                    field_candidates.append(values)
                elif isinstance(values, tuple):
                    field_candidates.extend(str(value) for value in values if value)
            for attribute in _SOURCE_FIELD_SCALAR_ATTRIBUTES:
                value = getattr(owner, attribute, None)
                if value:
                    field_candidates.append(str(value))
            fallback_sources = getattr(owner, "fallback_sources", ())
            if isinstance(fallback_sources, tuple):
                field_candidates.extend(
                    str(fallback[1])
                    for fallback in fallback_sources
                    if (
                        isinstance(fallback, tuple)
                        and len(fallback) > _FALLBACK_SOURCE_FIELD_INDEX
                        and fallback[_FALLBACK_SOURCE_FIELD_INDEX]
                    )
                )
        return (
            supported,
            data_sources,
            command_sources,
            tuple(dict.fromkeys(field_candidates)),
            supervisor_only,
        )

    def _online_marker_available(self, transport_reachable: bool) -> bool:
        """Return availability after applying the optional cloud online marker."""
        online = self._device_meta.get(FIELD_ONLINE_STATUS)
        if online is None:
            online = self._system.get(FIELD_ONLINE_STATE)
        parsed_online = jackery_online_state(online) if online is not None else None
        if parsed_online is not None:
            return parsed_online or transport_reachable
        return transport_reachable or self._device_id in (self.coordinator.data or {})

    def _calculate_available(self) -> bool:
        """Calculate availability before Home Assistant writes entity state."""
        if self._device_id not in (self.coordinator.data or {}):
            return False
        supported, data_sources, command_sources, fields, supervisor_only = (
            self._source_capability_contract(command_fields_only=True)
        )
        if not supported:
            return False
        source_checker = getattr(
            self.coordinator,
            "is_entity_source_available",
            None,
        )
        if callable(source_checker) and (command_sources or supervisor_only):
            transport_reachable = bool(
                source_checker(
                    self._device_id,
                    data_sources=data_sources,
                    command_sources=command_sources,
                    fields=fields,
                    supervisor_only=supervisor_only,
                )
            )
            if not transport_reachable:
                return False
        else:
            transport_reachable = self.coordinator.is_device_reachable(
                self._device_id,
            )
        if not transport_reachable:
            return False
        # A missing value is ``unknown`` (native_value None), not ``unavailable``:
        # unavailable is reserved for an unreachable device or transport.
        return self._online_marker_available(transport_reachable)

    @callback
    def _refresh_availability_cache(self) -> None:
        """Prepare availability outside Home Assistant's synchronous state write."""
        self._cached_available = self._calculate_available()

    @property
    def available(self) -> bool:
        """Availability prepared for the current coordinator snapshot."""
        if getattr(self, "_availability_cache_active", False):
            return self._cached_available
        return self._calculate_available()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Prepare common availability before listeners write entity states."""
        if self._availability_cache_active:
            self._refresh_availability_cache()
        self._write_prepared_state()

    @callback
    def _write_prepared_state(self) -> None:
        """Write changes immediately; receipt clocks alone do not create events."""
        available = self.available
        state = self.state if available else None
        signature = (
            available,
            type(state),
            state,
            self.capability_attributes,
            self.state_attributes,
            self.unit_of_measurement,
            self.name,
            self.icon,
            self.entity_picture,
            self.assumed_state,
            self.device_class,
            self.supported_features,
            self.attribution,
            _state_attributes_without_receipt_times(self.extra_state_attributes),
        )
        current = self.hass.states.get(self.entity_id)
        if (
            not self.force_update
            and current is not None
            and current is getattr(self, "_prepared_write_state", None)
            and signature == getattr(self, "_prepared_write_signature", None)
        ):
            return
        try:
            captured_signature = deepcopy(signature)
        except (TypeError, ValueError, RecursionError) as _ignored:
            # Unsupported diagnostic objects must retain ordinary state writes.
            captured_signature = None
        generation = getattr(self, "_prepared_write_generation", 0) + 1
        self._prepared_write_generation = generation
        # Capture mutable evidence before synchronous state listeners can change
        # it. A nested write owns the newer signature and must keep its cache.
        super()._handle_coordinator_update()
        if self._prepared_write_generation == generation:
            self._prepared_write_signature = captured_signature
            self._prepared_write_state = self.hass.states.get(self.entity_id)

    async def async_added_to_hass(self) -> None:
        """Prime availability before Home Assistant performs the first state write."""
        self._availability_cache_active = True
        self._prepared_write_signature = None
        self._prepared_write_state = None
        self._refresh_availability_cache()
        try:
            await super().async_added_to_hass()
        except Exception:
            self._availability_cache_active = False
            raise

    async def async_will_remove_from_hass(self) -> None:
        """Stop serving the prepared cache after the entity leaves Home Assistant."""
        self._availability_cache_active = False
        await super().async_will_remove_from_hass()
