"""Go: fill the model from a syntax tree, and find what an import names.

A package is one module for all its files; each file adds a scope for its imports between that module's names and the
file's own code. A local declaration opens a new scope, so a name shadows only what comes after it.
"""

import posixpath
import re
import sys
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property

import tree_sitter_go
from tree_sitter import Language, Query, QueryCursor

from callgraphlib import model
from callgraphlib.walker import Walker, text
from callgraphlib.walker import end as _end
from callgraphlib.walker import named as _named

SUFFIXES = {".go": ("go", tree_sitter_go.language())}
FAMILY = "go"
TYPES_ENFORCED = True

# shortcut: an expression nested deeper than this is unknown, which keeps every walk of it shallow
_EXPRESSION = 32
_FUNCTIONS = frozenset(
    [
        "append",
        "cap",
        "clear",
        "close",
        "complex",
        "copy",
        "delete",
        "imag",
        "len",
        "make",
        "max",
        "min",
        "new",
        "panic",
        "print",
        "println",
        "real",
        "recover",
    ]
)
_TYPES = frozenset(
    [
        "any",
        "bool",
        "byte",
        "comparable",
        "complex64",
        "complex128",
        "float32",
        "float64",
        "int",
        "int8",
        "int16",
        "int32",
        "int64",
        "rune",
        "string",
        "uint",
        "uint8",
        "uint16",
        "uint32",
        "uint64",
        "uintptr",
    ]
)
# the names _kept finds; a query, because walking a function for them takes several times as long
_KEPT = Query(
    Language(tree_sitter_go.language()),
    """
    (selector_expression operand: (identifier) @name field: (field_identifier) @field (#any-of? @field "Error" "Err"))
    (return_statement (expression_list (identifier) @name))
    (literal_element (identifier) @name)
    (assignment_statement
        left: (expression_list
            [(selector_expression) (index_expression) (unary_expression) (parenthesized_expression)])
        right: (expression_list (identifier) @name))
    (function_declaration result: (parameter_list (parameter_declaration name: (identifier) @name)))
    (method_declaration result: (parameter_list (parameter_declaration name: (identifier) @name)))
    (func_literal result: (parameter_list (parameter_declaration name: (identifier) @name)))
    """,
)
_SAME_TYPE = {"byte": "uint8", "rune": "int32"}
_NEW = b"nEw"  # stands for `new` where the grammar cannot parse what it is given
# what a conversion may be written as, besides a name
_TYPE_NODES = frozenset(["array_type", "channel_type", "function_type", "map_type", "slice_type"])
_BLOCKS = [
    "block",
    "if_statement",
    "for_statement",
    "expression_switch_statement",
    "select_statement",
    "expression_case",
    "default_case",
    "communication_case",
]


def lose(program, path: str):
    """A file that was left out may be of any package of its directory."""
    _cache(program).lost.add(posixpath.dirname(path))


def rewrite(content: bytes) -> bytes:
    """The grammar takes what `new` is given to be a type. Under another name of the same length, an expression
    parses too; `_text` gives the name back."""
    return re.sub(rb"\bnew\(", _NEW + b"(", content)


def is_global(name: str) -> bool:
    return name in _FUNCTIONS or name in ("error", "true", "false", "iota")


def _predeclared() -> model.Scope:
    """Above every package: the predeclared types, so that converting to one is known to be no call."""
    universe = model.Module("", sys.modules[__name__]).top
    for name in _TYPES:
        universe.bind(name, model.ClassRef(_class(model.Definition(0, FAMILY, "class", name, "", 0, 0), universe)))
    return universe


def _class(definition, scope) -> model.Class:
    return model.Class(definition, scope, embeds=[], converts=True)


_UNIVERSE = _predeclared()


@dataclass
class _Cache:
    """What `finish` and `find_module` need once every file is read."""

    files: list  # (directory, package name, module, file scope, imports, declarations, methods), one per file
    constants: set  # (scope, name) that is a function, a type or an import, not a variable
    packages: dict  # directory -> {package name: module}
    defined: list  # (class, what `type X Y` names as Y)
    held: list = field(default_factory=list)  # (id of a function literal, id of the definition it is written in)
    unnamed: set = field(default_factory=set)  # the classes that are another name for a type written out
    type_parameters: set = field(default_factory=set)  # (scope, name)
    identities: dict = field(default_factory=dict)  # (expr, scope) -> _identity
    signatures: dict = field(default_factory=dict)  # function -> _resolved
    lost: set = field(default_factory=set)  # directories with a file that was left out
    modules: dict | None = None  # module path -> directories, from every go.mod
    replaces: dict | None = None  # import path -> {directory it applies under: target directory or None}
    longest: int = 0  # of the module paths `modules` and `replaces` know


def _cache(program) -> _Cache:
    if FAMILY not in program.cache:
        program.cache[FAMILY] = _Cache([], set(), {}, [])
    return program.cache[FAMILY]


# Imports


def _read_modules(program, cache):
    cache.modules, cache.replaces = {}, {}
    for path, content in sorted(program.files.items()):
        kind = posixpath.basename(path)
        if kind not in ("go.mod", "go.work"):
            continue
        directory = posixpath.dirname(path)
        text = re.sub(r"//[^\n]*", "", content.decode("utf-8", "replace"))
        if kind == "go.mod" and (named := re.search(r'^[^\S\n]*module\s+"?([^\s"]+)', text, re.M)):
            cache.modules.setdefault(named[1], []).append(directory)
        for old, new in re.findall(
            r"^[ \t]*(?:replace[ \t]+)?([^\s()]+)(?:[ \t]+v\S+)?[ \t]*=>[ \t]*(\S+)", text, re.M
        ):
            target = None
            if new.startswith((".", "/")):
                target = posixpath.normpath(posixpath.join(directory, new))
                target = None if target.startswith(("..", "/")) else target.removeprefix(".")
            cache.replaces.setdefault(old, {}).setdefault(directory, target)
    cache.longest = max(map(len, [*cache.modules, *cache.replaces]), default=0)


def _under(path: str, directory: str) -> bool:
    return not directory or path == directory or path.startswith(directory + "/")


def _prefixes(name: str, longest: int):
    """The leading elements of an import path, the most first, one string at a time, none much over `longest`."""
    prefix = name[: longest + 1]  # cut inside an element, it is longer than any module path and so matches none
    while prefix:
        yield prefix
        prefix = prefix.rpartition("/")[0]


def _directory(program, name: str, importer: str):
    """The directory an import path names: None when outside the repository, else possibly model.Mark.MISSING."""
    cache = _cache(program)
    if cache.modules is None:
        _read_modules(program, cache)
    # the replace of the nearest go.mod or go.work above the importer, for the longest module path
    for old in _prefixes(name, cache.longest):
        if table := cache.replaces.get(old):
            at = importer
            while at and at not in table:
                at = posixpath.dirname(at)
            if at in table:
                target = table[at]
                return None if target is None else posixpath.join(target, name[len(old) + 1 :]).rstrip("/")
    for prefix in _prefixes(name, cache.longest):
        if prefix not in cache.modules:
            continue
        directories = cache.modules[prefix]
        own = [each for each in directories if _under(importer, each)]
        if own:
            directories = [max(own, key=len)]
        rest = name[len(prefix) + 1 :]
        return posixpath.join(directories[0], rest).rstrip("/") if len(directories) == 1 else model.Mark.MISSING
    return None


def package(name: str) -> str:
    return name  # an import path names its package


def find_module(program, name: str, module):
    directory = _directory(program, name, module.path.partition("\0")[0])
    if directory is None or directory is model.Mark.MISSING:
        return directory
    packages = _cache(program).packages.get(directory, {})
    found = [each for package, each in packages.items() if package != "main" and not package.endswith("_test")]
    return found[0] if len(found) == 1 else model.Mark.MISSING


def _guesses(path: str) -> list[str]:
    """The names an outside package at `path` probably has: the source does not say."""
    parts = path.split("/")
    if len(parts) > 1 and re.fullmatch(r"v\d+", parts[-1]):
        parts.pop()
    base = re.sub(r"\.v\d+$", "", parts[-1])
    trimmed = base.removeprefix("go-").removesuffix("-go").removesuffix(".go")
    return list(dict.fromkeys([base, trimmed, trimmed.rpartition("-")[2], trimmed.replace("-", "")]))


