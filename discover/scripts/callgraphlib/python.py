"""Python: fill the model from a syntax tree, and find what an import names."""

import builtins
import posixpath
import re
import sys
from dataclasses import dataclass, replace

import tree_sitter_python

from callgraphlib import model
from callgraphlib.walker import Walker, handled
from callgraphlib.walker import end as _end
from callgraphlib.walker import named as _named
from callgraphlib.walker import text as _text

SUFFIXES = {".py": ("python", tree_sitter_python.language())}
FAMILY = "python"
TYPES_ENFORCED = False  # an annotation is not checked when the program runs
# the standard submodules that are clients of their own: a call through one has it as its package
SUBMODULES = frozenset(["http.client", "urllib.request", "xmlrpc.client"])

# shortcut: an expression nested deeper than this is unknown, which keeps every walk of it shallow
_EXPRESSION = 32
_LITERALS = frozenset(
    [
        "string",
        "concatenated_string",
        "integer",
        "float",
        "true",
        "false",
        "list",
        "dictionary",
        "set",
        "list_comprehension",
        "dictionary_comprehension",
        "set_comprehension",
        "generator_expression",
        "not_operator",
        "ellipsis",
    ]
)
_OPERATORS = frozenset(["binary_operator", "unary_operator", "comparison_operator"])
# decorators whose effect the walker knows
_KNOWN_DECORATORS = frozenset(
    ["property", "staticmethod", "classmethod", "abstractmethod", "overload", "setter", "getter", "deleter"]
)
_SEQUENCES = frozenset(
    [
        "list",
        "set",
        "frozenset",
        "deque",
        "List",
        "Set",
        "FrozenSet",
        "Deque",
        "Sequence",
        "MutableSequence",
        "Iterable",
        "Iterator",
        "AbstractSet",
        "MutableSet",
        "Collection",
        "Generator",
        "AsyncIterator",
        "AsyncIterable",
        "AsyncGenerator",
    ]
)
_MAPPINGS = frozenset(["dict", "Dict", "Mapping", "MutableMapping", "defaultdict", "DefaultDict", "OrderedDict"])
_UNTYPED = frozenset({"Any", "object", "Callable", "Awaitable", "Coroutine", "type", "Type", "LiteralString"})
_DOTTED = re.compile(r"[A-Za-z_]\w*(\.[A-Za-z_]\w*)*")
_OBJECT = frozenset(dir(object))
_EVERY = frozenset(["Exception", "BaseException"])  # a handler for one of these takes every error
_SUPPRESS = model.Import("contextlib", "suppress")
_EXITS = frozenset(["sys.exit", "exit", "quit", "os._exit", "os.abort"])
# raised, they end the process or a generator: no handler for every error takes them
_ENDS = frozenset(["SystemExit", "KeyboardInterrupt", "GeneratorExit"])
_SPAWNERS = frozenset(["create_task", "ensure_future", "run_coroutine_threadsafe", "gather"])
# a lambda given to one of these runs later or elsewhere, where the call does not get its error
_DEFERS = frozenset(["Thread", "Timer", "submit", "signal.signal", "atexit.register"])
# what an argument of a gathering may be written inside
_HOLDERS = frozenset(
    ["parenthesized_expression", "list_splat", "keyword_argument", "list", "tuple", "list_comprehension"]
)


def is_global(name: str) -> bool:
    return hasattr(builtins, name) or (name.startswith("__") and name.endswith("__"))


# Imports


def package(name: str) -> str:
    """The package an outside module is of: of the standard library, the module itself."""
    head = name.partition(".")[0]
    return name if head in sys.stdlib_module_names else head


def _index(program) -> tuple[dict, set, dict]:
    """The repository's Python files, its directories that hold any, and both by every dotted tail."""
    if FAMILY not in program.cache:
        files = {path for path in program.files if path.endswith(".py")}
        directories = set()
        for path in files:
            while path := posixpath.dirname(path):
                directories.add(path)
        tails = {}
        stems = {path[:-3].removesuffix("/__init__") for path in files} | directories
        for stem in stems:
            parts = stem.split("/")
            for start in range(len(parts)):
                tails.setdefault("/".join(parts[start:]), []).append(stem)
        program.cache[FAMILY] = files, directories, tails
    return program.cache[FAMILY]


