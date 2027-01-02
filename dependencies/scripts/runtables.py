"""The run database's contract tables: one table per list or map of objects, made from ``runshapes.json`` (#212).

A shape is a contract's schema reduced to what storage needs; ``gen_runfiles.py`` builds it and copies this file and
it into each plugin beside ``runfiles.py``. A key's fields are columns of its root table, an object's are prefixed with
its name, a list of plain values or an object with no declared fields is one JSON column, and an optional or nullable
object, list of objects or map has a column of its own name that is NULL when it is missing.

Standard library only, Python 3.9.
"""

from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path

_SHAPES_FILE = Path(__file__).with_name("runshapes.json")
# only the generator, building the first one, imports this without the file
SHAPES: dict = json.loads(_SHAPES_FILE.read_text(encoding="utf-8")) if _SHAPES_FILE.is_file() else {}

# Only where a script refuses, or never writes, a dangling reference or a duplicate id.
# (table, column) -> the (table, column) it names
FOREIGN_KEYS = {
    ("synthesis_graph_edges", "from"): ("synthesis_graph_nodes", "id"),
    ("synthesis_graph_edges", "to"): ("synthesis_graph_nodes", "id"),
    ("synthesis_health", "service_id"): ("synthesis_graph_nodes", "id"),
    ("synthesis_package_graph_edges", "from"): ("synthesis_package_graph_nodes", "id"),
    ("synthesis_package_graph_edges", "to"): ("synthesis_package_graph_nodes", "id"),
    ("synthesis_package_graph_edges", "profile"): ("synthesis_package_graph_profiles", "id"),
    ("resilience_findings", "dependency_id"): ("synthesis_graph_nodes", "id"),
    ("resilience_errors", "dependency_id"): ("synthesis_graph_nodes", "id"),
}
_REFERENCED = frozenset(FOREIGN_KEYS.values())
# the run database's views and the call graph's tables and indexes
_TAKEN = (
    *("components", "dependencies", "evidence", "edges", "health_conditions", "findings", "handling"),
    *("definitions", "calls", "call_targets", "call_facts", "callbacks", "calls_caller", "call_targets_target"),
)
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}
_DEFERRED = "DEFERRABLE INITIALLY DEFERRED"


def _name(*parts: str) -> str:
    return "_".join(part.replace("-", "_").replace(".", "_") for part in parts if part)


def _stem(key: str) -> str:
    return _name(key[: -len(".json")])


def _kind(shape: dict) -> str:
    """How a field is stored: "list" or "map" in a child table, "object" in prefixed columns, else one "column"."""
    if "values" in shape:
        return "map"
    if "properties" in shape:
        return "object"
    return "list" if "properties" in shape.get("items", {}) else "column"


# ---------- the tables ----------


def _literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _column(table: str, column: str, shape: dict, required: bool) -> str:
    kind = shape["type"]
    if kind == "boolean":
        declared, check = " INTEGER", f'"{column}" IN (0, 1)'
    elif kind == "number":  # no declared type: 1 and 1.0 come back as they were
        declared, check = "", f"typeof(\"{column}\") IN ('integer', 'real', 'null')"
    else:
        held = "integer" if kind == "integer" else "text"
        declared, check = f" {held.upper()}", f"typeof(\"{column}\") IN ('{held}', 'null')"
    if "enum" in shape:
        check = f'"{column}" IN ({", ".join(map(_literal, shape["enum"]))})'
    sql = f'"{column}"{declared}{" NOT NULL" if required else ""} CHECK({check})'
    if (table, column) in _REFERENCED:
        sql += " UNIQUE"
    if (table, column) in FOREIGN_KEYS:
        other, named = FOREIGN_KEYS[table, column]
        sql += f' REFERENCES "{other}"("{named}") {_DEFERRED}'
    return sql


