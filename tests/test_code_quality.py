"""Lightweight static checks for integration code hygiene."""

import ast
import importlib.util
import json
import pathlib
import re
import sys
import types

# pyrefly: ignore [untyped-import]
import yaml

CUSTOM_COMPONENT = pathlib.Path("custom_components/jackery_solarvault")
CLIENT_PACKAGE = pathlib.Path("custom_components/jackery_solarvault/client")
API_IMPLEMENTATION = CLIENT_PACKAGE / "api.py"
MQTT_IMPLEMENTATION = CLIENT_PACKAGE / "mqtt_push.py"
LOG_METHODS = {"debug", "info", "warning", "error", "exception"}
PERCENT_PLACEHOLDER = re.compile(
    r"(?<!%)%(?:\([^)]+\))?[#0 +\-]*(?:\d+|\*)?(?:\.\d+)?[hlL]?[diouxXeEfFgGcrs]"
)


def _load_util_module() -> tuple[types.ModuleType, types.ModuleType]:
    package_dir = CUSTOM_COMPONENT
    previous_namespace = sys.modules.get("custom_components")
    previous_package = sys.modules.get("custom_components.jackery_solarvault")
    previous_const = sys.modules.get("custom_components.jackery_solarvault.const")
    previous_util = sys.modules.get("custom_components.jackery_solarvault.util")
    sys.modules.setdefault("custom_components", types.ModuleType("custom_components"))
    package = types.ModuleType("custom_components.jackery_solarvault")
    package.__path__ = [str(package_dir)]
    sys.modules.setdefault("custom_components.jackery_solarvault", package)

    const_spec = importlib.util.spec_from_file_location(
        "custom_components.jackery_solarvault.const",
        package_dir / "const.py",
    )
    assert const_spec is not None
    const_module = importlib.util.module_from_spec(const_spec)
    sys.modules[const_spec.name] = const_module
    assert const_spec.loader is not None
    const_spec.loader.exec_module(const_module)

    spec = importlib.util.spec_from_file_location(
        "custom_components.jackery_solarvault.util",
        package_dir / "util.py",
    )
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    try:
        spec.loader.exec_module(module)
    finally:
        if previous_namespace is None:
            sys.modules.pop("custom_components", None)
        else:
            sys.modules["custom_components"] = previous_namespace
        if previous_package is None:
            sys.modules.pop("custom_components.jackery_solarvault", None)
        else:
            sys.modules["custom_components.jackery_solarvault"] = previous_package
        if previous_const is None:
            sys.modules.pop("custom_components.jackery_solarvault.const", None)
        else:
            sys.modules["custom_components.jackery_solarvault.const"] = previous_const
        if previous_util is None:
            sys.modules.pop("custom_components.jackery_solarvault.util", None)
        else:
            sys.modules["custom_components.jackery_solarvault.util"] = previous_util
    return module, const_module


util, const_module = _load_util_module()


def _python_sources() -> list[pathlib.Path]:
    return sorted(CUSTOM_COMPONENT.glob("*.py"))


def _runtime_python_sources() -> list[pathlib.Path]:
    """Return every Python module shipped inside the integration package."""
    return sorted(CUSTOM_COMPONENT.rglob("*.py"))


def _translation_sources() -> dict[str, str]:
    """Return strings.json and every locale translation file."""
    paths = [
        CUSTOM_COMPONENT / "strings.json",
        *sorted((CUSTOM_COMPONENT / "translations").glob("*.json")),
    ]
    return {
        path.relative_to(CUSTOM_COMPONENT).as_posix(): path.read_text(encoding="utf-8")
        for path in paths
    }


def _exception_names(node: ast.AST | None) -> set[str]:
    """Return simple exception names from an except handler type expression."""
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, ast.Tuple):
        return {item.id for item in node.elts if isinstance(item, ast.Name)}
    return set()


def _handler_aborts_reauth_entry_missing(handler: ast.ExceptHandler) -> bool:
    """Return whether an except handler aborts with the missing reauth entry reason."""
    for node in ast.walk(ast.Module(body=handler.body, type_ignores=[])):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "async_abort"
        ):
            continue
        for keyword in node.keywords:
            if (
                keyword.arg == "reason"
                and isinstance(keyword.value, ast.Name)
                and keyword.value.id == "FLOW_ABORT_REAUTH_ENTRY_MISSING"
            ):
                return True
    return False


def test_internal_runtime_imports_are_package_relative() -> None:
    """Internal imports must remain relocatable with the custom component."""
    package = "custom_components.jackery_solarvault"
    failures: list[str] = []
    for path in _runtime_python_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module == package or module.startswith(f"{package}."):
                    failures.append(f"{path}:{node.lineno}: from {module}")
            elif isinstance(node, ast.Import):
                failures.extend(
                    f"{path}:{node.lineno}: import {alias.name}"
                    for alias in node.names
                    if alias.name == package or alias.name.startswith(f"{package}.")
                )

    assert not failures, (
        f"Integration-internal imports must use relative package syntax: {failures}"
    )


def test_api_handles_explicit_binascii_decode_errors() -> None:
    """Malformed cached MQTT seed data must name its concrete decode error."""
    tree = ast.parse(API_IMPLEMENTATION.read_text(encoding="utf-8"))

    assert any(
        isinstance(node, ast.Import)
        and any(alias.name == "binascii" for alias in node.names)
        for node in tree.body
    )
    assert any(
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "binascii"
        and node.attr == "Error"
        for node in ast.walk(tree)
    )


def test_manifest_treats_recorder_as_optional_after_dependency() -> None:
    """HA fixture collection should not hard-require recorder setup."""
    manifest = json.loads(
        (CUSTOM_COMPONENT / "manifest.json").read_text(encoding="utf-8")
    )

    assert "recorder" not in manifest.get("dependencies", [])
    assert "recorder" in manifest.get("after_dependencies", [])
    assert manifest["iot_class"] == "cloud_polling"


def test_manifest_zeroconf_properties_use_lowercase_values() -> None:
    """Zeroconf discovery property values must be lowercase.

    Home Assistant lowercases discovered zeroconf property values before
    matching them against the manifest, so an uppercase manifest value such
    as the old "SolarVault" can never match a real advertisement and would
    silently break zeroconf discovery. This pins the fix that changed the
    "device" property to the lowercase "solarvault".
    """
    manifest = json.loads(
        (CUSTOM_COMPONENT / "manifest.json").read_text(encoding="utf-8")
    )

    zeroconf_entries = manifest.get("zeroconf", [])
    assert zeroconf_entries, "manifest.json must declare zeroconf entries"

    for entry in zeroconf_entries:
        properties = entry.get("properties", {})
        for key, value in properties.items():
            assert isinstance(value, str)
            assert value == value.lower(), (
                f"zeroconf property {key!r} for type {entry.get("type")!r} "
                f"must be lowercase, got {value!r}"
            )

    device_values = {
        entry["properties"]["device"]
        for entry in zeroconf_entries
        if "device" in entry.get("properties", {})
    }
    assert device_values == {"solarvault"}


def test_manifest_zeroconf_covers_expected_service_types() -> None:
    """Both the API and HTTP zeroconf service types must be declared."""
    manifest = json.loads(
        (CUSTOM_COMPONENT / "manifest.json").read_text(encoding="utf-8")
    )

    zeroconf_types = {entry["type"] for entry in manifest.get("zeroconf", [])}
    assert zeroconf_types == {
        "_api._tcp.local.",
        "_http._tcp.local.",
        "_jackery-solarvault._tcp.local.",
    }


def test_manifest_zeroconf_entries_match_expected_structure() -> None:
    """Pin the full zeroconf entry shape, not just the lowercase-value rule.

    Regression guard for the "SolarVault" -> "solarvault" fix: rather than
    only checking casing, compare each entry's full ``type``/``properties``
    mapping against the expected structure so an entry that regresses to the
    old value (or drops the "device" property entirely) fails loudly.
    """
    manifest = json.loads(
        (CUSTOM_COMPONENT / "manifest.json").read_text(encoding="utf-8")
    )

    expected = {
        "_api._tcp.local.": {"device": "solarvault"},
        "_http._tcp.local.": {"device": "solarvault"},
        "_jackery-solarvault._tcp.local.": {"device": "solarvault"},
    }
    entries = manifest.get("zeroconf", [])
    actual = {entry["type"]: entry.get("properties", {}) for entry in entries}
    assert len(entries) == len(expected)
    assert actual == expected


def test_previously_unsorted_imports_no_longer_carry_stale_ruff_ignore() -> None:
    """Imports that are actually sorted must not keep a leftover ignore pragma.

    ``import operator`` in ``__init__.py``, ``import logging`` in
    ``config_flow.py``, the ``dataclass`` import in ``number.py`` and the
    ``TYPE_CHECKING``-only ``Callable`` import in ``sensor.py`` previously
    carried a ``# ruff:ignore[unsorted-imports]`` pragma even though they were
    already correctly ordered relative to their surrounding block. Pin the
    cleanup so the dead pragma is not silently reintroduced.
    """
    checks = {
        CUSTOM_COMPONENT / "__init__.py": "import operator",
        CUSTOM_COMPONENT / "config_flow.py": "import logging",
        CUSTOM_COMPONENT / "number.py": "from dataclasses import dataclass",
        CUSTOM_COMPONENT / "sensor.py": "from collections.abc import Callable",
    }
    for path, plain_import in checks.items():
        text = path.read_text(encoding="utf-8")
        assert plain_import in text, f"{path}: expected import {plain_import!r}"
        stale = f"{plain_import}  # ruff:ignore[unsorted-imports]"
        assert stale not in text, f"{path}: stale unsorted-imports pragma reappeared"


def test_no_duplicate_literal_dict_keys() -> None:
    """Catch accidental duplicate payload keys such as login registerAppId."""
    for path in _python_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict):
                continue
            seen: set[str] = set()
            for key in node.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    assert key.value not in seen, (
                        f"{path}:{node.lineno} duplicates {key.value!r}"
                    )
                    seen.add(key.value)


def test_logging_format_argument_counts_match() -> None:
    """Prevent lazy-logging format strings from receiving extra/missing args."""
    for path in _python_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in LOG_METHODS
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                continue
            fmt = node.args[0].value.replace("%%", "")
            expected = len(PERCENT_PLACEHOLDER.findall(fmt))
            actual = len(node.args) - 1
            assert actual == expected, (
                f"{path}:{node.lineno} logging args mismatch: "
                f"expected {expected}, got {actual}, format={node.args[0].value!r}"
            )


def test_mqtt_wire_message_literals_are_centralized() -> None:
    """Keep documented MQTT messageType strings in const.py only."""
    forbidden = {
        "DevicePropertyChange",
        "ControlCombine",
        "QueryCombineData",
        "UploadCombineData",
        "UploadIncrementalCombineData",
        "UploadWeatherPlan",
        "QueryWeatherPlan",
        "SendWeatherAlert",
        "CancelWeatherAlert",
        "DownloadDeviceSchedule",
        "QuerySubDeviceGroupProperty",
    }
    for path in _python_sources():
        if path.name == "const.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in forbidden:
                raise AssertionError(  # ruff: ignore[raise-exception-with-message]
                    f"{path}:{node.lineno} uses raw MQTT messageType {node.value!r}; "
                    "use const.py instead"
                )