def _at(program, stem: str, namespace: bool = True):
    """The module at `stem` (a path without suffix): a package, a file, a directory without `__init__.py`
    when `namespace` allows one, or None. A file that was left out is model.Mark.MISSING."""
    files, directories, _ = _index(program)
    for path in (posixpath.join(stem, "__init__.py"), f"{stem}.py"):
        if path in files:
            return program.modules.get(path) or model.Mark.MISSING
    if namespace and stem in directories:
        key = f"{stem}/"
        if key not in program.modules:
            program.modules[key] = model.Module(key, sys.modules[__name__], package=True, private="_")
        return program.modules[key]
    return None


def submodule(program, module, name: str):
    return _at(program, posixpath.join(posixpath.dirname(module.path), name)) if module.package else None


def find_module(program, name: str, module):
    """A relative import is in the repository. An absolute one takes the module in the importer's directory,
    else in the nearest directory above, else the only one in the repository; None when it is outside."""
    rest = name.lstrip(".")
    parts = rest.split(".") if rest else []
    directory = posixpath.dirname(module.path)  # of "pkg/", a directory without __init__.py, that is "pkg"
    if level := len(name) - len(rest):
        for _ in range(level - 1):
            directory = posixpath.dirname(directory)
        return _at(program, posixpath.join(directory, *parts)) or model.Mark.MISSING
    standard = parts[0] in sys.stdlib_module_names
    files = _index(program)[0]
    # a package's own directories are not on the path: the search starts above the top package
    while directory and posixpath.join(directory, "__init__.py") in files:
        directory = posixpath.dirname(directory)

    def near(stem):
        where = directory
        while True:
            # a standard module is preferred over a directory without __init__.py, as Python prefers it
            found = _at(program, posixpath.join(where, stem), namespace=not standard)
            if found or not where:
                return found
            where = posixpath.dirname(where)

    stem = "/".join(parts)
    if found := near(stem):
        return found
    if standard:  # not looked for across the repository: it is Python's own
        return None
    tails = _index(program)[2]
    if stems := tails.get(stem):
        if len(stems) > 1:
            return model.Mark.MISSING
        found = _at(program, stems[0])
        return None if found is module else found  # a file named for the outside module it imports
    # not there: it should be when its first part is the repository's
    return model.Mark.MISSING if near(parts[0]) or parts[0] in tails else None


# Errors


def _ends(node) -> bool:
    """Whether the process may end here: the error is neither taken nor passed on."""
    if node.type == "call":
        return _text(node.child_by_field_name("function")) in _EXITS
    if node.type == "raise_statement" and _named(node):
        raised = _named(node)[0]
        raised = raised.child_by_field_name("function") if raised.type == "call" else raised
        return _text(raised) in _ENDS
    return node.type == "assert_statement"


def _handler(block) -> str:
    """What an `except` does with its error: "takes" it, always "raises" it again, or "unclear"."""
    if block is None:
        return "unclear"
    return handled(block, "raise_statement", ("function_definition", "lambda"), _ends)


def _try_guard(node) -> tuple[str, int] | None:
    """(fate, line) of an error raised in the body of this `try`; None when it passes on. `named`: every handler takes
    what it catches and each names types, so what covers them is not known from the syntax."""
    handlers, every = [], False
    for clause in node.named_children:
        if clause.type != "except_clause":
            continue
        types = []
        for value in clause.children_by_field_name("value"):
            if value.type == "as_pattern":
                value = _named(value)[0]
            types += _named(value) if value.type in ("tuple", "parenthesized_expression") else [value]
        block = next((child for child in clause.named_children if child.type == "block"), None)
        handlers.append((clause.start_point[0] + 1, _handler(block)))
        if not types or any(_text(each) in _EVERY for each in types):
            every = True
            break  # the later ones are never reached
    open_to = [line for line, does in handlers if does != "raises"]
    if not open_to:
        return None
    if all(does == "takes" for _, does in handlers):
        return ("caught", handlers[-1][0]) if every else ("named", handlers[0][0])
    return "unclear", open_to[0]


def _name(call) -> str:
    """The last part of what `call` calls."""
    function = call.child_by_field_name("function")
    return _text(function.child_by_field_name("attribute") if function.type == "attribute" else function)


def _is(call, names) -> bool:
    """Whether `call` is of one of `names`: by its last part, or for a dotted one as written."""
    name = _name(call)  # first, as a long chain of calls is not to be read for each of its links
    dotted = any(each.endswith(f".{name}") for each in names)
    return name in names or (dotted and _text(call.child_by_field_name("function")) in names)


def _spawns(call) -> bool:
    return _name(call) in _SPAWNERS


