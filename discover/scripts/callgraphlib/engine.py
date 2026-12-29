"""Infer what each callee is, without knowing the language, and give every call one outcome.

Nothing is guessed: a value that cannot be known is unknown, and unknown absorbs whatever it is combined with.
"""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath

from tree_sitter import Language, Parser

from callgraphlib import model, python
from callgraphlib.model import Mark

# An extractor module has SUFFIXES {suffix: (language, grammar)}, FAMILY, extract(program, path, tree),
# find_module(program, name, module), submodule(program, module, name) and is_global(name).
EXTRACTORS = (python,)

OUTCOMES = ("resolved", "ambiguous", "external", "unresolved")
_NESTING = 1000  # syntax tree levels; a deeper file is left out
# shortcut: an answer that needs a longer chain of inferences is unknown; raise it when a real repository needs
# that, keeping it well inside Python's recursion limit (each inference takes about eight frames)
_DEPTH = 64
_NO_CYCLE = float("inf")


_OUTSIDE = (Mark.EXTERNAL, Mark.RESULT, Mark.MEMBER, Mark.INHERITED)


@dataclass(frozen=True)
class Defined:
    """One definition of the repository, or with `dispatch` any of the implementations that may run."""

    functions: tuple[model.Function, ...]
    dispatch: bool = False


@dataclass(frozen=True)
class ClassValue:
    cls: model.Class
    open: bool = False


@dataclass(frozen=True)
class Instance:
    cls: model.Class
    open: bool = False
    after: bool = False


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
    found = []
    for value in values:
        for option in value.options if isinstance(value, Several) else (value,):
            if option in (Mark.UNKNOWN, Mark.NO_MEMBER):
                return Mark.UNKNOWN
            if option is Mark.MEMBER:
                option = Mark.RESULT
            if isinstance(option, Instance) and (twin := replace(option, open=not option.open)) in found:
                found.remove(twin)  # the same class, known exactly in one place only
                option = replace(option, open=True)
            if option is not Mark.NOTHING and option not in found:
                found.append(option)
    collections = [value for value in found if isinstance(value, Collection)]
    if len(collections) > 1:
        found = [value for value in found if not isinstance(value, Collection)]
        found.append(Collection(merge(c.item for c in collections), merge(c.each for c in collections)))
    if not found:
        return Mark.NOTHING
    if len(found) == 1:
        return found[0]
    if Mark.MISSING in found:
        return Mark.UNKNOWN
    if all(value in _OUTSIDE for value in found):
        return Mark.RESULT
    return Several(tuple(found))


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