class _Tables:
    """What the shapes make, filled by ``declare``: the statements, and where each table's rows come from."""

    def __init__(self) -> None:
        self.statements: list[str] = []
        self.columns: dict[str, list[str]] = {}
        self.places: dict[str, tuple[str, str]] = {}  # table -> (key, JSON path)
        self.keys: dict[str, list[str]] = {}  # key -> its tables, each after its parent
        self.shapes: dict[str, dict] = {}  # table -> the shape of one of its rows
        self._names = set(_TAKEN)

    def _claim(self, name: str, taken: set) -> None:
        if name.lower() in taken:
            raise ValueError(f"two fields, lists or tables map to the name {name!r}")
        taken.add(name.lower())

    def table(self, key: str, name: str, shape: dict, path: str, parent: str | None, keyed: bool = False) -> None:
        self._claim(name, self._names)
        self.places[name] = (key, path)
        self.shapes[name] = shape
        self.keys.setdefault(key, []).append(name)
        columns = self.columns[name] = ["_row"]
        if parent is None:
            defined = ['"_row" INTEGER PRIMARY KEY CHECK("_row" = 1)']
        else:
            columns += ["_parent", "_at"] + (["_key"] if keyed else [])
            defined = [
                '"_row" INTEGER PRIMARY KEY',
                f'"_parent" INTEGER NOT NULL REFERENCES "{parent}"("_row") ON DELETE CASCADE {_DEFERRED}',
                '"_at" INTEGER NOT NULL',
            ] + (['"_key" TEXT NOT NULL'] if keyed else [])
        index = len(self.statements)
        self.statements.append("")  # before its child tables'
        taken = {column.lower() for column in columns}
        if "properties" in shape:
            self._fields(key, name, "", shape, path, defined, taken, True)
        else:
            self._field(key, name, "_value", shape, path, defined, taken, True, True)
        if parent is not None:
            defined.append('UNIQUE("_parent", "_at")')
        self.statements[index] = f'CREATE TABLE "{name}" ({", ".join(defined)})'

    def _fields(self, key, table, prefix, shape, path, defined, taken, sure) -> None:
        for field, sub in shape["properties"].items():
            required = field in shape.get("required", ())
            self._field(key, table, _name(prefix, field), sub, f"{path}.{field}", defined, taken, required, sure)

    def _field(self, key, table, column, shape, path, defined, taken, required, sure) -> None:
        """One field; ``sure`` is False inside an object that can be missing."""
        optional = not required or shape.get("null", False)
        kind = _kind(shape)
        self._claim(column, taken)
        if kind == "column":
            self.columns[table].append(column)
            defined.append(_column(table, column, shape, sure and not optional))
            return
        if optional:
            self.columns[table].append(column)
            defined.append(f'"{column}" INTEGER CHECK("{column}" = 1)')
        if kind == "object":
            self._fields(key, table, column, shape, path, defined, taken, sure and not optional)
        else:
            element = shape["items" if kind == "list" else "values"]
            self.table(key, f"{table}_{column}", element, path, table, kind == "map")


def declare(shapes: dict) -> _Tables:
    """The tables and indexes of ``shapes`` (key -> shape); ValueError when two names are one."""
    made = _Tables()
    for key, shape in shapes.items():
        made.table(key, _stem(key), shape, "$", None)
    for table, column in FOREIGN_KEYS:
        if table in made.columns:
            index = f"{table}_{column}_index"
            made._claim(index, made._names)
            made.statements.append(f'CREATE INDEX "{index}" ON "{table}"("{column}")')
    return made


_MADE = declare(SHAPES)
SCHEMA = tuple(_MADE.statements)


# ---------- the JSON of a stored object, in SQL ----------


def _cell_sql(shape: dict, cell: str) -> str:
    if shape["type"] == "boolean":
        return f"json(CASE {cell} WHEN 1 THEN 'true' WHEN 0 THEN 'false' ELSE 'null' END)"
    return f"json({cell})" if shape["type"] in ("array", "object") else cell


def _object_sql(table: str, shape: dict, prefix: str) -> str:
    required, optional = [], []
    for name, sub in shape["properties"].items():
        column, kind = _name(prefix, name), _kind(sub)
        if kind == "column":
            value = _cell_sql(sub, f'"{table}"."{column}"')
        elif kind == "list":
            child = f"{table}_{column}"
            value = (
                f"(SELECT json_group_array(json(item)) FROM (SELECT {_object_sql(child, sub['items'], '')} AS item "
                f'FROM "{child}" WHERE "{child}"."_parent" = "{table}"."_row" ORDER BY "{child}"."_at"))'
            )
            if name not in shape["required"] or sub.get("null"):
                value = f'CASE WHEN "{table}"."{column}" = 1 THEN {value} END'
            value = f"json({value})"
        else:  # shortcut: no object or map inside one of these; add it when a contract's details has one
            raise ValueError(f"{table}.{column} is a {kind}, which the views cannot show")
        # rebuild leaves out a missing field that cannot be null, which json_patch does for a null of its patch
        (required if name in shape["required"] or sub.get("null") else optional).append(f"'{name}', {value}")
    made = f"json_object({', '.join(required)})"
    return f"json_patch({made}, json_object({', '.join(optional)}))" if optional else made


