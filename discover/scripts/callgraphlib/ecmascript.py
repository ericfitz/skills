"""JavaScript and TypeScript: fill the model from a syntax tree, and find what an import names.

The engine knows one namespace, TypeScript has two: a type is bound as `~Name`, a value as `Name`, and a class, an
import or a namespace as both.
"""

import json
import posixpath
import re
import sys
from bisect import bisect_right
from dataclasses import dataclass, replace

import tree_sitter_javascript
import tree_sitter_typescript

from callgraphlib import model
from callgraphlib.walker import Walker, handled
from callgraphlib.walker import end as _end
from callgraphlib.walker import named as _named
from callgraphlib.walker import text as _text

_JS = tree_sitter_javascript.language()
SUFFIXES = {
    **dict.fromkeys([".js", ".mjs", ".cjs", ".jsx"], ("javascript", _JS)),
    **dict.fromkeys([".ts", ".mts", ".cts"], ("typescript", tree_sitter_typescript.language_typescript())),
    ".tsx": ("typescript", tree_sitter_typescript.language_tsx()),
}
FAMILY = "ecmascript"
TYPES_ENFORCED = True  # by the compiler; plain JavaScript declares none
OPEN_OBJECTS = True

# shortcut: an expression or type nested deeper than this is unknown, which keeps every walk of it shallow
_EXPRESSION = 32
_CODE = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".d.ts")  # in the order an import tries them
_OBJECT = frozenset(
    ["hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString", "toString", "valueOf"]
)
_FUNCTIONS = frozenset(["arrow_function", "function_expression", "generator_function"])
_DECLARED_FUNCTIONS = frozenset(["function_declaration", "generator_function_declaration"])
_CLASSES = frozenset(["class_declaration", "abstract_class_declaration", "class"])
_TRANSPARENT = frozenset(["parenthesized_expression", "non_null_expression"])
_LITERALS = frozenset(["string", "template_string", "number", "array", "regex", "true", "false", "unary_expression"])
_SEQUENCES = frozenset(["Array", "ReadonlyArray", "Set", "ReadonlySet"])
_SAME = frozenset(["Partial", "Readonly", "Required", "NonNullable"])  # the members are the argument's
_MEMBERS_OF_FIRST = _SAME | {"Omit", "Pick"}  # as a base, the members come from the first argument
_PACKAGE = re.compile(r"(@[a-z0-9~-][a-z0-9._~-]*/)?[a-z0-9-][a-z0-9._~-]*(/|$)")
# types that say nothing of what a value's members are
_UNTYPED = frozenset(["any", "unknown", "object", "never", "Object", "Function", "Record"])
_MOCKS = ("Mock", "Mocked", "MockedObject", "SpyObj", "Spy")  # a test double: the calls do not reach the type
_WRAPPERS = _TRANSPARENT | {"as_expression", "satisfies_expression", "type_assertion"}  # they only say a type
_LINKS = frozenset(["then", "catch", "finally", "pipe", "subscribe"])  # a promise's and an observable's own members
_AWAITERS = frozenset(["firstValueFrom", "lastValueFrom"])  # RxJS: the promise of what an observable gives
# the RxJS operators that subscribe to what their function returns, so that its error is the chain's
_FLATTENING = frozenset("switchMap mergeMap concatMap exhaustMap flatMap expand catchError retryWhen".split())  # noqa: SIM905
_QUIET = frozenset(["EMPTY", "NEVER"])  # RxJS observables that fail nothing
# written where a value is returned, what `catchError` can make an observable of
_VALUES = frozenset("array object string template_string number true false member_expression".split())  # noqa: SIM905
_ELSEWHERE = _FUNCTIONS | _DECLARED_FUNCTIONS | {"method_definition"}  # their code does not run where it is written
_EXITS = frozenset(["process.exit", "process.abort", "exit"])
_FORWARDS = frozenset(["reject", "throwError"])  # what is given one of these fails something else with it
_OBSERVERS = frozenset(["observer", "subscriber"])  # as they are usually named: their `error` fails an observable
# the language's own globals that give no promise, themselves or by a member
_SYNCHRONOUS = frozenset("Array Boolean console Date Error JSON Map Math Number Object Set String".split())  # noqa: SIM905


def is_global(name: str) -> bool:
    return True  # an undeclared name is a global


GLOBAL_PACKAGES = True  # a call on one is recorded as of the package `<global>.name`
_NODE = frozenset(
    """assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel dns domain
    events fs http http2 https inspector module net os path perf_hooks process punycode querystring readline repl
    stream string_decoder sys timers tls trace_events tty url util v8 vm wasi worker_threads zlib""".split()  # noqa: SIM905
)


def package(name: str) -> str:
    """The package of an outside module, without the path into it."""
    parts = name.split("/")
    if parts[:3] == ["@angular", "common", "http"]:  # Angular's HTTP client; the rest of `@angular/common` is none
        return "@angular/common/http"
    if name.startswith("@"):
        return "/".join(parts[:2])
    return f"node:{parts[0]}" if parts[0] in _NODE else parts[0]


# Errors


def synchronous(program, call) -> bool:
    """Whether the call surely gives no promise, by its name or as one of the language's own."""
    if call.name and call.name.endswith("Sync"):
        return True
    callee, member = call.callee, None
    if isinstance(callee, model.Attribute):
        callee, member = callee.value, callee.name
    if not isinstance(callee, model.Name) or callee.name not in _SYNCHRONOUS or member == "fromAsync":
        return False
    scope = call.scope
    while scope and callee.name not in scope.names:
        scope = scope.parent
    return scope is None  # not a name the repository binds


def _forwards(name: str) -> bool:
    """Whether what is given to `name` fails something else with it."""
    owner, _, member = name.replace("?", "").rpartition(".")
    return member in _FORWARDS or (member == "error" and owner.rpartition(".")[2] in _OBSERVERS)


def _ends(node) -> bool:
    """Whether the error is then neither taken nor passed on: the process ends, or something else fails with it."""
    if node.type == "new_expression":
        return _text(node.child_by_field_name("constructor")) == "Promise"
    if node.type != "call_expression":
        return False
    name = _text(node.child_by_field_name("function")).replace("?", "")
    return name in _EXITS or _forwards(name)


def _handler(block) -> str:
    """What a `catch` block or a handler's body does with its error."""
    return handled(block, "throw_statement", _ELSEWHERE, _ends)


def _rejection(handler) -> str:
    """What the function given to `.catch`, or second to `.then`, does with the error."""
    handler = _bare(handler)
    if handler.type in _FUNCTIONS:
        return _handler(handler.child_by_field_name("body"))
    if handler.type in ("identifier", "member_expression"):
        return "unclear" if _forwards(_text(handler)) else "takes"
    return "unclear"


def _wrapped(node):
    """`node` with what is written around it that changes nothing of its value."""
    while node.parent.type in _WRAPPERS:
        node = node.parent
    return node


def _leaves(statement) -> bool:
    """Whether nothing runs on past `statement`."""
    if statement is None:
        return False
    if statement.type in ("return_statement", "throw_statement"):
        return True
    if statement.type == "statement_block":
        return _leaves(next(reversed(_named(statement)), None))
    if statement.type == "else_clause":
        return _leaves(next(iter(_named(statement)), None))
    if statement.type != "if_statement":
        return False
    return _leaves(statement.child_by_field_name("consequence")) and _leaves(
        statement.child_by_field_name("alternative")
    )


def _throws_error(node) -> bool:
    return node.type == "call_expression" and _text(node.child_by_field_name("function")) == "throwError"


def _recovery(function):
    """What `function` does with the error `catchError` gives it: "takes" it, "raises" it again, "unclear", or the one
    call it returns, whose function then decides."""
    body = function.child_by_field_name("body")
    block = body.type == "statement_block"
    # a parameter after the first may be returned: the first is the error, and the second what failed
    parameters = _named(function.child_by_field_name("parameters"))[1:]
    harmless = _QUIET | {_text(each.child_by_field_name("pattern") or each) for each in parameters}
    returns, throws, other, pending = [] if block else [_bare(body)], False, False, [body]
    while pending:
        node = pending.pop()
        if node.type in _ELSEWHERE:
            continue
        pending += node.named_children
        if node.type == "return_statement":
            returns.append(_bare(next(iter(_named(node)), None)))
        throws = throws or node.type == "throw_statement"
        other = other or (_ends(node) and not _throws_error(node))
    if other or (block and not _leaves(body)):  # a handler that returns nothing fails in its turn
        return "unclear"
    raising = [each for each in returns if each is not None and _throws_error(each)]
    if len(raising) == len(returns):
        return "raises"
    if throws or raising or None in returns:
        return "unclear"
    calls = [e for e in returns if e.type == "call_expression" and _text(e.child_by_field_name("function")) != "of"]
    if not calls:
        plain = (
            e.type in _VALUES or e.type == "call_expression" or (e.type == "identifier" and _text(e) in harmless)
            for e in returns
        )
        return "takes" if all(plain) else "unclear"
    return calls[0] if len(returns) == 1 else "unclear"