def test_period_reset_descriptions_use_date_type_constants() -> None:
    """Prevent drift between period sensors and documented dateType constants."""
    for path in _python_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg != "reset_period":
                    continue
                if isinstance(keyword.value, ast.Constant) and isinstance(
                    keyword.value.value, str
                ):
                    raise AssertionError(  # ruff: ignore[type-check-without-type-error]  # ruff: ignore[raise-exception-with-message]
                        f"{path}:{keyword.value.lineno} uses raw reset_period "
                        f"{keyword.value.value!r}; use DATE_TYPE_* constants"
                    )


def test_const_exports_are_not_reassigned() -> None:
    """Avoid accidental duplicate constant assignments in const.py."""
    path = CUSTOM_COMPONENT / "const.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    seen: dict[str, int] = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            name = node.target.id
        elif (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
        ):
            name = node.targets[0].id
        else:
            continue
        assert name not in seen, (
            f"{path}:{node.lineno} reassigns {name}; first assignment at line {seen[name]}"  # ruff: ignore[line-too-long]
        )
        seen[name] = node.lineno


def test_ct_wire_keys_are_centralized() -> None:
    """Keep CT/Smart-Meter wire keys centralized in const.py."""
    forbidden = {
        "aPhasePw",
        "bPhasePw",
        "cPhasePw",
        "tPhasePw",
        "anPhasePw",
        "bnPhasePw",
        "cnPhasePw",
        "tnPhasePw",
        "power1",
        "power2",
        "power3",
    }
    for path in _python_sources():
        if path.name == "const.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in forbidden:
                raise AssertionError(  # ruff: ignore[raise-exception-with-message]
                    f"{path}:{node.lineno} uses raw CT wire key {node.value!r}; "
                    "use const.py instead"
                )


def test_mqtt_credential_keys_are_centralized() -> None:
    """Keep login/MQTT credential dict keys centralized in const.py."""
    forbidden = {"mqttPassWord", "userId", "client_id", "user_id"}
    for path in _python_sources():
        if path.name == "const.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in forbidden:
                raise AssertionError(  # ruff: ignore[raise-exception-with-message]
                    f"{path}:{node.lineno} uses raw MQTT credential key {node.value!r}; "  # ruff: ignore[line-too-long]
                    "use const.py instead"
                )


def test_mqtt_topic_literals_are_centralized() -> None:
    """Keep documented MQTT topic layout in const.py only."""
    forbidden = {"hb/app", "hb/app/"}
    for path in _python_sources():
        if path.name == "const.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in forbidden:
                raise AssertionError(  # ruff: ignore[raise-exception-with-message]
                    f"{path}:{node.lineno} uses raw MQTT topic prefix {node.value!r}; "
                    "use MQTT_TOPIC_PREFIX from const.py instead"
                )


def test_app_period_stat_keys_are_centralized() -> None:
    """Keep app period/trend stat-key strings centralized in const.py."""
    forbidden = {
        "totalInCtEnergy",
        "totalOutCtEnergy",
        "totalChgEgy",
        "totalDisChgEgy",
    }
    for path in _python_sources():
        if path.name == "const.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in forbidden:
                raise AssertionError(  # ruff: ignore[raise-exception-with-message]
                    f"{path}:{node.lineno} uses raw app stat key {node.value!r}; "
                    "use APP_STAT_* constants from const.py instead"
                )


def _const_string_values(name: str) -> tuple[str, ...]:
    """Read a tuple/frozenset/list constant of strings from const.py via AST."""
    const_tree = ast.parse((CUSTOM_COMPONENT / "const.py").read_text(encoding="utf-8"))
    env: dict[str, str] = {}
    target_node: ast.AST | None = None
    for node in const_tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if isinstance(node.value, ast.Constant) and isinstance(
                node.value.value, str
            ):
                env[node.target.id] = node.value.value
            if node.target.id == name:
                target_node = node.value
    assert target_node is not None, f"const.py is missing {name}"

    def eval_node(node: ast.AST) -> object:
        """Implement eval node."""
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return env[node.id]
        if isinstance(node, ast.Tuple | ast.List | ast.Set):
            return tuple(eval_node(item) for item in node.elts)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "frozenset"
        ):
            assert node.args, f"frozenset in {name} is missing its iterable"
            iterable = node.args[0]
            assert isinstance(iterable, ast.Tuple | ast.List | ast.Set)
            return tuple(eval_node(item) for item in iterable.elts)
        raise AssertionError(  # ruff: ignore[raise-exception-with-message]
            f"Unsupported const expression in {name}: {ast.dump(node)}"
        )

    values = eval_node(target_node)
    assert isinstance(values, tuple)
    assert all(isinstance(value, str) for value in values)
    return values


def test_app_specific_subdevice_markers_are_centralized() -> None:
    """Avoid scattering magic devType/subType numbers through code."""
    forbidden_contexts = ("FIELD_DEV_TYPE", "FIELD_DEVICE_TYPE", "FIELD_SUB_TYPE")
    for path in _python_sources():
        if path.name == "const.py":
            continue
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and node.value in {"2", "3"}):
                continue
            line = source.splitlines()[node.lineno - 1]
            if any(context in line for context in forbidden_contexts):
                raise AssertionError(  # ruff: ignore[raise-exception-with-message]
                    f"{path}:{node.lineno} uses raw subdevice marker {node.value!r}; "
                    "use SUBDEVICE_TYPE_* constants"
                )


def _class_constant_int(tree: ast.Module, class_name: str, attr_name: str) -> int:
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        for stmt in node.body:
            if not isinstance(stmt, ast.Assign):
                continue
            if not any(
                isinstance(target, ast.Name) and target.id == attr_name
                for target in stmt.targets
            ):
                continue
            if isinstance(stmt.value, ast.Constant) and isinstance(
                stmt.value.value, int
            ):
                return stmt.value.value
    raise AssertionError(f"Missing {class_name}.{attr_name} integer constant")  # ruff: ignore[raise-exception-with-message]


def test_config_entries_do_not_use_internal_version_ladder() -> None:
    """The first public package must not carry internal entry-version history."""
    const_source = (CUSTOM_COMPONENT / "const.py").read_text(encoding="utf-8")
    init_source = (CUSTOM_COMPONENT / "__init__.py").read_text(encoding="utf-8")
    config_tree = ast.parse(
        (CUSTOM_COMPONENT / "config_flow.py").read_text(encoding="utf-8")
    )

    assert "CONFIG_ENTRY_VERSION" not in const_source
    assert "CONF_DEVICE_ID" not in const_source
    assert "CONF_SYSTEM_ID" not in const_source
    # async_migrate_entry IS required by HA when config_flow.VERSION >= 1
    # The test name refers to internal version ladder (CONFIG_ENTRY_VERSION, etc.)
    # not the required migration function
    assert "_async_clean_entry_config" not in init_source
    assert "version=" not in init_source
    assert _class_constant_int(config_tree, "JackeryConfigFlow", "VERSION") == 1


def test_workflow_cache_paths_reference_existing_dependency_files() -> None:
    """Cache dependency paths in workflows should not silently point at typos."""
    missing: list[str] = []
    for workflow in pathlib.Path(".github/workflows").glob("*.y*ml"):
        source = workflow.read_text(encoding="utf-8")
        for match in re.finditer(r"^\s{12}([^\s#][^\n#]*)$", source, re.MULTILINE):
            candidate = match.group(1).strip()
            if not candidate.startswith("requirements") or not candidate.endswith(
                ".txt"
            ):
                continue
            if not pathlib.Path(candidate).exists():
                missing.append(f"{workflow}:{candidate}")
    assert not missing


def test_period_source_diagnostics_stay_minimal() -> None:
    """Period sensors should expose calculation facts, not redundant contracts."""
    const_source = (CUSTOM_COMPONENT / "const.py").read_text(encoding="utf-8")
    sensor_source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    (CUSTOM_COMPONENT / "util.py").read_text(encoding="utf-8")
    # Period sensors expose only compact diagnostic facts. JSON-stringified
    # duplicates and cloud-shape heuristics belong in diagnostics /
    # payload_debug, not in entity attributes.
    for removed in (
        "SOURCE_CONTRACT_",
        "SOURCE_KIND_",
        "CHART_KIND_APP_BUCKET_SERIES",
        'attrs["source_contract"]',
        'attrs["source_kind"]',
        'attrs["chart_kind"]',
        'attrs["external_statistics_id"]',
        'attrs["external_statistics_bucket"]',
        'attrs["native_source"]',
        'attrs["period_total_method"]',
        'attrs["server_total_used"]',
        'attrs["period_labels"]',
        'attrs["period_labels_count"]',
        'attrs["period_labels_json"]',
        'attrs["period_values_count"]',
        'attrs["period_values_json"]',
        'attrs["period_values_by_label_json"]',
        'attrs["cloud_year_chart_nonzero_months"]',
        'attrs["cloud_year_chart_first_nonzero_month"]',
        'attrs["cloud_year_chart_last_nonzero_month"]',
        'attrs["cloud_year_appears_incomplete"]',
    ):
        assert removed not in const_source
        assert removed not in sensor_source
    for kept in (
        '"source_section"',
        '"source_key"',
        '"chart_series_key"',
        '"chart_series_sum"',
        '"server_total"',
        '"period_values"',
        '"request"',
    ):
        assert kept in sensor_source


def test_diagnostics_anonymize_outer_payload_keys() -> None:
    """Diagnostics must not expose device IDs or serials as raw map keys."""
    source = (CUSTOM_COMPONENT / "diagnostics.py").read_text(encoding="utf-8")
    assert "def _redacted_payload_map(" in source
    assert (
        'devices = _redacted_payload_map(coordinator.data or {}, "device", redact_keys)'
        in source
    )
    for forbidden in (
        "dev_id: async_redact_data",
        "key: async_redact_data",
        "sn: async_redact_data",
        "sn_or_id: async_redact_data",
    ):
        assert forbidden not in source
    for prefix in (
        "property_response",
        "device_statistic_response",
        "device_period_stat_response",
        "battery_pack_response",
        "ota_response",
        "location_response",
    ):
        assert f'"{prefix}"' in source


def test_polling_diagnostic_counter_uses_safe_int_parser() -> None:
    """Polling diagnostics must not raw-cast counter values."""
    source = (CUSTOM_COMPONENT / "coordinator.py").read_text(encoding="utf-8")
    block = source.split("def _bump_polling_diag", 1)[1].split(
        "\n\n        # Per-system calls",
        1,
    )[0]

    assert "current = safe_int(values.get(key)) or 0" in block
    assert "values[key] = current + 1" in block
    assert " = int(values.get" not in block


def _class_methods(
    path: pathlib.Path, class_name: str
) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    """Scope source checks to methods defined directly on the named class."""
    module = ast.parse(path.read_text(encoding="utf-8"))
    owner = next(
        node
        for node in module.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    )
    return {
        method.name: method
        for method in owner.body
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef)
    }


