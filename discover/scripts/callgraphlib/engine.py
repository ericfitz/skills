"""Infer what each callee is, without knowing the language, and give every call one outcome.

Nothing is guessed: a value that cannot be known is unknown, and unknown absorbs whatever it is combined with.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from tree_sitter import Language, Parser

from callgraphlib import ecmascript, golang, model, python
from callgraphlib.model import Mark

# An extractor module has SUFFIXES {suffix: (language, grammar)}, FAMILY, extract(program, path, tree),
# find_module(program, name, module), is_global(name) and TYPES_ENFORCED, whether
# the language holds a name to its declared type; it may have finish(program) for what needs every file, and
# holds_variable(program, call) for a callee whose value is not to be followed; rewrite(content) giving content of the
# same length that the grammar parses where it does not parse the source; and OPEN_OBJECTS where any object's property
# may be given anything: an outside object's too, and a field may stand in for a method. It may have lose(program, path)
# for a file that is left out, where other files' answers may rest on what that one declares, and
# submodule(program, module, name) where a package has modules under it. package(name) is the package that the
# outside module `name` is of, and GLOBAL_PACKAGES is set where a global stands for what a package would.
EXTRACTORS = (python, golang, ecmascript)

OUTCOMES = ("resolved", "ambiguous", "external", "unresolved")
_NESTING = 1000  # syntax tree levels; a deeper file is left out
# tree-sitter's parser recurses on some nestings, as `{x:{x:` in JavaScript, and crashes at about 87,000 of them on an
# 8 MiB stack, so a file with more brackets open than this is left out unparsed.
# shortcut: every bracket counts, a closing one in a string or comment too, which can hide real depth; read the tokens
# if a file made to hide it matters
_BRACKETS = 10_000
_NOT_BRACKETS = bytes(set(range(256)).difference(b"()[]{}"))
# shortcut: an answer that needs a longer chain of inferences is unknown; raise it when a real repository needs
# that, keeping it well inside Python's recursion limit (each inference takes about eight frames)
_DEPTH = 64
_NO_CYCLE = float("inf")
# shortcut: a graph with more target rows is refused (same-named methods times their calls); the largest measured
# repository has 227,672. Raise it when a real one needs more
_TARGETS = 5_000_000


class TooLarge(BaseException):
    """The build is over one of its limits; the message says which. Not an `Exception`: it may be raised at any
    point of the build, by the caller's timer too, and no handler for what a file trips over may take it."""


_LONGEST_PACKAGE = 300  # characters
_OUTSIDE = (Mark.EXTERNAL, Mark.RESULT, Mark.MEMBER, Mark.INHERITED)


@dataclass(frozen=True)
class Defined:
    """One definition of the repository, or with `dispatch` any of the implementations that may run."""

    functions: tuple[model.Function, ...]
    dispatch: bool = False
    # the interface's methods, whose result types the call has; None: something outside declares it, so none is known
    declares: tuple[model.Function, ...] | None = ()


@dataclass(frozen=True)
class ClassValue:
    cls: model.Class
    open: bool = False


@dataclass(frozen=True)
class Instance:
    cls: model.Class
    open: bool = False
    after: model.Class | None = None  # members are looked up past this class, as `super` does


@dataclass(frozen=True)
class Collection:
    item: object
    each: object


@dataclass(frozen=True)
class Results:
    items: tuple


@dataclass(frozen=True)
class Several:
    options: tuple


def merge(values) -> object:
    """What a name that may hold each of `values` holds."""
    found = {}  # an ordered set
    for value in values:
        for option in value.options if isinstance(value, Several) else (value,):
            if option in (Mark.UNKNOWN, Mark.NO_MEMBER):
                return Mark.UNKNOWN
            if option is Mark.MEMBER:
                option = Mark.RESULT
            if option is not Mark.NOTHING:
                found[option] = None
    found = list(found)
    if not found:
        return Mark.NOTHING
    if len(found) == 1:
        return found[0]
    if Mark.MISSING in found:
        return Mark.UNKNOWN
    if all(value in _OUTSIDE for value in found):
        return Mark.RESULT
    return Several(tuple(found))


def _is_outside(value) -> bool:
    return value in _OUTSIDE or isinstance(value, Collection)


def _is_named(declared: model.Expr) -> bool:
    if isinstance(declared, model.Either):
        return any(map(_is_named, declared.options))
    return isinstance(declared, model.Shaped | model.GenericOf)


def _open_objects(scope) -> bool:
    return getattr(scope.module.extractor, "OPEN_OBJECTS", False)


def _agreed(values) -> object:
    """The one value they all are, else unknown."""
    value = merge(values)
    return Mark.UNKNOWN if isinstance(value, Several) else value


@dataclass
class Graph:
    definitions: list[tuple]  # id, language, kind, name, file, line, end_line
    calls: list[tuple]  # id, caller_id, file, line, column, callee, outcome, reason
    targets: list[tuple]  # call_id, target_id
    languages: dict  # language -> {files, definitions, calls: {outcome: count}}
    skipped: list[tuple[str, str]] = field(default_factory=list)  # file, reason
    syntax_errors: list[str] = field(default_factory=list)
    facts: list[tuple] = field(default_factory=list)  # call_id, package, fate, line
    callbacks: list[tuple] = field(default_factory=list)  # definition_id, call_id


def _too_deep(tree) -> bool:
    cursor, depth = tree.walk(), 0
    while True:
        if cursor.goto_first_child():
            depth += 1
            if depth > _NESTING:
                return True
            continue
        while not cursor.goto_next_sibling():
            if not cursor.goto_parent():
                return False
            depth -= 1


def _too_nested(content) -> bool:
    depth = 0
    for bracket in content.translate(None, _NOT_BRACKETS):
        depth = depth + 1 if bracket in b"([{" else max(depth - 1, 0)
        if depth > _BRACKETS:
            return True
    return False


def _parse(parser, content):
    """`parser.parse(content)` that a signal stops: a handler runs only when the parser calls back into Python, and
    a parse of bytes calls no progress callback. A node's text is read through the same callback, so it gives little
    at a time: each call copies what it gives."""
    try:
        return parser.parse(lambda at, _point: content[at : at + 512], progress_callback=lambda *_: False)
    except SystemError as error:  # what the binding makes of an exception raised while it reads
        raised = error
        while isinstance(raised, SystemError) and raised.__cause__:
            raised = raised.__cause__
        raise raised from None