def _operators(operators, named: list) -> tuple[str, int] | None:
    """(fate, line) by the arguments of a `pipe`; None when the error passes through. A `catchError` handler that only
    a name tells of is added to `named`, as (the name, line)."""
    for each in operators:
        operator = _bare(each)
        function = operator.child_by_field_name("function") if operator.type == "call_expression" else None
        line = each.start_point[0] + 1
        if function is None or function.type != "identifier":
            return "unclear", line
        if _text(function) != "catchError":
            continue
        handler = _bare(_argument(operator))
        if handler is None:
            does = "unclear"
        elif handler.type in _FUNCTIONS:
            does = _recovery(handler)
        elif handler.type in ("identifier", "member_expression"):
            does = handler
        else:
            does = "unclear"
        if not isinstance(does, str):
            expr = does if does.type != "call_expression" else does.child_by_field_name("function")
            named.append((expr, line, False))
        elif does != "raises":
            return "caught" if does == "takes" else "unclear", line
    return None


def _subscribed(given: list) -> str:
    """The fate that the arguments of `subscribe` give. `stops` only where they can be read to have no handler."""
    if not given:
        return "stops"
    first = _bare(given[0])
    if len(given) > 1:
        does = _rejection(given[1])
    elif first.type in _FUNCTIONS:
        return "stops"
    elif first.type != "object":
        return "unclear"
    else:
        found = []
        for member in _named(first):
            key = member.child_by_field_name("key") or member.child_by_field_name("name")
            if member.type == "spread_element" or (key is not None and key.type == "computed_property_name"):
                return "unclear"
            if (_text(member) if member.type == "shorthand_property_identifier" else _key(key)) == "error":
                found.append(member)
        if not found:
            return "stops"
        error = found[0]
        if len(found) > 1 or _has(error, "get", "set"):
            return "unclear"
        if error.type == "pair":
            does = _rejection(error.child_by_field_name("value"))
        elif error.type == "method_definition":
            does = _handler(error.child_by_field_name("body"))
        else:
            does = "takes"  # `{ error }`: by name
    return "caught" if does == "takes" else "unclear"  # one that throws again has no one to pass it to


def _decides(argument) -> bool:
    """Whether an argument of `pipe` can decide what becomes of an error: every other operator changes nothing."""
    operator = _bare(argument)
    function = operator.child_by_field_name("function") if operator.type == "call_expression" else None
    return function is None or function.type != "identifier" or _text(function) == "catchError"


def _piped(node, pipes: dict):
    """(the `pipe` call, its later operators that decide, the operator's name, its line) when the function that returns
    `node` is what one of its operators is given. `pipes` keeps what each list of operators holds, read once."""
    outer = node.parent
    if outer.type == "return_statement":
        while outer.type not in _ELSEWHERE and outer.parent is not None:
            outer = outer.parent
    elif outer.type != "arrow_function" or node != outer.child_by_field_name("body"):
        return None
    arguments = _wrapped(outer).parent if outer.parent is not None else None
    if arguments is None or arguments.type != "arguments":
        return None
    operator = arguments.parent
    if operator.type != "call_expression" or operator.child_by_field_name("function").type != "identifier":
        return None
    given = _wrapped(operator).parent
    pipe = given.parent
    if given.type != "arguments" or pipe.type != "call_expression" or not _is_pipe(pipe):
        return None
    if given.id not in pipes:
        operators = _named(given)
        deciding = [(at, each) for at, each in enumerate(operators) if _decides(each)]
        pipes[given.id] = {each.id: at for at, each in enumerate(operators)}, deciding
    places, deciding = pipes[given.id]
    first = bisect_right(deciding, places[_wrapped(operator).id], key=lambda each: each[0])
    later = (deciding[at][1] for at in range(first, len(deciding)))
    return pipe, later, _text(operator.child_by_field_name("function")), operator.start_point[0] + 1


def _is_pipe(call) -> bool:
    function = _bare(call.child_by_field_name("function"))
    if function is None or function.type != "member_expression":
        return False
    return _text(function.child_by_field_name("property")) == "pipe"


# these run what they are given later, where nobody gets its error
_TIMERS = frozenset(["setTimeout", "setInterval", "setImmediate", "queueMicrotask", "requestAnimationFrame"])


def _callbacks(node) -> tuple[list, bool]:
    """The functions written as arguments of the call `node` whose errors may come out of it, and whether it, or the
    chain it starts, is awaited or returned. None of a chain's links, whose functions the chain rules place, and none
    of a statement of its own."""
    function = _bare(node.child_by_field_name("function") or node.child_by_field_name("constructor"))
    member = function is not None and function.type == "member_expression"
    called = function.child_by_field_name("property") if member else function
    name = _text(called) if called is not None and called.type.endswith("identifier") else None
    if (member and name in _LINKS) or name in _TIMERS:
        return [], False
    arguments = node.child_by_field_name("arguments")
    given = [_bare(each) for each in _named(arguments)] if arguments is not None else []
    literals = [each for each in given if each.type in ("arrow_function", "function_expression")]
    if not literals:
        return [], False
    current = _wrapped(node)
    while current.parent.type == "member_expression" and current == current.parent.child_by_field_name("object"):
        member = _wrapped(current.parent)
        if _text(current.parent.child_by_field_name("property")) not in _LINKS:
            break
        if member.parent.type != "call_expression" or member.parent.child_by_field_name("function") != member:
            break
        current = _wrapped(member.parent)
    outer = current.parent
    settled = outer.type in ("await_expression", "return_statement") or (
        outer.type == "arrow_function" and current == outer.child_by_field_name("body")
    )
    return literals if settled or outer.type != "expression_statement" else [], settled


def _errors(node, guard, around, pipes: dict) -> dict:
    """What the caller does with an error of the call `node`, as the fields of its `model.Call`; `guard` is that of the
    `try` around it, `around` those around each function it is written in. `recoveries` holds nodes, not expressions."""
    function = _bare(node.child_by_field_name("function"))
    if function is not None and function.type == "member_expression":
        owner = _bare(function.child_by_field_name("object"))
        link = _text(function.child_by_field_name("property")) in _LINKS
        if link and owner.type in ("call_expression", "new_expression"):
            return {"chained": True}  # the call the chain starts from carries its fate
    named, current, chained, observable, inside, dropped = [], _wrapped(node), False, False, False, False

    def decided(fate, line, awaited=True):
        return {"fate": fate, "fate_line": line, "awaited": awaited and not dropped, "recoveries": tuple(named)}

    if node.type == "call_expression" and _is_pipe(node):  # of an observable that is no call: its operators count too
        observable = True
        if found := _operators(_named(node.child_by_field_name("arguments")), named):
            return decided(*found)
    while True:
        parent = current.parent
        if parent.type == "member_expression" and current == parent.child_by_field_name("object"):
            member = _wrapped(parent)
            invoked = member.parent
            if invoked.type == "call_expression" and invoked.child_by_field_name("function") == member:
                property_ = parent.child_by_field_name("property")
                name, line = _text(property_), property_.start_point[0] + 1
                given = _named(invoked.child_by_field_name("arguments"))
                if name not in _LINKS or (name == "catch" and not given):
                    return decided("unclear", line)
                if name == "subscribe":
                    return decided(_subscribed(given), line)
                if name == "pipe":
                    observable = True
                    if found := _operators(given, named):
                        return decided(*found)
                for handler in given[:1] if name == "catch" else given[1:2] if name == "then" else []:
                    does = _rejection(handler)
                    if does == "takes" and _bare(handler).type not in _FUNCTIONS:
                        named.append((_bare(handler), line, True))  # the repository's function of that name may not
                    elif does != "raises":
                        return decided("caught" if does == "takes" else "unclear", line)
                current, chained = _wrapped(invoked), True
                continue
        if parent.type == "arguments":
            function = parent.parent.child_by_field_name("function")
            if function is not None and _text(function) in _AWAITERS and current == parent.named_child(0):
                current, chained, observable = _wrapped(parent.parent), True, False
                continue
        if guard is None and (piped := _piped(current, pipes)):  # its error is that of the chain, not of its caller
            pipe, operators, operator, line = piped
            if operator not in _FLATTENING:  # only what it throws itself gets there, not what it gives fails with
                if chained:
                    return decided("unclear", line)
                dropped = True
            if found := _operators(operators, named):
                return decided(*found)
            guard, around = (around[0], around[1:]) if around else (None, ())
            current, chained, observable, inside = _wrapped(pipe), True, True, True
            continue
        break
    outer = current.parent
    returned = outer.type == "return_statement" or (
        outer.type == "arrow_function" and current == outer.child_by_field_name("body")
    )
    awaited = outer.type == "await_expression" or (guard is None and returned)
    fate, line = guard or (None, None)
    if observable:  # lazy: no `try` around it sees its error
        fate, line, awaited = None if returned else "unclear", None, True
    elif chained and not awaited:  # a promise, whose error arises where nothing here sees it
        fate, awaited = "unclear", True
    if inside and fate is None:
        fate = "unclear"
    return decided(fate, line, awaited)