def test_coordinator_interval_seconds_use_safe_int_parser() -> None:
    """Clamp safely parsed seconds to the configured minimum and use the default."""
    methods = _class_methods(
        CUSTOM_COMPONENT / "coordinator.py", "JackerySolarVaultCoordinator"
    )
    setup = methods["_init_api_http_state"]
    assignments = [
        ast.unparse(node.value)
        for node in ast.walk(setup)
        if isinstance(node, ast.Assign)
        and any(ast.unparse(target) == "interval_sec" for target in node.targets)
    ]
    assert assignments == [
        (
            "max(MIN_SCAN_INTERVAL_SEC, safe_int(update_interval.total_seconds()) "
            "or DEFAULT_SCAN_INTERVAL_SEC)"
        )
    ]
    assert not any(
        isinstance(node, ast.Call) and ast.unparse(node.func) == "int"
        for node in ast.walk(setup)
    )


def test_diagnostics_redaction_preserves_routing_and_masks_raw_frames() -> None:
    """Keep structural metadata while masking credentials, location and frame data."""
    required = {
        const_module.FIELD_TOKEN,
        const_module.FIELD_MQTT_PASSWORD,
        const_module.FIELD_MAC_ID,
        const_module.FIELD_BLUETOOTH_KEY,
        const_module.FIELD_LATITUDE,
        const_module.FIELD_LONGITUDE,
        const_module.CONF_THIRD_PARTY_MQTT_IP,
        const_module.CONF_THIRD_PARTY_MQTT_USERNAME,
        const_module.CONF_THIRD_PARTY_MQTT_PASSWORD,
        const_module.CONF_THIRD_PARTY_MQTT_TOKEN,
        "base64_encoded",
        "email",
        "phone",
        "raw_bytes",
        "raw_hex",
        "trailer_hex",
    }
    routing = {"cmd": 107, "flags": 3022, "frame_index": 1, "chunk_count": 2}
    assert isinstance(util.REDACT_KEYS, frozenset)
    assert required <= util.REDACT_KEYS
    assert util.REDACT_KEYS.isdisjoint(routing)
    assert "body_preview" not in util.REDACT_KEYS
    payload = {key: f"synthetic-{key}" for key in required}
    payload["body_preview"] = "received synthetic-raw_hex"
    result = util.redacted_json_safe_payload({**routing, **payload}, unredacted=False)
    assert result == {
        **routing,
        **dict.fromkeys(required, "**REDACTED**"),
        "body_preview": "received **REDACTED**",
    }


def test_ble_transport_debug_logs_do_not_expose_raw_payloads() -> None:
    """BLE debug logs must not expose raw encrypted or decoded frame payloads."""
    source = (CUSTOM_COMPONENT / "client" / "ble_transport.py").read_text(
        encoding="utf-8"
    )

    assert "raw=%s" not in source
    assert "base64=%s" not in source
    assert 'parsed.body[:200].decode("utf-8", errors="replace")' not in source
    assert "Logs frame sizes and parse metadata" in source


def test_subdevice_attributes_do_not_publish_serials_or_network_ids() -> None:
    """Subdevice entity attributes should avoid serial numbers and IP-like IDs."""
    sensitive_fields = ("FIELD_DEVICE_SN", "FIELD_DEV_SN", "FIELD_SN", "FIELD_WIP")

    binary_source = (CUSTOM_COMPONENT / "binary_sensor.py").read_text(encoding="utf-8")
    switch_source = (CUSTOM_COMPONENT / "switch.py").read_text(encoding="utf-8")
    sensor_source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    const_source = (CUSTOM_COMPONENT / "const.py").read_text(encoding="utf-8")

    blocks = [
        binary_source
        .split("class JackerySmartPlugStateBinarySensor", 1)[1]
        .split(
            "# ---------------------------------------------------------------------------",  # ruff: ignore[line-too-long]
            1,
        )[0]
        .split("def extra_state_attributes", 1)[1]
        .split("return attrs", 1)[0],
        switch_source
        .split("class JackerySmartPlugSwitch", 1)[1]
        .split("class JackerySmartPlugPrioritySwitch", 1)[0]
        .split("def extra_state_attributes", 1)[1]
        .split("return attrs", 1)[0],
        sensor_source
        .split("class JackerySmartPlugSensor(JackeryEntity", 1)[1]
        .split("class JackeryMeterHeadSensor", 1)[0]
        .split("def extra_state_attributes", 1)[1]
        .split("return attrs", 1)[0],
        sensor_source
        .split("class JackeryMeterHeadSensor(JackeryEntity", 1)[1]
        .split("class JackerySmartMeterSensor", 1)[0]
        .split("def extra_state_attributes", 1)[1]
        .split("return attrs", 1)[0],
    ]
    ct_attr_fields = const_source.split("CT_ATTRIBUTE_FIELDS: Final = (", 1)[1].split(
        ")\n\nFIELD_TARGET_MODULE_VERSION", 1
    )[0]
    blocks.append(ct_attr_fields)

    for block in blocks:
        for field in sensitive_fields:
            assert field not in block


def test_diagnostics_redaction_has_no_runtime_bypass_surface() -> None:
    """Diagnostics and JSONL payload debug must always redact sensitive values."""
    diagnostics_source = (CUSTOM_COMPONENT / "diagnostics.py").read_text(
        encoding="utf-8"
    )
    coordinator_source = (CUSTOM_COMPONENT / "coordinator.py").read_text(
        encoding="utf-8"
    )
    util_source = (CUSTOM_COMPONENT / "util.py").read_text(encoding="utf-8")
    mqtt_source = MQTT_IMPLEMENTATION.read_text(encoding="utf-8")

    for source in (diagnostics_source, coordinator_source, util_source):
        assert "diagnostic_redactions_disabled" not in source
        assert "dev_mode_redactions_disabled" not in source
        assert "redactions_disabled" not in source
    assert "mqtt_diagnostics_snapshot(" in diagnostics_source
    assert "redact_topics=False" not in diagnostics_source
    assert "redact_topics" not in mqtt_source
    assert "def diagnostics_snapshot(self) -> dict[str, Any]:" in mqtt_source


def test_payload_debug_redaction_is_recursive_casefolded_and_mandatory() -> None:
    """Default payload logging and entity attributes mask nested sensitive fields."""
    event = {
        "cmd": 107,
        "password": "account-secret",
        "nested": {
            "MQTTPASSWORD": "mqtt-seed",
            "LATITUDE": "52.520008",
            "LONGITUDE": "13.404954",
            "Third_Party_MQTT_Username": "example-user",
        },
        "items": ({"BLUETOOTHKEY": "ble-key"},),
    }
    redacted = util._payload_debug_redacted(event)  # ruff: ignore[private-member-access]
    entity_attrs = util.redacted_json_safe_payload(event)

    assert util.active_redact_keys() is util.REDACT_KEYS
    assert util._payload_debug_redacted.__code__.co_argcount == 1  # ruff: ignore[private-member-access]
    assert util.append_payload_debug_line.__code__.co_argcount == 2  # ruff: ignore[magic-value-comparison]
    expected = {
        "cmd": 107,
        "password": "**REDACTED**",
        "nested": {
            "MQTTPASSWORD": "**REDACTED**",
            "LATITUDE": "**REDACTED**",
            "LONGITUDE": "**REDACTED**",
            "Third_Party_MQTT_Username": "**REDACTED**",
        },
        "items": [{"BLUETOOTHKEY": "**REDACTED**"}],
    }
    assert redacted == expected
    assert entity_attrs == expected


def test_config_flow_connection_failures_are_not_error_logged() -> None:
    """Expected setup/reconfigure/reauth connection failures should stay quiet."""
    source = (CUSTOM_COMPONENT / "config_flow.py").read_text(encoding="utf-8")

    assert "_LOGGER.error(" not in source
    assert "errors[FLOW_ERROR_BASE] = FLOW_ERROR_CANNOT_CONNECT" in source
    assert "Cannot connect to Jackery during setup" in source
    assert "Cannot connect to Jackery during reconfigure" in source
    assert "Cannot connect to Jackery during reauth" in source


def test_expected_entity_action_failures_are_not_error_logged() -> None:
    """User-triggered action failures should be returned to HA, not double-logged."""
    for module_name in ("number.py", "text.py"):
        source = (CUSTOM_COMPONENT / module_name).read_text(encoding="utf-8")
        assert "_LOGGER.error(" not in source


def test_number_platform_has_no_unwired_experimental_setter() -> None:
    """Number platform should not keep dead experimental write paths."""
    source = (CUSTOM_COMPONENT / "number.py").read_text(encoding="utf-8")

    assert "_set_max_power_experimental" not in source
    assert "JackeryError" not in source


def test_mqtt_diagnostics_do_not_expose_mac_id_suffix() -> None:
    """Diagnostics may report credential source, but not device-correlating IDs."""
    coordinator_source = (CUSTOM_COMPONENT / "coordinator.py").read_text(
        encoding="utf-8"
    )

    assert 'diag["credential_mac_id_source"] = self.api.mqtt_mac_id_source' in (
        coordinator_source
    )
    assert "credential_mac_id_suffix" not in coordinator_source


def test_entity_platforms_use_shared_unique_id_append_helper() -> None:
    """Keep duplicate unique_id filtering in one shared setup helper."""
    platform_files = {
        "binary_sensor.py",
        "button.py",
        "number.py",
        "select.py",
        "sensor.py",
        "switch.py",
        "text.py",
    }
    for name in platform_files:
        source = (CUSTOM_COMPONENT / name).read_text(encoding="utf-8")
        assert "append_unique_entity(" in source, name
        assert "seen_unique_ids.add" not in source, name
        assert "Skip duplicate" not in source, name


def test_unique_id_contract_is_documented_and_followed() -> None:
    """Unique IDs must stay independent from names/translations."""
    entity_source = (CUSTOM_COMPONENT / "entity.py").read_text(encoding="utf-8")
    assert 'self._attr_unique_id = f"{device_id}_{key_suffix}"' in entity_source
    forbidden_fragments = {
        "FIELD_DEVICE_NAME",
        "FIELD_WNAME",
        "translation_key",
        "name=",
    }
    assignment_line = next(
        line.strip()
        for line in entity_source.splitlines()
        if "self._attr_unique_id" in line
    )
    for fragment in forbidden_fragments:
        assert fragment not in assignment_line


def test_data_quality_warning_utilities_remain_available() -> None:
    """Contradictory app data is still normalized for diagnostics/logging."""
    util_source = (CUSTOM_COMPONENT / "util.py").read_text(encoding="utf-8")

    assert "app_data_quality_warnings" in util_source
    assert "normalized_data_quality_warnings" in util_source
    assert "format_data_quality_warning" in util_source