def finish(program):
    """Join each package's files: its names, its methods, what the imports are called, and its defined types."""
    cache = _cache(program)
    for directory, package, module, _, _, declarations, _ in cache.files:
        cache.packages.setdefault(directory, {})[package] = module
        module.partial = module.partial or directory in cache.lost
        for name, binding in declarations:
            module.top.names.setdefault(name, []).append(binding)
    lost: dict[tuple, model.Class] = {}
    for _, _, module, scope, imports, _, methods in cache.files:
        module.public = frozenset(name for name in module.top.names if name[:1].isupper())
        for receiver, name, function in methods:
            classes = _receivers(module, receiver)
            if not classes and module.partial:  # the type was not read: its methods are still candidates by name
                if (module, receiver) not in lost:
                    definition = model.Definition(0, FAMILY, "class", receiver, "", 0, 0)
                    cls = lost[module, receiver] = _class(definition, module.top)
                    cls.embeds.append(model.Binding(model.Unknown(), module.top))  # and what else it has
                    program.classes.append(cls)
                classes = [lost[module, receiver]]
            for cls in classes:
                cls.methods.setdefault(name, []).append(function)
        _bind_imports(program, cache, module, scope, imports)
    _define(program, cache)


def _receivers(module, name) -> list[model.Class]:
    """The types a method with the receiver `name` belongs to, which may be an alias of them."""
    found, pending = [], [name]
    for each in pending:  # which grows as it goes
        for binding in module.top.names.get(each, []):
            if isinstance(binding.expr, model.ClassRef):
                found.append(binding.expr.cls)
            elif isinstance(binding.expr, model.Name) and binding.expr.name not in pending:
                pending.append(binding.expr.name)
    return found


def _bind_imports(program, cache, module, scope, imports):
    """The names a file's imports go by. Where the source does not say, a name is guessed: a guess never takes a
    name something else is known by, and a name two imports may go by is unknown."""
    known, guessed = {}, {}
    for alias, path in imports:
        if alias == ".":
            module.stars.append(path)
            continue
        target = None if alias else find_module(program, path, module)
        if alias:
            known[alias] = path
        elif isinstance(target, model.Module):
            known[target.path.partition("\0")[2]] = path
        elif "." not in path.partition("/")[0]:  # the standard library's packages are named as their paths end
            known[_guesses(path)[0]] = path
        else:
            for name in _guesses(path):
                guessed.setdefault(name, set()).add(path)
    for name, paths in guessed.items():
        if name not in known and name not in module.top.names:
            known[name] = next(iter(paths)) if len(paths) == 1 else None
    for name, path in known.items():
        if name != "_":
            scope.names[name] = [model.Binding(model.Unknown() if path is None else model.Import(path), scope)]
            cache.constants.add((scope, name))


def _define(program, cache):
    """`type X Y`: X has the fields and the embedded types of Y but not Y's own methods; where Y is an interface,
    its whole method set."""
    of = dict(cache.defined)
    for cls, named in cache.defined:
        seen, underlying = {cls}, cls
        while underlying in of:
            named = of[underlying]
            found = program.class_named(named.expr, named.scope)
            if found is None or found in seen:
                break
            underlying = found
            seen.add(underlying)
        if (
            program.class_named(named.expr, named.scope) is None
        ):  # outside: whether an interface or a struct is not known
            cls.embeds.append(model.Binding(model.Unknown(), cls.scope))
        elif underlying.interface:
            cls.interface = True
            cls.embeds.append(named)
        elif underlying not in of:
            cls.embeds += underlying.embeds
            for name, bindings in underlying.attributes.items():
                cls.attributes.setdefault(name, []).extend(bindings)


# Signatures


def agrees(program, given, declared) -> bool:
    """Whether the method `given` may be what an interface's `declared` asks for: nothing surely differs."""
    return _same(_resolved(program, given), _resolved(program, declared))


def _resolved(program, function):
    """The function's signature with each name read, once: a method is compared with many."""
    known = _cache(program).signatures
    if function not in known:
        known[function] = _read(program, function.signature)
    return known[function]


def _read(program, written):
    """A type as _Walker._written gives it, with what each name is in its place; None where it may be any."""
    if written is None:
        return None
    if written[0] == "name":
        return _identity(program, *written[1:])
    return tuple(
        part
        if isinstance(part, (str, bool))  # the shape, a channel's direction, whether the last parameter is variadic
        else tuple(_read(program, each) for each in part)  # parameters, or results
        if isinstance(part, list)
        else _read(program, part)
        for part in written
    )


def _same(a, b) -> bool:
    """Whether two types, as _read gives them, may be one."""
    if a is None or b is None or a == b:
        return True
    if not (isinstance(a, tuple) and isinstance(b, tuple)) or len(a) != len(b):
        return False
    return all(map(_same, a, b))


def _identity(program, expr, scope, depth=0) -> tuple | None:
    """What the type named `expr` in `scope` is, the same for every way to write it; None where that is not known."""
    if depth > _EXPRESSION:
        return None
    cache = _cache(program)
    key = expr, scope
    if key not in cache.identities:  # once each: aliases may name one another, and more than once
        cache.identities[key] = None  # what a name that leads back to itself is
        cache.identities[key] = _look_up(program, expr, scope, depth)
    return cache.identities[key]


def _look_up(program, expr, scope, depth) -> tuple | None:
    cache = _cache(program)
    if isinstance(expr, model.Name):
        origin = scope.module
        while scope and expr.name not in scope.names:
            scope = scope.parent
        if scope is None:
            return ("predeclared", expr.name) if expr.name == "error" and not origin.partial else None
        if scope is _UNIVERSE:
            if origin.partial or expr.name in ("any", "comparable"):
                return None
            return "predeclared", _SAME_TYPE.get(expr.name, expr.name)
        if (scope, expr.name) in cache.type_parameters:
            return None
        bindings = scope.names[expr.name]
    elif isinstance(expr, model.Attribute) and isinstance(expr.value, model.Name):
        holder = scope
        while holder and expr.value.name not in holder.names:
            holder = holder.parent
        imported = [b.expr for b in holder.names[expr.value.name]] if holder else []
        if len(imported) != 1 or not isinstance(imported[0], model.Import):
            return None
        path = imported[0].module
        target = find_module(program, path, scope.module)
        if target is None:
            # An outside package may give another's type its own name, nearly always the same one (`os.FileInfo`,
            # `openapi_types.UUID`), so outside types are told apart by name alone.
            # shortcut: an outside alias under a new name reads as another type, resolve it when one hides a method
            return "outside", expr.name
        bindings = target.top.names.get(expr.name, []) if isinstance(target, model.Module) else []
    elif isinstance(expr, model.ClassRef):
        if expr.cls in cache.unnamed or not expr.cls.definition.id:
            return None
        return "type", expr.cls.scope.module.path, expr.cls.definition.name
    else:
        return None
    found = {_identity(program, b.expr, b.scope, depth + 1) for b in bindings}
    return found.pop() if len(found) == 1 else None


# Calls


def holds_variable(program, call) -> bool:
    """Whether what is called is a variable. Which function it holds is not followed: it may be assigned anywhere."""
    cache, callee = _cache(program), call.callee
    if isinstance(callee, model.Instantiated):
        if not program.is_definition(callee.value, call.scope):
            return True  # an element of a collection
        callee = callee.value
    if isinstance(callee, model.Name):
        scope = call.scope
        while scope and callee.name not in scope.names:
            scope = scope.parent
        if scope:
            return scope is not _UNIVERSE and (scope, callee.name) not in cache.constants
        stars = [find_module(program, star, call.scope.module) for star in call.scope.module.stars]
        return any(program.is_variable(star, callee.name, cache.constants) for star in stars)
    if not isinstance(callee, model.Attribute):
        return False
    return program.is_variable(program.evaluate(callee.value, call.scope), callee.name, cache.constants)


# Fates: what a function does with the error a call gives it. Only the forms named here are claimed; every other call
# is `unclear`. A fate is (fate, line, handed), and (None, None, ()) is an error returned to the caller.

_PASSED_ON = (None, None, ())
_JUMPS = ("break_statement", "continue_statement", "goto_statement")
_UNREAD = ("expression_statement", "defer_statement", "go_statement")  # the result of a call that is one is dropped
_FUNCTION_NODES = ("function_declaration", "method_declaration", "func_literal")
# what stands between a call and the member of its result that another call is of
_RECEIVER_NODES = (
    "selector_expression",
    "index_expression",
    "slice_expression",
    "parenthesized_expression",
    "type_assertion_expression",
    "unary_expression",
)