# Imports


def _json(program, path: str) -> dict | None:
    """`path` read as JSON with comments and trailing commas; None when it is not an object."""
    text = program.files[path].decode("utf-8-sig", "replace")
    string = r'("(?:\\.|[^"\\\n])*"?)'  # an unclosed string or comment runs on, so no text is scanned twice
    text = re.sub(string + r"|//[^\n]*|/\*.*?(?:\*/|\Z)", lambda m: m[1] or " ", text, flags=re.S)
    text = re.sub(string + r"|,(?=\s*[}\]])", lambda m: m[1] or "", text)
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _options(program, path: str, seen: frozenset) -> tuple[str | None, tuple[dict, str] | None]:
    """(baseUrl, (paths, the directory they start from)) of a tsconfig and those it extends by a relative path."""
    config, here = _json(program, path) or {}, posixpath.dirname(path)
    base = paths = None
    extends = config.get("extends")
    for each in extends if isinstance(extends, list) else [extends]:
        if not isinstance(each, str) or not each.startswith("."):
            continue
        parent = posixpath.normpath(posixpath.join(here, each))
        parent = parent if parent in program.files else f"{parent}.json"
        if parent in program.files and parent not in seen and len(seen) < _EXPRESSION:
            found_base, found_paths = _options(program, parent, seen | {parent})
            base, paths = found_base if found_base is not None else base, found_paths or paths
    options = config.get("compilerOptions")
    options = options if isinstance(options, dict) else {}
    if isinstance(options.get("baseUrl"), str):
        base = posixpath.normpath(posixpath.join(here, options["baseUrl"]))
    if isinstance(options.get("paths"), dict):
        paths = options["paths"], here, _by_head(options["paths"])
    return base, paths


def _config(program, directory: str):
    """The options of the nearest tsconfig.json at or above `directory`."""
    found = program.cache.setdefault("tsconfig", {})
    missing = []
    while directory not in found:
        path = posixpath.join(directory, "tsconfig.json")
        if path in program.files:
            found[directory] = _options(program, path, frozenset([path]))
        elif not directory:
            found[directory] = None, None
        else:
            missing.append(directory)
            directory = posixpath.dirname(directory)
    found.update(dict.fromkeys(missing, found[directory]))
    return found[directory]


def _packages(program) -> set:
    """The names the repository's own packages go by."""
    if "packages" not in program.cache:
        manifests = [path for path in program.files if posixpath.basename(path) == "package.json"]
        names = [(_json(program, path) or {}).get("name") for path in manifests]
        program.cache["packages"] = {name for name in names if isinstance(name, str)}
    return program.cache["packages"]


def _patterns(program) -> dict:
    """The `paths` patterns of every TypeScript configuration, but for the catch-all, as `_by_head` gives them."""
    if "patterns" not in program.cache:
        found = []
        for path in program.files:
            name = posixpath.basename(path)
            if name == "jsconfig.json" or (name.startswith("tsconfig") and name.endswith(".json")):
                options = (_json(program, path) or {}).get("compilerOptions")
                paths = options.get("paths") if isinstance(options, dict) else None
                found += [pattern for pattern in paths if pattern != "*"] if isinstance(paths, dict) else []
        program.cache["patterns"] = _by_head(dict.fromkeys(found))
    return program.cache["patterns"]


def _matched(pattern: str, name: str) -> str | None:
    """What the `*` of a `paths` pattern stands for in `name`; None when it does not match."""
    head, star, tail = pattern.partition("*")
    if not star:
        return "" if pattern == name else None
    fits = name.startswith(head) and name.endswith(tail) and len(name) >= len(head + tail)
    return name[len(head) : len(name) - len(tail)] if fits else None


def _names_entry(program, directory: str) -> bool:
    """Whether a directory's `package.json` says which file the directory is, or cannot be read."""
    found = program.cache.setdefault("entries", {})
    if directory not in found:
        path = posixpath.join(directory, "package.json")
        config = _json(program, path) if path in program.files else {}
        found[directory] = config is None or "main" in config
    return found[directory]


def _by_head(patterns) -> dict:
    """`paths` patterns by the length and text of what stands before their `*`."""
    found: dict = {}
    for pattern in patterns:
        head = pattern.partition("*")[0]
        found.setdefault(len(head), {}).setdefault(head, []).append(pattern)
    return found


def _matches(patterns: dict, name: str):
    """(pattern, what its `*` stands for) of each of the `patterns` of `_by_head` that matches `name`."""
    for length, heads in patterns.items():
        for pattern in heads.get(name[:length], ()):
            if (middle := _matched(pattern, name)) is not None:
                yield pattern, middle


def _file(program, stem: str) -> str | None:
    """The walked file a path without `package.json` reaches: itself, with a suffix, or its `index`."""
    root, suffix = posixpath.splitext(stem)
    tried = [stem] if suffix in SUFFIXES else []
    if suffix in (".js", ".jsx", ".mjs", ".cjs"):  # written for what the build makes of a .ts file
        tried += [root + each for each in (".ts", ".tsx", ".mts", ".cts", ".d.ts")]
    tried += [stem + each for each in _CODE]
    if not _names_entry(program, stem):
        tried += [posixpath.join(stem, "index" + each) for each in _CODE]
    return next((path for path in tried if path in program.files), None)


def _at(program, stem: str):
    """The module an import of the path `stem` reaches: None when there is no file, MISSING when the file there
    was left out, is not code or cannot be told."""
    stem = posixpath.normpath(stem)
    stem = "" if stem == "." else stem
    path = _file(program, stem)
    if path is None and posixpath.join(stem, "package.json") in program.files:
        return model.Mark.MISSING
    if path is not None:
        return program.modules.get(path) or model.Mark.MISSING
    return model.Mark.MISSING if stem in program.files else None


def find_module(program, name: str, module):
    """A relative path is in the repository. Another name is looked for by `paths` and `baseUrl`; None when it is
    outside."""
    if name.startswith("\0"):
        return program.cache["namespaces"].get(name, model.Mark.MISSING)
    directory = posixpath.dirname(module.path)
    if name in (".", "..") or name.startswith(("./", "../")):
        return _at(program, posixpath.join(directory, name)) or model.Mark.MISSING
    base, paths = _config(program, directory)
    if paths:
        table, start, patterns = paths
        matches = []
        for pattern, middle in _matches(patterns, name):
            length = len(pattern.partition("*")[0]) if "*" in pattern else len(name) + 1  # an exact one first
            matches.append((length, pattern, middle))
        if matches:
            length, pattern, middle = max(matches)
            targets = table[pattern]
            for target in targets if isinstance(targets, list) else []:
                if isinstance(target, str):
                    stem = posixpath.join(start if base is None else base, target.replace("*", middle))
                    if found := _at(program, stem):
                        return found
            if length:  # not for a catch-all, which also matches every package
                return model.Mark.MISSING
    if base is not None and (found := _at(program, posixpath.join(base, name))):
        return found
    own = "/".join(name.split("/")[: 2 if name.startswith("@") else 1])
    if own in _packages(program):
        return model.Mark.MISSING
    # what npm would not take as a package's name is an alias of a build tool (a `:` marks a runtime's own); so
    # is what another configuration of the repository maps
    alias = not (_PACKAGE.match(name) or ":" in name.partition("/")[0])
    alias = alias or any(_matches(_patterns(program), name))
    return model.Mark.MISSING if alias else None


# Extraction