def test_user_visible_action_errors_have_translations() -> None:
    """Service/entity action error keys must be present in every translation file."""
    required_exception_keys = {
        "delete_storm_alert_failed",
        "dynamic_tariff_unavailable",
        "entity_action_failed",
        "invalid_number_allowed_values",
        "invalid_number_range",
        "invalid_select_option",
        "invalid_text_value",
        "missing_system_id",
        "mqtt_command_failed",
        "mqtt_missing_device_sn",
        "mqtt_missing_subdevice_sn",
        "query_third_party_mqtt_config_failed",
        "refresh_weather_plan_failed",
        "rename_system_failed",
        "send_ble_command_failed",
        "set_third_party_mqtt_config_failed",
    }
    required_service_keys = {
        "delete_storm_alert",
        "query_third_party_mqtt_config",
        "refresh_weather_plan",
        "rename_system",
        "send_ble_command",
        "set_third_party_mqtt_config",
    }

    for path in (
        CUSTOM_COMPONENT / "strings.json",
        *sorted((CUSTOM_COMPONENT / "translations").glob("*.json")),
    ):
        data = json.loads(path.read_text(encoding="utf-8"))
        assert required_exception_keys <= set(data["exceptions"]), path
        assert required_service_keys <= set(data["services"]), path


def test_data_quality_warnings_are_normalized_and_formatted_for_repairs() -> None:
    """Implement test data quality warnings are normalized and formatted for repairs."""
    warning_a = util.AppDataQualityWarning(
        level="warning",
        reason="year_less_than_week",
        metric_key="device_ongrid_output_energy",
        label="Device grid-side output energy",
        source_section="device_home_stat_year",
        source_value=30.28,
        reference_section="device_home_stat_week",
        reference_value=89.08,
    ).as_dict()
    warning_b = dict(warning_a)
    warning_c = util.AppDataQualityWarning(
        level="warning",
        reason="lifetime_less_than_year",
        metric_key="pv_energy",
        label="PV energy",
        source_section="statistic",
        source_value=41.31,
        reference_section="device_pv_stat_year",
        reference_value=126.97,
    ).as_dict()

    normalized = util.normalized_data_quality_warnings([
        warning_b,
        warning_c,
        warning_a,
    ])

    assert normalized == [warning_c, warning_a]
    assert util.format_data_quality_warning(normalized[0]) == (
        "PV energy: statistic=41.31 < device_pv_stat_year=126.97"
    )
    assert util.format_data_quality_warning(normalized[1]) == (
        "Device grid-side output energy: device_home_stat_year=30.28 "
        "< device_home_stat_week=89.08"
    )


def test_system_discovery_auth_errors_trigger_reauth() -> None:
    """Auth failures in initial rediscovery are reauth problems, not generic UpdateFailed."""  # ruff: ignore[line-too-long]
    coordinator_source = (CUSTOM_COMPONENT / "coordinator.py").read_text(
        encoding="utf-8"
    )
    module = ast.parse(coordinator_source)
    coordinator_class = next(
        node
        for node in module.body
        if isinstance(node, ast.ClassDef)
        and node.name == "JackerySolarVaultCoordinator"
    )
    discover_block = "\n".join(
        source
        for node in coordinator_class.body
        if isinstance(node, ast.AsyncFunctionDef)
        and node.name in {"_async_get_system_discovery", "_async_get_legacy_discovery"}
        and (source := ast.get_source_segment(coordinator_source, node)) is not None
    )

    assert "except JackeryAuthError as err" in discover_block
    assert "Jackery credentials were rejected during system discovery" in discover_block
    assert "Jackery credentials were rejected during legacy device discovery" in (
        discover_block
    )
    assert "raise ConfigEntryAuthFailed" in discover_block


def test_system_discovery_does_not_keep_unpublished_manual_id_paths() -> None:
    """Unreleased manual device/system config paths are migration ballast."""
    coordinator_source = (CUSTOM_COMPONENT / "coordinator.py").read_text(
        encoding="utf-8"
    )

    assert "manual deviceId" not in coordinator_source
    assert "Configured device_id=" not in coordinator_source
    assert "self.entry.data.get(CONF_DEVICE_ID)" not in coordinator_source
    assert "CONF_SYSTEM_ID" not in coordinator_source
    assert "CONF_DEVICE_ID" not in coordinator_source


def test_number_setter_rejects_non_finite_values_before_transform() -> None:
    """Number service writes must not let NaN/Infinity reach int(round(...))."""
    number_source = (CUSTOM_COMPONENT / "number.py").read_text(encoding="utf-8")
    block = number_source.split("async def async_set_native_value", 1)[1].split(
        "\n\n# ---------------------------------------------------------------------------\n"  # ruff: ignore[line-too-long]
        "# Setup",
        1,
    )[0]

    assert "parsed_value = safe_float(value)" in block
    assert "parsed_value is None" in block
    assert "not isfinite(parsed_value)" in block
    assert "self._raise_validation_error(" in block
    assert '"invalid_number_range"' in block
    assert "value = parsed_value" in block
    assert block.index("value = parsed_value") < block.index(
        "self.entity_description.value_transform(value)"
    )
    assert "value_transform: Callable[[float], Any] = _rounded_int" in number_source
    assert "value_transform: Callable[[float], Any] = lambda v: int(round(v))" not in (
        number_source
    )


def test_number_float_transform_uses_shared_parser() -> None:
    """Float number writes should use the same finite-value parser as HA values."""
    number_source = (CUSTOM_COMPONENT / "number.py").read_text(encoding="utf-8")

    assert "def _wire_float(value: float | str | None) -> float:" in number_source
    assert "value_transform=_wire_float" in number_source
    assert "value_transform=lambda v: float(v)" not in number_source


def test_number_allowed_value_checks_use_shared_rounding_helper() -> None:
    """Discrete number validation should centralize round/int conversion."""
    number_source = (CUSTOM_COMPONENT / "number.py").read_text(encoding="utf-8")
    block = number_source.split("async def async_set_native_value", 1)[1].split(
        "\n\n# ---------------------------------------------------------------------------\n"  # ruff: ignore[line-too-long]
        "# Setup",
        1,
    )[0]

    assert "def _rounded_int(value: float | str | None) -> int:" in number_source
    assert "parsed = safe_float(value)" in number_source
    assert "if allowed and _rounded_int(value) not in" in block
    assert "str(_rounded_int(v)) for v in allowed" in block
    assert "int(round(value))" not in block
    assert "int(round(v))" not in block


def test_max_feed_grid_is_not_aliased_to_grid_standard_limit() -> None:
    """MaxGridStdPw is a fallback/readout, not the maxFeedGrid setting."""
    const_source = (CUSTOM_COMPONENT / "const.py").read_text(encoding="utf-8")
    alias_block = const_source.split("MAIN_PROPERTY_ALIAS_PAIRS", 1)[1].split(
        "TASK_PLAN_BODY",
        1,
    )[0]

    assert "(FIELD_MAX_FEED_GRID, FIELD_MAX_GRID_STD_PW)" not in alias_block


def test_property_setters_keep_local_override_during_stale_refresh_window() -> None:
    """Fresh local writes should beat stale HTTP/MQTT snapshots briefly."""
    coordinator_source = (CUSTOM_COMPONENT / "coordinator.py").read_text(
        encoding="utf-8"
    )

    assert "_PROPERTY_OVERRIDE_TTL_SEC" in coordinator_source
    assert "self._property_overrides" in coordinator_source
    assert "def _merge_main_properties_for_device(" in coordinator_source
    assert "return self._merge_main_properties(merged, overrides)" in coordinator_source


def test_redact_keys_cover_mqtt_credential_aliases() -> None:
    """Diagnostics redaction must cover raw and normalized MQTT credential keys."""
    for key_name in (
        "FIELD_MQTT_PASSWORD",
        "MQTT_CREDENTIAL_PASSWORD",
    ):
        assert getattr(const_module, key_name) in util.REDACT_KEYS


def test_mqtt_diagnostics_track_dropped_messages_and_timestamps() -> None:
    """Diagnostics need actionable MQTT health data without exposing credentials."""
    mqtt_source = MQTT_IMPLEMENTATION.read_text(encoding="utf-8")

    for fragment in (
        "self._messages_dropped = 0",
        "self._last_message_error: str | None = None",
        "self._last_connect_at: str | None = None",
        "self._last_disconnect_at: str | None = None",
        "self._last_message_at: str | None = None",
        "self._last_publish_at: str | None = None",
        '"messages_dropped": self._messages_dropped',
        '"last_message_error": self._last_message_error',
        '"last_connect_at": self._last_connect_at',
        '"last_disconnect_at": self._last_disconnect_at',
        '"last_message_at": self._last_message_at',
        '"last_publish_at": self._last_publish_at',
    ):
        assert fragment in mqtt_source

    assert '"payload_decode_error": str(err)' in mqtt_source
    assert "non-object JSON payload" in mqtt_source


def test_api_trend_endpoints_use_shared_period_range_contract() -> None:
    """System trend helpers must not fall back to today..today for month/year."""
    api_source = API_IMPLEMENTATION.read_text(encoding="utf-8")

    assert "app_period_date_bounds," in api_source
    assert "date.today().isoformat()" not in api_source
    for function_name in (
        "async_get_pv_trends",
        "async_get_home_trends",
        "async_get_battery_trends",
        "_async_get_device_period_stat",
    ):
        block = api_source.split(f"async def {function_name}", 1)[1]
        if function_name != "_async_get_device_period_stat":
            next_marker = "async def "
            block = block.split(next_marker, 1)[0]
        else:
            block = block.split("async def async_get_device_pv_stat", 1)[0]
        assert "app_period_date_bounds(" in block
        assert "APP_REQUEST_BEGIN_DATE: str(begin_date)" in block
        assert "APP_REQUEST_END_DATE: str(end_date)" in block


def test_runtime_code_has_no_unreachable_statements_after_terminal_nodes() -> None:
    """Catch dead code such as duplicate return statements in helpers."""
    terminal = (ast.Return, ast.Raise, ast.Break, ast.Continue)

    def check_body(path: pathlib.Path, body: list[ast.stmt]) -> None:
        """Implement check body."""
        terminal_node: ast.stmt | None = None
        for stmt in body:
            if terminal_node is not None:
                raise AssertionError(  # ruff: ignore[raise-exception-with-message]
                    f"{path}:{stmt.lineno} unreachable statement after "
                    f"line {terminal_node.lineno}"
                )
            if isinstance(stmt, terminal):
                terminal_node = stmt

    def walk_statement_lists(path: pathlib.Path, node: ast.AST) -> None:
        """Implement walk statement lists."""
        for _field, value in ast.iter_fields(node):
            if (
                isinstance(value, list)
                and value
                and all(isinstance(item, ast.stmt) for item in value)
            ):
                check_body(path, value)
            for child in value if isinstance(value, list) else [value]:
                if isinstance(child, ast.AST):
                    walk_statement_lists(path, child)

    for path in _python_sources():
        walk_statement_lists(path, ast.parse(path.read_text(encoding="utf-8")))