def _line(node) -> int:
    return node.start_point[0] + 1


def _called(node):
    """The node that names what `node` calls, which is where the call is recorded; None when it is no call."""
    if node.type == "type_conversion_expression":  # `f[int](x)` of a function reads the same
        kind = node.child_by_field_name("type")
        if kind.type != "generic_type":
            return None
        named = kind.child_by_field_name("type")
        return named.child_by_field_name("name") if named.type == "qualified_type" else named
    if node.type != "call_expression":
        return None
    name = node.child_by_field_name("function")
    while name.type in ("parenthesized_expression", "index_expression"):
        name = name.child_by_field_name("operand") or _named(name)[0]
    return name.child_by_field_name("field") if name.type == "selector_expression" else name


def _callee(call) -> str | None:
    """`f` or `pkg.f` as written; None where it is longer than any looked for, so that a long one is not read for
    each argument of its call."""
    function = call.child_by_field_name("function")
    if function is None or function.end_byte - function.start_byte > len("errors.Join"):
        return None
    return text(function)


def _exits(node) -> bool:
    name = _called(node)
    if name is None or name.type not in ("identifier", "field_identifier"):
        return False
    return _is_exit_name(_text(name))


def _error_call(node):
    """The call whose error `node` is: `f()`, or `f().Error`."""
    while node.type == "parenthesized_expression" and _named(node):
        node = _named(node)[0]
    if node.type == "selector_expression" and _text(node.child_by_field_name("field")) == "Error":
        node = node.child_by_field_name("operand")
    return node if _called(node) is not None else None


def _nodes(node):
    """`node` and all under it, each with whether it is inside a function literal under `node`."""
    pending = [(node, False)]
    while pending:
        node, literal = pending.pop()
        yield node, literal
        literal = literal or node.type == "func_literal"
        pending += [(child, literal) for child in reversed(node.named_children)]


def _is_error_name(name: str) -> bool:
    return name.startswith("err") or name.endswith(("err", "Err", "Error"))


def _kept(function) -> set[str]:
    """The names in `function` that may hold an error inside, or take it elsewhere: read as `.Error` or `.Err`,
    returned, stored in a field, an element or a composite literal, or a named result."""
    return {_text(node) for node in QueryCursor(_KEPT).captures(function).get("name", [])}


def gives_error(functions) -> bool:
    """Whether one of `functions` declares `error` as its last result."""
    declared = [function.declared[0] for function in functions if function.declared]
    last = [each.items[-1:] if isinstance(each, model.TupleOf) else (each,) for each in declared]
    return (model.TypeOf(model.Name("error")),) in last


def _last_result_is_error(function) -> bool:
    result = function.child_by_field_name("result")
    if result is not None and result.type == "parameter_list":
        result = _named(result)[-1].child_by_field_name("type") if _named(result) else None
    return result is not None and _text(result) == "error"


def _fails(statement) -> bool:
    """Whether the last value a `return` gives is not `nil`."""
    values = [value for each in _named(statement) for value in _named(each)]
    return bool(values) and values[-1].type != "nil"


def ending(program, targets) -> set[int]:
    """The ids of the definitions that can end the process: those that hold a call named as an exit, and those that
    hold one of them or run it by one of `targets`."""
    own = [call.scope.module.extractor.FAMILY == FAMILY for call in program.calls]
    callers = defaultdict(list)
    for number, target in targets:
        if own[number - 1]:
            callers[target].append(program.calls[number - 1].caller.id)
    for literal, holder in _cache(program).held:
        callers[literal].append(holder)
    pending = [c.caller.id for c, go in zip(program.calls, own, strict=True) if go and c.name and _is_exit_name(c.name)]
    found = set(pending)
    for each in pending:  # which grows as it goes
        for caller in callers.get(each, []):
            if caller not in found:
                found.add(caller)
                pending.append(caller)
    return found


def _is_exit_name(name: str) -> bool:
    return name.startswith(("Fatal", "Panic")) or name in ("panic", "Exit")


def _is(node, name: str) -> bool:
    return node.type == "identifier" and _text(node) == name


def _is_error_of(node, name: str, result: bool) -> bool:
    """Whether `node` is the error: the name itself, or with `result` its `.Error`."""
    if not result:
        return _is(node, name)
    return (
        node.type == "selector_expression"
        and _text(node.child_by_field_name("field")) == "Error"
        and _is(node.child_by_field_name("operand"), name)
    )


def _declared(statement) -> list[str]:
    """The names a statement declares for what comes after it."""
    if statement is None:
        return []
    if statement.type == "short_var_declaration":
        return [_text(each) for each in _named(statement.child_by_field_name("left"))]
    if statement.type != "var_declaration":
        return []
    specs = (node for node, _ in _nodes(statement) if node.type == "var_spec")
    return [_text(name) for spec in specs for name in spec.children_by_field_name("name")]


def _parameters(function, fields) -> set[str]:
    lists = [function.child_by_field_name(field) for field in fields]
    return {
        _text(name)
        for each in lists
        if each is not None and each.type == "parameter_list"
        for parameter in _named(each)
        for name in parameter.children_by_field_name("name")
    }


class _Sequence:
    """The children of a list; for the statements of one block or case, also in which of them each thing happens.
    That is read only when asked for, and then once, so that a long block costs no more for each of its checks."""

    def __init__(self, node):
        self.statements = _named(node)
        self.at = {each.id: index for index, each in enumerate(self.statements)}

    @cached_property
    def index(self) -> "_Index":
        return _Index(self.statements)


class _Index:
    def __init__(self, statements):
        self.mentions = defaultdict(list)  # name -> the statements that use it
        self.declares: dict[str, int] = {}  # name -> the first statement that declares it
        self.captures: dict[str, int] = {}  # name -> the first that keeps it: in a function literal, or as `&name`
        self.returns, self.bare, self.jumps = [], [], []
        self.leaves = []  # the statements with a `break` or `continue` that may leave the block
        for index, statement in enumerate(statements):
            for node, literal in _nodes(statement):
                if node.type == "identifier":
                    self.mentions[_text(node)].append(index)
                    if literal:
                        self.captures.setdefault(_text(node), index)
                elif node.type == "unary_expression" and _text(node.child_by_field_name("operator")) == "&":
                    self.captures.setdefault(_text(node.child_by_field_name("operand")), index)
                elif node.type == "return_statement" and not literal:
                    self.returns.append(index)
                    if not _named(node):
                        self.bare.append(index)
                elif node.type in _JUMPS and not literal:
                    if node.type != "continue_statement":
                        self.jumps.append(index)
                    stays = statement.type == "for_statement" or (
                        node.type == "break_statement"
                        and statement.type.endswith(("switch_statement", "select_statement"))
                    )
                    if node.type == "goto_statement" or _named(node) or not stays:
                        self.leaves.append(index)
            for name in _declared(statement):
                self.declares.setdefault(name, index)


def _after(indices: list[int], index: int) -> int | None:
    at = bisect_right(indices, index)
    return indices[at] if at < len(indices) else None


def _overwrites(statement, name: str, declared: bool) -> bool:
    """Whether `statement` gives `name` another value without reading the one it has; `declared` when a `:=` of the
    statement's own block gives that name, not a new one."""
    initializer = statement.type == "if_statement"
    if initializer:
        statement = statement.child_by_field_name("initializer")
    if statement is None or statement.type not in ("short_var_declaration", "assignment_statement"):
        return False
    operator = statement.child_by_field_name("operator")
    if operator is None:  # `:=`
        if initializer or not declared:
            return False
    elif _text(operator) != "=":
        return False
    return any(_is(each, name) for each in _named(statement.child_by_field_name("left"))) and not any(
        _is(node, name) for node, _ in _nodes(statement.child_by_field_name("right"))
    )


def _checks(condition, name: str, result: bool) -> bool:
    """Whether `condition` is `<the error> != nil` and nothing else."""
    if condition.type != "binary_expression" or _text(condition.child_by_field_name("operator")) != "!=":
        return False
    left, right = condition.child_by_field_name("left"), condition.child_by_field_name("right")
    if left.type == "nil":
        left, right = right, left
    return right.type == "nil" and _is_error_of(left, name, result)