@dataclass(frozen=True)
class _Context:
    scope: model.Scope  # where `let`, `const` and functions are bound
    hoisted: model.Scope  # where `var` is bound
    caller: model.Definition
    exports: model.Module  # what `export` adds to
    prefix: str = ""  # of qualified names
    this: model.Expr | None = None
    cls: model.Class | None = None  # whose `super` this is
    function: model.Function | None = None
    ambient: bool = False  # `declare`: describes what is made elsewhere
    strict: bool = False  # a module or class: a function of a block stays in it
    guard: tuple[str, int] | None = None  # (fate, line) by the innermost `catch` that keeps errors
    around: tuple = ()  # the guard around each function this is written in, the nearest first


def extract(program, path: str, tree):
    module = model.Module(path, sys.modules[__name__])
    module.exports = model.Scope(module)
    module.partial = tree.root_node.has_error
    program.modules[path] = module
    if "globals" not in program.cache:  # what every file sees: script files and `declare global` add to it
        program.cache["globals"] = model.Module("<global>", sys.modules[__name__]).top
        program.cache["namespaces"] = {}
    module.top.parent = program.cache["globals"]
    _Walker(program, path, module).walk(tree.root_node)


def _has(node, *types) -> bool:
    return any(child.type in types for child in node.children)


def _string(node) -> str | None:
    """The text of a string literal."""
    return _text(node)[1:-1] if node is not None and node.type == "string" else None


def _key(node) -> str | None:
    """The name of a property, None when it is computed."""
    if node is not None and node.type == "computed_property_name":
        return _string(_named(node)[0]) if _named(node) else None
    if node is None:
        return None
    return _string(node) if node.type == "string" else _text(node)


def _replaces(node) -> bool:
    """Whether a member's name is computed, so that it may be any other; a well-known symbol is none of them."""
    return node is not None and node.type == "computed_property_name" and not _text(node).startswith("[Symbol.")


def _strict(body) -> bool:
    """Whether a program or function body starts with `"use strict"`."""
    first = _named(body)[:1]
    if not first or first[0].type != "expression_statement" or not _named(first[0]):
        return False
    return _string(_named(first[0])[0]) == "use strict"


def _bare(node):
    """An expression without what only says something about its type."""
    while node is not None and node.type in _WRAPPERS:
        parts = _named(node)
        if not parts:
            break
        node = parts[-1] if node.type in ("parenthesized_expression", "type_assertion") else parts[0]
    return node


def _argument(call) -> object:
    values = _named(call.child_by_field_name("arguments"))
    return values[0] if values else None


def _arguments(node) -> list:
    """What the calls written in `node` are given, a callee's calls too."""
    found, pending = [], [node]
    while pending:
        each = _bare(pending.pop())
        if each is None:
            continue
        if each.type in ("call_expression", "new_expression"):
            given = _named(each.child_by_field_name("arguments"))
            found += map(_bare, given)
            pending += given
            pending.append(each.child_by_field_name("function") or each.child_by_field_name("constructor"))
        elif each.type == "member_expression":
            pending.append(each.child_by_field_name("object"))
        elif each.type in ("binary_expression", "ternary_expression", "await_expression"):
            pending += _named(each)
    return found


def _either(values: list) -> model.Expr:
    return model.Either(tuple(values)) if len(values) != 1 else values[0]