def object_sql(table: str, field: str) -> str:
    """The object ``field`` of ``table``'s rows as JSON, with the keys ``rebuild`` gives it."""
    return _object_sql(table, _MADE.shapes[table]["properties"][field], field)


# ---------- load ----------


def _refuse(path: str, reason: str) -> ValueError:
    return ValueError(f"{path}: {reason}")


def _text(value: str, path: str) -> None:
    try:
        value.encode()
    except UnicodeEncodeError:
        raise _refuse(path, "is not Unicode text (a lone surrogate); remove the character") from None


def _expect(value: object, kind: str, path: str) -> None:
    if not isinstance(value, _TYPES[kind]) or (kind in ("integer", "number") and isinstance(value, bool)):
        raise _refuse(path, f"expected {kind}, got {type(value).__name__}; fix the value")


def _declared(shape: dict, value: dict, path: str) -> None:
    """Refuse an object with a field its shape lacks, which would be lost, or without a required one."""
    for name in value:
        if name not in shape["properties"]:
            raise _refuse(f"{path}.{name}", "unknown field; remove it")
    for name in shape.get("required", ()):
        if name not in value:
            raise _refuse(f"{path}.{name}", "required field is missing; add it")


def _check(shape: dict, value: object, path: str) -> None:
    """Refuse a value a JSON column or a plain column cannot take."""
    if value is None and shape.get("null"):
        return
    kind = shape["type"]
    _expect(value, kind, path)
    if "enum" in shape and value not in shape["enum"]:
        raise _refuse(path, f"{value!r} is not one of {shape['enum']}")
    if isinstance(value, str):
        _text(value, path)
    elif isinstance(value, float) and not math.isfinite(value):
        raise _refuse(path, "is not a finite number")
    elif isinstance(value, int) and not -(2**63) <= value < 2**63:
        raise _refuse(path, "is an integer over 64 bits")
    elif kind == "array" and "items" in shape:
        for at, item in enumerate(value):
            _check(shape["items"], item, f"{path}[{at}]")
    elif "properties" in shape:
        _declared(shape, value, path)
        for name, item in value.items():
            _check(shape["properties"][name], item, f"{path}.{name}")
    elif "values" in shape:
        for name, item in value.items():
            _check(shape["values"], item, f"{path}.{name}")


def _cell(shape: dict, value: object, path: str):
    _check(shape, value, path)
    if value is None:
        return None
    if shape["type"] not in ("array", "object"):
        return value
    try:  # what an object with no declared fields holds is not checked above
        return json.dumps(value, separators=(",", ":"), allow_nan=False)
    except (ValueError, RecursionError) as exc:
        raise _refuse(path, f"cannot be written as JSON ({exc})") from exc


def _add(table: str, shape: dict, value: object, path: str, rows: dict, place: dict) -> None:
    """Add the row of ``value`` to ``table``'s rows, and those of its lists and maps to theirs."""
    row = {"_row": len(rows[table]) + 1, **place}
    rows[table].append(row)
    if "properties" in shape:
        _fill(table, row, "", shape, value, path, rows)
    else:
        row["_value"] = _cell(shape, value, path)


def _fill(table: str, row: dict, prefix: str, shape: dict, value: object, path: str, rows: dict) -> None:
    _expect(value, "object", path)
    _declared(shape, value, path)
    for name, sub in shape["properties"].items():
        if name not in value:
            continue
        item, at, column = value[name], f"{path}.{name}", _name(prefix, name)
        kind = _kind(sub)
        if kind == "column":
            row[column] = _cell(sub, item, at)
            continue
        if item is None and sub.get("null"):
            continue
        row[column] = 1  # stored only where the field can be missing
        if kind == "object":
            _fill(table, row, column, sub, item, at, rows)
        elif kind == "list":
            _expect(item, "array", at)
            for index, element in enumerate(item):
                place = {"_parent": row["_row"], "_at": index}
                _add(f"{table}_{column}", sub["items"], element, f"{at}[{index}]", rows, place)
        else:
            _expect(item, "object", at)
            for index, (key, element) in enumerate(item.items()):
                _text(key, at)
                place = {"_parent": row["_row"], "_at": index, "_key": key}
                _add(f"{table}_{column}", sub["values"], element, f"{at}.{key}", rows, place)