# Where a value may stand and still be carried by what stands around it.
_CARRIERS = frozenset(
    [
        "composite_literal",
        "keyed_element",
        "literal_element",
        "literal_value",
        "parenthesized_expression",
        "slice_expression",
        "type_assertion_expression",
        "type_conversion_expression",
        "variadic_argument",
    ]
)
# and where it is only looked at
_CONSUMERS = frozenset(
    ["expression_statement", "expression_switch_statement", "for_clause", "for_statement", "if_statement"]
)


def _handled(check, name: str, result: bool, function, sequence):
    """What the body of `if <the error> != nil`, in `function`, does with it; `sequence` reads a list of statements."""
    body = check.child_by_field_name("consequence")
    unclear = ("unclear", _line(check), ())
    for statements in _named(body):  # a block holds one list of them, or none
        for each in _named(statements):
            if each.type == "expression_statement" and _exits(_named(each)[0]):
                return "stops", _line(_called(_named(each)[0])), ()
    nodes = list(_nodes(body))
    if any(node.type == "goto_statement" or _exits(node) for node, _ in nodes):
        return unclear  # it ends the process on some paths only, or goes where it is not followed
    returns = [node for node, literal in nodes if node.type == "return_statement" and not literal]
    failing = _last_result_is_error(function)
    for each in returns:
        if (failing and _fails(each)) or any(_is_error_of(node, name, result) for node, _ in _nodes(each)):
            return _PASSED_ON
    if _parameters(function, ["result"]) and any(not _named(each) for each in returns):
        return unclear
    uses = _Uses(body, nodes, sequence).follow(name)
    if uses is None:
        return unclear
    handed, names = uses
    made = {_text(node) for each in returns for node, _ in _nodes(each) if node.type == "identifier"} & names
    if made:  # a value made from the error
        return _PASSED_ON if all(map(_is_error_name, made)) else unclear
    return "caught", _line(check), tuple(sorted(handed))


def _give(handed: set, call) -> None:
    """Add to `handed` where `call`, if it is one, is recorded."""
    if (called := _called(call)) is not None:
        handed.add((called.start_point[0] + 1, called.start_point[1] + 1))


class _Uses:
    """Where the body of a check takes an error, and every value made from it."""

    def __init__(self, body, nodes, sequence):
        self.body, self.sequence = body, sequence
        self.parents = {}
        self.mentions = defaultdict(list)  # name -> (the identifier, whether inside a function literal)
        self.written = set()  # the names that are assigned to, or are part of what is
        self.declarations = set()  # the identifiers that only declare
        self.spread = set()  # the statements all of whose names are followed already
        for node, literal in nodes:
            for child in node.named_children:
                self.parents[child.id] = node
            if node.type == "identifier":
                self.mentions[_text(node)].append((node, literal))
            elif node.type in ("short_var_declaration", "range_clause", "receive_statement"):
                self.declarations.update(each.id for each in _named(node.child_by_field_name("left")))
            elif node.type == "var_spec":
                self.declarations.update(each.id for each in node.children_by_field_name("name"))
            elif node.type in ("assignment_statement", "inc_statement", "dec_statement"):
                left = node.child_by_field_name("left") or _named(node)[0]
                for each in _named(left) if left.type == "expression_list" else [left]:
                    if each.type != "identifier":  # a field or an element
                        self.written.update(_text(n) for n, _ in _nodes(each) if n.type == "identifier")

    def follow(self, name):
        """(the calls given the error `name` or a value made from it, the names that hold such a value); None where
        one of them may be kept."""
        names, pending, handed = {name}, [name], set()
        while pending:
            each = pending.pop()
            if each in self.written:
                return None
            for node, literal in self.mentions.get(each, []):
                if node.id in self.declarations:
                    continue
                made = None if literal else self._flow(node, handed, name)
                if made is None:
                    return None
                pending += made - names
                names |= made
        return handed, names

    def _flow(self, node, handed, name) -> set[str] | None:
        """The names the value of `node` goes to; None where it is kept, or goes where it is not followed."""
        while node.id != self.body.id:
            parent = self.parents[node.id]
            kind = parent.type
            if kind == "argument_list":
                call = self.parents[parent.id]
                function = _callee(call)
                if function in ("append", "copy"):
                    return None
                _give(handed, call)
                if function == "errors.As":  # what it is pointed at is given the error's value
                    target = self.sequence(parent).statements[-1].child_by_field_name("operand")
                    if target is None or target.type != "identifier" or not self._local(call, _text(target)):
                        return None
                    made = self._flow(call, handed, name)
                    return None if made is None else made | {_text(target)}
                node = call
            elif kind == "selector_expression":
                call = self.parents.get(parent.id)
                if call is not None and call.child_by_field_name("function") == parent:
                    if not _is(node, name):  # a method of a value made from the error may do anything with it
                        _give(handed, call)
                    node = call  # what a method of it gives
                elif _is_error_name(_text(parent.child_by_field_name("field"))):
                    node = parent
                else:
                    return set()  # another field of it
            elif kind == "binary_expression":
                if _text(parent.child_by_field_name("operator")) != "+":
                    return set()
                node = parent
            elif kind == "unary_expression":
                if _text(parent.child_by_field_name("operator")) == "!":
                    return set()
                node = parent
            elif kind == "index_expression":
                if parent.child_by_field_name("index") == node:
                    return set()
                node = parent
            elif kind in _CARRIERS or kind == "call_expression":  # the latter: a value made from it is called
                if kind == "type_conversion_expression":  # or `f[int](x)`, which gives it to `f`
                    _give(handed, parent)
                node = parent
            elif kind == "expression_list":
                return self._assigned(parent, node)
            elif kind == "type_switch_statement":
                alias = parent.child_by_field_name("alias")
                return {_text(each) for each in _named(alias)} if alias is not None else set()
            elif kind == "range_clause":
                left = parent.child_by_field_name("left")
                declares = any(child.type == ":=" for child in parent.children)
                if left is None:
                    return set()
                return {_text(each) for each in _named(left)} - {"_"} if declares else None
            elif kind in _CONSUMERS or kind == "return_statement":  # returns are judged apart
                return set()
            else:
                return None
        return set()

    def _assigned(self, values, node) -> set[str] | None:
        statement = self.parents[values.id]
        if statement.type in ("expression_case", "return_statement"):
            return set()
        if statement.type not in ("short_var_declaration", "assignment_statement", "var_spec"):
            return None
        given = self.sequence(values)  # these are read once: a list may be as long as the file
        left, paired = [], False
        if statement.type != "var_spec":
            left = self.sequence(statement.child_by_field_name("left")).statements
            paired = len(left) == len(given.statements)
        if paired:
            left = [left[given.at[node.id]]]
        elif statement.id in self.spread:
            return set()
        else:
            self.spread.add(statement.id)
            if statement.type == "var_spec":
                return {_text(each) for each in statement.children_by_field_name("name")} - {"_"}
        if any(each.type != "identifier" for each in left):
            return None
        names = {_text(each) for each in left} - {"_"}
        if statement.child_by_field_name("operator") is not None and not all(
            self._local(statement, each) for each in names
        ):
            return None
        return names

    def _local(self, node, name: str) -> bool:
        """Whether `name`, at `node`, is declared inside the body."""
        while node.id != self.body.id:
            parent = self.parents[node.id]
            if parent.type == "statement_list":
                sequence = self.sequence(parent)
                at = sequence.at[node.id]
                if sequence.index.declares.get(name, at) < at:
                    return True
            elif name in _declared(parent.child_by_field_name("initializer")):
                return True
            node = parent
        return False


# Extraction


def _text(node) -> str:
    return "new" if node.text == _NEW else text(node)


@dataclass
class _Block:
    """Where the walk is: `scope` moves on with each declaration, and `names` are the block's own."""

    scope: model.Scope
    caller: model.Definition
    prefix: str
    names: set
    top: bool = False


def extract(program, path: str, tree):
    clause = next((node for node in tree.root_node.named_children if node.type == "package_clause"), None)
    package = _text(_named(clause)[0]) if _named(clause) else ""
    directory = posixpath.dirname(path)
    key = f"{directory}\0{package}"
    module = program.modules.get(key)
    if not module:
        module = program.modules[key] = model.Module(key, sys.modules[__name__])
        module.top.parent = _UNIVERSE
    module.partial = module.partial or tree.root_node.has_error
    walker = _Walker(program, path, module)
    walker.walk(tree.root_node)
    cache = _cache(program)  # nothing of the file is kept unless all of it was read
    cache.files.append((directory, package, module, walker.file, walker.imports, walker.declarations, walker.methods))
    cache.constants.update(walker.constants)
    cache.defined += walker.defined
    cache.held += walker.held
    cache.unnamed |= walker.unnamed
    cache.type_parameters |= walker.type_parameters