def _defers(call) -> bool:
    return _is(call, _DEFERS)


def _keeps(call) -> bool:
    """Whether a gathering gives its errors as results instead of raising them."""
    arguments = _named(call.child_by_field_name("arguments"))
    return any(_text(each.child_by_field_name("name")) == "return_exceptions" for each in arguments)


def _awaited(node) -> bool:
    """Whether what `node` gives is awaited in place, by itself, in an awaited gathering or `wait_for`, or by
    `asyncio.run`."""
    while True:
        outer = node.parent
        while outer.type in _HOLDERS:
            outer = outer.parent
        if outer.type == "await":
            return True
        node = outer.parent
        if outer.type != "argument_list" or node.type != "call":
            return False
        if _is(node, {"asyncio.run"}):
            return True
        if _name(node) != "wait_for" and (not _spawns(node) or _keeps(node)):
            return False


def _returned(node) -> bool:
    outer = node.parent
    while outer.type == "parenthesized_expression":
        outer = outer.parent
    return outer.type == "return_statement"


# Extraction


@dataclass(frozen=True)
class _Context:
    scope: model.Scope  # where names are bound and looked up
    outer: model.Scope  # what a function defined here closes over; differs in a class body
    caller: model.Definition
    prefix: str = ""  # of qualified names
    cls: model.Class | None = None  # whose body this is, directly
    this: model.Class | None = None  # whose method this is in
    self_name: str | None = None
    function: model.Function | None = None
    home: model.Scope | None = None  # where `:=` binds: the scope outside any comprehension
    guard: tuple[str, int] | None = None  # (fate, line) by the innermost `try` or `suppress` that keeps errors


def extract(program, path: str, tree):
    module = model.Module(path, sys.modules[__name__], private="_")
    module.package = posixpath.basename(path) == "__init__.py"
    module.partial = tree.root_node.has_error
    program.modules[path] = module
    _Walker(program, path, module).walk(tree.root_node)