def load(db: sqlite3.Connection, key: str, document: object) -> None:
    """Replace the stored document ``key`` with ``document``, in the caller's transaction.

    A document that does not fit its shape is a ValueError naming the JSON path, raised before anything is changed.
    """
    tables = _MADE.keys[key]
    rows: dict[str, list[dict]] = {table: [] for table in tables}
    _add(_stem(key), SHAPES[key], document, "$", rows, {})
    for table, column in _REFERENCED:
        seen = set()
        for row in rows.get(table, ()):
            if row[column] in seen:
                raise _refuse(f"{_MADE.places[table][1]}[{row['_at']}].{column}", f"duplicate id {row[column]!r}")
            seen.add(row[column])
    for table in reversed(tables):
        db.execute(f'DELETE FROM "{table}"')
    for table in tables:
        columns = _MADE.columns[table]
        db.executemany(
            f'INSERT INTO "{table}" VALUES ({", ".join("?" * len(columns))})',
            [tuple(row.get(column) for column in columns) for row in rows[table]],
        )


# ---------- rebuild ----------


def _value(shape: dict, cell):
    if shape["type"] == "boolean":
        return bool(cell)
    return json.loads(cell) if shape["type"] in ("array", "object") else cell


def _object(table: str, shape: dict, row: dict, prefix: str, children: dict) -> dict:
    out = {}
    for name, sub in shape["properties"].items():
        column, kind = _name(prefix, name), _kind(sub)
        if row.get(column, 1) is None:  # a list or map that cannot be missing has no column
            if sub.get("null"):
                out[name] = None
        elif kind == "column":
            out[name] = _value(sub, row[column])
        elif kind == "object":
            out[name] = _object(table, sub, row, column, children)
        else:
            child = f"{table}_{column}"
            element = sub["items" if kind == "list" else "values"]
            found = [(each, _element(child, element, each, children)) for each in children[child].get(row["_row"], ())]
            out[name] = [item for _, item in found] if kind == "list" else {each["_key"]: item for each, item in found}
    return out


def _element(table: str, shape: dict, row: dict, children: dict):
    if "properties" in shape:
        return _object(table, shape, row, "", children)
    return None if row["_value"] is None else _value(shape, row["_value"])


def rebuild(db: sqlite3.Connection, key: str) -> dict | None:
    """The stored document ``key`` with its fields in schema order, or None when none is stored."""
    children: dict[str, dict] = {}  # table -> _parent -> rows in order
    for table in _MADE.keys[key]:
        columns = _MADE.columns[table]
        order = ' ORDER BY "_parent", "_at"' if "_at" in columns else ""
        grouped = children[table] = {}
        for found in db.execute(f'SELECT {", ".join(map(_quoted, columns))} FROM "{table}"{order}'):
            row = {column: found[index] for index, column in enumerate(columns)}
            grouped.setdefault(row.get("_parent"), []).append(row)
    root = children[_stem(key)].get(None)
    return None if root is None else _object(_stem(key), SHAPES[key], root[0], "", children)


def _quoted(name: str) -> str:
    return f'"{name}"'


def has(db: sqlite3.Connection, key: str) -> bool:
    return db.execute(f'SELECT 1 FROM "{_stem(key)}" LIMIT 1').fetchone() is not None


def dangling(db: sqlite3.Connection) -> str | None:
    """The first foreign key violation in words, or None."""
    found = db.execute("PRAGMA foreign_key_check").fetchone()
    if found is None:
        return None
    table, row, _, number = found
    column = next(entry[3] for entry in db.execute(f'PRAGMA foreign_key_list("{table}")') if entry[0] == number)
    value, at = db.execute(f'SELECT "{column}", "_at" FROM "{table}" WHERE "_row" = ?', (row,)).fetchone()
    key, path = _MADE.places[table]
    other, named = FOREIGN_KEYS[table, column]
    other_key, other_path = _MADE.places[other]
    return f"{key} {path}[{at}].{column}: {value!r} is not the {named} of any entry of {other_path} in {other_key}"