class _Walker(Walker):
    def __init__(self, program, path, module):
        super().__init__(program, path, module)
        self.pipes: dict = {}  # node id of the arguments of a `pipe` -> what `_piped` read of them
        self.made: dict = {}  # node id -> (its value, what is left to walk inside it)
        self.asynchronous: set = set()  # functions whose returns are promises the source does not declare
        self.merged: dict = {}  # (scope, name) -> the class or namespace that further declarations add to
        self.later: list = []  # assignments and signatures, placed once every scope is filled
        self.angular: dict = {}  # local name -> what `@angular/core` calls it
        self.modular = False

    def walk(self, root):
        definition = self.program.define("module", "<module>", self.path, 1, _end(root))
        top = self.module.top
        for statement in root.named_children:
            if statement.type == "import_statement":
                self._angular(statement)
        esm = any(each.type in ("import_statement", "export_statement") for each in root.named_children)
        self.modular = self.path.endswith((".mjs", ".cjs", ".mts", ".cts"))
        ambient = self.path.endswith((".d.ts", ".d.mts"))
        context = _Context(top, top, definition, self.module, ambient=ambient, strict=esm or _strict(root))
        self._push(root.named_children, context)
        self._walk_stack()
        self._place()

    def _place(self):
        """Give each assignment to the scope that declares the name; a signature counts where nothing else does."""
        shared = self.program.cache["globals"]
        self.module.modular = self.modular
        for scope, name, binding, signature in self.later:
            if signature:
                if name not in scope.names:
                    scope.names[name] = [binding]
                continue
            while scope and name not in scope.names:
                scope = scope.parent
            if scope and scope is not shared:
                scope.names[name].append(binding)
            else:
                shared.bind(name, model.Unknown())
        if not self.modular:  # a script: what it declares at its top is every file's
            for name, bindings in self.module.top.names.items():
                shared.names.setdefault(name, []).extend(bindings)
                if name.startswith("~") and self.path.endswith(".d.ts"):
                    for binding in bindings:  # an interface there may add to one that is outside
                        cls = getattr(binding.expr, "cls", None)
                        if cls and cls.interface and not cls.bases:
                            cls.bases.append(model.Literal())

    def _given(self, node, context) -> tuple[model.Expr, ...]:
        return tuple(self._expr(each, context) for each in _arguments(node))

    def _bind(self, scope, name: str, expr, declared=False, at=None, given=()):
        scope.names.setdefault(name, []).append(model.Binding(expr, at or scope, declared, given=given))

    def _export(self, context, name: str, expr, at=None, given=()):
        self._bind(context.exports.exports, name, expr, at=at or context.scope, given=given)

    def _define(self, kind, context, name, node) -> model.Definition:
        return self.program.define(kind, context.prefix + name, self.path, node.start_point[0] + 1, _end(node))

    def _call(self, scope, callee, name, node, context, errors: dict, literals=(), settled=False):
        row, column = node.start_point
        if errors.get("recoveries"):
            errors["recoveries"] = tuple(
                (self._expr(e, context), at, promise) for e, at, promise in errors["recoveries"]
            )
        if errors.get("fate"):
            errors["fate_line"] = errors.get("fate_line") or row + 1
        call = model.Call(
            scope, callee, name, self.path, row + 1, column + 1, context.caller, settled=settled, **errors
        )
        self.program.calls.append(call)
        for each in literals:
            if each.id in self.made:  # defined already, as what a base class is given is
                call.callbacks.append(self.made[each.id][0].function.definition)
            else:
                self.literals[each.id] = call.callbacks

    # Expressions

    def _expr(self, node, context, depth=0, name="<anonymous>") -> model.Expr:
        """What `node` stands for. A function, class or object literal in it is made here, under `name`."""
        if node is None or depth > _EXPRESSION:
            return model.Unknown()

        def inner(child):
            return self._expr(child, context, depth + 1, name)

        match node.type:
            case "identifier" | "shorthand_property_identifier":
                return model.Name(_text(node))
            case "undefined" | "null":
                return model.Nothing()
            case "this":
                return context.this or model.Unknown()
            case "member_expression":
                owner = node.child_by_field_name("object")
                member = _text(node.child_by_field_name("property"))
                if owner.type == "super":
                    if not context.cls:
                        return model.Unknown()
                    return model.Attribute(model.Super(context.cls, model.ClassRef(context.cls)), member)
                return model.Attribute(inner(owner), member)
            case "subscript_expression":
                return model.Element(inner(node.child_by_field_name("object")))
            case "call_expression":
                return self._invoked(node, context, depth)
            case "new_expression":
                return model.New(inner(node.child_by_field_name("constructor")))
            case "await_expression":
                return model.Awaited(inner(_named(node)[0])) if _named(node) else model.Unknown()
            case "parenthesized_expression" | "non_null_expression" | "sequence_expression":
                return inner(_named(node)[-1]) if _named(node) else model.Unknown()
            case "assignment_expression":
                return inner(node.child_by_field_name("right"))
            case "as_expression" | "satisfies_expression" | "type_assertion":
                parts = _named(node)
                if node.type == "satisfies_expression" or len(parts) < 2:  # `as const`
                    return inner(parts[0]) if parts else model.Unknown()
                if node.type == "type_assertion":  # `<T>x`
                    return self._type(_named(parts[0])[0], context) if _named(parts[0]) else inner(parts[1])
                return self._type(parts[1], context)
            case "binary_expression":
                if _text(node.child_by_field_name("operator")) in ("||", "&&", "??"):
                    return _either([inner(node.child_by_field_name("left")), inner(node.child_by_field_name("right"))])
                return model.Literal()
            case "ternary_expression":
                return _either(
                    [inner(node.child_by_field_name("consequence")), inner(node.child_by_field_name("alternative"))]
                )
            case kind if kind in _FUNCTIONS or kind in _CLASSES or kind == "object":
                return self._make(node, context, name)[0]
            case kind if kind in _LITERALS:
                return model.Literal()
        return model.Unknown()

    def _invoked(self, node, context, depth) -> model.Expr:
        """What a call gives, with the forms that import or inject."""
        function = node.child_by_field_name("function")
        first = _argument(node)
        if function.type == "identifier" and _text(function) == "require" and _string(first) is not None:
            return model.Import(_string(first))
        if function.type == "import":
            module = _string(first)
            return model.PromiseOf(model.Import(module)) if module is not None else model.Unknown()
        if first is not None and first.type in ("identifier", "member_expression"):
            injects = self.angular.get(_text(function)) == "inject" or (
                function.type == "member_expression"
                and self.angular.get(_text(function.child_by_field_name("object"))) == "TestBed"
                and _text(function.child_by_field_name("property")) == "inject"
            )
            if injects:
                return model.TypeOf(self._expr(first, context, depth + 1))
        return model.Invoke(self._expr(function, context, depth + 1))

    def _angular(self, node):
        if _string(node.child_by_field_name("source")) not in ("@angular/core", "@angular/core/testing"):
            return
        stack = list(node.named_children)
        while stack:
            child = stack.pop()
            if child.type == "import_specifier":
                name = child.child_by_field_name("name")
                self.angular[_text(child.child_by_field_name("alias") or name)] = _text(name)
            else:
                stack += child.named_children

    # Types

    def _type_name(self, node, depth=0) -> model.Expr:
        """What a type's name refers to, in the type namespace."""
        if node is None or depth > _EXPRESSION:
            return model.Unknown()
        match node.type:
            case "identifier" | "type_identifier" | "property_identifier":
                return model.Name("~" + _text(node))
            case "nested_type_identifier" | "member_expression" | "nested_identifier":
                parts = _named(node)
                if len(parts) == 2:
                    return model.Attribute(self._type_name(parts[0], depth + 1), "~" + _text(parts[1]))
            case "generic_type":
                head = node.child_by_field_name("name")
                arguments = _named(node.child_by_field_name("type_arguments"))
                if _text(head) in _MEMBERS_OF_FIRST and arguments:
                    return self._type_name(arguments[0], depth + 1)
                return self._type_name(head, depth + 1)
        return model.Unknown()

    def _type(self, node, context, depth=0) -> model.Expr:
        """A value of the declared type; unknown when the type does not say what its members are."""
        if node is None or depth > _EXPRESSION:
            return model.Unknown()

        def inner(child):
            return self._type(child, context, depth + 1)

        parts = _named(node)
        match node.type:
            case "type_annotation" | "parenthesized_type" | "readonly_type":
                return inner(parts[0]) if parts else model.Unknown()
            case "type_identifier" | "nested_type_identifier":
                if _text(node) in _UNTYPED or _text(node).endswith(_MOCKS):
                    return model.Unknown()
                return model.Shaped(self._type_name(node))
            case "this_type" | "this":
                return context.this or model.Unknown()
            case "predefined_type":
                return model.Unknown() if _text(node) in _UNTYPED else model.Literal()
            case "literal_type":
                return model.Nothing() if _text(node) in ("null", "undefined") else model.Literal()
            case "template_literal_type" | "type_predicate_annotation":
                return model.Literal()
            case "array_type":
                item = inner(parts[0])
                return model.CollectionOf(item, item)
            case "tuple_type":
                return model.TupleOf(tuple(inner(part) for part in parts))
            case "union_type":
                found = [inner(part) for part in parts]
                return _either(found) if found else model.Unknown()
            case "type_query":
                return model.Subclass(self._expr(parts[0], context, depth + 1)) if parts else model.Unknown()
            case "generic_type":
                head = node.child_by_field_name("name")
                arguments = _named(node.child_by_field_name("type_arguments"))
                name = _text(head).rpartition(".")[2]
                if name in _UNTYPED or name.endswith(_MOCKS):
                    return model.Unknown()
                first = inner(arguments[0]) if arguments else model.Unknown()
                if name in _SAME:
                    return first
                if name in ("Promise", "PromiseLike"):
                    return model.PromiseOf(first)
                if name in _SEQUENCES:
                    outside = model.CollectionOf(first, first)
                elif name in ("Map", "ReadonlyMap", "WeakMap"):
                    second = inner(arguments[1]) if len(arguments) > 1 else model.Unknown()
                    outside = model.CollectionOf(second, model.Unknown())
                else:
                    outside = model.Shaped(self._type_name(head))
                return model.GenericOf(self._type_name(head), outside)
        return model.Unknown()

    def _type_parameters(self, node, context) -> _Context:
        """A scope that has the type parameters of `node`, each standing for its constraint."""
        parameters = node.child_by_field_name("type_parameters")
        if parameters is None:
            return context
        scope = model.Scope(self.module, context.scope)
        for each in _named(parameters):
            constraint = each.child_by_field_name("constraint")
            named = self._type_name(_named(constraint)[0]) if _named(constraint) else model.Unknown()
            self._bind(scope, "~" + _text(each.child_by_field_name("name")), named)
        return replace(context, scope=scope)

    # Functions, classes and object literals

    def _make(self, node, context, name="<anonymous>") -> tuple[model.Expr, list]:
        """The value of a function, class or object literal, made once, and what is left to walk inside it."""
        if node.id not in self.made:
            if node.type == "object":
                self.made[node.id] = self._object(node, context, name)
            elif node.type in _CLASSES or node.type == "interface_declaration":
                self.made[node.id] = self._class(node, context, name)
            else:
                own = node.child_by_field_name("name")
                name = _text(own) if own is not None else name
                arrow = node.type == "arrow_function"
                function, pending, body = self._function(
                    node, context, name, "function", context.this if arrow else None, context.cls if arrow else None
                )
                if own is not None and node.type in _FUNCTIONS:  # a named expression knows itself
                    self._bind(body.scope, name, model.FunctionRef(function))
                self.made[node.id] = model.FunctionRef(function), pending
        return self.made[node.id]

    def _visit(self, node, context):
        self._push_pending(self._make(node, context)[1])

    _on_arrow_function = _on_function_expression = _on_generator_function = _on_object = _on_class = _visit

    def _function(self, node, context, name, kind, this, cls) -> tuple[model.Function, list, _Context]:
        definition = self._define(kind, context, name, node)
        if (given := self.literals.pop(node.id, None)) is not None:
            given.append(definition)
        function = model.Function(definition)
        self.program.functions.append(function)
        outer = self._type_parameters(node, context).scope
        scope = model.Scope(self.module, outer)
        body = replace(
            context,
            scope=scope,
            hoisted=scope,
            caller=definition,
            prefix=definition.name + ".",
            this=this,
            cls=cls,
            function=function,
            guard=None,
            around=(context.guard, *context.around),
            strict=context.strict or _strict(node.child_by_field_name("body")),
        )
        asynchronous = function.asynchronous = _has(node, "async")
        function.generator = _has(node, "*") or node.type.startswith("generator")
        return_type = node.child_by_field_name("return_type")
        if return_type is not None:
            function.declared = self._type(return_type, replace(body, scope=outer)), outer
        elif asynchronous:
            self.asynchronous.add(function)
        parameters = node.child_by_field_name("parameters")
        single = node.child_by_field_name("parameter")
        if single is not None:
            self._bind(scope, _text(single), model.Unknown())
        self._parameters(parameters, body, cls if name == "constructor" else None)
        content = node.child_by_field_name("body")
        function.abstract = content is None
        if content is not None:
            does = _recovery(node)
            function.recovers = does if isinstance(does, str) else None
            function.handles = _handler(content)
        pending = [(each, body) for each in _named(parameters)]
        if content is not None and content.type != "statement_block":
            self._returns(function, self._expr(content, body), scope)
            pending.append((content, body))
        elif content is not None:
            pending += [(each, body) for each in content.named_children]
        return function, pending, body

    def _returns(self, function, expr, scope):
        if function in self.asynchronous:
            expr = model.PromiseOf(model.Awaited(expr))
        function.returns.append((expr, scope))

    def _parameters(self, parameters, body, constructing):
        for parameter in _named(parameters):
            pattern = parameter.child_by_field_name("pattern") or parameter
            annotation = parameter.child_by_field_name("type")
            declared = self._type(annotation, body) if annotation is not None else None
            rest = pattern.type == "rest_pattern"
            if rest:
                pattern = _named(pattern)[0]
            elif pattern.type == "assignment_pattern":
                pattern = pattern.child_by_field_name("left")
            if pattern.type == "this":
                continue
            expr = declared if declared is not None else model.Unknown()
            if rest and declared is None:
                expr = model.CollectionOf(model.Unknown(), model.Unknown())
            self._pattern(pattern, body.scope, expr, declared is not None)
            if constructing and _has(parameter, "accessibility_modifier", "readonly", "override_modifier"):
                binding = model.Binding(expr, body.scope, declared is not None)
                constructing.fields.setdefault(_text(pattern), []).append(binding)

    def _pattern(self, node, scope, expr, declared=False, at=None, assigning=None, given=()):
        """Bind what is on the left of a declaration or parameter; with `assigning`, the context of an assignment,
        whose members are written."""
        stack = [(node, expr, declared, 0)]
        while stack:
            node, expr, declared, depth = stack.pop()
            if depth > _EXPRESSION:
                expr, declared = model.Unknown(), False
            parts = []
            match node.type:
                case "identifier" | "shorthand_property_identifier_pattern":
                    if assigning:
                        binding = model.Binding(expr, at or scope, declared, given=given)
                        self.later.append((scope, _text(node), binding, False))
                    else:
                        self._bind(scope, _text(node), expr, declared, at, given)
                case "member_expression" | "subscript_expression" if assigning:
                    self._write(node, model.Unknown(), assigning)
                case "object_pattern":
                    for each in _named(node):
                        if each.type == "shorthand_property_identifier_pattern":
                            parts.append((each, model.Attribute(expr, _text(each))))
                        elif each.type == "pair_pattern":
                            key = _key(each.child_by_field_name("key"))
                            value = model.Attribute(expr, key) if key is not None else model.Unknown()
                            parts.append((each.child_by_field_name("value"), value))
                        elif each.type == "object_assignment_pattern":
                            left = each.child_by_field_name("left")
                            default = model.Unknown()  # it applies when the member is missing
                            parts.append((left, _either([model.Attribute(expr, _text(left)), default])))
                        elif each.type == "rest_pattern":
                            parts.append((_named(each)[0], model.Unknown()))
                case "array_pattern":
                    index = 0
                    for each in node.children:
                        if each.type == ",":
                            index += 1
                        elif each.is_named and each.type != "comment":
                            parts.append((each, model.Item(expr, index)))
                case "rest_pattern":
                    parts.append((_named(node)[0], model.Unknown()))
                case "assignment_pattern":
                    parts.append((node.child_by_field_name("left"), model.Unknown()))
            stack += [(part, value, declared, depth + 1) for part, value in reversed(parts)]

    def _class(self, node, context, name) -> tuple[model.Expr, list]:
        """A class or an interface. Declarations of one name in one scope add to the same one."""
        own = node.child_by_field_name("name")
        name = _text(own) if own is not None else name
        interface = node.type == "interface_declaration"
        cls = self.merged.get((context.scope, name)) if node.type != "class" else None
        if not isinstance(cls, model.Class):
            definition = self._define("class", context, name, node)
            cls = model.Class(definition, context.scope, interface=interface, builtins=_OBJECT)
            cls.constructor, cls.class_member = "constructor", "constructor"
            self.program.classes.append(cls)
            if own is not None and node.type != "class":
                self.merged[context.scope, name] = cls
                for each in ("~" + name,) if interface else (name, "~" + name):
                    self._bind(context.scope, each, model.ClassRef(cls))
        elif not interface:
            cls.interface = False
            self._bind(context.scope, name, model.ClassRef(cls))
        outer = self._type_parameters(node, context)
        cls.scope = outer.scope
        if not cls.interface and cls.statics is None:
            cls.statics = model.Class(cls.definition, outer.scope, builtins=_OBJECT, static=True)
            cls.statics.bases, cls.statics.given = cls.bases, cls.given
            self.program.classes.append(cls.statics)
        decorators = [each for each in node.children if each.type == "decorator"]
        if node.parent.type == "export_statement":
            decorators += [each for each in node.parent.children if each.type == "decorator"]
        for side in (cls, cls.statics) if cls.statics else ():
            side.decorators += [(self._decorator(each, context), context.scope) for each in decorators]
        if node.type == "class" and own is not None:  # a class expression's name is its own
            outer = replace(outer, scope=model.Scope(self.module, outer.scope))
            self._bind(outer.scope, name, model.ClassRef(cls))
            self._bind(outer.scope, "~" + name, model.ClassRef(cls))
        pending = [(each, context) for each in _named(node) if each.type == "decorator"]
        for child in _named(node):
            if child.type == "extends_type_clause":  # of an interface
                cls.bases += [self._type_name(each) for each in _named(child)]
            elif child.type == "class_heritage":
                for clause in _named(child):
                    if clause.type == "implements_clause":
                        cls.implements += [self._type_name(each) for each in _named(clause)]
                        continue
                    value = clause.child_by_field_name("value") if clause.type == "extends_clause" else clause
                    cls.bases.append(self._expr(value, outer))
                    cls.given += self._given(value, outer)
                    pending.append((value, outer))
        inside = replace(outer, prefix=cls.definition.name + ".", this=model.InstanceRef(cls), cls=cls, strict=True)
        inside = replace(inside, guard=None)  # a field or static block runs when the class or an instance is made
        pending += self._members(node.child_by_field_name("body"), inside, cls)
        return model.ClassRef(cls), pending

    def _members(self, body, inside, cls) -> list:
        """Fill `cls` from the body of a class, interface or object type."""
        members = _named(body)
        implemented = {
            (_key(m.child_by_field_name("name")), _has(m, "static")) for m in members if m.type == "method_definition"
        }
        pending, decorators = [], []
        for member in members:
            if member.type == "decorator":
                decorators.append(member)
                continue
            static = _has(member, "static")
            side = cls.statics if static and cls.statics else cls
            context = replace(inside, this=model.ClassRef(cls, True), cls=side) if static else inside
            named = member.child_by_field_name("name") or member.child_by_field_name("property")
            key = _key(named)
            if named is not None and named.type == "computed_property_name":
                pending.append((named, replace(inside, cls=None, this=None)))
            own = [*decorators, *(each for each in member.named_children if each.type == "decorator")]
            decorators = []
            pending += [(each, replace(inside, cls=None, this=None)) for each in own]
            match member.type:
                case "method_definition" | "method_signature" | "abstract_method_signature":
                    signature = member.type != "method_definition"
                    if signature and (key == "constructor" or (key, static) in implemented):
                        continue  # an overload's signature is not what runs
                    if _replaces(named):
                        self._replaced(side)
                    function, inner, _ = self._function(
                        member, context, key or "<anonymous>", "method", context.this, context.cls
                    )
                    pending += inner
                    function.decorators = [(self._decorator(each, inside), inside.scope) for each in own]
                    function.accessor = _has(member, "get")
                    if key is not None and not _has(member, "set"):
                        side.methods.setdefault(key, []).append(function)
                case "public_field_definition" | "field_definition" | "property_signature":
                    value = member.child_by_field_name("value")
                    annotation = member.child_by_field_name("type")
                    pending.append((value, context))
                    if _replaces(named):
                        self._replaced(side)
                    if key is None:
                        continue
                    if value is not None and value.type in _FUNCTIONS:
                        self._method(value, context, key, context.this, side).own = True
                        continue
                    given = side.fields.setdefault(key, [])
                    if annotation is not None:
                        given.append(model.Binding(self._type(annotation, context), context.scope, True))
                    if value is not None:
                        expr = self._expr(value, context, name=key)
                        given.append(model.Binding(expr, context.scope, given=self._given(value, context)))
                    elif annotation is None:
                        given.append(model.Binding(model.Nothing(), context.scope))
                case _:
                    pending.append((member, context))
        return pending

    def _replaced(self, cls):
        """A computed name may be any name already given, here or by a base."""
        cls.computed = True
        for key in [*cls.methods, *cls.fields]:
            cls.fields.setdefault(key, []).append(model.Binding(model.Unknown(), cls.scope))

    def _method(self, value, context, key, this, cls) -> model.Function:
        """A function written as the value of a field or property: a method, made before the walk reaches it."""
        this = context.this if value.type == "arrow_function" else this
        function, pending, _ = self._function(value, context, key, "method", this, context.cls)
        self.made[value.id] = model.FunctionRef(function), pending
        cls.methods.setdefault(key, []).append(function)
        return function

    def _decorator(self, node, context) -> model.Expr:
        value = _named(node)[0] if _named(node) else None
        if value is not None and value.type == "call_expression":
            value = value.child_by_field_name("function")
        return self._expr(value, context)

    def _object(self, node, context, name) -> tuple[model.Expr, list]:
        """An object literal is a class of its own, used through its one instance."""
        line = node.start_point[0] + 1
        definition = model.Definition(0, self.program.language, "class", "<anonymous>", self.path, line, _end(node))
        cls = model.Class(definition, context.scope, builtins=_OBJECT)
        this = model.InstanceRef(cls, open=False)
        prefix = context.prefix if name == "<anonymous>" else f"{context.prefix}{name}."
        outside = replace(context, prefix=prefix)
        own = model.LiteralThis(cls)
        inside = replace(outside, this=own, cls=None)
        pending = []
        for member in _named(node):
            named = member.child_by_field_name("name") or member.child_by_field_name("key")
            if named is not None and named.type == "computed_property_name":
                pending.append((named, context))
            if _replaces(named):
                self._replaced(cls)
            match member.type:
                case "method_definition":
                    key = _key(named)
                    function, inner, _ = self._function(member, inside, key or "<anonymous>", "method", own, None)
                    pending += inner
                    function.accessor = _has(member, "get")
                    if key is not None and not _has(member, "set"):
                        cls.methods.setdefault(key, []).append(function)
                case "pair":
                    key = _key(member.child_by_field_name("key"))
                    value = member.child_by_field_name("value")
                    pending.append((value, outside))
                    if key is None:
                        continue
                    if value.type in _FUNCTIONS:
                        self._method(value, outside, key, own, cls)
                    else:
                        expr = self._expr(value, outside, name=key)
                        given = self._given(value, outside)
                        cls.fields.setdefault(key, []).append(model.Binding(expr, context.scope, given=given))
                case "shorthand_property_identifier":
                    key = _text(member)
                    cls.fields.setdefault(key, []).append(model.Binding(model.Name(key), context.scope))
                case "spread_element":  # may replace whatever came before it
                    self._replaced(cls)
                    cls.spreads += [self._expr(each, context) for each in _named(member)]
                    pending.append((member, context))
        if cls.methods or any(b.expr.may_call for bindings in cls.fields.values() for b in bindings):
            self.program.classes.append(cls)
        return this, pending

    # Declarations

    def _on_function_declaration(self, node, context):
        name = _text(node.child_by_field_name("name"))
        expr, pending = self._make(node, context)
        self._bind(context.scope, name, model.Unknown() if context.ambient else expr)
        if not context.strict and context.scope is not context.hoisted:  # also the function's around the block
            self._bind(context.hoisted, name, expr, at=context.scope)
        self._push_pending(pending)

    _on_generator_function_declaration = _on_function_declaration

    def _on_function_signature(self, node, context):
        """`declare function`, or the signature of an overload: what runs is not here."""
        name = _text(node.child_by_field_name("name"))
        self.later.append((context.scope, name, model.Binding(model.Unknown(), context.scope), True))

    _on_class_declaration = _on_abstract_class_declaration = _on_interface_declaration = _visit

    def _on_type_alias_declaration(self, node, context):
        name = _text(node.child_by_field_name("name"))
        value = node.child_by_field_name("value")
        outer = self._type_parameters(node, context)
        if value.type == "object_type":
            definition = self._define("class", context, name, node)
            cls = model.Class(definition, outer.scope, interface=True, builtins=_OBJECT)
            self.program.classes.append(cls)
            inside = replace(outer, prefix=definition.name + ".", this=model.InstanceRef(cls), cls=cls)
            self._push_pending(self._members(value, inside, cls))
            named = model.ClassRef(cls)
        elif value.type == "union_type":
            named = _either([self._type_name(each) for each in _named(value)] or [model.Unknown()])
        else:
            named = self._type_name(value)
        self._bind(context.scope, "~" + name, named, at=outer.scope)

    def _on_enum_declaration(self, node, context):
        name = _text(node.child_by_field_name("name"))
        self._bind(context.scope, name, model.Literal())
        self._bind(context.scope, "~" + name, model.Unknown())
        self._push(node.named_children, context)

    def _on_internal_module(self, node, context):
        """A namespace is a module of its own inside the file."""
        named = node.child_by_field_name("name")
        body = node.child_by_field_name("body")
        if named is None or named.type == "string":  # `declare module 'x'`: seen by no file's names
            scope = model.Scope(self.module, context.scope)
            return self._push(_named(body), replace(context, scope=scope, ambient=True))
        inside = context
        for name in _text(named).split("."):
            scope = inside.scope
            if not isinstance(self.merged.get((scope, name)), tuple):
                key = f"\0{len(self.program.cache['namespaces'])}"
                module = model.Module(f"{self.path}{key}", sys.modules[__name__])
                module.exports = model.Scope(module)
                module.partial = self.module.partial
                self.program.cache["namespaces"][key] = module
                self.merged[scope, name] = module, model.Scope(self.module, scope)
                for each in (name, "~" + name):
                    self._bind(scope, each, model.Import(key))
                    if inside is not context:  # `A.B`: B is A's
                        self._export(inside, each, model.Name(each), at=scope)
            module, block = self.merged[scope, name]
            inside = replace(
                inside, scope=block, hoisted=block, exports=module, prefix=f"{inside.prefix}{name}.", this=None
            )
        self._push(_named(body), inside)

    _on_module = _on_internal_module

    def _on_ambient_declaration(self, node, context):
        if not _has(node, "global"):
            return self._push(node.named_children, replace(context, ambient=True))
        shared = self.program.cache["globals"]
        context = replace(context, scope=shared, hoisted=shared, ambient=True)
        members = [each for block in _named(node) for each in _named(block)]
        for each in members:
            if each.type == "interface_declaration":  # it adds members to a type that is mostly outside
                self._make(each, context)[0].cls.bases.append(model.Literal())
        self._push(members, context)

    def _declaration(self, node, context):
        """`const`, `let` and `var`."""
        scope = context.hoisted if node.type == "variable_declaration" else context.scope
        for each in _named(node):
            if each.type != "variable_declarator":
                continue
            target = each.child_by_field_name("name")
            value = each.child_by_field_name("value")
            annotation = each.child_by_field_name("type")
            name = _text(target) if target.type == "identifier" else "<anonymous>"
            # a function, class or object written out says more than the annotated type does
            written = value is not None and (value.type == "object" or value.type in _FUNCTIONS | _CLASSES)
            if annotation is not None and not written:
                self._pattern(target, scope, self._type(annotation, context), True, context.scope)
            if value is not None:
                expr = self._expr(value, context, name=name)
                self._pattern(target, scope, expr, at=context.scope, given=self._given(value, context))
            elif annotation is None:
                self._pattern(target, scope, model.Nothing(), at=context.scope)
        self._push(_named(node), context)

    _on_lexical_declaration = _on_variable_declaration = _declaration

    # Statements

    def _block(self, node, context):
        self._push(node.named_children, replace(context, scope=model.Scope(self.module, context.scope)))

    _on_statement_block = _on_switch_body = _on_for_statement = _block

    def _on_class_static_block(self, node, context):
        scope = model.Scope(self.module, context.scope)
        inside = replace(context, scope=scope, hoisted=scope)
        if context.cls:
            inside = replace(inside, this=model.ClassRef(context.cls, True), cls=context.cls.statics or context.cls)
        self._push(_named(node.child_by_field_name("body")), inside)

    def _on_try_statement(self, node, context):
        guard, clause = None, node.child_by_field_name("handler")
        if clause is not None:
            does = _handler(clause.child_by_field_name("body"))
            if does != "raises":
                guard = "caught" if does == "takes" else "unclear", clause.start_point[0] + 1
        body = node.child_by_field_name("body")
        guarded = replace(context, guard=guard) if guard else context  # not the `catch` or `finally`
        self._push_pending([(child, guarded if child == body else context) for child in node.named_children])

    def _on_catch_clause(self, node, context):
        scope = model.Scope(self.module, context.scope)
        parameter = node.child_by_field_name("parameter")
        if parameter is not None:
            self._pattern(parameter, scope, model.Unknown())
        self._push([node.child_by_field_name("body")], replace(context, scope=scope))

    def _on_for_in_statement(self, node, context):
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        value = model.Each(self._expr(right, context)) if _has(node, "of") else model.Literal()
        inner = replace(context, scope=model.Scope(self.module, context.scope))
        if _has(node, "const", "let"):
            self._pattern(left, inner.scope, value, at=context.scope)
        elif _has(node, "var"):
            self._pattern(left, context.hoisted, value, at=context.scope)
        elif left.type in ("member_expression", "subscript_expression"):
            self._write(left, model.Unknown(), context)
        else:
            self._pattern(left, context.scope, value, assigning=context)
        self._push([right], context)
        self._push([left, node.child_by_field_name("body")], inner)

    def _on_return_statement(self, node, context):
        if context.function:
            values = _named(node)
            expr = self._expr(values[0], context) if values else model.Nothing()
            self._returns(context.function, expr, context.scope)
        self._push(node.named_children, context)

    def _write(self, target, expr, context, given=()):
        """`x.name = value` or `x['name'] = value`: a field of whatever `x` is."""
        if target.type == "member_expression":
            name = _text(target.child_by_field_name("property"))
        elif (name := _string(target.child_by_field_name("index"))) is None:
            return
        owner = _bare(target.child_by_field_name("object"))
        binding = model.Binding(expr, context.scope, given=given)
        this = context.this
        if owner.type == "member_expression" and _text(owner.child_by_field_name("property")) == "prototype":
            of = model.New(self._expr(_bare(owner.child_by_field_name("object")), context))
            self.program.writes.append((of, name, binding))
        elif owner.type != "this":
            self.program.writes.append((self._expr(owner, context), name, binding))
        elif isinstance(this, model.ClassRef):
            (this.cls.statics or this.cls).fields.setdefault(name, []).append(binding)
        elif isinstance(this, model.InstanceRef | model.LiteralThis):
            this.cls.fields.setdefault(name, []).append(binding)
        elif this is None and context.function is None:  # `this` at the top of a script is the global object
            self.program.writes.append((model.Name("globalThis"), name, binding))

    def _on_assignment_expression(self, node, context):
        left = _bare(node.child_by_field_name("left"))
        right = node.child_by_field_name("right")
        text = _text(left)
        if left.type in ("member_expression", "subscript_expression"):
            named = left.child_by_field_name("property") or left.child_by_field_name("index")
            name = _string(named) or _text(named)
            expr = self._expr(right, context, name=name)
            if text == "module.exports":
                if self.module.value:
                    expr = model.Either((self.module.value[0], expr))
                self.module.value = expr, context.scope
                self.module.given += self._given(right, context)
                self._commonjs()
            elif text.startswith(("exports.", "module.exports.", "exports[", "module.exports[")):
                if named.type in ("property_identifier", "string"):
                    self._export(context, name, expr, given=self._given(right, context))
                self._commonjs()
            else:
                self._write(left, expr, context, self._given(right, context))
        else:
            expr = self._expr(right, context, name=text)
            self._pattern(left, context.scope, expr, assigning=context, given=self._given(right, context))
        self._push(node.named_children, context)

    def _commonjs(self):
        """`module` and `exports` are this file's own, not globals."""
        self.modular = True
        for name in ("module", "exports"):
            if name not in self.module.top.names:
                self._bind(self.module.top, name, model.Unknown())

    def _on_augmented_assignment_expression(self, node, context):
        left = node.child_by_field_name("left")
        either = _text(node.child_by_field_name("operator")) in ("||=", "&&=", "??=")
        expr = self._expr(node.child_by_field_name("right"), context) if either else model.Literal()
        if left.type in ("member_expression", "subscript_expression"):
            self._write(left, expr, context)
        elif left.type == "identifier":
            self._pattern(left, context.scope, expr, assigning=context)
        self._push(node.named_children, context)

    def _on_call_expression(self, node, context):
        function = node.child_by_field_name("function")
        if function.type == "identifier" and _text(function) == "require":
            self.modular = True
        if function.type == "super":
            cls = context.cls
            base = cls.bases[0] if cls and cls.bases else model.Unknown()
            self._call(
                cls.scope if cls else context.scope,
                base,
                "super",
                function,
                context,
                _errors(node, context.guard, context.around, self.pipes),
            )
        else:
            self._called(
                function,
                self._expr(function, context),
                context,
                _errors(node, context.guard, context.around, self.pipes),
                *_callbacks(node),
            )
        self._push(node.named_children, context)

    def _on_new_expression(self, node, context):
        constructor = node.child_by_field_name("constructor")
        self._called(
            constructor,
            self._expr(constructor, context),
            context,
            _errors(node, context.guard, context.around, self.pipes),
            *_callbacks(node),
        )
        self._push(node.named_children, context)

    def _called(self, node, callee, context, errors, literals=(), settled=False):
        while node.type in _TRANSPARENT and _named(node):
            node = _named(node)[-1]
        if node.type == "member_expression":
            node = node.child_by_field_name("property")
        named = node.type in ("identifier", "property_identifier", "private_property_identifier", "import")
        if node.type == "import":
            callee = model.Name("import")
        self._call(context.scope, callee, _text(node) if named else None, node, context, errors, literals, settled)

    # Imports and exports

    def _on_import_statement(self, node, context):
        self.modular = True
        source = _string(node.child_by_field_name("source"))

        def bind(local, expr, typed):
            self._bind(context.scope, local, expr)
            self._bind(context.scope, "~" + local, typed)

        for clause in _named(node):
            if clause.type == "import_require_clause":
                required = model.Import(_string(clause.child_by_field_name("source")) or "")
                bind(_text(_named(clause)[0]), required, required)
            elif clause.type == "import_clause" and source is not None:
                for each in _named(clause):
                    if each.type == "identifier":
                        bind(_text(each), model.Import(source, "default"), model.Import(source, "~default"))
                    elif each.type == "namespace_import":
                        bind(_text(_named(each)[0]), model.Import(source), model.Import(source))
                    elif each.type == "named_imports":
                        for specifier in _named(each):
                            name = _key(specifier.child_by_field_name("name"))
                            if name is None:  # damaged source
                                continue
                            local = _text(specifier.child_by_field_name("alias")) or name
                            bind(local, model.Import(source, name), model.Import(source, "~" + name))

    def _on_import_alias(self, node, context):
        parts = _named(node)
        if len(parts) == 2:
            self._bind(context.scope, _text(parts[0]), self._expr(parts[1], context))
            self._bind(context.scope, "~" + _text(parts[0]), self._type_name(parts[1]))

    def _on_export_statement(self, node, context):
        self.modular = self.modular or context.exports is self.module
        source = _string(node.child_by_field_name("source"))
        declaration = node.child_by_field_name("declaration")
        value = node.child_by_field_name("value")
        clause = next((each for each in _named(node) if each.type == "export_clause"), None)
        namespace = next((each for each in _named(node) if each.type == "namespace_export"), None)
        if namespace is not None:
            name = _key(_named(namespace)[0]) or ""
            for each in (name, "~" + name):
                self._export(context, each, model.Import(source))
        elif clause is not None:
            for specifier in _named(clause):
                name = _key(specifier.child_by_field_name("name"))
                if name is None:  # damaged source
                    continue
                alias = _key(specifier.child_by_field_name("alias")) or name
                for prefix in ("", "~"):
                    expr = model.Import(source, prefix + name) if source is not None else model.Name(prefix + name)
                    self._export(context, prefix + alias, expr)
        elif source is not None:
            context.exports.stars.append(source)
        elif declaration is not None:
            self._export_declaration(declaration, context, _has(node, "default"))
        elif value is not None:
            expr = self._expr(value, context, name="default")
            self._export(context, "default", expr, given=self._given(value, context))
            if value.type == "identifier":
                self._export(context, "~default", model.Name("~" + _text(value)))
            elif isinstance(expr, model.ClassRef):
                self._export(context, "~default", expr)
        elif _has(node, "=") and _named(node):  # `export = x`
            self.module.value = self._expr(_named(node)[-1], context), context.scope
            self.module.given += self._given(_named(node)[-1], context)
        self._push([each for each in _named(node) if each.type != "export_clause"], context)

    def _export_declaration(self, node, context, default):
        while node.type == "ambient_declaration" and _named(node):
            node = _named(node)[0]
        if node.type in ("lexical_declaration", "variable_declaration"):
            for each in _named(node):
                declared = model.Scope(self.module)
                self._pattern(each.child_by_field_name("name") or each, declared, model.Unknown())
                for name in declared.names:
                    self._export(context, name, model.Name(name))
            return
        named = node.child_by_field_name("name")
        if named is None:
            return
        name = _text(named).split(".")[0]
        kind = node.type
        if kind not in ("interface_declaration", "type_alias_declaration"):
            self._export(context, "default" if default else name, model.Name(name))
        if kind not in _DECLARED_FUNCTIONS | {"function_signature"}:
            self._export(context, "~default" if default else "~" + name, model.Name("~" + name))