def test_config_entry_bool_option_calls_use_config_key_and_default() -> None:
    """Optional entity cleanup must pass option key plus fallback default."""
    source = (CUSTOM_COMPONENT / "__init__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "config_entry_bool_option"
    ]
    assert calls
    for call in calls:
        assert len(call.args) == 3, (  # ruff: ignore[magic-value-comparison]
            f"config_entry_bool_option call at line {call.lineno} must pass entry, key, default"  # ruff: ignore[line-too-long]
        )

    assert "CONF_CREATE_SMART_METER_DERIVED_SENSORS" in source
    assert "CONF_CREATE_CALCULATED_POWER_SENSORS" in source
    assert "DEFAULT_CREATE_SMART_METER_DERIVED_SENSORS" in source
    assert "DEFAULT_CREATE_CALCULATED_POWER_SENSORS" in source
    assert "entry,\n            DEFAULT_CREATE_" not in source


def test_ota_info_accepts_single_dict_payload_shapes() -> None:
    """OTA responses may be a list, a single dict, or a dict body wrapper."""
    api_source = API_IMPLEMENTATION.read_text(encoding="utf-8")
    block = api_source.split("async def async_get_ota_info", 1)[1].split(
        "async def async_get_location", 1
    )[0]

    assert "items = self._payload_list(data, OTA_LIST_PATH)" in block
    assert "raw = data.get(FIELD_DATA)" in block
    assert "raw_body = raw.get(FIELD_BODY)" in block
    for field in (
        "FIELD_CURRENT_VERSION",
        "FIELD_VERSION",
        "FIELD_TARGET_VERSION",
        "FIELD_TARGET_MODULE_VERSION",
        "FIELD_UPDATE_STATUS",
        "FIELD_UPDATE_CONTENT",
        "FIELD_IS_FIRMWARE_UPGRADE",
        "FIELD_UPGRADE_TYPE",
    ):
        assert field in block


def test_ota_info_selects_requested_device_from_multi_item_response() -> None:
    """Reject foreign firmware details even in a single-item response."""
    methods = _class_methods(API_IMPLEMENTATION, "JackeryApi")
    selector = methods["_select_ota_item"]
    request, search, fallback, missing = (
        node for node in selector.body if not isinstance(node, ast.Expr)
    )
    assert ast.unparse(request) == "requested_sn = str(device_sn)"
    assert ast.unparse(search) == (
        "for item in items:\n"
        "    if str(item.get(FIELD_DEVICE_SN) or '') == requested_sn:\n"
        "        return item"
    )
    assert isinstance(fallback, ast.If)
    assert isinstance(fallback.test, ast.BoolOp)
    assert isinstance(fallback.test.op, ast.And)
    assert [ast.unparse(term) for term in fallback.test.values] == [
        "len(items) == 1",
        "not items[0].get(FIELD_DEVICE_SN)",
    ]
    assert [ast.unparse(node) for node in fallback.body] == ["return items[0]"]
    assert not fallback.orelse
    assert ast.unparse(missing) == "return {}"

    lookup = methods["async_get_ota_info"]
    source = ast.unparse(lookup)
    assert any(
        isinstance(node, ast.If)
        and ast.unparse(node.test) == "not self._select_ota_item([raw], device_sn)"
        and ast.unparse(node.body[0]) == "return {}"
        for node in ast.walk(lookup)
    )
    assert "selected = self._select_ota_item(body_items, device_sn)" in source
    assert {
        ast.unparse(node) for node in ast.walk(lookup) if isinstance(node, ast.Return)
    } == {
        "return {}",
        "return selected",
        "return self._select_ota_item(items, device_sn)",
        "return self._select_ota_item([candidate], device_sn)",
    }


def test_battery_pack_single_object_detection_accepts_firmware_only_payloads() -> None:
    """Pack list fallback must keep BatteryPackSub firmware-only payloads."""
    api_source = API_IMPLEMENTATION.read_text(encoding="utf-8")
    block = api_source.split("async def async_get_battery_pack_list", 1)[1].split(
        "async def async_get_home_trends", 1
    )[0]

    for field in (
        "FIELD_VERSION",
        "FIELD_CURRENT_VERSION",
        "FIELD_IS_FIRMWARE_UPGRADE",
        "FIELD_UPDATE_STATUS",
    ):
        assert field in block