class _Walker(Walker):
    def __init__(self, program, path, module):
        super().__init__(program, path, module)
        self.file = model.Scope(module, module.top)
        self.imports: list[tuple[str | None, str]] = []  # alias, import path
        self.declarations: list[tuple[str, model.Binding]] = []  # of the package
        self.methods: list[tuple[str, str, model.Function]] = []  # receiver type, name, function
        self.constants: set = set()
        self.defined: list[tuple[model.Class, model.Binding]] = []
        self.discarded: dict = {}  # id of a call's node -> Call.discarded
        self.held: list = []  # (id of a function literal, id of the definition it is written in)
        self.unnamed: set = set()  # _Cache.unnamed
        self.type_parameters: set = set()  # _Cache.type_parameters
        self.fates: dict = {}  # id of a call's node -> its fate, where it is not the usual `unclear`
        self.chained: set = set()  # ids of the calls that are the receiver of another
        self.enclosing: dict = {}  # id of a node -> the function it is in
        self.names: dict = {}  # id of a `var` spec -> its names
        self.sequences: dict = {}  # id of a list of statements -> _Sequence
        # what many assignments ask of one statement, read once for each name
        self.mentioned: dict = {}  # (id of a statement, name) -> whether it reads the name
        self.chains: dict = {}  # (id of an `if`, name) -> the first of its `else if` chain, or None
        self.checked: dict = {}  # (id of a check, name, result) -> (_handled, _unseen), or a `return`'s fate
        self.kept: dict = {}  # index in `declared` of a function -> _kept
        self.declared: list = []  # the declarations of the file, and where each starts
        self.starts: list[int] = []

    def walk(self, root):
        definition = self.program.define("module", "<module>", self.path, 1, _end(root))
        self.stack.append((root, _Block(self.file, definition, "", set(), top=True)))
        self.declared = root.named_children
        self.starts = [each.start_byte for each in self.declared]
        self._walk_stack()

    def _member(self, name: str) -> str:
        """The name a field or method goes by: unexported, it is its package's alone."""
        return name if name[:1].isupper() else f"{name}\0{self.module.path}"

    # Scopes

    def _child(self, block, **changes) -> _Block:
        scope = model.Scope(self.module, block.scope)
        return replace(block, scope=scope, names=set(), top=False, **changes)

    def _declare(self, block, bindings, constant=False):
        """Declare `bindings` [(name, expr, declared)] from here on; their values are read where `block` is now."""
        here = block.scope
        if block.top:
            for name, expr, declared in bindings:
                if name not in ("_", "init"):
                    self.declarations.append((name, model.Binding(expr, here, declared)))
                    if constant:
                        self.constants.add((self.module.top, name))
            return
        new = [each for each in bindings if each[0] != "_" and each[0] not in block.names]  # `:=` keeps the rest
        if not new:
            return
        block.scope = model.Scope(self.module, here)
        for name, expr, declared in new:
            block.names.add(name)
            block.scope.names[name] = [model.Binding(expr, here, declared)]
            if constant:
                self.constants.add((block.scope, name))

    # Types and values

    def _type(self, node, scope, depth=0) -> model.Expr:
        """A value of the type written as `node`."""
        if node is None or depth > _EXPRESSION:
            return model.Unknown()

        def inner(child):
            return self._type(child, scope, depth + 1)

        match node.type:
            case "type_identifier" | "qualified_type":
                return model.TypeOf(self._type_name(node))
            case "pointer_type" | "parenthesized_type":
                return inner(_named(node)[0]) if _named(node) else model.Unknown()
            case "generic_type":
                return inner(node.child_by_field_name("type"))
            case "slice_type" | "array_type" | "implicit_length_array_type":
                element = inner(node.child_by_field_name("element"))
                return model.CollectionOf(element, element)
            case "channel_type" | "map_type":
                element = inner(node.child_by_field_name("value"))
                return model.CollectionOf(element, element)
            case "struct_type" | "interface_type":
                definition = model.Definition(0, FAMILY, "class", "<anonymous>", self.path, 0, 0)
                cls = self._members(node, _class(definition, scope), depth)
                if node.type == "struct_type":  # its fields count among the repository's
                    self.program.classes.append(cls)
                return model.TypeOf(model.ClassRef(cls))
        return model.Unknown()  # a function type among them: which function is not known

    def _type_name(self, node) -> model.Expr:
        """The type itself, by name."""
        while node.type in ("generic_type", "pointer_type", "parenthesized_type"):
            node = node.child_by_field_name("type") or _named(node)[0]
        if node.type == "qualified_type":
            package = model.Name(_text(node.child_by_field_name("package")))
            return model.Attribute(package, _text(node.child_by_field_name("name")))
        return model.Name(_text(node))

    def _expr(self, node, scope, depth=0) -> model.Expr:
        if node is None or depth > _EXPRESSION:
            return model.Unknown()

        def inner(child):
            return self._expr(child, scope, depth + 1)

        match node.type:
            case "identifier" | "type_identifier" | "package_identifier":
                return model.Name(_text(node))
            case "selector_expression":
                field = self._member(_text(node.child_by_field_name("field")))
                return model.Attribute(inner(node.child_by_field_name("operand")), field)
            case "call_expression":
                return self._invoked(node, scope, depth)
            case "parenthesized_expression":
                return inner(_named(node)[0]) if _named(node) else model.Unknown()
            case "unary_expression":
                operand = inner(node.child_by_field_name("operand"))
                operator = _text(node.child_by_field_name("operator"))
                if operator == "<-":
                    return model.Element(operand)
                return operand if operator in ("&", "*") else model.Unknown()
            case "composite_literal" | "type_assertion_expression":
                return self._type(node.child_by_field_name("type"), scope, depth + 1)
            case "type_conversion_expression":
                kind = node.child_by_field_name("type")
                if kind.type == "generic_type":  # or a generic function: the tree cannot tell
                    return model.Invoke(model.Instantiated(self._type_name(kind)))
                return self._type(kind, scope, depth + 1)
            case "index_expression":
                return model.Instantiated(inner(node.child_by_field_name("operand")))
            case "slice_expression":
                return inner(node.child_by_field_name("operand"))
            case "nil":
                return model.Nothing()
        return model.Unknown()

    def _invoked(self, node, scope, depth) -> model.Expr:
        function = node.child_by_field_name("function")
        arguments = _named(node.child_by_field_name("arguments"))
        if function.type == "identifier" and _text(function) in ("new", "make", "append") and arguments:
            first = arguments[0]
            if _text(function) == "append":
                usual = self._expr(first, scope, depth + 1)
            else:  # a type, which in an argument's place may be read as an expression
                usual = self._type(first, scope, depth + 1)
                if first.type in ("identifier", "selector_expression"):
                    usual = model.TypeOf(self._expr(first, scope, depth + 1))
                elif first.type in ("call_expression", "composite_literal"):  # `new(value)`: of the value's type
                    usual = self._expr(first, scope, depth + 1)
            return model.GenericOf(model.Name(_text(function)), usual)  # a definition of that name comes first
        return model.Invoke(self._expr(function, scope, depth + 1))

    def _values(self, names, right, scope) -> list:
        """What each of `names` is given by the expressions `right`."""
        if len(right) == len(names):
            return [self._expr(each, scope) for each in right]
        if len(right) != 1:
            return [model.Unknown() for _ in names]
        value = self._expr(right[0], scope)
        if right[0].type == "call_expression":
            return [model.Item(value, index) for index in range(len(names))]
        return [value] + [model.Unknown() for _ in names[1:]]  # the `ok` of `v, ok :=`

    # Fates

    def _sequence(self, node) -> _Sequence:
        if node.id not in self.sequences:
            self.sequences[node.id] = _Sequence(node)
        return self.sequences[node.id]

    def _enclosing(self, node):
        """The innermost function `node` is in, remembered for every node on the way: climbing is slow."""
        climbed = []
        while node is not None and node.type not in _FUNCTION_NODES and node.id not in self.enclosing:
            climbed.append(node.id)
            node = node.parent
        if node is not None and node.type not in _FUNCTION_NODES:
            node = self.enclosing[node.id]
        self.enclosing.update(dict.fromkeys(climbed, node))
        return node

    def _assigned(self, node):
        """Give the call on the right of `x, err := f()` what is done with `err`."""
        left = _named(node.child_by_field_name("left"))
        right = _named(node.child_by_field_name("right"))
        operator = node.child_by_field_name("operator")
        if len(right) != 1 or (operator is not None and _text(operator) != "="):
            return
        call = _error_call(right[0])
        if call is None or left[-1].type != "identifier":
            return
        name, fate = _text(left[-1]), None
        if name == "_":
            fate = ("ignored", _line(node), ())
            if call.id == right[0].id:  # of a call not asked for its `.Error`: the last result may be no error
                names = [_text(each) for each in left if each.type == "identifier"]
                # not by the `err` prefix: `errBody, _ :=` is a body
                named = next((each for each in reversed(names) if each.endswith(("err", "Err", "Error"))), None)
                other = self._followed(node, named, False) if named else None
                self.discarded[call.id] = (other or ("unclear", _line(node), ()), named is not None)
        elif _is_error_name(name):
            fate = self._followed(node, name, False)
        elif len(left) == 1 and node.type == "short_var_declaration" and call.id == right[0].id:
            if not self._keeps(node, name):
                return  # a plain value
            fate = self._followed(node, name, True)  # `r := f()`, then `r.Error` stands for the name
        if fate:
            self.fates[call.id] = fate

    def _keeps(self, node, name) -> bool:
        """Whether `name`, given a value at `node`, is among the _kept of its function; outside one it may be."""
        # the declaration of the file that holds it: climbing to it, parent by parent, is far slower
        index = bisect_right(self.starts, node.start_byte) - 1
        function = self.declared[index]
        if function.type not in _FUNCTION_NODES:
            return True
        if index not in self.kept:
            self.kept[index] = _kept(function)
        return name in self.kept[index]

    def _plain(self, node):
        """Where the result of the call `node` is used as a plain value, so that no error shows: the position of the
        call it is the only argument of, if any. None where it is not used so."""
        parent = node.parent
        while parent.type == "parenthesized_expression":
            node, parent = parent, parent.parent
        if parent.type == "variadic_argument":
            node, parent = parent, parent.parent
        match parent.type:
            case "argument_list" | "type_conversion_expression":
                outer = parent.parent if parent.type == "argument_list" else parent
                if _exits(outer) or _callee(outer) == "errors.Join":
                    return None
                name = _called(outer)
                if name is None or (parent.type == "argument_list" and len(self._sequence(parent).statements) > 1):
                    return ()
                return ((name.start_point[0] + 1, name.start_point[1] + 1),)
            case "binary_expression":
                operator = _text(parent.child_by_field_name("operator"))
                sides = (parent.child_by_field_name("left"), parent.child_by_field_name("right"))
                return None if operator in ("==", "!=") and any(side.type == "nil" for side in sides) else ()
            case "unary_expression" | "range_clause":
                return ()
            case "literal_element":  # an error travels on in a field that is named like one
                keyed = parent.parent.type == "keyed_element"
                return None if keyed and _is_error_name(_text(_named(parent.parent)[0])) else ()
            case "if_statement" | "for_statement" | "for_clause" | "expression_switch_statement":
                return ()  # the condition, or what is switched on
            case "index_expression":
                return () if parent.child_by_field_name("index").id == node.id else None
            case "expression_list":
                return self._plain_value(node, parent)
        return None

    def _plain_value(self, node, values):
        """`_plain` for one of a list of values: of a case, or of an assignment to a name."""
        statement = values.parent
        if statement.type == "expression_case":
            return ()
        if statement.type not in ("short_var_declaration", "assignment_statement", "var_spec"):
            return None
        operator = statement.child_by_field_name("operator")
        if operator is not None and _text(operator) != "=":
            return ()  # an operand: `n += f()`
        given = self._sequence(values)  # read once: a list may be as long as the file
        if statement.type == "var_spec":
            if statement.id not in self.names:
                self.names[statement.id] = statement.children_by_field_name("name")
            names = self.names[statement.id]
        else:
            names = self._sequence(statement.child_by_field_name("left")).statements
        if len(names) != len(given.statements):
            return None
        name = names[given.at[node.id]]
        if name.type != "identifier" or _text(name) == "_" or _is_error_name(_text(name)):
            return None
        return None if self._keeps(statement, _text(name)) else ()

    def _used(self, node, name):
        """The first statement after `node` that reads `name`, going out of the branches of an `if` or `switch` it is
        in; None when it is not known."""
        while node.parent.type == "statement_list":
            statements = node.parent
            sequence = self._sequence(statements)
            at = sequence.at[node.id]
            use = at + 1  # which is nearly always where it is, and then no more of the block is read
            if use < len(sequence.statements) and self._reads(sequence.statements[use], name):
                return sequence.statements[use]
            index = sequence.index
            use = _after(index.mentions.get(name, []), at)
            left = [each for each in (_after(index.returns, at), _after(index.leaves, at)) if each is not None]
            if use is not None:
                return None if any(each < use for each in left) else sequence.statements[use]
            last = sequence.statements[-1].type
            if left or index.declares.get(name, at + 1) <= at or last == "fallthrough_statement":
                return None
            owner = statements.parent  # a block, or a case
            if not (owner.type.endswith("_case") or (owner.type == "block" and owner.parent.type == "if_statement")):
                return None
            node = self._chain(owner.parent, name)
            if node is None:
                return None
        return None

    def _reads(self, statement, name) -> bool:
        key = statement.id, name
        if key not in self.mentioned:
            self.mentioned[key] = any(_is(node, name) for node, _ in _nodes(statement))
        return self.mentioned[key]

    def _chain(self, node, name):
        """The first `if` of the `else if` chain `node` is in; None where one from `node` up declares `name`."""
        climbed = []
        while (key := (node.id, name)) not in self.chains:
            climbed.append(key)
            if name in _declared(node.child_by_field_name("initializer")):
                first = None
                break
            parent = node.parent
            if parent.type != "if_statement":
                first = node
                break
            node = parent
        else:
            first = self.chains[key]
        self.chains.update(dict.fromkeys(climbed, first))
        return first

    def _followed(self, node, name, result):
        """The fate of the error `node` assigns to `name`, by its first use; None when it is not known."""
        parent = node.parent
        if parent.type == "if_statement":
            check = parent
        elif parent.type == "statement_list":
            check = self._used(node, name)
            if check is None:
                return None
            if check.type == "return_statement":
                key = check.id, name, result
                if key not in self.checked:
                    values = (value for each in _named(check) for value in _named(each))
                    self.checked[key] = _PASSED_ON if any(_is_error_of(v, name, result) for v in values) else None
                return self.checked[key]
            first = check.child_by_field_name("initializer") if check.type == "if_statement" else None
            if first is not None and self._reads(first, name):
                return None
        else:
            return None
        if check.type != "if_statement" or not _checks(check.child_by_field_name("condition"), name, result):
            return "unclear", _line(check), ()
        function = self._enclosing(check)
        if function is None:
            return None
        key = check.id, name, result
        if key not in self.checked:
            fate = _handled(check, name, result, function, self._sequence)
            named_result = name in _parameters(function, ["result"])
            self.checked[key] = fate, fate[0] == "caught" and self._unseen(check, name, named_result)
        fate, unseen = self.checked[key]
        # declared by the `if` itself, nothing after it sees the error
        scoped = parent.type == "if_statement" and node.type == "short_var_declaration"
        if fate[0] == "caught" and not scoped and not unseen:
            return "unclear", fate[1], ()
        return fate

    def _unseen(self, statement, name, named_result) -> bool:
        """Whether nothing but the check `statement` sees the error: not what comes after it, up to where `name`
        goes out of scope, and not a function literal or a pointer from before it."""
        last = [each for body in _named(statement.child_by_field_name("consequence")) for each in _named(body)]
        jumps = ("break_statement", "goto_statement")
        returns = (  # nothing after is reached with this error
            bool(last)
            and last[-1].type == "return_statement"
            and not any(node.type in jumps for node, _ in _nodes(statement))
        )
        while (outer := statement.parent) is not None:
            if outer.type == "statement_list":
                sequence = self._sequence(outer)
                at, index = sequence.at[statement.id], sequence.index
                if index.captures.get(name, at) < at or sequence.statements[-1].type == "fallthrough_statement":
                    return False  # the next case is not followed
                if not returns:
                    uses = [_after(index.mentions.get(name, []), at)]
                    if named_result:
                        uses.append(_after(index.bare, at))
                    if uses := [each for each in uses if each is not None]:
                        use = min(uses)
                        jump = _after(index.jumps, at - 1)  # which may go past what overwrites it
                        declared = index.declares.get(name, use) < use or (
                            outer.parent.parent.type in _FUNCTION_NODES
                            and name in _parameters(outer.parent.parent, ["receiver", "parameters", "result"])
                        )
                        if not _overwrites(sequence.statements[use], name, declared) or (
                            jump is not None and jump < use
                        ):
                            return False
                        returns = True
                if index.declares.get(name, at + 1) <= at:
                    return True
                statement = outer.parent
            elif outer.type in _FUNCTION_NODES:
                return name in _parameters(outer, ["receiver", "parameters", "result"])
            elif outer.type == "for_statement":
                return False  # the next round may see it
            else:
                if name in _declared(outer.child_by_field_name("initializer")):
                    return True
                statement = outer
        return False

    # Declarations

    def _on_import_declaration(self, node, block):
        stack = list(_named(node))
        while stack:
            each = stack.pop()
            if each.type != "import_spec":
                stack += _named(each)
                continue
            alias = each.child_by_field_name("name")
            path = _text(each.child_by_field_name("path")).strip('"`')
            self.imports.append((_text(alias) if alias else None, path))

    def _on_type_spec(self, node, block):
        name = _text(node.child_by_field_name("name"))
        kind = node.child_by_field_name("type")
        if node.type == "type_alias" and kind.type in ("type_identifier", "qualified_type", "generic_type"):
            return self._declare(block, [(name, self._type_name(kind), False)], constant=True)
        line = node.start_point[0] + 1
        definition = self.program.define("class", block.prefix + name, self.path, line, _end(node))
        cls = _class(definition, block.scope)
        self.program.classes.append(cls)
        self._declare(block, [(name, model.ClassRef(cls), False)], constant=True)
        if node.type == "type_alias":
            self.unnamed.add(cls)
        # its own name and its type parameters are seen inside
        inner = self._child(block)
        self._type_parameters(node.child_by_field_name("type_parameters"), inner)
        cls.scope = inner.scope
        if node.type == "type_spec" and kind.type in (
            "type_identifier",
            "qualified_type",
            "generic_type",
            "pointer_type",
        ):
            self.defined.append((cls, model.Binding(self._type_name(kind), cls.scope)))
        self._members(kind, cls, 0)

    _on_type_alias = _on_type_spec

    def _members(self, node, cls, depth) -> model.Class:
        """The fields, embedded types and interface methods written in a type."""
        if node.type == "struct_type":
            for field_list in _named(node):
                for each in _named(field_list):
                    self._field(each, cls, depth)
        elif node.type == "interface_type":
            cls.interface = True
            for element in _named(node):
                if element.type == "method_elem":
                    self._method_element(element, cls)
                elif element.type == "type_elem" and len(_named(element)) == 1:  # more are a constraint
                    embedded = _named(element)[0]
                    if embedded.type in ("type_identifier", "qualified_type", "generic_type"):
                        cls.embeds.append(model.Binding(self._type_name(embedded), cls.scope))
        return cls

    def _field(self, node, cls, depth):
        kind = node.child_by_field_name("type")
        names = [_text(each) for each in node.children_by_field_name("name")]
        value = self._type(kind, cls.scope, depth + 1)
        if not names and kind is not None:  # embedded: a field by the type's name
            embedded = self._type_name(kind)
            cls.embeds.append(model.Binding(embedded, cls.scope))
            names = [embedded.name]
        for name in map(self._member, names):
            cls.attributes.setdefault(name, []).append(model.Binding(value, cls.scope, True))

    def _method_element(self, node, cls):
        name = _text(node.child_by_field_name("name"))
        line = node.start_point[0] + 1
        qualified = f"{cls.definition.name}.{name}"
        definition = model.Definition(0, FAMILY, "method", qualified, self.path, line, _end(node))
        if cls.definition.id:  # an interface written inside an expression has no rows
            definition = self.program.define("method", qualified, self.path, line, _end(node))
        function = model.Function(definition, abstract=True)
        function.declared = self._results(node.child_by_field_name("result"), cls.scope)[0]
        function.signature = self._signature(node, cls.scope)
        cls.methods.setdefault(self._member(name), []).append(function)

    def _type_parameters(self, node, block):
        for parameter in _named(node):
            constraint = _named(parameter.child_by_field_name("type"))
            value = None
            if len(constraint) == 1 and constraint[0].type in ("type_identifier", "qualified_type", "generic_type"):
                value = self._type_name(constraint[0])
            elif len(constraint) == 1 and constraint[0].type == "interface_type":
                value = self._type(constraint[0], block.scope).type
            for name in parameter.children_by_field_name("name"):
                self._parameter_type(block, _text(name), value)

    def _parameter_type(self, block, name, value=None):
        """A type parameter: its constraint, else a type nothing is known of."""
        if value is None:
            definition = model.Definition(0, FAMILY, "class", name, self.path, 0, 0)
            value = model.ClassRef(_class(definition, block.scope))
        self._declare(block, [(name, value, False)], constant=True)
        self.type_parameters.add((block.scope, name))

    def _signature(self, node, scope, depth=0) -> tuple | None:
        """("func", parameters, results, variadic) of what `node` writes; None where it did not parse."""
        parameters, result = node.child_by_field_name("parameters"), node.child_by_field_name("result")
        if parameters is None or parameters.has_error or (result is not None and result.has_error):
            return None
        variadic = False
        lists = []
        for each in (parameters, result):
            types = []
            if each is not None and each.type != "parameter_list":  # one result, without brackets
                types.append(self._written(each, scope, depth + 1))
            for parameter in _named(each) if each is not None and each.type == "parameter_list" else []:
                variadic = variadic or parameter.type == "variadic_parameter_declaration"
                written = self._written(parameter.child_by_field_name("type"), scope, depth + 1)
                types += [written] * max(1, len(parameter.children_by_field_name("name")))
            lists.append(types)
        return "func", *lists, variadic

    def _written(self, node, scope, depth) -> tuple | None:
        """The type written as `node`, for _same: ("name", expr, scope) or (shape, parts); None where it may be any."""
        if node is None or depth > _EXPRESSION:
            return None

        def inner(child):
            return self._written(child, scope, depth + 1)

        match node.type:
            case "type_identifier" | "qualified_type":
                return "name", self._type_name(node), scope
            case "generic_type":  # what it is given may be anything
                return inner(node.child_by_field_name("type"))
            case "parenthesized_type":
                return inner(_named(node)[0]) if _named(node) else None
            case "pointer_type":
                return ("pointer", inner(_named(node)[0])) if _named(node) else None
            case "slice_type" | "array_type" | "implicit_length_array_type":
                # a length is not compared: it may be a constant written in two ways
                return node.type.removeprefix("implicit_length_"), inner(node.child_by_field_name("element"))
            case "map_type":
                return "map", inner(node.child_by_field_name("key")), inner(node.child_by_field_name("value"))
            case "channel_type":
                arrow = " ".join(child.type for child in node.children if not child.is_named)
                return "channel", arrow, inner(node.child_by_field_name("value"))
            case "function_type":
                return self._signature(node, scope, depth)
        return None  # a struct or an interface written out

    def _results(self, node, scope) -> tuple[tuple | None, list]:
        """((the declared return type, its scope), [(name, type) of the named results])."""
        if node is None:
            return None, []
        if node.type != "parameter_list":
            return (self._type(node, scope), scope), []
        types, names = [], []
        for each in _named(node):
            value = self._type(each.child_by_field_name("type"), scope)
            given = [_text(name) for name in each.children_by_field_name("name")]
            names += [(name, value) for name in given]
            types += [value] * max(1, len(given))
        return (types[0] if len(types) == 1 else model.TupleOf(tuple(types)), scope), names

    def _on_function_declaration(self, node, block):
        name = _text(node.child_by_field_name("name"))
        function, body = self._function(node, block, name, "function")
        self._declare(block, [(name, model.FunctionRef(function), False)], constant=True)
        self._push(body[0], body[1])

    def _on_method_declaration(self, node, block):
        name = _text(node.child_by_field_name("name"))
        parameters = _named(node.child_by_field_name("receiver"))
        kind = parameters[0].child_by_field_name("type") if parameters else None
        arguments = []
        while kind is not None and kind.type in ("pointer_type", "parenthesized_type"):
            kind = _named(kind)[0]
        if kind is not None and kind.type == "generic_type":
            arguments = [_text(each) for each in _named(kind.child_by_field_name("type_arguments"))]
            kind = kind.child_by_field_name("type")
        receiver = _text(kind) if kind is not None else ""
        function, body = self._function(node, block, f"{receiver}.{name}", "method", arguments)
        self.methods.append((receiver, self._member(name), function))
        self._push(body[0], body[1])

    def _on_func_literal(self, node, block):
        _, body = self._function(node, block, "<anonymous>", "function")
        self._push(body[0], body[1])

    def _function(self, node, block, name, kind, type_arguments=()):
        """Define a function and bind its parameters. Returns it and (its body, the block to walk that in)."""
        qualified = block.prefix + name
        line = node.start_point[0] + 1
        definition = self.program.define(kind, qualified, self.path, line, _end(node))
        if (given := self.literals.pop(node.id, None)) is not None:
            given.append(definition)
        if node.type == "func_literal":
            self.held.append((definition.id, block.caller.id))
        inner = self._child(block, caller=definition, prefix=qualified + ".")
        for argument in type_arguments:
            self._parameter_type(inner, argument)
        self._type_parameters(node.child_by_field_name("type_parameters"), inner)
        outer = inner.scope  # where the types of the signature are looked up
        declared, results = self._results(node.child_by_field_name("result"), outer)
        function = model.Function(definition, declared=declared)
        if node.type != "func_literal":
            function.signature = self._signature(node, outer)
        self.program.functions.append(function)
        bindings = [(name, value, True) for name, value in results]
        for part in ("receiver", "parameters"):
            for parameter in _named(node.child_by_field_name(part)):
                value = self._type(parameter.child_by_field_name("type"), outer)
                if parameter.type == "variadic_parameter_declaration":
                    value = model.CollectionOf(value, value)
                bindings += [(_text(each), value, True) for each in parameter.children_by_field_name("name")]
        self._declare(inner, bindings)
        # the body's statements share the parameters' block, so `:=` there reuses a parameter or a named result
        return function, (_named(node.child_by_field_name("body")), inner)

    def _on_var_spec(self, node, block):
        names = [_text(each) for each in node.children_by_field_name("name")]
        kind = node.child_by_field_name("type")
        value = node.child_by_field_name("value")
        right = _named(value) if value is not None and value.type == "expression_list" else [value]
        here = block.scope
        self._push([value], replace(block, top=False) if block.top else replace(block))
        if kind is not None:
            declared = self._type(kind, here)
            self._declare(block, [(name, declared, True) for name in names])
        elif value is not None:
            values = self._values(names, right, here)
            self._declare(block, [(name, each, False) for name, each in zip(names, values, strict=True)])
        else:  # a constant that repeats the one above it
            self._declare(block, [(name, model.Unknown(), False) for name in names])

    _on_const_spec = _on_var_spec

    def _on_short_var_declaration(self, node, block):
        self._assigned(node)
        left = _named(node.child_by_field_name("left"))
        right = _named(node.child_by_field_name("right"))
        here = block.scope
        self._push([node.child_by_field_name("right")], replace(block))
        values = self._values(left, right, here)
        self._declare(block, [(_text(name), each, False) for name, each in zip(left, values, strict=True)])

    # Statements

    def _block(self, node, block):
        self._push(node.named_children, self._child(block))

    def _on_assignment_statement(self, node, block):
        self._assigned(node)
        self._push(node.named_children, block)

    def _on_return_statement(self, node, block):
        for each in _named(node):
            for value in _named(each) if each.type == "expression_list" else [each]:
                if (call := _error_call(value)) is not None:
                    self.fates[call.id] = _PASSED_ON
        self._push(node.named_children, block)

    def _on_range_clause(self, node, block):
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        self._push([right], replace(block))
        if left is not None and any(child.type == ":=" for child in node.children):
            names = [_text(each) for each in _named(left)]
            values = [model.Unknown() for _ in names]
            if len(names) == 2:  # one name alone is an index, a key or a channel's element: not told apart
                values[1] = model.Each(self._expr(right, block.scope))
            self._declare(block, [(name, each, False) for name, each in zip(names, values, strict=True)])

    def _on_receive_statement(self, node, block):
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        self._push([right], replace(block))
        if left is not None and any(child.type == ":=" for child in node.children):
            names = [_text(each) for each in _named(left)]
            values = self._values(names, [right], block.scope)
            self._declare(block, [(name, each, False) for name, each in zip(names, values, strict=True)])

    def _on_type_switch_statement(self, node, block):
        outer = self._child(block)
        alias = node.child_by_field_name("alias")
        subject = node.child_by_field_name("value")
        cases = [child for child in node.named_children if child.type in ("type_case", "default_case")]
        mark = len(self.stack)
        initializer = node.child_by_field_name("initializer")
        if initializer is not None and initializer.type == "short_var_declaration":
            self._on_short_var_declaration(initializer, outer)  # now, as what follows reads what it declares
            work = [(subject, outer)]
        else:
            work = [(initializer, outer), (subject, outer)]
        for case in cases:
            types = case.children_by_field_name("type")
            inner = self._child(outer)
            if alias is not None and _named(alias):
                # one type gives the case's variable; several, `nil` or `default` leave it as it was
                single = len(types) == 1 and types[0].type != "nil"
                value = self._type(types[0], outer.scope) if single else self._expr(subject, outer.scope)
                self._declare(inner, [(_text(_named(alias)[0]), value, False)])
            work += [(child, inner) for child in case.named_children if child not in types]
        # under what the initializer left to visit, which comes first in the source
        self.stack[mark:mark] = reversed([each for each in work if each[0] is not None])

    def _on_call_expression(self, node, block):
        function = node.child_by_field_name("function")
        name_node = _called(node)
        if function.type in _TYPE_NODES or (
            function.type == "parenthesized_expression" and name_node.type in _TYPE_NODES
        ):
            return self._push([node.child_by_field_name("arguments")], block)
        self._receiver(function)
        if function.type == "func_literal":  # run where it is written: the one literal that is followed
            called, body = self._function(function, block, "<anonymous>", "function")
            self._record(model.FunctionRef(called), node, block)
            self._push([node.child_by_field_name("arguments")], block)
            return self._push(body[0], body[1])
        self._record(self._expr(function, block.scope), node, block)
        self._push(node.named_children, block)

    def _receiver(self, function):
        """Mark the call whose result `function` is a member of: the error surfaces at the outer call."""
        member = False
        while function is not None and function.type in _RECEIVER_NODES:
            member = member or function.type == "selector_expression"
            function = function.child_by_field_name("operand") or next(iter(_named(function)), None)
        if member and function is not None and _called(function) is not None:
            self.chained.add(function.id)

    def _on_type_conversion_expression(self, node, block):
        kind = node.child_by_field_name("type")
        if kind.type == "generic_type":  # `f[int](x)` of a function reads the same
            self._record(model.Instantiated(self._type_name(kind)), node, block)
        self._push([node.child_by_field_name("operand")], block)

    def _record(self, callee, node, block):
        name_node = _called(node)
        name = _text(name_node) if name_node.type in ("identifier", "field_identifier", "type_identifier") else None
        row, column = name_node.start_point
        chained = node.id in self.chained
        fate, line, handed = _PASSED_ON if chained else self.fates.get(node.id, ("unclear", row + 1, ()))
        if not chained and node.id not in self.fates and (plain := self._plain(node)) is not None:
            chained, handed = True, plain
        where = (self.path, row + 1, column + 1, block.caller)
        call = model.Call(block.scope, callee, name, *where, fate, line, handed, chained=chained, settled=True)
        if node.id in self.discarded:
            call = replace(call, discarded=self.discarded[node.id])
        self.program.calls.append(call)
        # what a helper's function returns may come out of the helper, unless nothing is read of what that gives
        arguments = node.child_by_field_name("arguments")
        if not chained and arguments is not None and node.parent.type not in _UNREAD:
            for each in _named(arguments):
                if each.type == "func_literal" and _last_result_is_error(each):
                    self.literals[each.id] = call.callbacks


for _kind in _BLOCKS:
    setattr(_Walker, f"_on_{_kind}", _Walker._block)
