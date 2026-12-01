"""Minimal JSON Schema subset validator for the chaos-plan contract.

The plugin's own equivalent of tests/schema_check.validate (same error strings,
no $ref support); a parity test keeps the two aligned.
"""

import json
from pathlib import Path

CONTRACTS = Path(__file__).resolve().parents[2] / "references" / "contracts"

_TYPE_CHECKS = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
}


def load_schema() -> dict:
    return json.loads((CONTRACTS / "chaos-plan.schema.json").read_text(encoding="utf-8"))


_ECHO_LIMIT = 300


def _echo(value: object) -> str:
    """repr of a value taken from the document under test, bounded so one hostile value cannot flood an error."""
    text = repr(value)
    return text if len(text) <= _ECHO_LIMIT else text[: _ECHO_LIMIT - 3] + "..."


def validate(instance: object, schema: dict, path: str = "$") -> list[str]:
    """Return error strings; empty means valid. An unknown schema type is an error, never a silent pass."""
    errors: list[str] = []

    expected = schema.get("type")
    if expected:
        types = expected if isinstance(expected, list) else [expected]
        for name in types:
            if name not in _TYPE_CHECKS:
                return [f"{path}: unsupported schema type {name!r}"]
        if not any(_TYPE_CHECKS[t](instance) for t in types):
            return [f"{path}: expected type {'|'.join(types)}, got {type(instance).__name__}"]

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {_echo(instance)} not in enum {schema['enum']!r}")

    if isinstance(instance, dict):
        for name in schema.get("required", []):
            if name not in instance:
                errors.append(f"{path}: missing required property {name!r}")
        props = schema.get("properties", {})
        for name, subschema in props.items():
            if name in instance:
                errors.extend(validate(instance[name], subschema, f"{path}.{name}"))
        extra = schema.get("additionalProperties", True)
        for name in instance:
            if name in props or extra is True:
                continue
            if extra is False:
                errors.append(f"{path}: unexpected property {_echo(name)}")
            elif isinstance(extra, dict):
                errors.extend(validate(instance[name], extra, f"{path}.{name}"))

    if isinstance(instance, list):
        if len(instance) < schema.get("minItems", 0):
            n = schema["minItems"]
            errors.append(f"{path}: expected at least {n} item{'' if n == 1 else 's'}")
        if len(instance) > schema.get("maxItems", len(instance)):
            n = schema["maxItems"]
            errors.append(f"{path}: expected at most {n} item{'' if n == 1 else 's'}")
        if "items" in schema:
            for index, item in enumerate(instance):
                errors.extend(validate(item, schema["items"], f"{path}[{index}]"))

    return errors