class Program:
    def __init__(self, files: Mapping[str, bytes], left_out: Iterable[str] = ()):
        """`left_out` are the files of the repository the caller does not give the content of."""
        self.left_out = frozenset(left_out)
        self.files = {**files, **dict.fromkeys(self.left_out, b"")}  # repository path -> content
        # What the extractors fill
        self.modules: dict[str, model.Module] = {}
        self.definitions: list[model.Definition] = []
        self.classes: list[model.Class] = []
        self.calls: list[model.Call] = []
        self.functions: list[model.Function] = []
        self.writes: list[tuple[model.Expr, str, model.Binding]] = []  # through a receiver that is not `self`
        self.cache: dict = {}  # an extractor's own indexes
        self.language = ""  # of the file being extracted
        # Inference
        self._bases: dict = {}  # class -> (its bases in order, the classes an unknown one may be)
        self._subclasses = defaultdict(list)
        self._guessed = defaultdict(list)  # (family, name, static) -> classes with an unknown base of that name
        self._orders: dict = {}  # class -> its `mro`, kept once every class's bases are known
        self._implemented: dict = {}  # interface -> the classes that have its methods
        self._lines: dict = {}  # class -> its `_along`
        self._members: dict = {}  # (class, name, ...) -> (its member, how many inferences deep it went)
        self._rewritten: set = set()  # names written through something outside, so no longer surely outside
        self._shapes: dict = {}  # class -> the names it could implement an interface with
        self._given: dict = {}  # (class, name) -> the methods it surely has by that name, to compare signatures with
        self._answers: dict = {}  # key -> (value, how many inferences deep it went)
        self._cuts: dict = {}  # key -> the deepest budget found too small for it
        self._open: list = []  # keys in progress or in a cycle not yet closed (Tarjan's stack)
        self._lows: dict = {}  # open key -> the lowest position in `_open` it depends on
        self._depth, self._low, self._height, self._cut = 0, _NO_CYCLE, 0, False

    def define(self, kind: str, name: str, file: str, line: int, end_line: int) -> model.Definition:
        definition = model.Definition(len(self.definitions) + 1, self.language, kind, name, file, line, end_line)
        self.definitions.append(definition)
        return definition

    # Building

    def build(self) -> Graph:
        skipped, errors, files = [], [], Counter()
        suffixes = {suffix: (extractor, *how) for extractor in EXTRACTORS for suffix, how in extractor.SUFFIXES.items()}
        for path in sorted(self.files):
            found = suffixes.get(PurePosixPath(path).suffix)
            if not found:
                continue
            extractor, self.language, grammar = found
            lose = getattr(extractor, "lose", lambda program, path: None)
            if path in self.left_out:
                lose(self, path)
                continue
            if _too_nested(self.files[path]):  # before the parser, which it can crash
                skipped.append((path, "too-deep"))
                lose(self, path)
                continue
            parser = Parser(Language(grammar))
            tree = _parse(parser, self.files[path])
            if tree.root_node.has_error and hasattr(extractor, "rewrite"):
                again = _parse(parser, extractor.rewrite(self.files[path]))
                tree = tree if again.root_node.has_error else again
            if _too_deep(tree):
                skipped.append((path, "too-deep"))
                lose(self, path)
                continue
            if not self._extract(extractor, path, tree):
                skipped.append((path, "unreadable"))
                lose(self, path)
                continue
            if tree.root_node.has_error:
                errors.append(path)
            files[self.language] += 1
        for extractor in EXTRACTORS:
            getattr(extractor, "finish", lambda program: None)(self)
        self._link()
        calls, targets = self._resolve()
        languages = {
            language: {
                "files": count,
                "definitions": sum(d.language == language for d in self.definitions),
                "calls": dict.fromkeys(OUTCOMES, 0),
            }
            for language, count in sorted(files.items())
        }
        for call, row in zip(self.calls, calls, strict=True):
            languages[call.caller.language]["calls"][row[6]] += 1
        definitions = [(d.id, d.language, d.kind, d.name, d.file, d.line, d.end_line) for d in self.definitions]
        return Graph(definitions, calls, targets, languages, skipped, errors, *self._facts(calls, targets))

    def _extract(self, extractor, path, tree) -> bool:
        """Fill the model from one file; a file that cannot be extracted leaves nothing behind."""
        filled = (self.definitions, self.classes, self.calls, self.functions, self.writes)
        before = [len(each) for each in filled]
        try:
            extractor.extract(self, path, tree)
        except Exception:  # the source is untrusted: whatever it trips over costs that file, not the build
            for each, length in zip(filled, before, strict=True):
                del each[length:]
            self.modules.pop(path, None)
            return False
        return True

    def _link(self):
        """What is only known once every file is read. Answers given before each step did not see it."""
        bases = {cls: self._read_bases(cls) for cls in self.classes}
        self._bases = bases
        for cls, (entries, maybe) in bases.items():
            for parent in [*entries, *maybe]:
                if isinstance(parent, model.Class):
                    self._subclasses[parent].append(cls)
                elif isinstance(parent, tuple):  # every class of that family and name
                    self._guessed[*parent, cls.static].append(cls)
            for expr in cls.implements:
                named = self.evaluate(expr, cls.scope)
                if isinstance(named, ClassValue):
                    self._subclasses[named.cls].append(cls)
        self._forget()
        written, outside = [], []
        for receiver, name, binding in self.writes:
            value = self.evaluate(receiver, binding.scope)
            for option in value.options if isinstance(value, Several) else (value,):
                if isinstance(option, ClassValue):
                    written.append((option.cls.statics or option.cls, name, binding))
                elif isinstance(option, Instance):
                    written.append((option.cls, name, binding))
                elif _is_outside(option) and _open_objects(binding.scope):
                    outside.append((name, binding))
        for cls, name, binding in written:
            cls.fields.setdefault(name, []).append(binding)
        self._forget()
        # a name written so with what may be the repository's may run it; what is read back by such a name may too
        while added := {
            name
            for name, binding in outside
            if name not in self._rewritten
            and not ((given := self.evaluate(binding.expr, binding.scope)) is Mark.NOTHING or _is_outside(given))
        }:
            self._rewritten |= added
            self._forget()
        wrapped = [
            declaration
            for declaration in (*self.functions, *self.classes)
            if getattr(declaration, "replaced", False)
            or any(self.evaluate(expr, scope) not in _OUTSIDE for expr, scope in declaration.decorators)
        ]
        for declaration in wrapped:
            declaration.wrapped = True
        self._forget()

    def _forget(self):
        self._answers.clear()
        self._cuts.clear()
        self._implemented.clear()
        self._lines.clear()
        self._members.clear()
        self._shapes.clear()
        self._given.clear()

    def _resolve(self) -> tuple[list[tuple], list[tuple]]:
        methods, names = defaultdict(list), defaultdict(set)
        for cls in self.classes:
            family = cls.scope.module.extractor.FAMILY
            for name, functions in cls.methods.items():
                methods[family, name] += [f.definition for f in functions if not f.accessor]
            for name, bindings in cls.attributes.items():  # a function the body gives a name runs as a method does
                methods[family, name] += [
                    b.expr.function.definition for b in bindings if isinstance(b.expr, model.FunctionRef)
                ]
        families = {
            language: extractor.FAMILY for extractor in EXTRACTORS for language, _ in extractor.SUFFIXES.values()
        }
        for definition in self.definitions:
            names[families[definition.language]].add(definition.name.rpartition(".")[2])
        for cls in self.classes:  # a field or a property of that name may be what an outside call returned
            family = cls.scope.module.extractor.FAMILY
            names[family].update(name.partition("\0")[0] for name in (*cls.attributes, *cls.fields))
        calls, targets = [], []
        self.calls = [call for call in self.calls if not self._converts(call)]
        for number, call in enumerate(self.calls, 1):
            family = call.scope.module.extractor.FAMILY
            holds_variable = getattr(call.scope.module.extractor, "holds_variable", None)
            if holds_variable and holds_variable(self, call):
                value = Mark.UNKNOWN
            elif isinstance(call.callee, model.Attribute):
                # asked of the receiver, so that a cycle through the callee itself still leaves a name to go by
                receiver = self.evaluate(call.callee.value, call.scope)
                value = self._member(receiver, call.callee.name, call.scope)
            else:
                value = self.evaluate(call.callee, call.scope)
                if isinstance(call.callee, model.Name) and self._of_a_script(call.callee.name, call.scope):
                    value = merge([value, Mark.EXTERNAL])  # the script may not be loaded
            outcome, reason, reached = self._judge(value)
            if outcome is None:
                if isinstance(call.callee, model.Attribute) and value in (Mark.NO_MEMBER, Mark.MEMBER):
                    # the attribute's name, which may say more than the row's (a Go name of one package)
                    reached = methods.get((family, call.callee.name), [])
                    if isinstance(call.callee.value, model.LiteralThis):
                        reached = reached + self._held(call.callee.value.cls, call.callee.name)
                    if reached:
                        outcome, reason = "ambiguous", "name-only"
                    elif value is Mark.MEMBER and call.name not in names[family]:
                        outcome, reason = "external", "no-such-name"
                    else:
                        outcome, reason = "unresolved", "unknown-receiver"
                else:
                    outcome, reason = "unresolved", "function-value"
            name = call.name
            if isinstance(call.callee, model.Instantiated) and not self.is_definition(call.callee.value, call.scope):
                name = None  # an element of a collection: the name is the collection's
            calls.append((number, call.caller.id, call.file, call.line, call.column, name, outcome, reason))
            found = sorted({d.id for d in reached})
            if len(targets) + len(found) > _TARGETS:
                raise TooLarge(f"the graph has more than {_TARGETS:,} call targets")
            targets += [(number, target) for target in found]
        return calls, targets

    def _facts(self, calls, targets) -> tuple[list[tuple], list[tuple]]:
        """The rows of `call_facts` and `callbacks`, numbered as `_resolve` numbers the calls it leaves in
        `self.calls`."""
        packages = self._packages(
            {
                number: self._package_root(call, reason)
                for (number, *_, outcome, reason), call in zip(calls, self.calls, strict=True)
                if outcome == "external"
            }
        )
        later = {f.definition.id for f in self.functions if f.asynchronous and not f.generator}
        deferred = {number for number, target in targets if target in later}
        iterated = {f.definition.id for f in self.functions if f.generator}
        lazy = {number for number, target in targets if target in iterated}
        inside = {  # the calls that are not known to leave the repository
            (call.file, call.line, call.column)
            for (*_, outcome, _), call in zip(calls, self.calls, strict=True)
            if outcome != "external"
        }
        functions = {f.definition.id: f for f in self.functions}
        reached = defaultdict(list)
        for number, target in targets:
            if target in functions:
                reached[number].append(functions[target])
        ends = set()  # the definitions that can end the process
        # through `resolved` calls only: by every target an interface may reach, much of a repository could
        certain = [(number, target) for number, target in targets if calls[number - 1][6] == "resolved"]
        for extractor in EXTRACTORS:
            ends |= getattr(extractor, "ending", lambda *_: set())(self, certain)
        fatal = {number for number, target in targets if target in ends}
        unsafe = {  # the calls an error is not safely given to: what they run is not known, or can end the process
            (call.file, call.line, call.column)
            for (number, *_, outcome, _), call in zip(calls, self.calls, strict=True)
            if outcome == "unresolved" or number in fatal
        }
        rows, callbacks = [], []
        for number, call in enumerate(self.calls, 1):
            extractor = call.scope.module.extractor
            gives_error = getattr(extractor, "gives_error", lambda _: False)
            # a language whose extractor has `synchronous` defers the error of any call that may give a promise
            synchronous = getattr(extractor, "synchronous", None)
            # no error shows in the syntax, unless what it runs or what it is given to says otherwise
            if call.chained and not (
                call.fate and (any((call.file, *at) in inside for at in call.handed) or gives_error(reached[number]))
            ):
                continue
            fate, line = self._recovered(call) or (call.fate, call.fate_line)
            handed = call.handed
            if fate == "ignored" and call.discarded:  # `_` may have taken something that is no error
                other, named = call.discarded
                declared = reached[number] and not gives_error(reached[number])
                if declared or (named and calls[number - 1][6] == "external"):
                    fate, line, handed = other
            # an error of a function given to a call that may defer is not known to come out of it
            if (
                call.callbacks
                and not call.chained
                and (call.settled or (synchronous(self, call) if synchronous else number not in deferred))
            ):
                callbacks += [(definition.id, number) for definition in call.callbacks]
            if fate == "caught" and any((call.file, *at) in unsafe for at in handed):
                fate = "unclear"
            unheard = not call.awaited
            eager = synchronous and unheard and not synchronous(self, call)
            eager = eager and self._may_promise(call, reached[number])
            if eager or (number in deferred and unheard):
                fate, line = "unclear", line or call.line  # what is around the call does not see its error
            if number in lazy and fate in ("caught", "named"):  # it raises where it is iterated, maybe after the guard
                fate = "unclear"
            package = packages.get(number)
            if package and len(package) > _LONGEST_PACKAGE:  # stored with every call: a long one would fill the disk
                package = None
            if package or fate:
                rows.append((number, package, fate, line if fate else None))
        return rows, sorted(callbacks)

    def _recovered(self, call) -> tuple[str, int] | None:
        """(fate, line) by the first of the call's named handlers that does not raise again; None when all do."""
        for expr, line, promise in call.recoveries:
            value = self.evaluate(expr, call.scope)
            options = value.options if isinstance(value, Several) else (value,)
            does = None
            if promise and not any(isinstance(option, Defined) for option in options):
                does = "takes"  # an outside or unknown name is taken to handle the error
            elif isinstance(value, Defined) and not value.dispatch and len(value.functions) == 1:
                function = value.functions[0]
                does = None if function.wrapped else function.handles if promise else function.recovers
            if does != "raises":
                return "caught" if does == "takes" else "unclear", line
        return None

    def _may_promise(self, call, reached: list[model.Function]) -> bool:
        """Whether what the call gives may be a promise; `reached` are the repository's functions it may run."""
        value = self.evaluate(model.Invoke(call.callee), call.scope)
        if isinstance(value, Mark | Several):  # nothing, too, when a function passes on a promise of nothing
            return value is not Mark.NOTHING or any(
                not isinstance(expr, model.Nothing) for function in reached for expr, _ in function.returns
            )
        if not isinstance(value, Collection):
            return False
        # a declared type that is only a name, as an alias of a promise or an outside one, says nothing of that
        return value.item is Mark.PROMISE or any(f.declared and _is_named(f.declared[0]) for f in reached)

    # The package of an outside call: a walk of its own over what was bound, which changes no answer. A node is
    # (kind, a, b, slot); `slot` says which value is asked for: the value itself (None), result `slot` of several,
    # or an element of it ("in").

    def _package_root(self, call, reason) -> tuple:
        if reason == "inherited" and isinstance(call.callee, model.Attribute):
            return "inherited", self.evaluate(call.callee.value, call.scope), None, None
        return "expr", call.callee, call.scope, None

    def _packages(self, roots: dict) -> dict:
        """For each key of `roots`, the one package its node leads to; none when there is no package or are several.

        Every node is expanded once and takes at most two packages, so the walk is linear however often a name is
        read, and a cycle needs no special case."""
        pending = list(dict.fromkeys(roots.values()))
        seen, before, found, level = set(pending), defaultdict(list), defaultdict(set), []
        for node in pending:  # which grows as it goes
            package, after = self._package_step(*node)
            if package:
                found[node].add(package)
                level.append((node, package))
            for each in after:
                before[each].append(node)
                if each not in seen:
                    seen.add(each)
                    pending.append(each)
        for _ in range(_DEPTH):  # back from the imports, so the nearest come first whatever was asked first
            above = []
            for node, package in level:
                for each in before.get(node, ()):
                    if len(found[each]) < 2 and package not in found[each]:
                        found[each].add(package)
                        above.append((each, package))
            level = above
        return {key: next(iter(found[node])) for key, node in roots.items() if len(found.get(node, ())) == 1}

    def _package_step(self, kind, a, b, slot) -> tuple[str | None, list]:
        """The package a node names itself, and the nodes it leads to."""
        match kind:
            case "expr":
                return self._package_of(a, b, slot)
            case "name":  # `a` is the scope that has the name `b`, or the top of the module that does not
                bindings = self._bindings(model.Name(b), a)
                extractor = a.module.extractor
                if not bindings and getattr(extractor, "GLOBAL_PACKAGES", False) and not a.module.partial:
                    return f"<global>.{b.removeprefix('~')}", []
            case "member":  # `a` is what has the member `b`
                owners = list(a.options if isinstance(a, Several) else (a,))
                for owner in list(owners):  # what a base class gives it too
                    if isinstance(owner, Instance | ClassValue):
                        line = self.mro(owner.cls)[1:]
                        owners += [type(owner)(each) for each in line if isinstance(each, model.Class)]
                bindings = self._held_as(Several(tuple(owners)), b)
            case "inherited":
                options = a.options if isinstance(a, Several) else (a,)
                return None, [("base", o.cls, None, None) for o in options if isinstance(o, Instance | ClassValue)]
            case "base":  # the outside bases of the class `a`, and those of the classes it has in the repository
                after = []
                for expr, scope in [(base, a.scope) for base in a.bases] + [(e.expr, e.scope) for e in a.embeds or []]:
                    value = self.evaluate(expr, scope)
                    if isinstance(value, ClassValue):
                        after.append(("base", value.cls, None, None))
                    elif _is_outside(value):
                        after.append(("expr", expr, scope, None))
                return None, after
        return None, [("expr", binding.expr, binding.scope, slot) for binding in bindings]

    def _package_of(self, expr, scope, slot) -> tuple[str | None, list]:
        def to(*exprs, as_=slot, where=scope):
            return None, [("expr", each, where, as_) for each in exprs]

        match expr:
            case model.Import(module, member):
                extractor = scope.module.extractor
                if extractor.find_module(self, module, scope.module) is None:
                    submodule = f"{module}.{member}"  # `from urllib import request`
                    if submodule in getattr(extractor, "SUBMODULES", ()):
                        return submodule, []
                    return extractor.package(module), []
                return None, [("expr", b.expr, b.scope, slot) for b in self._bindings(expr, scope)]
            case model.Name(name):
                holder = scope
                while holder and name not in holder.names:
                    holder = holder.parent
                return None, [("name", holder or scope.module.top, name, slot)]
            case model.Attribute(value, name):
                extractor = scope.module.extractor
                if (
                    isinstance(value, model.Name)  # `urllib.request` after `import urllib.request`
                    and (submodule := f"{value.name}.{name}") in getattr(extractor, "SUBMODULES", ())
                    and any(b.expr == model.Import(value.name) for b in self._bindings(value, scope))
                    and extractor.find_module(self, value.name, scope.module) is None
                ):
                    return submodule, []
                _, after = to(value, as_=None)
                owner = self.evaluate(value, scope)
                if not isinstance(owner, Mark):
                    after.append(("member", owner, name, slot))
                return None, after
            case model.Invoke(callee) | model.New(callee):
                return self._package_of_result(callee, scope, slot)
            case model.TypeOf(named) | model.Shaped(named) | model.Caught(named) | model.Subclass(named):
                return to(named, as_=None)
            case model.GenericOf(head, outside):
                _, after = to(outside)
                return None, after if slot == "in" else [*after, ("expr", head, scope, None)]
            case model.Awaited(value) | model.PromiseOf(value):
                return to(value)
            case model.Instantiated(value):
                return to(value, as_=slot if self.is_definition(value, scope) else "in")
            case model.Element(value) | model.Each(value):
                return to(value, as_="in")
            case model.Item(value, index):
                return to(value, as_=index)
            case model.Either(options):
                return to(*options)
            case model.TupleOf(items):
                if isinstance(slot, int):
                    return to(*items[slot : slot + 1 or None], as_=None)
                return to(*items, as_=None) if slot == "in" else (None, [])
            case model.CollectionOf(item, each):
                return to(item, each, as_=None) if slot == "in" else (None, [])
        return None, []

    def _package_of_result(self, callee, scope, slot) -> tuple[str | None, list]:
        """A function of the repository is followed through what it declares or returns, anything else through
        what is called."""
        value = self.evaluate(callee, scope)
        options = value.options if isinstance(value, Several) else (value,)
        after, followed = [], False
        for option in options:
            if isinstance(option, Defined):
                for function in option.declares or option.functions:
                    returned = [function.declared] if function.declared else function.returns
                    after += [("expr", expr, where, slot) for expr, where in returned]
            elif not isinstance(option, ClassValue):
                followed = True
        if followed:
            after.append(("expr", callee, scope, None))
        return None, after

    def _of_a_script(self, name, scope) -> bool:
        """Whether a module reaches `name` only as what a script file shares."""
        module = scope.module
        while module.modular and scope:
            if name in scope.names:
                return scope.parent is None and scope is not module.top
            scope = scope.parent
        return False

    def _held(self, cls, name) -> list[model.Definition]:
        """What the values given to the field `name` of `cls` reach, each on its own."""
        values = (self.evaluate(binding.expr, binding.scope) for binding in cls.fields.get(name, []))
        return [definition for value in values for definition in self._judge(value)[2]]

    def _converts(self, call) -> bool:
        """Whether the call is a conversion: what is called is a type that converting is all calling does."""
        value = self.evaluate(call.callee, call.scope)
        options = value.options if isinstance(value, Several) else (value,)
        return all(isinstance(option, ClassValue) and option.cls.converts for option in options)

    def _judge(self, value) -> tuple[str | None, str | None, list[model.Definition]]:
        """(outcome, reason, targets) of calling `value`; the outcome is None when the value does not say."""
        match value:
            case Defined(functions, dispatch):
                reached = [f.definition for f in functions]
                if any(f.wrapped for f in functions):
                    return "ambiguous", "several-values", reached
                return ("ambiguous", "dispatch", reached) if dispatch else ("resolved", None, reached)
            case ClassValue(cls, is_open):
                return self._judge_construction(cls, is_open)
            case Instance(cls) if cls.call:
                method = self.member(value, cls.call)
                if isinstance(method, Defined) or method is Mark.INHERITED:
                    return self._judge(method)
            case Several(options):
                judged = [self._judge(option) for option in options]
                reached = [d for _, _, found in judged for d in found]
                if reached:
                    return "ambiguous", "several-values", reached
                if all(outcome == "external" for outcome, _, _ in judged):
                    return "external", "declared", []
            case Mark.EXTERNAL:
                return "external", "declared", []
            case Mark.INHERITED:
                return "external", "inherited", []
            case Mark.MISSING:
                return "unresolved", "module-not-found", []
        return None, None, []

    def _judge_construction(self, cls, is_open) -> tuple[str, str | None, list[model.Definition]]:
        """Constructing reaches the constructor the repository defines, else the class."""
        subclasses = self.subclasses(cls) if is_open else []
        reached, doubt = [], False
        for each in (cls, *subclasses):
            found, _, rest, wrapped = self._along(each)
            doubt = doubt or wrapped
            owner, outside, unknown = found.get(cls.constructor, rest)
            constructors = owner.methods.get(cls.constructor, []) if owner else []
            reached += [f.definition for f in constructors] or [each.definition]
            doubt = doubt or bool(constructors and (outside or unknown)) or any(f.wrapped for f in constructors)
            line = [c for c in self.mro(each) if isinstance(c, model.Class)]
            # a base that is unknown, or lost with what did not parse, may have the constructor
            hidden = any(self._partial(c) or Mark.UNKNOWN in self._read_bases(c)[0] for c in line)
            doubt = doubt or (hidden and not constructors)
        if subclasses:
            return "ambiguous", "dispatch", reached
        if doubt or len(reached) > 1:
            return "ambiguous", "several-values", reached
        return "resolved", None, reached

    # Inference

    def evaluate(self, expr: model.Expr, scope: model.Scope) -> object:
        return self._infer((expr, scope), lambda: self._evaluate(expr, scope))

    def _infer(self, key, compute) -> object:
        """Answer `key` once. A key on a cycle, or needing a chain past the depth limit, is unknown, however it
        is first reached; so no answer depends on the order of the questions."""
        budget = _DEPTH - self._depth
        if key in self._answers:
            value, height = self._answers[key]
            if height > budget:
                self._cut = True
                return Mark.UNKNOWN
            self._height = max(self._height, height)
            return value
        if key in self._lows:
            self._low = min(self._low, self._lows[key])
            return Mark.UNKNOWN
        if budget <= self._cuts.get(key, 0):
            self._cut = True
            return Mark.UNKNOWN
        position = self._lows[key] = len(self._open)
        self._open.append(key)
        outer_low, outer_height, outer_cut = self._low, self._height, self._cut
        self._low, self._height, self._cut = _NO_CYCLE, 0, False
        self._depth += 1
        value = compute()
        self._depth -= 1
        low, height, cut = self._low, self._height + 1, self._cut
        self._height, self._cut = max(outer_height, height), outer_cut or cut
        if low < position:  # part of a cycle that closes further down the stack
            self._lows[key] = low
            self._low = min(outer_low, low)
            return Mark.UNKNOWN
        self._low = outer_low
        closed = self._open[position:]
        del self._open[position:]
        for each in closed:
            del self._lows[each]
        if low == position:
            self._answers.update(dict.fromkeys(closed, (Mark.UNKNOWN, 0)))
            return Mark.UNKNOWN
        if cut:
            self._cuts[key] = budget
            return Mark.UNKNOWN
        self._answers[key] = (value, height)
        return value

    def _evaluate(self, expr, scope) -> object:
        match expr:
            case model.Unknown():
                return Mark.UNKNOWN
            case model.Nothing():
                return Mark.NOTHING
            case model.Literal():
                return Collection(Mark.UNKNOWN, Mark.UNKNOWN)
            case model.Name(name):
                return self._lookup(name, scope)
            case model.Attribute(value, name):
                return self._property(value, name, scope)
            case model.Invoke(callee):
                return self._result(self.evaluate(callee, scope))
            case model.FunctionRef(function):
                return Defined((function,))
            case model.ClassRef(cls, is_open):
                return ClassValue(cls, is_open)
            case model.Subclass(value):
                return self._subclass(self.evaluate(value, scope))
            case model.InstanceRef(cls, is_open):
                return Instance(cls, is_open)
            case model.Super(cls, start):
                named = self.evaluate(start, scope)
                return Instance(cls, True, named.cls) if isinstance(named, ClassValue) else Mark.UNKNOWN
            case model.Shaped(named):
                value = self._typed(self.evaluate(named, scope))
                return Collection(Mark.UNKNOWN, Mark.UNKNOWN) if value is Mark.EXTERNAL else value
            case model.GenericOf(head, outside):
                named = self.evaluate(head, scope)
                if isinstance(named, ClassValue):
                    return Instance(named.cls, True)
                return self.evaluate(outside, scope) if _is_outside(named) else Mark.UNKNOWN
            case model.New(callee):
                value = self.evaluate(callee, scope)
                return Mark.EXTERNAL if value is Mark.EXTERNAL else self._result(value)
            case model.PromiseOf(value):
                return Collection(Mark.PROMISE, self.evaluate(value, scope))
            case model.Awaited(value):
                return self._awaited(self.evaluate(value, scope))
            case model.Caught(kind):
                return self._caught(self.evaluate(kind, scope))
            case model.Operator(operands):
                values = [self.evaluate(operand, scope) for operand in operands]
                options = [o for v in values for o in (v.options if isinstance(v, Several) else (v,))]
                if any(isinstance(option, ClassValue | Instance) for option in options):
                    return Mark.UNKNOWN
                # the first operand's own method runs, so only that one says the result is from outside
                return Mark.RESULT if _is_outside(values[0]) else Mark.UNKNOWN
            case model.Import(module, member):
                return self._import(module, member, scope.module)
            case model.TypeOf(named):
                return self._typed(self.evaluate(named, scope))
            case model.CollectionOf(item, each):
                return Collection(self.evaluate(item, scope), self.evaluate(each, scope))
            case model.TupleOf(items):
                return Results(tuple(self.evaluate(item, scope) for item in items))
            case model.Item(value, index):
                return self._item(self.evaluate(value, scope), index)
            case model.Element(value):
                return self._element(self.evaluate(value, scope), "item")
            case model.Each(value):
                return self._element(self.evaluate(value, scope), "each")
            case model.Instantiated(value):
                of = self.evaluate(value, scope)
                return of if isinstance(of, Defined | ClassValue) else self._element(of, "item")
            case model.Either(options):
                return merge([self.evaluate(option, scope) for option in options])
        raise TypeError(f"not an expression form: {expr!r}")

    def _member(self, value, name, scope) -> object:
        """`member`, asked from `scope`."""
        options = value.options if isinstance(value, Several) else (value,)
        if name in self._rewritten and _open_objects(scope) and any(_is_outside(option) for option in options):
            return Mark.NO_MEMBER
        return self.member(value, name)

    def _property(self, receiver, name, scope) -> object:
        """A member read and not called. What an outside object holds may be the repository's, so asking it for a
        further member is asking what an outside call returned; a type's name, and a module's, stay declared."""
        value = self.evaluate(receiver, scope)
        found = self._member(value, name, scope)
        kept = name.startswith("~") or isinstance(receiver, model.Import)
        if found is Mark.EXTERNAL and _is_outside(value) and _open_objects(scope) and not kept:
            return Mark.RESULT
        return found

    def _bound(self, bindings) -> object:
        """What bindings give together. A declared type stands alone unless a value that disagrees with it is
        assigned too."""
        declared = merge([self.evaluate(b.expr, b.scope) for b in bindings if b.declared])
        values = [(b, self.evaluate(b.expr, b.scope)) for b in bindings if not b.declared]
        if not any(b.declared for b in bindings):
            return merge([value for _, value in values])
        added = [
            value
            for b, value in values
            if not self._agrees(value, declared, b.own or b.scope.module.extractor.TYPES_ENFORCED)
        ]
        return merge([declared, *added])

    def _agrees(self, value, declared, trusted) -> bool:
        """Whether `value` adds nothing to what `declared` says. A value we know nothing of does not when the
        declaration is `trusted` over it: the language enforces it, or the value is the declaration's own."""
        if isinstance(value, Several):
            return all(self._agrees(option, declared, trusted) for option in value.options)
        if isinstance(value, Mark) and value is not Mark.EXTERNAL:
            return trusted or value is Mark.NOTHING or (value in _OUTSIDE and _is_outside(declared))
        match declared:
            case Several(options):
                return any(self._agrees(value, option, trusted) for option in options)
            case Instance(cls):
                return isinstance(value, Instance) and cls in self.mro(value.cls)
            case Collection() | Mark.EXTERNAL:
                return value is Mark.EXTERNAL or isinstance(value, Collection)
            case Results():
                return isinstance(value, Results | Collection)
        return declared in (Mark.UNKNOWN, Mark.MISSING)

    def _lookup(self, name, scope) -> object:
        each = scope
        while each:
            if name in each.names:
                # a name every file shares may also be written through the global object
                if each.parent is None and name in self._rewritten and _open_objects(each):
                    return Mark.UNKNOWN
                return self._named(each, name)
            each = each.parent
        if scope.module.partial:  # not a builtin either: the declaration may be in what did not parse
            return Mark.UNKNOWN
        # a module with `exports` of its own re-exports by its stars, which brings no name into it
        value = self._starred(scope.module, name) if scope.module.exports is None else None
        if value is not None:
            return value
        if name in self._rewritten and _open_objects(scope):
            return Mark.UNKNOWN
        return Mark.EXTERNAL if scope.module.extractor.is_global(name) else Mark.UNKNOWN

    def _named(self, scope, name) -> object:
        """What `name`, bound in `scope`, holds: a star import further down the module may bind it again."""
        value = self._bound(scope.names[name])
        module = scope.module
        if scope is module.top and name in module.rebound:
            later = self._starred(module, name, module.rebound[name])
            if later is not None:
                return merge([value, later])
        return value

    def _starred(self, module, name, start=0) -> object:
        """What the module's star imports, from the one at `start`, give `name`; None when none of them does."""
        values, outside = [], False
        for star in module.stars[start:]:
            target = module.extractor.find_module(self, star, module)
            if target is None:
                outside = True
            elif target is Mark.MISSING:
                values.append(Mark.MISSING)
            elif target.public_unknown:  # it may or may not be among the names the star takes
                if self._exported(target, name) is not None:
                    values.append(Mark.UNKNOWN)
            elif target.public is not None:
                if name in target.public:
                    value = self._exported(target, name)
                    values.append(Mark.UNKNOWN if value is None else value)
            elif not (target.private and name.startswith(target.private)):
                value = self._exported(target, name)
                if value is not None:
                    values.append(value)
                elif target.partial:
                    values.append(Mark.UNKNOWN)
        if outside:
            values.append(Mark.EXTERNAL)
        return merge(values) if values else None

    def _exported(self, module, name) -> object:
        """The module's attribute `name`, None when it has none."""
        return self._infer(("export", module, name), lambda: self._export(module, name))

    def _export(self, module, name) -> object:
        offered = module.top if module.exports is None else module.exports
        if name in offered.names:
            return self._named(offered, name)
        found = self._submodule(module, name)
        if found is None and module.partial:
            return Mark.UNKNOWN
        if found is not None or (name == "default" and module.exports is not None):  # no star gives a default
            return found
        return self._starred(module, name)

    def _submodule(self, module, name) -> object:
        """The module `name` under the package `module`, in a language that has such; else None."""
        submodule = getattr(module.extractor, "submodule", None)
        return submodule(self, module, name) if submodule else None

    def _import(self, name, member, importer) -> object:
        target = importer.extractor.find_module(self, name, importer)
        if target is None:
            return Mark.EXTERNAL
        if target is not Mark.MISSING and target.value:
            value = self.evaluate(*target.value)
            return value if member in (None, "default") else self.member(value, member)
        if target is Mark.MISSING or member is None:
            return target
        # `from . import x` in the package itself: asking the module again would go round
        value = self._submodule(target, member) if target is importer else self._exported(target, member)
        return Mark.MISSING if value is None else value

    def _typed(self, value) -> object:
        """A value of the type `value` names."""
        match value:
            case ClassValue(cls):
                return Instance(cls, True)
            case Several(options):
                return merge([self._typed(option) for option in options])
            case Mark.EXTERNAL | Mark.MEMBER:
                return Mark.EXTERNAL
            case Mark.MISSING:
                return value
        return Mark.UNKNOWN

    def _subclass(self, value) -> object:
        match value:
            case ClassValue(cls):
                return ClassValue(cls, True)
            case Several(options):
                return merge([self._subclass(option) for option in options])
        return Mark.UNKNOWN  # the type of another value: whatever has the same shape

    def _caught(self, value) -> object:
        match value:
            case ClassValue(cls):
                return Instance(cls, True)
            case Several(options):
                return merge([self._caught(option) for option in options])
            case Results(items):
                return merge([self._caught(item) for item in items])
        return Mark.RESULT if _is_outside(value) else Mark.UNKNOWN

    def _awaited(self, value) -> object:
        match value:
            case Collection(Mark.PROMISE, result):
                return result
            case Several(options):
                return merge([self._awaited(option) for option in options])
        return value

    def _item(self, value, index) -> object:
        match value:
            case Results(items):
                return items[index] if -len(items) <= index < len(items) else Mark.UNKNOWN
            case Collection(_, each):  # unpacking iterates
                return each
            case Several(options):
                return _agreed([self._item(option, index) for option in options])
        return Mark.RESULT if value in _OUTSIDE else Mark.UNKNOWN

    def _element(self, value, which) -> object:
        match value:
            case Collection():
                return getattr(value, which)
            case Results(items):
                return _agreed(items)
            case Several(options):
                return _agreed([self._element(option, which) for option in options])
        return Mark.RESULT if value in _OUTSIDE else Mark.UNKNOWN

    def _result(self, value) -> object:
        """What calling `value` returns."""
        match value:
            case Defined(_, _, None):
                return Mark.UNKNOWN
            case Defined(functions, _, declares):
                return _agreed([self._returned(function) for function in declares or functions])
            case ClassValue(cls, is_open):
                return Instance(cls, is_open)
            case Instance(cls) if cls.call:
                method = self.member(value, cls.call)
                return self._result(method) if isinstance(method, Defined) else Mark.UNKNOWN
            case Several(options):
                return _agreed([self._result(option) for option in options])
        return Mark.RESULT if value in _OUTSIDE else Mark.UNKNOWN

    def _returned(self, function) -> object:
        if function.wrapped:
            return Mark.UNKNOWN
        if function.declared:
            declared = self.evaluate(*function.declared)
            if function.generator or function.declared[1].module.extractor.TYPES_ENFORCED:
                return declared
            # as of a variable: a returned value that is something else is added; an unknown one is not
            returned = [self.evaluate(expr, scope) for expr, scope in function.returns]
            added = [value for value in returned if not self._agrees(value, declared, True)]
            return merge([declared, *added]) if added else declared
        if function.generator:
            return Mark.UNKNOWN
        return _agreed([self.evaluate(expr, scope) for expr, scope in function.returns])

    def member(self, value, name) -> object:
        match value:
            case model.Module():
                found = self._exported(value, name)
                return Mark.UNKNOWN if found is None else found
            case ClassValue(cls, is_open):
                return self._attribute(cls.statics or cls, name, is_open, False)
            case Instance(cls, is_open, after):
                return self._attribute(cls, name, is_open, after)
            case Several(options):
                found = [self.member(option, name) for option in options]
                if all(each in (Mark.EXTERNAL, Mark.MEMBER) for each in found):  # merging would forget it is asked now
                    return Mark.MEMBER if Mark.MEMBER in found else Mark.EXTERNAL
                return merge(found)
            case Collection() | Results() | Mark.EXTERNAL:
                return Mark.EXTERNAL
            case Mark.RESULT | Mark.MEMBER | Mark.INHERITED:
                return Mark.MEMBER
            case Mark.MISSING:
                return value
        return Mark.NO_MEMBER

    # Classes

    def _read_bases(self, cls) -> tuple[list, list]:
        """The bases in order, `Mark.INHERITED` standing for one outside the repository and `Mark.UNKNOWN` for
        one we cannot tell; then the classes that one may be, so that `cls` still counts among their subclasses. A
        (family, name) there stands for every class of the name."""
        if cls in self._bases:
            return self._bases[cls]
        entries, maybe = [], []
        for base in cls.bases:
            value = self.evaluate(base, cls.scope)
            if isinstance(value, ClassValue):
                entries.append(value.cls)
            elif _is_outside(value):
                entries.append(Mark.INHERITED)
            else:
                entries.append(Mark.UNKNOWN)
                if isinstance(value, Several):
                    maybe += [option.cls for option in value.options if isinstance(option, ClassValue)]
                else:
                    maybe += self._named_by(base, cls)
        if classes := self._given_to(cls):
            entries.append(Mark.UNKNOWN)
            maybe += classes
        if cls.static:
            entries, maybe = ([getattr(each, "statics", None) or each for each in line] for line in (entries, maybe))
        return entries, maybe

    def _given_to(self, cls) -> list[model.Class]:
        """The classes given to a call that a base of `cls` is written as, or that made what a base names. Each may
        be a base too: a call may return a class of what it is given."""
        found, seen = {}, set()
        pending = [(base, cls.scope, False) for base in cls.bases] + [(each, cls.scope, True) for each in cls.given]
        while pending:
            expr, scope, given = step = pending.pop()
            if step in seen:
                continue
            seen.add(step)
            if given:
                value = self.evaluate(expr, scope)
                options = value.options if isinstance(value, Several) else (value,)
                found.update(dict.fromkeys(o.cls for o in options if isinstance(o, ClassValue) and o.cls is not cls))
            if isinstance(expr, model.Either):
                pending += [(option, scope, given) for option in expr.options]
            for binding in self._bindings(expr, scope):
                pending.append((binding.expr, binding.scope, given))
                pending += [(each, binding.scope, True) for each in binding.given]
        return list(found)

    def _bindings(self, expr, scope) -> list[model.Binding]:
        """What the name `expr` reads was given: through scopes, imports and the members of modules and classes."""
        match expr:
            case model.Name(name):
                module = scope.module
                while scope and name not in scope.names:
                    scope = scope.parent
                # a module's name may also come, or come again, by a star import, unless it lists its `exports`
                if module.exports is None and (scope is None or scope is module.top):
                    return self._offered(module, name)
                return scope.names[name] if scope else []
            case model.Attribute(value, name):
                return self._held_as(self.evaluate(value, scope), name) + self._beside(value, scope, name)
            case model.Import(module, member):
                target = scope.module.extractor.find_module(self, module, scope.module)
                if isinstance(target, model.Module) and target.value:
                    if member in (None, "default"):
                        return [model.Binding(*target.value, given=target.given)]
                    return self._held_as(self.evaluate(*target.value), member) + self._offered(target, member)
                return self._offered(target, member)
        return []

    def _held_as(self, owner, name) -> list[model.Binding]:
        """What the member `name` of the value `owner` was given, through what is spread into it."""
        found, pending, seen = [], [owner], set()
        for option in pending:  # which grows as it goes
            if isinstance(option, Several):
                pending += option.options
            elif isinstance(option, ClassValue | Instance):  # an object literal is an instance
                cls = option.cls
                if isinstance(option, ClassValue):
                    cls = cls.statics or cls
                if cls not in seen:
                    seen.add(cls)
                    found += [*cls.attributes.get(name, []), *cls.fields.get(name, [])]
                    pending += [self.evaluate(spread, cls.scope) for spread in cls.spreads]
            else:
                found += self._offered(option, name)
        return found

    def _beside(self, value, scope, name) -> list[model.Binding]:
        """What a module that is one value offers by `name` beside it (`module.exports.name = ...`), where `value`
        is that module or a name it was imported as."""
        found = []
        imports = [model.Binding(value, scope)] if isinstance(value, model.Import) else self._bindings(value, scope)
        for binding in imports:
            expr, module = binding.expr, binding.scope.module
            if isinstance(expr, model.Import) and expr.member in (None, "default"):
                target = module.extractor.find_module(self, expr.module, module)
                if isinstance(target, model.Module) and target.value:
                    found += self._offered(target, name)
        return found

    def _offered(self, module, name) -> list[model.Binding]:
        """What others get by `name` from `module` was given, through its star imports."""
        pending, seen, found = [module], set(), []
        for each in pending:  # which grows as it goes
            if not isinstance(each, model.Module) or each in seen:
                continue
            seen.add(each)
            offered, stars = each.top if each.exports is None else each.exports, each.stars
            if name in offered.names:
                found += offered.names[name]
                stars = stars[each.rebound.get(name, len(stars)) :]  # those that may bind it again
            pending += [each.extractor.find_module(self, star, each) for star in stars]
        return found

    def _named_by(self, base, cls) -> list[tuple]:
        """The (family, name) an unresolved base goes by, as it was imported or written; none when it has no name."""
        if not isinstance(base, model.Name | model.Attribute):
            return []
        name, scope = base.name, cls.scope
        while isinstance(base, model.Name) and scope:
            imported = [b.expr.member for b in scope.names.get(base.name, []) if isinstance(b.expr, model.Import)]
            name, scope = next(filter(None, imported), name), scope.parent
        return [(cls.scope.module.extractor.FAMILY, name)]

    def mro(self, cls) -> list:
        """`cls` and its bases in C3 order, with a mark where a base is not a class of the repository. Where the
        order is not exact (among several bases, an unknown one, or branches that leave the repository at
        different classes, which may share an ancestor out there; a hierarchy Python would reject; a cycle),
        `Mark.UNKNOWN` follows `cls`: only what its own body gives is then certain."""
        if cls in self._orders:
            return self._orders[cls]
        orders, started, stack = {}, set(), [cls]
        while stack:  # bases first, without recursion
            each = stack[-1]
            if each in orders or each in self._orders:
                stack.pop()
                continue
            parents = self._read_bases(each)[0]
            if each not in started:
                started.add(each)
                waiting = [p for p in parents if isinstance(p, model.Class) and p not in started]
                if waiting:
                    stack += waiting
                    continue
            stack.pop()
            lines = [
                [p] if isinstance(p, Mark) else self._orders.get(p) or orders.get(p) or [Mark.UNKNOWN] for p in parents
            ]
            orders[each] = self._merged(each, parents, lines)
        if self._bases:
            self._orders.update(orders)
        return orders.get(cls) or self._orders[cls]

    def _merged(self, cls, parents, lines) -> list:
        """The C3 merge. A mark never has to wait: what is outside or unknown constrains no order here."""
        if len(lines) < 2:
            return [cls, *(lines[0] if lines else [])]
        # the classes of each line that have a base outside: one line must hold them all
        leaving = [
            {c for c in line if isinstance(c, model.Class) and Mark.INHERITED in self._read_bases(c)[0]}
            for line in lines
        ]
        exact = set().union(*leaving) in leaving and not any(Mark.UNKNOWN in line for line in lines)
        queues = [*lines, parents]
        at = [0] * len(queues)
        behind = Counter(each for queue in queues for each in queue[1:] if not isinstance(each, Mark))
        order = [cls]
        while heads := [(i, queue[at[i]]) for i, queue in enumerate(queues) if at[i] < len(queue)]:
            found = next(((i, head) for i, head in heads if isinstance(head, Mark) or not behind[head]), None)
            if found is None:  # inconsistent: keep every class, in no particular order
                exact = False
                order += dict.fromkeys(e for i, queue in enumerate(queues) for e in queue[at[i] :] if e not in order)
                break
            first, head = found
            for i in [first] if isinstance(head, Mark) else [i for i, other in heads if other is head]:
                at[i] += 1
                if at[i] < len(queues[i]) and not isinstance(queues[i][at[i]], Mark):
                    behind[queues[i][at[i]]] -= 1
            if head is not order[-1]:
                order.append(head)
        return order if exact else [cls, Mark.UNKNOWN, *order[1:]]

    def _find(self, line, name) -> tuple[model.Class | None, bool, bool]:
        """The first class along `line` whose body gives `name`, and whether an outside or an unknown base is
        ahead of it."""
        outside = unknown = False
        for each in line:
            if each is Mark.INHERITED:
                outside = True
            elif each is Mark.UNKNOWN:
                unknown = True
            elif name in each.attributes or any(not f.own for f in each.methods.get(name, [])):
                return each, outside, unknown
            else:
                unknown = unknown or each.computed or self._partial(each)
        return None, outside, unknown

    def _along(self, cls) -> tuple[dict, dict, tuple, bool]:
        """`mro(cls)` read once: name -> what `_find` answers for it, name -> the fields its classes are given,
        what `_find` answers for any other name, and whether a class of the line is wrapped."""
        if cls in self._lines:
            return self._lines[cls]
        found, fields, own = {}, {}, {}
        outside = unknown = wrapped = False
        for each in self.mro(cls):
            if each is Mark.INHERITED:
                outside = True
            elif each is Mark.UNKNOWN:
                unknown = True
            else:
                wrapped = wrapped or each.wrapped
                for name in (*each.methods, *each.attributes):
                    found.setdefault(name, (each, outside, unknown))
                for name, functions in each.methods.items():
                    if any(f.own for f in functions):
                        own.setdefault(name, (each, outside, unknown))
                unknown = unknown or each.computed
                for name, bindings in each.fields.items():
                    fields.setdefault(name, []).extend(bindings)
                unknown = unknown or self._partial(each)  # for what its body does not give
        along = {**found, **own}, fields, (None, outside, unknown), wrapped
        if self._bases:
            self._lines[cls] = along
        return along

    def _partial(self, cls) -> bool:
        return cls.scope.module.partial

    def subclasses(self, cls) -> list[model.Class]:
        found, seen = [cls], {cls}
        for each in found:  # which grows as it goes
            for sub in (*self._subclasses.get(each, []), *self._guessed_under(each)):
                if sub not in seen:
                    seen.add(sub)
                    found.append(sub)
        return found[1:]

    def _guessed_under(self, cls) -> list[model.Class]:
        """The classes whose unknown base may be `cls`, by its name."""
        key = cls.scope.module.extractor.FAMILY, cls.definition.name.rpartition(".")[2]
        if cls.static:
            return self._guessed.get((*key, True), [])
        static = self._guessed.get((*key, True), []) if cls.statics is None else []  # both sides are this one
        return [*self._guessed.get((*key, False), []), *static]

    def _implementers(self, interface) -> list[model.Class]:
        """The classes of the family that have every method of `interface`, with a signature that may be its own."""
        if interface not in self._implemented:
            wanted, family = self._shape(interface)[0], interface.scope.module.extractor.FAMILY
            found = self._implemented[interface] = []
            agrees, declared = self._signatures(interface)
            for cls in self.classes if wanted else []:
                if cls.interface or family != cls.scope.module.extractor.FAMILY:
                    continue
                names, incomplete = self._shape(cls)
                if (wanted <= names or (incomplete and wanted & names)) and self._satisfies(cls, declared, agrees):
                    found.append(cls)
        return self._implemented[interface]

    def _signatures(self, interface) -> tuple[object, dict]:
        """What compares `interface`'s methods by signature, and those methods; (None, {}) where the language has
        no such rule."""
        agrees = getattr(interface.scope.module.extractor, "agrees", None)
        return agrees, self._flat(interface)[0] if agrees else {}

    def _satisfies(self, cls, declared, agrees) -> bool:
        """Whether no method `cls` surely has for one of `declared` differs from it in signature."""
        for name, wanted in declared.items():
            if (cls, name) not in self._given:
                found, outside, unknown, _ = self._promoted(cls, name)
                # something outside, or unread, may give it from nearer: then nothing is sure
                sure = [] if outside or unknown else found
                self._given[cls, name] = [f for owner in sure for f in self._own(owner, name)]
            given = self._given[cls, name]
            if given and not any(agrees(self, method, each) for method in given for each in wanted):
                return False
        return True

    def _shape(self, cls) -> tuple[set[str], bool]:
        """The method names of `cls`, with open objects also those of fields given something that may be a function;
        and whether an embedded type that cannot be read may add to them."""
        if cls not in self._shapes:
            incomplete = False
            if cls.embeds is not None:
                names, incomplete = self._method_set(cls)
            else:
                line = [each for each in self.mro(cls) if isinstance(each, model.Class)]
                names = {name for each in line for name in each.methods}
                if _open_objects(cls.scope) and not cls.interface:
                    names.update(
                        name
                        for each in line
                        for name, bindings in each.fields.items()
                        if any(b.expr.may_call and not b.declared for b in bindings)
                    )
            self._shapes[cls] = names, incomplete
        return self._shapes[cls]

    def _candidates(self, cls, name) -> list[model.Class]:
        """Every class that what is typed as `cls` may be: itself, its subclasses, and for an interface the
        classes that implement it."""
        found = [cls, *self.subclasses(cls)]
        for each in self.mro(cls):
            if isinstance(each, model.Class) and each.interface and (each is cls or name in each.methods):
                found += self._implementers(each)
        return list(dict.fromkeys(found))

    # Embedding

    def _embedded(self, cls) -> tuple[list[model.Class], bool, bool]:
        """The classes `cls` embeds, and whether one is outside the repository and whether one is unknown."""
        found, outside, unknown = [], False, False
        for binding in cls.embeds:
            value = self.evaluate(binding.expr, binding.scope)
            for option in value.options if isinstance(value, Several) else (value,):
                if isinstance(option, ClassValue):
                    found.append(option.cls)
                elif _is_outside(option):
                    outside = True
                else:
                    unknown = True
        return found, outside, unknown

    def _flat(self, interface) -> tuple[dict, bool, bool]:
        """An interface's method set, name -> methods, those of the interfaces it embeds no deeper than its own;
        and whether it embeds something outside, or unknown."""
        methods, pending = {}, [interface]
        outside = unknown = False
        for each in pending:  # which grows as it goes
            for name, functions in each.methods.items():
                methods.setdefault(name, []).extend(functions)
            embedded, out, unsure = self._embedded(each)
            outside, unknown = outside or out, unknown or unsure or self._partial(each)
            pending += [c for c in embedded if c not in pending]
        return methods, outside, unknown

    def _own(self, cls, name) -> list[model.Function]:
        """The methods `cls` itself has by that name."""
        return (self._flat(cls)[0] if cls.interface else cls.methods).get(name, [])

    def _method_set(self, cls) -> tuple[set, bool]:
        names, pending, incomplete = set(), [cls], False
        for each in pending:  # which grows as it goes
            if each.interface:
                methods, outside, unknown = self._flat(each)
                names.update(methods)
                incomplete = incomplete or outside or unknown
                continue
            names.update(each.methods)
            embedded, outside, unknown = self._embedded(each)
            incomplete = incomplete or outside or unknown or self._partial(each)
            pending += [c for c in embedded if c not in pending]
        return names, incomplete

    def _promoted(self, cls, name) -> tuple[list[model.Class], bool, bool, bool]:
        """The classes at the shallowest depth of embedding that give `name` (twice when two ways lead to one);
        whether something outside, or unknown, may give it from no deeper; and whether an interface on the way
        embeds what cannot be read, so that any implementation may be what runs."""
        level, seen = [cls], set()
        outside = unknown = through = False  # what may give it from nearer than `level`
        beside_outside = beside_unknown = False  # and from the depth of `level`
        while level:
            found = [
                each
                for each in level
                if (self._own(each, name) if each.interface else name in each.methods or name in each.attributes)
            ]
            if found:  # an outside type beside them cannot give it too, or the call would not compile
                return found, outside, unknown, through
            outside, unknown = outside or beside_outside, unknown or beside_unknown
            beside_outside = beside_unknown = False
            seen.update(level)
            below = []
            for each in level:
                if each.interface:
                    _, out, unsure = self._flat(each)
                    outside, unknown, through = outside or out, unknown or unsure, through or out or unsure
                else:
                    embedded, out, unsure = self._embedded(each)
                    beside_outside, beside_unknown = beside_outside or out, beside_unknown or unsure
                    unknown = unknown or self._partial(each)
                    below += [c for c in embedded if c not in seen and below.count(c) < 2]
            level = below
        return [], outside or beside_outside, unknown or beside_unknown, through

    def _embedded_attribute(self, cls, name) -> object:
        """`_attribute` where members are promoted by embedding and nothing overrides: asked of `cls`, and for an
        interface, its own or a promoted one, of every class that implements it."""
        owners, pending = {}, [cls, *(self._implementers(cls) if cls.interface else [])]
        outside = unknown = unread = False
        for each in pending:  # which grows as it goes
            found, out, unsure, through = self._promoted(each, name)
            if each is cls:
                if len(found) > 1 or (found and (out or unsure)):
                    return Mark.NO_MEMBER
                outside, unknown = out, unsure
                if through and not found:  # whatever has the method may be what the interface holds
                    unread = True
                    wanted = set(self._flat(cls)[0]) if cls.interface else set()
                    agrees, declared = self._signatures(cls) if cls.interface else (None, {})
                    for other in self.classes:
                        if other.embeds is None or other.interface:
                            continue
                        names, incomplete = self._method_set(other)
                        may = name in names and (wanted <= names or incomplete) and other not in pending
                        if may and self._satisfies(other, declared, agrees):
                            pending.append(other)
            for owner in found:
                if owner not in owners and owner.interface and owner is not cls:
                    pending += [c for c in self._implementers(owner) if c not in pending]
                owners[owner] = None
        methods = list(dict.fromkeys(f for owner in owners for f in self._own(owner, name)))
        if not methods:
            bindings = [binding for owner in owners for binding in owner.attributes.get(name, [])]
            if bindings:
                return self._bound(bindings)
            if unread:  # "nothing here implements it" rests on every file having been read
                unknown = unknown or any(c.embeds is not None and self._partial(c) for c in self.classes)
            return Mark.INHERITED if outside and not unknown else Mark.NO_MEMBER
        concrete = tuple(f for f in methods if not f.abstract)
        if not concrete:
            return Mark.UNKNOWN
        declares = tuple(f for f in methods if f.abstract)
        if cls.interface or declares or unread:
            return Defined(concrete, True, None if unread else declares)
        return merge([Defined((f,)) for f in concrete])

    def class_named(self, expr, scope) -> model.Class | None:
        value = self.evaluate(expr, scope)
        return value.cls if isinstance(value, ClassValue) else None

    def is_definition(self, expr, scope) -> bool:
        return isinstance(self.evaluate(expr, scope), Defined | ClassValue)

    def is_variable(self, value, name, constants) -> bool:
        """Whether the member `name` of `value` is a field, or a module's name outside `constants`."""
        if isinstance(value, model.Module):
            return name in value.top.names and (value.top, name) not in constants
        if not isinstance(value, ClassValue | Instance):
            return False
        owners = self._promoted(value.cls, name)[0]
        return bool(owners) and not any(self._own(owner, name) for owner in owners)

    def _attribute(self, cls, name, is_open, after) -> object:
        """`_look_up` answered once. An answer that met a cycle or the depth limit is worked out again each time,
        so none depends on the order of the questions, and many calls of one much written field stay cheap."""
        key = cls, name, is_open, after
        if key in self._members:
            value, height = self._members[key]
            if height <= _DEPTH - self._depth:
                self._height = max(self._height, height)
                return value
        outer = self._low, self._height, self._cut
        self._low, self._height, self._cut = _NO_CYCLE, 0, False
        value = self._look_up(cls, name, is_open, after)
        if self._low == _NO_CYCLE and not self._cut:
            self._members[key] = value, self._height
        self._low, self._height = min(outer[0], self._low), max(outer[1], self._height)
        self._cut = outer[2] or self._cut
        return value

    def _look_up(self, cls, name, is_open, after) -> object:
        """A method or field of `cls`, asked of every class the receiver may be (`is_open`), each along its own
        bases. One definition is the answer only when all of them agree and nothing unseen can come first."""
        if cls.embeds is not None:
            return self._embedded_attribute(cls, name)
        owners, fields, attributes = {}, {}, {}
        outside = missed = loose = unsure = wrapped = False
        for each in self._candidates(cls, name) if is_open else [cls]:
            found, given_by, rest, decorated = self._along(each)
            unsure = unsure or rest[1] or rest[2]
            wrapped = wrapped or decorated
            if after:
                line = self.mro(each)
                if after not in line:
                    return Mark.NO_MEMBER
                start = line.index(after) + 1
                # a mark stands as early as what it stands for may be, so it holds past `after` too
                ahead = [mark for mark in (Mark.UNKNOWN, Mark.INHERITED) if mark in line[:start]]
                owner, behind_outside, behind_unknown = self._find([*ahead, *line[start:]], name)
                given = []
            else:
                owner, behind_outside, behind_unknown = found.get(name, rest)
                given = given_by.get(name, [])
            if behind_unknown and not given:
                return Mark.NO_MEMBER
            outside = outside or behind_outside
            fields.update(dict.fromkeys(given))
            if owner:
                owners[owner] = None
                values = owner.attributes.get(name, [])
                attributes.update(dict.fromkeys(values))
                # a body's value is only a default where construction may replace it
                loose = loose or bool(values and (owner.defaults_only or rest[1]))
            elif not behind_outside and not given:
                missed = True
        bindings = [*attributes, *fields]
        values = [self._bound(bindings)] if bindings else []
        if loose and not any(binding.declared for binding in attributes):
            values.append(Mark.UNKNOWN)
        methods = []
        for owner in owners:
            given = owner.methods.get(name, [])
            if after:  # `super` finds what the classes declare, never what each instance is given
                methods += [f for f in given if not f.own]
            else:
                methods += [f for f in given if f.own] or given
        methods = list(dict.fromkeys(methods))
        concrete = tuple(f for f in methods if not f.abstract)
        if any(f.accessor for f in methods):
            values.append(_agreed([self._returned(f) for f in concrete]))
            if outside:
                values.append(Mark.RESULT)
        elif methods:
            if not concrete:
                return Mark.UNKNOWN
            if outside or missed or len(owners) > 1 or len(concrete) < len(methods):
                values.append(Defined(concrete, True))
            else:
                values += [Defined((f,)) for f in concrete]
        if values:
            found = merge(values)
            # a decorator may have put something else there; a base we cannot see may give the name, or set the
            # field, where the repository's own code does not
            doubt = (fields and unsure) or (attributes and outside)
            if wrapped or (doubt and not _is_outside(found)):
                return merge([found, Mark.RESULT])
            return found
        if wrapped:
            return Mark.NO_MEMBER
        if name == cls.class_member:
            return ClassValue(cls, is_open)
        if name in cls.builtins:
            return Mark.EXTERNAL
        return Mark.INHERITED if outside else Mark.NO_MEMBER