class Program:
    def __init__(self, files: Mapping[str, bytes]):
        self.files = files  # repository path -> content
        # What the extractors fill
        self.modules: dict[str, model.Module] = {}
        self.definitions: list[model.Definition] = []
        self.classes: list[model.Class] = []
        self.calls: list[model.Call] = []
        self.cache: dict = {}  # an extractor's own indexes
        self.language = ""  # of the file being extracted
        # Inference
        self._bases: dict = {}  # class -> (its bases in the repository, has one outside, has an unknown one)
        self._subclasses = defaultdict(list)
        self._implemented: dict = {}  # interface -> the classes that have its methods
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
            tree = Parser(Language(grammar)).parse(self.files[path])
            if _too_deep(tree):
                skipped.append((path, "too-deep"))
                continue
            if tree.root_node.has_error:
                errors.append(path)
            files[self.language] += 1
            extractor.extract(self, path, tree)
        self._link_classes()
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
        return Graph(definitions, calls, targets, languages, skipped, errors)

    def _link_classes(self):
        bases = {cls: self._read_bases(cls) for cls in self.classes}
        self._bases = bases
        for cls, (parents, _, _) in bases.items():
            for parent in parents:
                self._subclasses[parent].append(cls)
        # answers given before the subclasses were known did not see them
        self._answers.clear()
        self._cuts.clear()
        self._implemented.clear()

    def _resolve(self) -> tuple[list[tuple], list[tuple]]:
        methods, names = defaultdict(list), defaultdict(set)
        for cls in self.classes:
            family = cls.scope.module.extractor.FAMILY
            for name, functions in cls.methods.items():
                methods[family, name] += [f.definition for f in functions if not f.accessor]
        families = {
            language: extractor.FAMILY for extractor in EXTRACTORS for language, _ in extractor.SUFFIXES.values()
        }
        for definition in self.definitions:
            names[families[definition.language]].add(definition.name.rpartition(".")[2])
        calls, targets = [], []
        for number, call in enumerate(self.calls, 1):
            family = call.scope.module.extractor.FAMILY
            if isinstance(call.callee, model.Attribute):
                # asked of the receiver, so that a cycle through the callee itself still leaves a name to go by
                value = self.member(self.evaluate(call.callee.value, call.scope), call.callee.name)
            else:
                value = self.evaluate(call.callee, call.scope)
            outcome, reason, reached = self._judge(value)
            if outcome is None:
                if isinstance(call.callee, model.Attribute) and value in (Mark.NO_MEMBER, Mark.MEMBER):
                    reached = methods.get((family, call.name), [])
                    if reached:
                        outcome, reason = "ambiguous", "name-only"
                    elif value is Mark.MEMBER and call.name not in names[family]:
                        outcome, reason = "external", "no-such-name"
                    else:
                        outcome, reason = "unresolved", "unknown-receiver"
                else:
                    outcome, reason = "unresolved", "function-value"
            calls.append((number, call.caller.id, call.file, call.line, call.column, call.name, outcome, reason))
            targets += [(number, target) for target in sorted({d.id for d in reached})]
        return calls, targets

    def _judge(self, value) -> tuple[str | None, str | None, list[model.Definition]]:
        """(outcome, reason, targets) of calling `value`; the outcome is None when the value does not say."""
        match value:
            case Defined(functions, dispatch):
                reached = [f.definition for f in functions]
                return ("ambiguous", "dispatch", reached) if dispatch else ("resolved", None, reached)
            case ClassValue(cls, is_open):
                subclasses = self.subclasses(cls) if is_open else []
                reached = [d for each in (cls, *subclasses) for d in self._constructors(each)]
                if subclasses:
                    return "ambiguous", "dispatch", reached
                return ("resolved", None, reached) if len(reached) == 1 else ("ambiguous", "several-values", reached)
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

    def _constructors(self, cls) -> list[model.Definition]:
        for each in self.lineage(cls)[0]:
            if cls.constructor in each.methods:
                return [f.definition for f in each.methods[cls.constructor]]
        return [cls.definition]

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
                return self.member(self.evaluate(value, scope), name)
            case model.Invoke(callee):
                return self._result(self.evaluate(callee, scope))
            case model.FunctionRef(function):
                return Defined((function,))
            case model.ClassRef(cls, is_open):
                return ClassValue(cls, is_open)
            case model.InstanceRef(cls, is_open, after):
                return Instance(cls, is_open and not after, after)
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
            case model.Either(options):
                return merge([self.evaluate(option, scope) for option in options])
        raise TypeError(f"not an expression form: {expr!r}")

    def _bound(self, pairs) -> object:
        """What bindings give together: the declared types if there are any, else every value."""
        declared = [pair for pair in pairs if pair[0].declared]
        return merge([self.evaluate(binding.expr, scope) for binding, scope in declared or pairs])

    def _lookup(self, name, scope) -> object:
        each = scope
        while each:
            if name in each.names:
                return self._bound([(binding, each) for binding in each.names[name]])
            each = each.parent
        value = self._starred(scope.module, name)
        if value is not None:
            return value
        return Mark.EXTERNAL if scope.module.extractor.is_global(name) else Mark.UNKNOWN

    def _starred(self, module, name) -> object:
        """What the module's star imports give `name`, None when none of them does."""
        values, outside = [], False
        for star in module.stars:
            target = module.extractor.find_module(self, star, module)
            if target is None:
                outside = True
            elif target is Mark.MISSING:
                values.append(Mark.MISSING)
            elif not (target.private and name.startswith(target.private)):
                value = self._exported(target, name)
                if value is not None:
                    values.append(value)
        if outside:
            values.append(Mark.EXTERNAL)
        return merge(values) if values else None

    def _exported(self, module, name) -> object:
        """The module's attribute `name`, None when it has none."""
        return self._infer(("export", module, name), lambda: self._export(module, name))

    def _export(self, module, name) -> object:
        if name in module.top.names:
            return self._bound([(binding, module.top) for binding in module.top.names[name]])
        found = module.extractor.submodule(self, module, name)
        return found if found is not None else self._starred(module, name)

    def _import(self, name, member, importer) -> object:
        target = importer.extractor.find_module(self, name, importer)
        if target is None:
            return Mark.EXTERNAL
        if target is Mark.MISSING or member is None:
            return target
        if target is importer:  # `from . import x` in the package itself: asking it again would go round
            value = target.extractor.submodule(self, target, member)
        else:
            value = self._exported(target, member)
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

    def _item(self, value, index) -> object:
        match value:
            case Results(items):
                return items[index] if index < len(items) else Mark.UNKNOWN
            case Collection(item):
                return item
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
            case Defined(functions):
                return _agreed([self._returned(function) for function in functions])
            case ClassValue(cls, is_open):
                return Instance(cls, is_open)
            case Instance(cls) if cls.call:
                method = self.member(value, cls.call)
                return self._result(method) if isinstance(method, Defined) else Mark.UNKNOWN
            case Several(options):
                return _agreed([self._result(option) for option in options])
        return Mark.RESULT if value in _OUTSIDE else Mark.UNKNOWN

    def _returned(self, function) -> object:
        if function.declared:
            return self.evaluate(*function.declared)
        if function.generator:
            return Mark.UNKNOWN
        return _agreed([self.evaluate(expr, scope) for expr, scope in function.returns])

    def member(self, value, name) -> object:
        match value:
            case model.Module():
                found = self._exported(value, name)
                return Mark.UNKNOWN if found is None else found
            case ClassValue(cls, is_open):
                return self._attribute(cls, name, is_open, False)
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

    def _read_bases(self, cls) -> tuple[list[model.Class], bool, bool]:
        if cls in self._bases:
            return self._bases[cls]
        parents, outside, unknown = [], False, False
        for base in cls.bases:
            match self.evaluate(base, cls.scope):
                case ClassValue(parent):
                    parents.append(parent)
                case Collection() | Mark.EXTERNAL | Mark.RESULT | Mark.MEMBER | Mark.INHERITED:
                    outside = True
                case _:
                    unknown = True
        return parents, outside, unknown

    def lineage(self, cls) -> tuple[list[model.Class], bool, bool]:
        """`cls` and its bases, a class before its own bases and the bases left to right; then whether any of them
        has a base outside the repository, or one that is unknown."""
        order, seen, outside, unknown = [], set(), False, False
        stack = [(cls, False)]
        while stack:
            each, done = stack.pop()
            if done:
                order.append(each)
            elif each not in seen:
                seen.add(each)
                parents, has_outside, has_unknown = self._read_bases(each)
                outside, unknown = outside or has_outside, unknown or has_unknown
                stack.append((each, True))
                stack += [(parent, False) for parent in parents]
        return order[::-1], outside, unknown

    def subclasses(self, cls) -> list[model.Class]:
        found, seen = [cls], {cls}
        for each in found:  # which grows as it goes
            for sub in self._subclasses.get(each, []):
                if sub not in seen:
                    seen.add(sub)
                    found.append(sub)
        return found[1:]

    def _implementers(self, interface) -> list[model.Class]:
        """The classes of the family that have every method of `interface`."""
        if interface not in self._implemented:

            def has(cls):
                return {name for each in self.lineage(cls)[0] for name in each.methods}

            wanted, family = has(interface), interface.scope.module.extractor.FAMILY
            self._implemented[interface] = [
                cls
                for cls in self.classes
                if wanted and not cls.interface and family == cls.scope.module.extractor.FAMILY and wanted <= has(cls)
            ]
        return self._implemented[interface]

    def _attribute(self, cls, name, is_open, after) -> object:
        """A method or field of `cls`; `is_open` when a subclass may be what is there."""
        line, outside, unknown = self.lineage(cls)
        if after:
            line = line[1:]
        subclasses = self.subclasses(cls) if is_open else []
        owner = next((each for each in line if name in each.methods or name in each.fields), None)
        own = owner.methods.get(name, []) if owner else []
        overrides = [f for each in subclasses for f in each.methods.get(name, [])]
        if is_open and (cls.interface or (owner and owner.interface)):
            for each in self._implementers(cls if cls.interface else owner):
                found = next((c for c in self.lineage(each)[0] if name in c.methods), None)
                overrides += [f for f in (found.methods[name] if found else []) if f not in overrides]
        functions = [*own, *overrides]
        if any(f.accessor for f in functions):
            return _agreed([self._returned(f) for f in functions if not f.abstract])
        fields = []
        if not owner or name in owner.fields:
            fields = [pair for each in (*line, *subclasses) for pair in each.fields.get(name, [])]
        values = [self._bound(fields)] if fields else []
        if functions:
            dispatch = is_open and (bool(overrides) or not owner or any(f.abstract for f in own))
            concrete = tuple(dict.fromkeys(f for f in functions if not f.abstract))
            if not concrete:
                return Mark.UNKNOWN
            values += [Defined(concrete, True)] if dispatch else [Defined((f,)) for f in concrete]
        if values:
            return merge(values)
        if name in cls.builtins:
            return Mark.EXTERNAL
        return Mark.INHERITED if outside and not unknown else Mark.NO_MEMBER
