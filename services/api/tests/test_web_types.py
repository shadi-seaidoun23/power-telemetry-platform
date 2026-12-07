"""The dashboard's hand-written API types (`web/src/api/types.ts`) against the API's own
OpenAPI document, so a field renamed, added as required, or made nullable on one side and not
the other fails here instead of in the browser. Needs no database: only the schema is read."""

import re
from pathlib import Path
from typing import Any

import pytest

from ptp_api.main import create_app

TYPES_TS = Path(__file__).parents[3] / "web" / "src" / "api" / "types.ts"

# TS interface -> OpenAPI component. `SeriesPoint` is one type in TS for both point shapes:
# its required fields are the raw point's, its optional ones the rollup bucket's extras.
CHECKED = {
    "Node": "Node",
    "Capabilities": "Capabilities",
    "MetricCapability": "MetricCapability",
    "MetricSeries": "MetricSeries",
    "SeriesPoint": "RollupPoint",
    "Anomaly": "Anomaly",
}

_INTERFACE = re.compile(r"^export interface (\w+) \{\n(.*?)^\}", re.MULTILINE | re.DOTALL)
_FIELD = re.compile(r"^\s+(\w+)(\??): ([^;]+);$", re.MULTILINE)
_ALIAS = re.compile(r'^export type (\w+) = ("[^;]+");$', re.MULTILINE)


def ts_interfaces(source: str) -> dict[str, dict[str, tuple[bool, str]]]:
    """Each interface's fields: name -> (optional, type text)."""
    return {
        name: {f: (opt == "?", typ.strip()) for f, opt, typ in _FIELD.findall(body)}
        for name, body in _INTERFACE.findall(source)
    }


def json_types(prop: dict[str, Any]) -> set[str]:
    """The JSON types a property allows: `string`, `null`, `array`, `$ref:<Name>` ..."""
    options = prop.get("anyOf", [prop])
    found = set()
    for option in options:
        if "$ref" in option:
            found.add("$ref:" + option["$ref"].rsplit("/", 1)[-1])
        elif option.get("type") == "integer":
            found.add("number")
        elif "type" in option:
            found.add(option["type"])
        elif "enum" in option or "const" in option:
            found.add("string")
    return found


def ts_types(text: str, aliases: set[str]) -> set[str]:
    found = set()
    for part in (p.strip() for p in text.split("|")):
        if part == "null":
            found.add("null")
        elif part.endswith("[]"):
            found.add("array")
        elif part in ("string", "number", "boolean"):
            found.add(part)
        elif part.startswith('"') or part in aliases:
            found.add("string")
        else:
            found.add("$ref:" + part)
    return found


@pytest.fixture(scope="module")
def schemas() -> dict[str, Any]:
    components: dict[str, Any] = create_app().openapi()["components"]["schemas"]
    return components


@pytest.fixture(scope="module")
def web() -> tuple[dict[str, dict[str, tuple[bool, str]]], set[str]]:
    source = TYPES_TS.read_text()
    aliases = {name for name, _ in _ALIAS.findall(source)}
    return ts_interfaces(source), aliases


@pytest.mark.parametrize(("ts_name", "schema_name"), CHECKED.items())
def test_web_types_match_the_openapi_schema(
    ts_name: str,
    schema_name: str,
    schemas: dict[str, Any],
    web: tuple[dict[str, dict[str, tuple[bool, str]]], set[str]],
) -> None:
    interfaces, aliases = web
    fields = interfaces[ts_name]
    schema = schemas[schema_name]
    required = set(schema.get("required", []))
    if ts_name == "SeriesPoint":
        required = set(schemas["SeriesPoint"]["required"])

    # Every field the web reads exists, and the web reads every field the API always sends.
    assert set(fields) <= set(schema["properties"]), f"{ts_name}: fields the API does not send"
    assert required <= set(fields), f"{ts_name}: required API fields missing from types.ts"
    for name, (optional, text) in fields.items():
        assert optional == (name not in required), f"{ts_name}.{name}: optional in one only"
        # `points` is an array of either point shape; arrays are compared as arrays.
        expected = {"array"} if name == "points" else json_types(schema["properties"][name])
        assert ts_types(text, aliases) == expected, f"{ts_name}.{name}: {text} vs {expected}"


def test_the_guard_notices_a_renamed_field(schemas: dict[str, Any]) -> None:
    # The parser must see fields at all, or the comparison above would pass on nothing.
    drifted = TYPES_TS.read_text().replace("  peak_value: number;", "  peak_val: number;")
    fields = ts_interfaces(drifted)["Anomaly"]

    assert "peak_val" in fields
    assert not set(fields) <= set(schemas["Anomaly"]["properties"])