def test_coordinator_imports_all_field_constants_it_references() -> None:
    """Catch runtime NameError regressions from missing FIELD_* imports."""
    source = (CUSTOM_COMPONENT / "coordinator.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported_from_const: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "const":
            imported_from_const.update(alias.name for alias in node.names)

    referenced_fields = {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id.startswith("FIELD_")
    }
    missing = sorted(referenced_fields - imported_from_const)
    assert not missing, f"Missing .const imports in coordinator.py: {missing}"


def test_service_numeric_ids_are_schema_serializable_but_trimmed_by_handlers() -> None:
    """Service IDs may include whitespace in UI/API input, then handlers strip them."""
    const_source = (CUSTOM_COMPONENT / "const.py").read_text(encoding="utf-8")
    services_source = (CUSTOM_COMPONENT / "services.py").read_text(encoding="utf-8")

    assert 'SERVICE_NUMERIC_ID_PATTERN: Final = r"^\\s*[0-9]+\\s*$"' in const_source
    # System rename keeps the strict numeric-id pattern; device-id handlers
    # tolerate HA device-registry UUIDs that the device selector emits.
    assert "vol.Match(SERVICE_NUMERIC_ID_PATTERN)" in services_source
    assert "str.strip" not in services_source


def test_rename_service_system_id_validates_direct_call_values() -> None:
    """Rename system_id constraints must not rely only on HA schema validation."""
    services_source = (CUSTOM_COMPONENT / "services.py").read_text(encoding="utf-8")

    assert "def _rename_system_id_from_service(" in services_source
    helper_block = services_source.split("def _rename_system_id_from_service(", 1)[
        1
    ].split("\n\n\ndef _rename_name_from_service", 1)[0]
    assert "isinstance(raw, str)" in helper_block
    assert "system_id = raw.strip()" in helper_block
    assert "system_id.isascii() and system_id.isdecimal()" in helper_block
    assert "rename_system_failed" in helper_block

    assert "system_id = call.data[SERVICE_FIELD_SYSTEM_ID].strip()" not in (
        services_source
    )
    assert "system_id = _rename_system_id_from_service(" in services_source


def test_rename_service_name_validates_direct_call_values() -> None:
    """Rename service name constraints must not rely only on HA schema validation."""
    services_source = (CUSTOM_COMPONENT / "services.py").read_text(encoding="utf-8")

    assert "def _rename_name_from_service(" in services_source
    helper_block = services_source.split("def _rename_name_from_service(", 1)[1].split(
        "\n\n\ndef _ble_body_from_service", 1
    )[0]
    assert "not isinstance(raw, str)" in helper_block
    assert "parsed = raw.strip()" in helper_block
    assert "if not parsed:" in helper_block
    assert "len(parsed) > _MAX_SYSTEM_NAME_LENGTH" in helper_block

    assert "new_name = call.data[SERVICE_FIELD_NEW_NAME].strip()" not in services_source
    assert "new_name = _rename_name_from_service(" in services_source


def test_delete_storm_alert_validates_direct_alert_id() -> None:
    """Delete service alert_id constraints must not rely only on HA schema validation."""  # ruff: ignore[line-too-long]
    services_source = (CUSTOM_COMPONENT / "services.py").read_text(encoding="utf-8")

    assert "def _storm_alert_id_from_service(" in services_source
    helper_block = services_source.split("def _storm_alert_id_from_service(", 1)[
        1
    ].split("\n\n\ndef _ble_body_from_service", 1)[0]
    assert "isinstance(raw, str)" in helper_block
    assert "alert_id = raw.strip()" in helper_block
    assert "delete_storm_alert_failed" in helper_block
    assert '"alert_id": alert_id' in helper_block

    assert "alert_id = call.data[SERVICE_FIELD_ALERT_ID].strip()" not in services_source
    assert "alert_id = _storm_alert_id_from_service(" in services_source


def test_service_boolean_fields_use_safe_bool_parser() -> None:
    """Service booleans must not regress to truthiness casts."""
    services_source = (CUSTOM_COMPONENT / "services.py").read_text(encoding="utf-8")

    # Assert the import relationship, not its formatting: the util import is a
    # single line or a parenthesised block depending on how many names it
    # carries, and pinning one spelling breaks on unrelated import changes.
    util_imports = {
        alias.name
        for node in ast.parse(services_source).body
        if isinstance(node, ast.ImportFrom)
        and node.module == "util"
        and node.level == 1
        for alias in node.names
    }
    assert "safe_bool" in util_imports
    assert "def _service_bool(" in services_source
    helper_block = services_source.split("def _service_bool(", 1)[1].split("\n\n# ", 1)[
        0
    ]
    assert "safe_bool(raw)" in helper_block
    assert "raise _service_validation_error(" in helper_block

    assert "bool(call.data" not in services_source
    assert "enable=_service_bool(" in services_source
    assert "field_name=SERVICE_FIELD_ENABLE" in services_source
    assert "wait_for_ack=_service_bool(" in services_source
    assert "field_name=SERVICE_FIELD_WAIT_FOR_ACK" in services_source
    # _service_bool raises ServiceValidationError itself; handlers must preserve it
    # so the field-specific translated error does not get wrapped again.
    assert services_source.count("except ServiceValidationError:\n        raise") >= 2  # ruff: ignore[magic-value-comparison]


def test_standby_switch_uses_strict_numeric_mode_parser() -> None:
    """Manual standby recognizes mode one, not every nonzero numeric mode."""
    util, _const = _load_util_module()
    assert util.standby_is_on("1") is True
    assert util.standby_is_on("1.0") is True
    assert util.standby_is_on("2") is False
    assert util.standby_is_on("2.0") is False
    assert util.standby_is_on("invalid") is None
    assert util.standby_is_on(None) is None


def test_service_optional_text_fields_do_not_stringify_none() -> None:
    """Optional service text fields must keep direct-call None values empty."""
    services_source = (CUSTOM_COMPONENT / "services.py").read_text(encoding="utf-8")

    assert "def _service_optional_text(" in services_source
    helper_block = services_source.split("def _service_optional_text(", 1)[1].split(
        "\n\n# ", 1
    )[0]
    assert 'return ""' in helper_block
    assert "not isinstance(raw, str)" in helper_block
    assert "parsed = raw" in helper_block
    assert "len(parsed) > max_length" in helper_block
    assert "return parsed" in helper_block

    assert "str(raw)" not in helper_block
    assert "str(call.data.get(SERVICE_FIELD_USERNAME" not in services_source
    assert "str(call.data.get(SERVICE_FIELD_PASSWORD" not in services_source
    assert "str(call.data.get(SERVICE_FIELD_TOKEN" not in services_source
    assert "username=_service_optional_text(" in services_source
    assert "password=_service_optional_text(" in services_source
    assert "token=_service_optional_text(" in services_source


def test_service_required_text_fields_validate_direct_call_values() -> None:
    """Required service text fields must not bypass schema checks in direct calls."""
    services_source = (CUSTOM_COMPONENT / "services.py").read_text(encoding="utf-8")

    assert "def _service_required_text(" in services_source
    helper_block = services_source.split("def _service_required_text(", 1)[1].split(
        "\n\n\ndef _service_optional_text", 1
    )[0]
    assert "not isinstance(raw, str)" in helper_block
    assert "parsed = raw.strip()" in helper_block
    assert "if not parsed:" in helper_block
    assert "len(parsed) > max_length" in helper_block

    assert "ip=str(call.data[SERVICE_FIELD_IP]).strip()" not in services_source
    assert "ip=_service_required_text(" in services_source
    assert "field_name=SERVICE_FIELD_IP" in services_source


def test_ble_service_body_validates_json_native_values() -> None:
    """BLE service body dicts must not reach json.dumps with altered semantics."""
    services_source = (CUSTOM_COMPONENT / "services.py").read_text(encoding="utf-8")

    assert "def _json_native_value(" in services_source
    assert "def _json_native_body(" in services_source
    assert "parse_constant=_reject_json_constant" in services_source
    assert "math.isfinite(value)" in services_source
    assert "body object keys must be strings" in services_source
    assert "body must contain only JSON-compatible values" in services_source
    assert "return dict(raw_body)" not in services_source
    assert "return _json_native_body(raw_body, device_id)" in services_source


def test_services_yaml_uses_device_selector_for_device_id_fields() -> None:
    """services.yaml must use HA's device selector for jackery_solarvault devices.

    The picker filters by ``integration: jackery_solarvault`` so users
    cannot pick a device from another integration. system_id stays a text
    selector because a Jackery system maps to multiple HA devices and the
    selector cannot represent that scope.
    """
    services = yaml.safe_load(
        (CUSTOM_COMPONENT / "services.yaml").read_text(encoding="utf-8")
    )

    refresh_field = services["refresh_weather_plan"]["fields"]["device_id"]
    delete_field = services["delete_storm_alert"]["fields"]["device_id"]
    ble_field = services["send_ble_command"]["fields"]["device_id"]
    rename_field = services["rename_system"]["fields"]["system_id"]

    for field in (refresh_field, delete_field, ble_field):
        assert field.get("required") is True
        device_selector = (field.get("selector") or {}).get("device") or {}
        assert device_selector.get("integration") == "jackery_solarvault", (
            "device_id field must filter the picker to this integration"
        )

    # System rename uses a text selector by design.
    assert "text" in (rename_field.get("selector") or {})


def _publish_options(method: ast.AST, publisher: str) -> dict[str, str]:
    """Require one awaited command publication via the expected transport path."""
    calls = [
        node.value
        for node in ast.walk(method)
        if isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
        and ast.unparse(node.value.func).startswith("self._async_publish_command")
    ]
    (call,) = calls
    assert ast.unparse(call.func) == f"self.{publisher}"
    return {kw.arg: ast.unparse(kw.value) for kw in call.keywords if kw.arg is not None}


def _home_ble_pairs(path: pathlib.Path) -> set[tuple[int, int]]:
    """Read the explicit Home BLE command allowlist."""
    pairs = next(
        node.value
        for node in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(node, ast.AnnAssign)
        and ast.unparse(node.target) == "_HOME_BLE_COMMAND_PAIRS"
    )
    assert isinstance(pairs, ast.Call)
    assert ast.unparse(pairs.func) == "frozenset"
    return ast.literal_eval(pairs.args[0])


def test_ble_first_setter_routing_uses_supported_command_pairs() -> None:
    """Check each setter's command and the explicit storm cancellation exception."""
    path = CLIENT_PACKAGE / "command_dispatcher.py"
    methods = _class_methods(path, "JackeryCommandDispatcherMixin")
    allowed = _home_ble_pairs(path)
    assert allowed == _home_ble_pairs(CUSTOM_COMPONENT / "coordinator.py")
    ble = "_async_publish_command_ble_first"
    commands = {
        "async_set_eps": "MQTT_CMD_DEVICE_PROPERTY_CHANGE",
        "async_set_soc_limits": "MQTT_CMD_DEVICE_PROPERTY_CHANGE",
        "async_set_max_feed_grid": "MQTT_CMD_CONTROL_COMBINE",
        "async_set_max_output_power": "MQTT_CMD_DEVICE_PROPERTY_CHANGE",
        "async_set_auto_standby_hours": "MQTT_CMD_CONTROL_COMBINE",
        "async_set_standby": "MQTT_CMD_DEVICE_PROPERTY_CHANGE",
        "async_set_work_model": "MQTT_CMD_CONTROL_COMBINE",
        "async_set_off_grid_shutdown": "MQTT_CMD_CONTROL_COMBINE",
        "async_set_off_grid_time": "MQTT_CMD_CONTROL_COMBINE",
        "async_set_default_power": "MQTT_CMD_CONTROL_COMBINE",
        "async_set_follow_meter": "MQTT_CMD_CONTROL_COMBINE",
        "async_set_temp_unit": "MQTT_CMD_CONTROL_COMBINE",
        "async_set_smart_plug_switch": "MQTT_CMD_CONTROL_SUB_DEVICE",
        "async_set_smart_plug_priority": "MQTT_CMD_CONTROL_SUB_DEVICE",
        "async_set_ct_phase": "MQTT_CMD_CONTROL_SUB_DEVICE",
        "async_query_third_party_mqtt_config": "MQTT_CMD_QUERY_THIRD_PARTY_MQTT_CONFIG",
    }
    for name, command in commands.items():
        options = _publish_options(methods[name], ble)
        assert options["cmd"] == command, name
        cmd = getattr(const_module, command)
        assert cmd > 0, name
        assert (getattr(const_module, options["action_id"]), cmd) in allowed, name

    assert const_module.MQTT_CMD_NONE == 0
    for name in ("async_set_storm_warning", "async_set_storm_minutes"):
        options = _publish_options(methods[name], "_async_publish_command")
        assert options["cmd"] == "MQTT_CMD_NONE", name

    delete = _publish_options(methods["async_delete_storm_alert"], ble)
    assert delete["cmd"] == "MQTT_CMD_NONE"
    assert delete["action_id"] == (
        "21 if self.device_ble_profile(device_id) == 'box_fixed' "
        "else ACTION_ID_DELETE_STORM_ALERT"
    )
    assert (const_module.ACTION_ID_DELETE_STORM_ALERT, 0) in allowed
    assert (3040, 0) not in allowed
    routing = ast.unparse(methods["_command_transport_operations"])
    assert "(action_id, cmd_value) in _HOME_BLE_COMMAND_PAIRS" in routing
    assert "if options.get('allow_ble', True) and ble_supported:" in routing


def test_third_party_mqtt_config_uses_one_identity_guarded_transport() -> None:
    """Serialize bridge writes and require an independent readback."""
    methods = _class_methods(
        CLIENT_PACKAGE / "command_dispatcher.py", "JackeryCommandDispatcherMixin"
    )
    setter = methods["async_set_third_party_mqtt_config"]
    locked = methods["_async_set_third_party_mqtt_config_locked"]
    (transaction,) = (node for node in setter.body if isinstance(node, ast.AsyncWith))
    assert ast.unparse(transaction.items[0].context_expr) == (
        "self._third_party_mqtt_transaction_lock(device_id)"
    )
    assert ast.unparse(transaction.body[-1]) == (
        "await self._async_set_third_party_mqtt_config_locked(device_id, **options)"
    )
    options = _publish_options(locked, "_async_publish_command_ble_first")
    assert options["cmd"] == "MQTT_CMD_THIRD_PARTY_MQTT_CONFIG"
    assert const_module.MQTT_CMD_THIRD_PARTY_MQTT_CONFIG > 0
    assert options["allow_ble"] == "ble_ready"
    assert options["allow_cloud"] == "not ble_ready"
    assert options["allow_local_mqtt"] == "False"
    assert options["wait_for_all_transports"] == "True"
    assert options["identity_guard"] == "owner_is_current"
    readback = "await self._async_confirm_third_party_mqtt_config(device_id, expected)"
    assert readback in ast.unparse(locked)


def test_third_party_mqtt_logs_do_not_emit_warning_noise() -> None:
    """Allow info logs with a device ID and only boolean configuration metadata."""
    methods = _class_methods(
        CLIENT_PACKAGE / "command_dispatcher.py", "JackeryCommandDispatcherMixin"
    )
    expected = {
        "async_set_third_party_mqtt_config": [],
        "_async_set_third_party_mqtt_config_locked": [
            [
                "device_id",
                "bool(expected[FIELD_THIRD_PARTY_MQTT_ENABLE])",
                (
                    "bool(expected[FIELD_THIRD_PARTY_MQTT_IP]) and "
                    "int(expected[FIELD_THIRD_PARTY_MQTT_PORT]) > 0"
                ),
                "bool(expected[FIELD_THIRD_PARTY_MQTT_USERNAME])",
                "bool(expected[FIELD_THIRD_PARTY_MQTT_TOKEN])",
            ],
            ["device_id"],
        ],
        "async_query_third_party_mqtt_config": [["device_id"]],
    }
    for name, arguments in expected.items():
        logs = [
            node
            for node in ast.walk(methods[name])
            if isinstance(node, ast.Call)
            and ast.unparse(node.func).startswith("_LOGGER.")
        ]
        for log in logs:
            assert ast.unparse(log.func) == "_LOGGER.info"
            assert isinstance(log.args[0], ast.Constant)
            assert isinstance(log.args[0].value, str)
            assert "user=%r" not in log.args[0].value
            assert not log.keywords
        assert [[ast.unparse(arg) for arg in log.args[1:]] for log in logs] == arguments


def test_component_modules_import_all_referenced_const_names() -> None:  # ruff: ignore[too-many-branches]
    """Catch runtime NameError regressions from missing .const imports in any module."""
    const_tree = ast.parse((CUSTOM_COMPONENT / "const.py").read_text(encoding="utf-8"))
    const_names: set[str] = set()
    for node in ast.walk(const_tree):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                const_names.add(target.id)

    modules_to_check = [path for path in _python_sources() if path.name != "const.py"]
    failures: dict[str, list[str]] = {}
    for path in modules_to_check:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported_from_const: set[str] = set()
        assigned: set[str] = set()
        used: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "const":
                imported_from_const.update(
                    alias.asname or alias.name for alias in node.names
                )
            elif isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                assigned.add(node.name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assigned.add(target.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                assigned.add(node.target.id)
            elif isinstance(node, ast.Name):
                used.add(node.id)
        missing = sorted((used & const_names) - imported_from_const - assigned)
        if missing:
            failures[path.name] = missing

    assert not failures, f"Missing .const imports: {failures}"


def test_component_modules_import_all_referenced_util_helpers() -> None:
    """Catch runtime NameError regressions from missing .util helper imports."""
    util_tree = ast.parse((CUSTOM_COMPONENT / "util.py").read_text(encoding="utf-8"))
    util_helpers = {
        node.name
        for node in ast.walk(util_tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and not node.name.startswith("_")
    }

    modules_to_check = [path for path in _python_sources() if path.name != "util.py"]
    failures: dict[str, list[str]] = {}
    for path in modules_to_check:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported_from_util: set[str] = set()
        assigned: set[str] = set()
        used: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "util":
                imported_from_util.update(
                    alias.asname or alias.name for alias in node.names
                )
            elif isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                assigned.add(node.name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        assigned.add(target.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                assigned.add(node.target.id)
            elif isinstance(node, ast.Name):
                used.add(node.id)
        missing = sorted((used & util_helpers) - imported_from_util - assigned)
        if missing:
            failures[path.name] = missing

    assert not failures, f"Missing .util helper imports: {failures}"


def test_derived_live_power_sensors_do_not_generate_long_term_statistics() -> None:
    """Calculated live-difference power sensors should not create LTS unit metadata."""
    sensor_source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    for class_name in (
        "JackeryBatteryNetPowerSensor",
        "JackeryBatteryStackNetPowerSensor",
        "JackeryGridNetPowerSensor",
        "JackeryHomeConsumptionPowerSensor",
    ):
        block = sensor_source.split(f"class {class_name}", 1)[1].split("\nclass ", 1)[0]
        assert "_attr_device_class = SensorDeviceClass.POWER" in block
        assert "_attr_native_unit_of_measurement = UnitOfPower.WATT" in block
        assert "_attr_state_class" not in block

    assert "historically existed without a compatible recorder unit" in sensor_source


def test_smart_meter_entities_cache_state_before_ha_state_write() -> None:
    """Smart-meter sensors must not recompute values during every HA state read."""
    sensor_source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    block = sensor_source.split(
        "class JackerySmartMeterSensor(JackeryEntity, RestoreSensor):", 1
    )[1].split("class JackeryRawPropertiesSensor", 1)[0]

    assert "self._cached_native_value: StateType = None" in block
    assert "self._cached_attrs: dict[str, Any] = {}" in block
    assert "def _refresh_cache(self) -> None:" in block
    assert "def _handle_coordinator_update(self) -> None:" in block
    assert "async def async_added_to_hass(self) -> None:" in block
    assert "return self._cached_native_value" in block
    assert "return self._cached_attrs" in block


def test_sensor_source_has_no_duplicate_battery_pack_ot_attribute_entry() -> None:
    """Battery-pack diagnostics should not expose the same raw key twice."""
    sensor_source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    block = sensor_source.split(
        "class JackeryBatteryPackSensor(JackeryEntity, RestoreSensor):", 1
    )[1].split("class JackerySmartMeterSensor", 1)[0]

    assert block.count("FIELD_OT,") == 1


def test_battery_pack_sensor_uses_ota_fallback_fields() -> None:
    """Check pack diagnostics and the shared firmware status fallback."""
    path = CUSTOM_COMPONENT / "sensor.py"
    source = path.read_text(encoding="utf-8")
    assert "from .firmware import firmware_upgrade_available" in source
    impl = next(
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_battery_pack_description_value"
    )
    block = ast.unparse(impl)
    assert "raw = pack.get(FIELD_CURRENT_VERSION)" in block
    assert (
        "raw = firmware_upgrade_available(pack) if field == FIELD_IS_FIRMWARE_UPGRADE "
        "else pack.get(field)" in block
    )
    fields = {node.id for node in ast.walk(impl) if isinstance(node, ast.Name)}
    assert {
        "FIELD_VERSION",
        "FIELD_CURRENT_VERSION",
        "FIELD_IS_FIRMWARE_UPGRADE",
        "FIELD_IN_PW",
        "FIELD_OUT_PW",
        "FIELD_IP",
        "FIELD_OP",
        "FIELD_DEV_SN",
        "FIELD_SN",
        "FIELD_DEVICE_SN",
        "FIELD_COMM_STATE",
        "FIELD_BAT_SOC",
        "FIELD_CELL_TEMP",
    } <= fields

    methods = _class_methods(path, "JackeryBatteryPackSensor")
    assert "_refresh_cache" in methods
    assert "return _battery_pack_description_value(pack, self.entity_description)" in (
        ast.unparse(methods["_value_from_pack"])
    )
    attrs = {
        node.id
        for node in ast.walk(methods["_attrs_from_pack"])
        if isinstance(node, ast.Name)
    }
    assert {
        "FIELD_IS_FIRMWARE_UPGRADE",
        "FIELD_UPDATE_STATUS",
        "FIELD_TARGET_VERSION",
        "FIELD_TARGET_MODULE_VERSION",
        "FIELD_UPDATE_CONTENT",
        "FIELD_UPGRADE_TYPE",
    } <= attrs

    firmware = (CUSTOM_COMPONENT / "firmware.py").read_text(encoding="utf-8")
    helper = next(
        node
        for node in ast.parse(firmware).body
        if isinstance(node, ast.FunctionDef)
        and node.name == "firmware_upgrade_available"
    )
    assert [
        ast.unparse(node) for node in helper.body if not isinstance(node, ast.Expr)
    ] == [
        "if not isinstance(payload, Mapping):\n    return None",
        "flag = payload.get(FIELD_IS_FIRMWARE_UPGRADE)",
        "if isinstance(flag, bool):\n    return flag",
        "status = payload.get(FIELD_UPDATE_STATUS)",
        "if type(status) is not int:\n    return None",
        "if status == 0:\n    return True",
        "if status == 6:\n    return False",
        "return None",
    ]


def test_data_quality_warnings_do_not_hide_sensor_states() -> None:
    """Repairs diagnose contradictions; entity states keep their documented source."""
    sensor_source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    stat_block = sensor_source.split(
        "class JackeryStatSensor(JackeryEntity, RestoreSensor):", 1
    )[1].split("class JackeryBatteryPackSensor", 1)[0]

    assert "def _data_quality_warning_for_own_source" not in stat_block
    assert "def _is_source_untrusted_by_data_quality" not in stat_block
    assert "PAYLOAD_DATA_QUALITY" not in stat_block
    assert "data_quality_untrusted" not in stat_block


def test_local_helper_calls_match_their_declared_arity() -> None:
    """Catch nested helper call mistakes before they create runtime coroutine leaks."""
    for path in _python_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for owner in ast.walk(tree):
            if not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            local_defs: dict[str, tuple[int, int | None, int]] = {}
            for stmt in owner.body:
                if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                positional_count = len(stmt.args.posonlyargs) + len(stmt.args.args)
                required_count = positional_count - len(stmt.args.defaults)
                max_count = None if stmt.args.vararg is not None else positional_count
                local_defs[stmt.name] = (required_count, max_count, stmt.lineno)
            if not local_defs:
                continue
            for call in ast.walk(owner):
                if not isinstance(call, ast.Call) or not isinstance(
                    call.func, ast.Name
                ):
                    continue
                if call.func.id not in local_defs:
                    continue
                required_count, max_count, definition_line = local_defs[call.func.id]
                actual_count = len(call.args)
                too_few = actual_count < required_count
                too_many = max_count is not None and actual_count > max_count
                assert not (too_few or too_many), (  # ruff: ignore[pytest-composite-assertion]
                    f"{path}:{call.lineno} calls local helper {call.func.id}() "
                    f"with {actual_count} positional args; definition at line "
                    f"{definition_line} expects {required_count}..{max_count}"
                )


def test_component_modules_have_no_unresolved_global_names() -> None:
    """Catch NameError-class bugs caused by missing imports or renamed locals."""
    import builtins  # ruff: ignore[import-outside-top-level]
    import symtable  # ruff: ignore[import-outside-top-level]

    builtins_names = set(dir(builtins))
    # Python's symtable surfaces compiler-generated module dunders as
    # "global references" that aren't statically assigned anywhere in the
    # source. Whitelist them so the unresolved-name guard does not produce
    # false positives across Python versions:
    #   * ``__file__``                — every module
    #   * ``__conditional_annotations__`` — Python 3.14+ (PEP 749, lazy
    #     evaluation of conditionally-emitted annotations).
    allowed_dunder_globals = {"__file__", "__conditional_annotations__"}
    for path in _python_sources():
        table = symtable.symtable(path.read_text(encoding="utf-8"), str(path), "exec")
        module_defs = {
            symbol.get_name()
            for symbol in table.get_symbols()
            if symbol.is_imported() or symbol.is_assigned() or symbol.is_namespace()
        }
        unresolved: set[str] = set()

        def walk(
            scope: symtable.SymbolTable,
            *,
            _module_defs: set[str] = module_defs,
            _unresolved: set[str] = unresolved,
        ) -> None:
            """Recursively collect unresolved global names from this scope."""
            for symbol in scope.get_symbols():
                name = symbol.get_name()
                if (
                    symbol.is_referenced()  # ruff: ignore[too-many-boolean-expressions]
                    and symbol.is_global()
                    and not symbol.is_imported()
                    and not symbol.is_assigned()
                    and name not in _module_defs
                    and name not in builtins_names
                    and name not in allowed_dunder_globals
                ):
                    _unresolved.add(name)
            for child in scope.get_children():
                walk(child, _module_defs=_module_defs, _unresolved=_unresolved)

        walk(table)
        assert not unresolved, (
            f"{path} has unresolved global names: {sorted(unresolved)}"
        )


def test_sensor_setup_uses_shared_bool_option_fallback_helper() -> None:
    """Sensor setup should share one fallback path from options/data/defaults."""
    sensor_source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    setup_block = sensor_source.split("async def async_setup_entry", 1)[1].split(
        "# ---------------------------------------------------------------------------\n# Entities",  # ruff: ignore[line-too-long]
        1,
    )[0]
    option_helper = sensor_source.split("def _sensor_entity_option_signature(", 1)[
        1
    ].split("\n\ndef _sensor_registration_eligibility", 1)[0]

    assert "config_entry_bool_option" in sensor_source
    assert "def _entry_bool_option(" not in sensor_source
    assert option_helper.count("config_entry_bool_option(") == 3  # ruff: ignore[magic-value-comparison]
    assert "_sensor_entity_option_signature(entry)" in setup_block
    assert ".options.get(" not in setup_block


def test_price_provider_gate_uses_validated_price_sources() -> None:
    """Price-provider select gate must ignore malformed provider payloads."""
    select_source = (CUSTOM_COMPONENT / "select.py").read_text(encoding="utf-8")
    provider_gate = select_source.split('if key == "electricity_price_provider":', 1)[
        1
    ].split("return False", 1)[0]

    assert "_price_sources_from_payload(payload)" in provider_gate
    assert "bool(payload.get(PAYLOAD_PRICE_SOURCES))" not in provider_gate


def test_no_direct_blocking_file_io_inside_async_functions() -> None:
    """HA runtime paths must not do disk IO directly in the event loop."""
    forbidden = {
        "open",
        "write_text",
        "read_text",
        "unlink",
        "mkdir",
        "stat",
    }
    for path in _python_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            for call in ast.walk(node):
                if not isinstance(call, ast.Call):
                    continue
                name = None
                if isinstance(call.func, ast.Name):
                    name = call.func.id
                elif isinstance(call.func, ast.Attribute):
                    name = call.func.attr
                if name in forbidden:
                    raise AssertionError(  # ruff: ignore[raise-exception-with-message]
                        f"{path}:{call.lineno} does blocking file IO in async function {node.name}()"  # ruff: ignore[line-too-long]
                    )


def test_all_python_sources_parse_with_current_and_ha_target_grammar() -> None:
    """Catch accidental syntax that only works on a different Python branch."""
    for path in _python_sources():
        source = path.read_text(encoding="utf-8")
        ast.parse(source, filename=str(path))
        # HA 2026 currently runs Python 3.14 in the user's diagnostics, but the
        # integration is intentionally packaged for Python 3.14+ only.
        ast.parse(source, filename=str(path), feature_version=(3, 14))


def test_pre_commit_python_target_matches_ha_minimum() -> None:
    """Keep pre-commit autofixes from rewriting code with newer-only syntax."""
    config = pathlib.Path(".pre-commit-config.yaml").read_text(encoding="utf-8")

    assert "python: python3.14" in config
    assert "--py314-plus" in config
    assert "python3.13" not in config
    assert "--py313-plus" not in config


def test_generated_payload_debug_logs_are_ignored() -> None:
    """Implement test generated payload debug logs are ignored."""
    gitignore = pathlib.Path(".gitignore").read_text(encoding="utf-8")

    assert "jackery_solarvault_payload_debug.jsonl" in gitignore
    assert "jackery_solarvault_payload_debug.jsonl.1" in gitignore


def test_hacs_manifest_uses_current_supported_keys() -> None:
    """Keep hacs.json compatible with the current HACS action schema."""
    manifest = json.loads(pathlib.Path("hacs.json").read_text(encoding="utf-8"))
    supported_keys = {
        "content_in_root",
        "country",
        "filename",
        "hacs",
        "hide_default_branch",
        "homeassistant",
        "name",
        "persistent_directory",
        "zip_release",
    }

    assert "name" in manifest
    assert not (set(manifest) - supported_keys)
    assert "render_readme" not in manifest


def test_brand_assets_are_packaged_without_runtime_sync() -> None:
    """Use packaged brand PNGs without mutating the custom component at runtime."""
    init_source = (CUSTOM_COMPONENT / "__init__.py").read_text(encoding="utf-8")
    brand_dir = CUSTOM_COMPONENT / "brand"

    assert not (CUSTOM_COMPONENT / "brand.py").exists()
    assert "_async_ensure_cached_brand_images" not in init_source
    assert "async_add_executor_job" not in init_source
    assert (brand_dir / "icon.png").is_file()
    assert (brand_dir / "icon@2x.png").is_file()
    assert (brand_dir / "dark_icon.png").is_file()
    assert (brand_dir / "dark_icon@2x.png").is_file()
    assert not pathlib.Path("brands/icon.svg").exists()
    assert not pathlib.Path("brands/logo.svg").exists()


def test_brand_runtime_sync_is_absent() -> None:
    """Read-only custom component mounts are safe because setup writes no brand files."""  # ruff: ignore[line-too-long]
    init_source = (CUSTOM_COMPONENT / "__init__.py").read_text(encoding="utf-8")
    component_sources = "\n".join(
        path.read_text(encoding="utf-8")
        for path in CUSTOM_COMPONENT.glob("*.py")
        if path.name != "__pycache__"
    )

    assert not (CUSTOM_COMPONENT / "brand.py").exists()
    assert "_async_ensure_cached_brand_images" not in component_sources
    assert "shutil.copy2" not in component_sources
    assert 'Path(__file__).with_name("brand")' not in component_sources
    assert "async_setup_services(hass)" in init_source


def test_legacy_suffix_match_is_boundary_anchored() -> None:
    """Removing legacy suffixes must not over-match current unique IDs.

    Regression for the diagnostics-reported gap: every reload deleted
    ``<device_id>_device_today_battery_charge`` because the legacy suffix
    ``_today_battery_charge`` matched its tail via a plain ``str.endswith``.
    The replacement helper anchors the head to the documented unique-id
    contract (numeric ``device_id`` optionally followed by ``_battery_pack_N``)
    so the legacy id is the only one that matches.
    """
    init_source = (CUSTOM_COMPONENT / "__init__.py").read_text(encoding="utf-8")
    assert "_legacy_suffix_matches" in init_source
    assert "_LEGACY_UID_HEAD_RE" in init_source
    # The naive ``any(uid.endswith(suffix) for ...)`` is now gone; the helper
    # delegates to the boundary-anchored matcher instead.
    assert "uid.endswith(suffix) for suffix in suffix_tuple" not in init_source
    assert "_legacy_suffix_matches(uid, suffix) for suffix in suffix_tuple" in (
        init_source
    )

    # Mirror the regex behaviour so this test fails fast if the contract
    # drifts. Keep the pattern in lock-step with ``__init__._LEGACY_UID_HEAD_RE``.
    pattern = re.compile(r"\d+(?:_battery_pack_\d+)?")

    def matches(uid: str, suffix: str) -> bool:
        if not uid.endswith(suffix):
            return False
        return pattern.fullmatch(uid[: -len(suffix)]) is not None

    # Legacy ids that must be removed.
    assert matches("573702884982521856_today_battery_charge", "_today_battery_charge")
    assert matches(
        "573702884982521856_battery_pack_0_today_battery_charge",
        "_today_battery_charge",
    )
    # Current ids that must NOT be removed even though their tail contains
    # the legacy suffix.
    assert not matches(
        "573702884982521856_device_today_battery_charge", "_today_battery_charge"
    )
    assert not matches(
        "573702884982521856_device_today_battery_discharge",
        "_today_battery_discharge",
    )


# ---------------------------------------------------------------------------
# Drift-protection: CHANGELOG "Three-part fix"
# ---------------------------------------------------------------------------


def test_stale_period_guard_publishes_none_for_all_periods() -> None:
    """Pin CHANGELOG "Three-part fix" against DAY-carve-out regressions.

    The CHANGELOG explicitly states the stale-period guard must set
    ``native_value`` to ``None`` for ALL period sensors when the wall
    clock has crossed a period boundary but the source data still has
    the previous period's begin_date. A previous ``raw = 0 if DAY else
    None`` carve-out reintroduced the midnight delta spike the
    three-part fix was designed to prevent.
    """
    source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    assert "raw = 0 if self._reset_period == DATE_TYPE_DAY" not in source
    assert "raw = 0 if self._reset_period" not in source


def test_total_revenue_uses_total_increasing_without_monetary_class() -> None:
    """Pin CHANGELOG "Three-part fix" for ``total_revenue``.

    Adding ``device_class=MONETARY`` forced ``state_class=TOTAL`` via the
    HA validator restriction (MONETARY -> {TOTAL} only), which lost the
    CHANGELOG fix that uses ``TOTAL_INCREASING`` so the Recorder treats the
    midnight cloud transient as a reset rather than a real loss.
    """
    source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    block = re.search(
        r'key="total_revenue",.*?\),',
        source,
        re.DOTALL,
    )
    assert block is not None, "total_revenue description not found in sensor.py"
    body = block.group(0)
    assert "SensorStateClass.TOTAL_INCREASING" in body, (
        "total_revenue must use SensorStateClass.TOTAL_INCREASING per CHANGELOG "
        '"Three-part fix" / Midnight race condition.'
    )
    assert "SensorDeviceClass.MONETARY" not in body, (
        "total_revenue must NOT carry device_class=MONETARY — it is not in any "
        "of the docs and it forces state_class back to TOTAL, undoing the "
        "three-part fix."
    )


def test_no_entity_layer_cross_period_repair() -> None:
    """Entity code must not reintroduce ad-hoc cross-period repair.

    Block re-introduction of the ``_clamp_backwards_period_value``
    pattern that papered over the stale-period guard regression at the
    wrong layer.
    """
    source = (CUSTOM_COMPONENT / "sensor.py").read_text(encoding="utf-8")
    assert "_clamp_backwards_period_value" not in source
    assert "_last_published_value" not in source
    assert "_last_published_anchor" not in source


def test_battery_pack_lifetime_entities_exist() -> None:
    """Pin Phase 8 — pack-lifetime entity descriptions.

    Without these two ``JackeryBatteryPackSensorDescription`` entries
    the BLE-sourced ``inEgy``/``outEgy`` lifetime counters stay buried
    in coordinator.data and are invisible to the Energy Dashboard.
    Both must be ``TOTAL_INCREASING`` (lifetime monotonic counters in
    kWh after the live 0.01 kWh unit transform) and
    ``entity_registry_enabled_default=False`` (BLE transport is opt-in).
    """
    source = (CUSTOM_COMPONENT / "descriptions" / "sensor.py").read_text(
        encoding="utf-8"
    )
    assert 'translation_key="battery_pack_lifetime_charge_energy"' in source
    assert 'translation_key="battery_pack_lifetime_discharge_energy"' in source
    assert "field=FIELD_IN_EGY" in source
    assert "field=FIELD_OUT_EGY" in source
    # Both must use TOTAL_INCREASING and be disabled by default.
    # Scan a ~700-char window starting at the translation_key line —
    # that covers the entire description block including the closing
    # ``),`` regardless of nested ``_div()`` calls in the transform.
    for key in (
        "battery_pack_lifetime_charge_energy",
        "battery_pack_lifetime_discharge_energy",
    ):
        anchor = source.find(f'translation_key="{key}"')
        assert anchor >= 0, f"{key} entity description not found"
        window = source[anchor : anchor + 700]
        assert "SensorStateClass.TOTAL_INCREASING" in window, (
            f"{key} must use TOTAL_INCREASING for lifetime counter semantics"
        )
        assert "entity_registry_enabled_default=False" in window, (
            f"{key} must be opt-in (BLE transport is optional)"
        )
        assert "_div(JACKERY_LIVE_ENERGY_UNITS_PER_KWH)" in window, (
            f"{key} must transform live 0.01 kWh units to kWh"
        )


def test_ble_listener_stats_track_unrouted_cmd_counter() -> None:
    """Count parsed, unrouted frames by device and command and expose a copy."""
    transport = (CLIENT_PACKAGE / "ble_transport.py").read_text(encoding="utf-8")
    stats = next(
        node
        for node in ast.parse(transport).body
        if isinstance(node, ast.ClassDef) and node.name == "BleListenerStats"
    )
    assert "unrouted_frames_by_cmd: dict[int, int] = field(default_factory=dict)" in (
        ast.unparse(stats)
    )
    events = _class_methods(
        CLIENT_PACKAGE / "ble_events.py", "JackeryBleEventAdapterMixin"
    )
    route = events["_finalize_ble_observation_route"]
    unrouted = next(
        node
        for node in route.body
        if isinstance(node, ast.If) and ast.unparse(node.test) == "not touched"
    )
    assert ast.unparse(unrouted) == (
        "if not touched:\n"
        "    if self._ble_listener is not None and observation.parsed is not None:\n"
        "        cmd = observation.parsed.cmd\n"
        "        stats = self._ble_listener.stats_for(device_id)\n"
        "        stats.unrouted_frames_by_cmd[cmd] = "
        "stats.unrouted_frames_by_cmd.get(cmd, 0) + 1\n"
        "    return BleProcessDisposition.UNROUTED"
    )
    methods = _class_methods(
        CUSTOM_COMPONENT / "coordinator.py", "JackerySolarVaultCoordinator"
    )
    assert (
        "'unrouted_frames_by_cmd': dict(getattr(stats, 'unrouted_frames_by_cmd', {}))"
        in ast.unparse(methods["ble_observations"])
    )