class _Walker(Walker):
    def __init__(self, program, path, module):
        super().__init__(program, path, module)
        self.redirects: dict[model.Scope, dict[str, model.Scope | None]] = {}  # `global`, and None: `nonlocal`
        self.nonlocals: list[tuple[model.Scope, str, model.Binding]] = []  # placed once every scope is filled

    def walk(self, root):
        definition = self.program.define("module", "<module>", self.path, 1, _end(root))
        top = self.module.top
        self.stack.append((root, _Context(top, top, definition, home=top)))
        self._walk_stack()
        for scope, name, binding in self.nonlocals:  # to the nearest enclosing function that binds the name
            scope = scope.parent
            while scope and scope.parent and name not in scope.names:
                scope = scope.parent
            if scope and scope.parent:
                scope.names[name].append(binding)

    def _bind(self, context, name: str, expr: model.Expr, declared: bool = False, own: bool = False, given=()):
        scope = self.redirects.get(context.scope, {}).get(name, context.scope)
        if scope is None:
            self.nonlocals.append((context.scope, name, model.Binding(expr, context.scope, declared, own, given)))
            return
        # the value's names are looked up where it is written, wherever the name it goes to lives
        binding = model.Binding(expr, context.scope, declared, own, given)
        scope.names.setdefault(name, []).append(binding)
        if context.cls and scope is context.scope:
            context.cls.attributes.setdefault(name, []).append(binding)

    def _given(self, node, context) -> tuple[model.Expr, ...]:
        """What the calls written in `node` are given, by position or keyword, a callee's calls too."""
        found, pending = [], [node]
        while pending:
            each = pending.pop()
            if each is None:
                continue
            if each.type == "call":
                for argument in _named(each.child_by_field_name("arguments")):
                    if argument.type == "keyword_argument":
                        argument = argument.child_by_field_name("value")
                    found.append(self._expr(argument, context))
                    pending.append(argument)
                pending.append(each.child_by_field_name("function"))
            elif each.type == "attribute":
                pending.append(each.child_by_field_name("object"))
            elif each.type in ("parenthesized_expression", "conditional_expression", "boolean_operator"):
                pending += _named(each)
            elif each.type == "named_expression":
                pending.append(each.child_by_field_name("value"))
        return tuple(found)

    def _target(self, node, context, expr, declared=False, own=False, given=()):
        """Bind what is on the left of an assignment."""
        stack = [(node, expr, declared, 0)]
        while stack:
            node, expr, declared, depth = stack.pop()
            if depth > _EXPRESSION:
                expr = model.Unknown()
            if node.type == "identifier":
                self._bind(context, _text(node), expr, declared, own, given)
            elif node.type == "attribute":
                owner = node.child_by_field_name("object")
                name = _text(node.child_by_field_name("attribute"))
                binding = model.Binding(expr, context.scope, declared, own, given)
                if context.this and owner.type == "identifier" and _text(owner) == context.self_name:
                    context.this.fields.setdefault(name, []).append(binding)
                else:
                    self.program.writes.append((self._expr(owner, context), name, binding))
            elif node.type in ("pattern_list", "tuple_pattern", "list_pattern", "tuple", "list"):
                targets = _named(node)
                star = next((i for i, each in enumerate(targets) if each.type == "list_splat_pattern"), len(targets))
                parts = []
                for index, each in enumerate(targets):
                    if index == star:
                        parts += [(child, model.Literal(), False, depth + 1) for child in each.named_children]
                    else:  # past the starred target, positions count from the end
                        position = index - len(targets) if index > star else index
                        item = model.Item(expr, position) if depth < _EXPRESSION else model.Unknown()
                        parts.append((each, item, False, depth + 1))
                stack += reversed(parts)

    # Expressions

    def _expr(self, node, context, depth=0) -> model.Expr:
        if node is None or depth > _EXPRESSION:
            return model.Unknown()

        def inner(child):
            return self._expr(child, context, depth + 1)

        match node.type:
            case "identifier":
                return model.Name(_text(node))
            case "attribute":
                return model.Attribute(
                    inner(node.child_by_field_name("object")), _text(node.child_by_field_name("attribute"))
                )
            case "call":
                function = node.child_by_field_name("function")
                if function.type == "identifier" and _text(function) == "super":
                    if not context.this:
                        return model.Unknown()
                    arguments = node.child_by_field_name("arguments")
                    named = _named(arguments) if arguments else []
                    start = inner(named[0]) if named else model.ClassRef(context.this)
                    return model.Super(context.this, start)
                return model.Invoke(inner(function))
            case "await" | "parenthesized_expression" | "type":
                return inner(_named(node)[0]) if _named(node) else model.Unknown()
            case "assignment":
                return inner(node.child_by_field_name("right"))
            case "named_expression":
                return inner(node.child_by_field_name("value"))
            case "none":
                return model.Nothing()
            case "tuple" | "expression_list":
                return model.TupleOf(tuple(inner(child) for child in _named(node)))
            case "boolean_operator":
                return model.Either((inner(node.child_by_field_name("left")), inner(node.child_by_field_name("right"))))
            case "conditional_expression":
                parts = _named(node)
                return model.Either((inner(parts[0]), inner(parts[-1])))
            case kind if kind in _OPERATORS:
                return model.Operator(tuple(inner(child) for child in _named(node)))
            case "subscript":
                value = inner(node.child_by_field_name("value"))
                sliced = any(child.type == "slice" for child in node.children_by_field_name("subscript"))
                return value if sliced else model.Element(value)
            case kind if kind in _LITERALS:
                return model.Literal()
        return model.Unknown()

    def _annotation(self, node, context, depth=0) -> model.Expr | None:
        """The declared type as a value; None when the annotation names no type we can follow."""
        if node is None or depth > _EXPRESSION:
            return None

        def inner(child):
            return self._annotation(child, context, depth + 1)

        def either(parts):
            found = [inner(part) for part in parts]
            if None in found:
                return None
            found = [each for each in found if not isinstance(each, model.Nothing)]
            if len(found) > 1:
                return model.Either(tuple(found))
            return found[0] if found else model.Nothing()

        match node.type:
            case "type":
                return inner(_named(node)[0])
            case "none":
                return model.Nothing()
            case "identifier" | "attribute":
                return self._type_named(_text(node), context)
            case "string":
                text = _text(node).strip("rRbBuU").strip("\"'")
                text = re.sub(r"^(?:typing\.)?Optional\[(.*)\]$", r"\1", text)
                parts = [part.strip() for part in text.split("|")]
                parts = [part for part in parts if part != "None"]
                return self._type_named(parts[0], context) if len(parts) == 1 else None
            case "union_type":
                return either(_named(node))
            case "binary_operator":
                return either([node.child_by_field_name("left"), node.child_by_field_name("right")])
            case "generic_type":
                named = _named(node)
                if len(named) > 1:
                    return self._generic(named[0], _named(named[1]), context, inner, either)
            case "subscript":
                arguments = node.children_by_field_name("subscript")
                return self._generic(node.child_by_field_name("value"), arguments, context, inner, either)
        return None

    def _type_named(self, name: str, context) -> model.Expr | None:
        if not _DOTTED.fullmatch(name):
            return None
        parts = name.split(".")
        if parts[-1] in _UNTYPED or len(parts) > _EXPRESSION:
            return None
        if parts[-1] == "None":
            return model.Nothing()
        if parts[-1] == "Self":
            return model.InstanceRef(context.this) if context.this else None
        expr = model.Name(parts[0])
        for part in parts[1:]:
            expr = model.Attribute(expr, part)
        return model.TypeOf(expr)

    def _generic(self, head, arguments, context, inner, either) -> model.Expr | None:
        """A generic type: a class of the repository by that name comes before the meaning the name usually has."""
        dotted = _text(head)
        if not _DOTTED.fullmatch(dotted):
            return None
        usual = self._usual_generic(dotted, arguments, context, inner, either)
        if usual is None:
            return None
        first, *rest = dotted.split(".")[:_EXPRESSION]
        named = model.Name(first)
        for part in rest:
            named = model.Attribute(named, part)
        return model.GenericOf(named, usual)

    def _usual_generic(self, dotted, arguments, context, inner, either) -> model.Expr | None:
        name = dotted.rpartition(".")[2]

        def argument(index):
            found = inner(arguments[index]) if index < len(arguments) else None
            return found if found is not None else model.Unknown()

        if name in ("Optional", "Annotated", "Final", "ClassVar", "Required", "NotRequired"):
            return inner(arguments[0]) if arguments else None
        if name == "Union":
            return either(arguments)
        if name in _SEQUENCES:
            return model.CollectionOf(argument(0), argument(0))
        if name in _MAPPINGS:
            return model.CollectionOf(argument(1), model.Unknown())
        if name in ("tuple", "Tuple"):
            if any(_text(each) == "..." for each in arguments):
                return model.CollectionOf(argument(0), argument(0))
            return model.TupleOf(tuple(argument(index) for index in range(len(arguments))))
        return self._type_named(dotted, context)

    # Definitions

    def _on_class_definition(self, node, context, decorators=()):
        name = _text(node.child_by_field_name("name"))
        qualified = context.prefix + name
        definition = self.program.define("class", qualified, self.path, node.start_point[0] + 1, _end(node))
        # its bases see the names of a class body it is written in
        cls = model.Class(definition, context.scope, constructor="__init__", call="__call__", builtins=_OBJECT)
        cls.class_member = "__class__"
        cls.defaults_only = node.parent.type == "decorated_definition"  # a dataclass, or something like one
        cls.decorators = [(self._expr(decorator, context), context.scope) for decorator in decorators]
        superclasses = node.child_by_field_name("superclasses")
        for base in _named(superclasses) if superclasses else []:
            if base.type == "keyword_argument":
                continue
            if base.type == "subscript":
                base = base.child_by_field_name("value")
            cls.given += self._given(base, context)
            if _text(base) == "object":
                continue
            if _text(base).rpartition(".")[2] == "Protocol":
                cls.interface = True
            cls.bases.append(self._expr(base, context))
        self.program.classes.append(cls)
        self._bind(context, name, model.ClassRef(cls))
        scope = model.Scope(self.module, context.outer)
        body = replace(context, scope=scope, home=scope, cls=cls, prefix=qualified + ".")
        self._push([node.child_by_field_name("body")], body)
        self._push([superclasses], context)

    def _on_decorated_definition(self, node, context):
        decorators = [child for child in node.named_children if child.type == "decorator"]
        definition = node.child_by_field_name("definition")
        parts = []
        for decorator in decorators:
            for expr in _named(decorator)[:1]:
                if expr.type == "call":
                    expr = expr.child_by_field_name("function")
                parts.append(expr)
        if definition.type == "function_definition":
            self._function(definition, context, parts)
        else:
            self._on_class_definition(definition, context, parts)
        self._push(decorators, context)

    def _function(self, node, context, decorators=()) -> model.Function:
        """A `def` or a `lambda`."""
        is_lambda = node.type == "lambda"
        name = "<anonymous>" if is_lambda else _text(node.child_by_field_name("name"))
        cls = None if is_lambda else context.cls
        names = [_text(decorator) for decorator in decorators]
        last = {each.rpartition(".")[2] for each in names}
        qualified = context.prefix + name
        kind = "method" if cls else "function"
        definition = self.program.define(kind, qualified, self.path, node.start_point[0] + 1, _end(node))
        if (given := self.literals.pop(node.id, None)) is not None:
            given.append(definition)
        if cls and name in ("__getattr__", "__getattribute__"):
            cls.computed = True  # any name may be answered, one that a base gives included
        function = model.Function(
            definition,
            asynchronous=node.children[0].type == "async",
            accessor=bool(last & {"property", "cached_property"}),
            abstract=any(each.endswith("abstractmethod") for each in last)
            or bool(cls and cls.interface and self._is_stub(node.child_by_field_name("body"))),
            replaced=bool(last & {"singledispatch", "singledispatchmethod"}),
        )
        function.decorators = [
            (self._expr(decorator, context), context.scope)
            for decorator, text in zip(decorators, names, strict=True)
            if text.rpartition(".")[2] not in _KNOWN_DECORATORS
        ]
        self.program.functions.append(function)
        inner = model.Scope(self.module, context.outer)
        body = replace(
            context,
            scope=inner,
            outer=inner,
            home=inner,
            caller=definition,
            prefix=qualified + ".",
            cls=None,
            this=cls or context.this,
            function=function,
            guard=None,
            self_name=None if cls else context.self_name,
        )
        parameters = node.child_by_field_name("parameters")
        body = self._parameters(parameters, context, body, cls, name, last)
        return_type = node.child_by_field_name("return_type")
        declared = self._annotation(return_type, body)
        if declared is not None:
            function.declared = (declared, context.outer)
        if cls:
            # a setter or deleter is not what reading or calling the member reaches, nor is an overload's stub
            if not last & {"setter", "deleter", "overload"}:
                cls.methods.setdefault(name, []).append(function)
                context.scope.bind(name, model.FunctionRef(function))
        elif not is_lambda and "overload" not in last:
            self._bind(context, name, model.FunctionRef(function))
        content = node.child_by_field_name("body")
        if is_lambda:
            function.returns.append((self._expr(content, body), inner))
        self._push([content], body)
        self._push([parameters, return_type], context)  # defaults and annotations run where the `def` does
        return function

    _on_function_definition = _on_lambda = _function

    def _is_stub(self, body) -> bool:
        """Whether a body only declares: a docstring, `...`, `pass` or raising NotImplementedError."""
        for statement in _named(body) if body else []:
            expression = _named(statement)[0].type if statement.type == "expression_statement" else None
            declares = statement.type == "raise_statement" and "NotImplementedError" in _text(statement)
            if not (declares or statement.type == "pass_statement" or expression in ("string", "ellipsis")):
                return False
        return True

    def _parameters(self, parameters, context, body, cls, function_name, decorators) -> _Context:
        for index, parameter in enumerate(_named(parameters) if parameters else []):
            annotation = parameter.child_by_field_name("type")
            name = parameter.child_by_field_name("name")
            if name is None:
                name = parameter if parameter.type != "typed_parameter" else _named(parameter)[0]
            splat = name.type if name.type in ("list_splat_pattern", "dictionary_splat_pattern") else None
            if splat:
                name = _named(name)[0]
            if name.type != "identifier":
                continue
            text = _text(name)
            if index == 0 and cls and "staticmethod" not in decorators:
                of_class = "classmethod" in decorators or function_name in ("__new__", "__init_subclass__")
                body.scope.bind(text, model.ClassRef(cls, True) if of_class else model.InstanceRef(cls))
                body = replace(body, self_name=text)
                continue
            declared = self._annotation(annotation, context)
            if splat:
                item = declared if declared is not None else model.Unknown()
                each = item if splat == "list_splat_pattern" else model.Unknown()
                body.scope.bind(text, model.CollectionOf(item, each), declared=True)
            elif declared is not None:
                body.scope.bind(text, declared, declared=True)
            else:
                body.scope.bind(text, model.Unknown())
        return body

    # Statements

    def _on_assignment(self, node, context):
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        kind = node.child_by_field_name("type")
        declared = self._annotation(kind, context)
        if context.scope is self.module.top and left.type == "identifier" and _text(left) == "__all__":
            self._public(right)
        own = declared is not None
        if own:
            self._target(left, context, declared, declared=True)
        if right is not None and right.type == "lambda":
            self._target(left, context, model.FunctionRef(self._function(right, context, [])), own=own)
            return self._push([left, kind], context)
        if right is not None:
            if context.cls and self._is_enum(context.cls):  # a member of the enum, not its value
                self._target(left, context, model.InstanceRef(context.cls, open=False), declared=True)
            else:
                self._target(left, context, self._expr(right, context), own=own, given=self._given(right, context))
        elif declared is None:  # only annotated, with a type we cannot follow: the name exists, holding nothing
            self._target(left, context, model.Nothing())
        self._push([left, kind, right], context)

    def _public(self, value):
        """`__all__`, when it is one list of strings; anything else leaves the public names unknown."""
        listed = value is not None and value.type in ("list", "tuple") and self.module.public is None
        if listed and all(each.type == "string" for each in _named(value)):
            self.module.public = frozenset(_text(each).strip("rRbBuU").strip("\"'") for each in _named(value))
        else:
            self.module.public_unknown = True

    def _on_augmented_assignment(self, node, context):
        left = node.child_by_field_name("left")
        if context.scope is self.module.top and _text(left) == "__all__":
            self.module.public_unknown = True
        self._target(left, context, model.Unknown())  # one more value, which we do not work out
        self._push(node.named_children, context)

    def _is_enum(self, cls) -> bool:
        names = [base.name for base in cls.bases if isinstance(base, model.Name | model.Attribute)]
        return any(name.endswith(("Enum", "Flag")) for name in names)

    def _on_named_expression(self, node, context):
        name = node.child_by_field_name("name")
        value = node.child_by_field_name("value")
        if context.home is context.scope:
            self._target(name, context, self._expr(value, context), given=self._given(value, context))
        else:  # out of a comprehension, whose own names the value may use
            outside = replace(context, scope=context.home, cls=None)
            self._target(name, outside, model.Unknown())
        self._push([value], context)

    def _comprehension(self, node, context):
        if node.type == "generator_expression" and context.guard:  # it may be consumed after the guard has ended
            context = replace(context, guard=("unclear", context.guard[1]))
        scope = model.Scope(self.module, context.outer)  # a class body's names are not seen inside
        inner = replace(context, scope=scope, outer=scope, cls=None)
        children = _named(node)
        first = next((child for child in children if child.type == "for_in_clause"), None)
        if context.cls and first:  # but for the first iterable, which runs in the class body
            self._target(first.child_by_field_name("left"), inner, model.Unknown())
            self._push([child for child in children if child != first], inner)
            self._push([first.child_by_field_name("right")], context)
        else:
            self._push(children, inner)

    _on_list_comprehension = _on_set_comprehension = _comprehension
    _on_dictionary_comprehension = _on_generator_expression = _comprehension

    def _on_for_statement(self, node, context):
        right = node.child_by_field_name("right")
        self._target(node.child_by_field_name("left"), context, model.Each(self._expr(right, context)))
        self._push(node.named_children, context)

    _on_for_in_clause = _on_for_statement

    def _on_as_pattern(self, node, context):
        values = _named(node)
        alias = node.child_by_field_name("alias")
        if values and alias is not None:
            value = values[0]
            target = _named(alias)[0] if alias.type == "as_pattern_target" and _named(alias) else alias
            parent = node.parent.type
            if parent == "with_item":
                statement = node.parent
                while statement and statement.type != "with_statement":
                    statement = statement.parent
                asynchronous = statement is not None and statement.children[0].type == "async"
                enter = "__aenter__" if asynchronous else "__enter__"
                expr = model.Invoke(model.Attribute(self._expr(value, context), enter))
            elif parent == "except_clause":
                caught = _named(value) if value.type == "tuple" else [value]
                expr = model.Either(tuple(model.Caught(self._expr(each, context)) for each in caught))
            else:
                expr = model.Unknown()
            self._target(target, context, expr)
        self._push(node.named_children, context)

    def _on_try_statement(self, node, context):
        guard = _try_guard(node)
        body = node.child_by_field_name("body")
        guarded = replace(context, guard=guard) if guard else context  # not the handlers, `else` or `finally`
        self._push_pending([(child, guarded if child == body else context) for child in node.named_children])

    def _on_with_statement(self, node, context):
        pending = []
        for child in node.named_children:
            if child.type != "with_clause":
                pending.append((child, context))
                continue
            for item in child.named_children:
                pending.append((item, context))
                if guard := self._suppression(item.child_by_field_name("value"), context):
                    context = replace(context, guard=guard)  # for the later items and the body
        self._push_pending(pending)

    def _suppression(self, node, context) -> tuple[str, int] | None:
        """(fate, line) when a `with` item is `contextlib.suppress` of something."""
        while node is not None and node.type in ("as_pattern", "parenthesized_expression"):
            node = next(iter(_named(node)), None)
        if node is None or node.type != "call":
            return None
        function = node.child_by_field_name("function")
        name = _text(function)
        if name != "contextlib.suppress":
            scope = context.scope
            while scope and name not in scope.names:
                scope = scope.parent
            if not scope or all(binding.expr != _SUPPRESS for binding in scope.names[name]):
                return None
        types = [_text(each) for each in _named(node.child_by_field_name("arguments"))]
        if not types:
            return None
        return "caught" if _EVERY.intersection(types) else "named", node.start_point[0] + 1

    def _on_case_clause(self, node, context):
        """Every capture in a pattern is bound by it."""
        stack = [child for child in _named(node) if child.type == "case_pattern"]
        while stack:
            pattern = stack.pop()
            children = _named(pattern)
            if pattern.type == "dotted_name":
                if len(children) == 1:  # a dotted name is a value, a bare one a capture
                    self._bind(context, _text(pattern), model.Unknown())
                continue
            if pattern.type in ("class_pattern", "keyword_pattern"):
                children = children[1:]  # the class, or the keyword
            elif pattern.type in ("splat_pattern", "as_pattern"):
                for name in children:
                    if name.type == "identifier":
                        self._bind(context, _text(name), model.Unknown())
            stack += children
        self._push(node.named_children, context)

    def _on_import_statement(self, node, context):
        for child in node.children_by_field_name("name"):
            if child.type == "aliased_import":
                module = _text(child.child_by_field_name("name"))
                self._bind(context, _text(child.child_by_field_name("alias")), model.Import(module))
            else:
                head = _text(child).split(".")[0]
                self._bind(context, head, model.Import(head))

    def _on_import_from_statement(self, node, context):
        module = _text(node.child_by_field_name("module_name"))
        for child in node.children_by_field_name("name"):
            alias = child.child_by_field_name("alias") if child.type == "aliased_import" else None
            name = _text(child.child_by_field_name("name") if alias else child)
            self._bind(context, _text(alias) if alias else name, model.Import(module, name))
        if any(child.type == "wildcard_import" for child in node.named_children):
            for name in self.module.top.names:
                self.module.rebound.setdefault(name, len(self.module.stars))
            self.module.stars.append(module)

    def _on_global_statement(self, node, context):
        for name in _named(node):
            self.redirects.setdefault(context.scope, {})[_text(name)] = self.module.top

    def _on_nonlocal_statement(self, node, context):
        for name in _named(node):
            self.redirects.setdefault(context.scope, {})[_text(name)] = None

    def _on_return_statement(self, node, context):
        if context.function:
            values = _named(node)
            expr = self._expr(values[0], context) if values else model.Nothing()
            context.function.returns.append((expr, context.scope))
        self._push(node.named_children, context)

    def _on_yield(self, node, context):
        if context.function:
            context.function.generator = True
        self._push(node.named_children, context)

    def _on_call(self, node, context):
        function = node.child_by_field_name("function")
        if context.scope is self.module.top and _text(function).startswith("__all__."):
            self.module.public_unknown = True
        callee = self._expr(function, context)
        name_node = function
        if function.type == "attribute":
            name_node = function.child_by_field_name("attribute")
        name = _text(name_node) if name_node.type == "identifier" else None
        row, column = name_node.start_point
        fate, line = context.guard or (None, None)
        awaited = _awaited(node) or (context.guard is None and _returned(node))
        settled = _awaited(node) or _returned(node)
        call = model.Call(
            context.scope,
            callee,
            name,
            self.path,
            row + 1,
            column + 1,
            context.caller,
            fate,
            line,
            awaited=awaited,
            settled=settled,
        )
        self.program.calls.append(call)
        arguments, given = node.child_by_field_name("arguments"), context
        outer = node.parent
        while outer.type == "parenthesized_expression":
            outer = outer.parent
        if outer.type != "expression_statement" and not _defers(node):
            for each in _named(arguments):
                if each.type == "keyword_argument":
                    each = each.child_by_field_name("value")
                while each.type == "parenthesized_expression" and _named(each):
                    each = _named(each)[0]
                if each.type == "lambda":
                    self.literals[each.id] = call.callbacks
        if _spawns(node) and (_keeps(node) or not _awaited(node)):  # their errors are not raised here
            given = replace(context, guard=("unclear", node.start_point[0] + 1))
        self._push_pending([(child, given if child == arguments else context) for child in node.named_children])
