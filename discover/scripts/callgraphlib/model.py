"""The small model every extractor fills: modules, classes, functions, scopes, calls and the expression forms."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Mark(Enum):
    """What inference can say of a value besides a definition."""

    UNKNOWN = "unknown"
    NOTHING = "nothing"  # None: not one of the values a name holds
    EXTERNAL = "external"  # declared outside the repository
    RESULT = "result"  # what an outside call returned
    MEMBER = "member"  # a member of RESULT, asked for just now
    INHERITED = "inherited"  # a member from a base class outside the repository
    NO_MEMBER = "no-member"  # a member of a receiver whose type does not give it
    MISSING = "missing"  # an import that should be in the repository; `find_module` returns it too
    PROMISE = "promise"  # marks the collection that holds what awaiting gives


@dataclass(frozen=True)
class Definition:
    """A row of `definitions`, in column order."""

    id: int
    language: str
    kind: str  # function, method, class or module
    name: str  # qualified in its file
    file: str
    line: int
    end_line: int


# Expression forms. They are frozen so that (expression, scope) is the key of a remembered answer, and an extractor
# keeps them shallow so that hashing one cannot run out of stack.


class Expr:
    """What a piece of source may stand for."""

    may_call = True  # it may stand for something that can be called


@dataclass(frozen=True)
class Unknown(Expr):
    """A parameter or anything else whose value the source does not give."""


@dataclass(frozen=True)
class Nothing(Expr):
    """The empty value (`None`, `null`, `nil`): not one of the things a name holds."""

    may_call = False


@dataclass(frozen=True)
class LiteralThis(Unknown):
    """`this` in an object literal's method. Another object may run it, so no answer rests on the literal, but what
    the literal holds by a called name is one of the candidates."""

    cls: "Class"


@dataclass(frozen=True)
class Literal(Expr):
    """A value of a built-in type written out in the source. Its elements are not followed."""

    may_call = False


@dataclass(frozen=True)
class Name(Expr):
    name: str


@dataclass(frozen=True)
class Attribute(Expr):
    value: Expr
    name: str


@dataclass(frozen=True)
class Invoke(Expr):
    """What calling `callee` returns; constructing is calling a class."""

    callee: Expr


@dataclass(frozen=True)
class FunctionRef(Expr):
    function: "Function"


@dataclass(frozen=True)
class ClassRef(Expr):
    """The class itself. `open` when it may be a subclass, as `cls` may."""

    cls: "Class"
    open: bool = False


@dataclass(frozen=True)
class Subclass(Expr):
    """The class `value` names, or a subclass of it; unknown when `value` is not a class."""

    value: Expr


@dataclass(frozen=True)
class InstanceRef(Expr):
    """`self` or `this`. Not `open` when it can only be this class."""

    cls: "Class"
    open: bool = True


@dataclass(frozen=True)
class Super(Expr):
    """`self` of a method of `cls`, with members looked up after the class `start` names."""

    cls: "Class"
    start: Expr


@dataclass(frozen=True)
class Import(Expr):
    """A module, or one `member` of it."""

    module: str
    member: str | None = None


@dataclass(frozen=True)
class TypeOf(Expr):
    """A value declared to be of the type `type` names."""

    type: Expr


@dataclass(frozen=True)
class Shaped(Expr):
    """A value declared to have a type that does not say whether calling it stays outside: as `TypeOf`, but of an
    outside type only the members are known to be outside."""

    type: Expr


@dataclass(frozen=True)
class GenericOf(Expr):
    """A declared generic type: an instance of the repository's class `head` names, else what `outside` stands
    for when that name is from outside."""

    head: Expr
    outside: Expr


@dataclass(frozen=True)
class Caught(Expr):
    """An exception caught as `type`, which may be an instance of any subclass."""

    type: Expr


@dataclass(frozen=True)
class Operator(Expr):
    """What an operator gives: outside when the first operand is and none is the repository's, else unknown."""

    operands: tuple[Expr, ...]


@dataclass(frozen=True)
class New(Expr):
    """What constructing `callee` gives: an outside class gives a value of its own type."""

    callee: Expr


@dataclass(frozen=True)
class PromiseOf(Expr):
    """A promise of `value`: its members are outside, and awaiting it gives `value`."""

    value: Expr


@dataclass(frozen=True)
class Awaited(Expr):
    """What awaiting `value` gives."""

    value: Expr


@dataclass(frozen=True)
class CollectionOf(Expr):
    """A collection: `item` is what a subscript gives, `each` what iteration gives."""

    item: Expr
    each: Expr


@dataclass(frozen=True)
class TupleOf(Expr):
    """Several results at once."""

    items: tuple[Expr, ...]


@dataclass(frozen=True)
class Item(Expr):
    """Result `index` of an expression that gives several."""

    value: Expr
    index: int


@dataclass(frozen=True)
class Element(Expr):
    """What a subscript of a collection gives."""

    value: Expr


@dataclass(frozen=True)
class Each(Expr):
    """What iterating over a collection gives."""

    value: Expr


@dataclass(frozen=True)
class Instantiated(Expr):
    """`value[...]`, where `value` may be generic: a function or type stays itself, else an element of it."""

    value: Expr


@dataclass(frozen=True)
class Either(Expr):
    options: tuple[Expr, ...]


# Declarations. Each is identified by itself, not by what it holds.


@dataclass(eq=False)
class Module:
    """A file, or a package of files. `extractor` answers the questions that depend on the language."""

    path: str
    extractor: Any  # an extractor module: FAMILY, find_module, submodule, is_global
    package: bool = False  # has submodules
    private: str = ""  # a star import leaves out names with this prefix
    stars: list[str] = field(default_factory=list)
    public: frozenset[str] | None = None  # the names a star import takes, when the module lists them
    public_unknown: bool = False  # it lists them in a way the source does not give
    # name bound here -> the index in `stars` of the first star import after it, which may bind it again
    rebound: dict[str, int] = field(default_factory=dict)
    exports: "Scope | None" = None  # what others can import, where that is not every name of `top`
    value: "tuple[Expr, Scope] | None" = None  # the whole module is this one value
    given: tuple[Expr, ...] = ()  # to the calls in that value
    modular: bool = False  # sees the shared names of script files, which may not be loaded
    partial: bool = False  # a file of it does not parse, so a declaration it lacks may be in what was lost
    top: "Scope" = field(init=False)

    def __post_init__(self):
        self.top = Scope(self)


@dataclass(frozen=True)
class Binding:
    """One thing a name or field is given: a value, or a declared type. `scope` is where its names are looked up."""

    expr: Expr
    scope: "Scope"
    declared: bool = False
    own: bool = False  # the value written in a declaration itself
    given: tuple[Expr, ...] = field(default=(), compare=False)  # to the calls in the written value


@dataclass(eq=False)
class Scope:
    module: Module
    parent: "Scope | None" = None
    names: dict[str, list[Binding]] = field(default_factory=dict)

    def bind(self, name: str, expr: Expr, declared: bool = False):
        self.names.setdefault(name, []).append(Binding(expr, self, declared))


@dataclass(eq=False)
class Function:
    definition: Definition
    declared: tuple[Expr, Scope] | None = None  # the declared return type and where its names are looked up
    returns: list[tuple[Expr, Scope]] = field(default_factory=list)
    accessor: bool = False  # reading the member calls it
    abstract: bool = False  # declares; another definition runs
    # what a type and an interface must share, for `extractor.agrees`; None: not known, or the language has no such rule
    signature: tuple | None = None
    generator: bool = False
    recovers: str | None = None  # as the handler of `catchError`: "takes", "raises" or "unclear"; None: not known
    handles: str | None = None  # the same as the handler of a rejected promise
    asynchronous: bool = False  # calling it only makes what raises when awaited
    decorators: list[tuple[Expr, Scope]] = field(default_factory=list)  # those that may not keep the function
    replaced: bool = False  # a decorator known to put something else in its place
    wrapped: bool = False  # set by the engine: what the name reaches may not be this function
    own: bool = False  # given to each instance, so it hides a method any class of the line declares


@dataclass(eq=False)
class Class:
    definition: Definition
    scope: Scope  # where the bases are looked up
    bases: list[Expr] = field(default_factory=list)
    given: list[Expr] = field(default_factory=list)  # to the call a base is written as: each may be a base
    methods: dict[str, list[Function]] = field(default_factory=dict)
    attributes: dict[str, list[Binding]] = field(default_factory=dict)  # given in the class's body
    fields: dict[str, list[Binding]] = field(default_factory=dict)  # given to an instance, or from outside
    defaults_only: bool = False  # the body's values may be replaced on construction
    class_member: str | None = None  # the member of an instance that is its class
    interface: bool = False  # implemented by every class that has all its methods
    decorators: list[tuple[Expr, Scope]] = field(default_factory=list)  # those that may not keep the class
    wrapped: bool = False  # set by the engine: what the name reaches may not be this class
    implements: list[Expr] = field(default_factory=list)  # may stand in for these, inheriting nothing
    constructor: str | None = None  # the method that constructing runs
    call: str | None = None  # the method that calling an instance runs
    builtins: frozenset[str] = frozenset()  # members every class of the language has
    embeds: list["Binding"] | None = None  # a list: members are promoted from these, by depth, and nothing inherits
    converts: bool = False  # calling the class converts to it, which is not a call
    statics: "Class | None" = None  # the members of the class value, where they are apart from an instance's
    static: bool = False  # this is such a `statics`
    computed: bool = False  # a member's name is computed, so it may replace any that a base gives
    spreads: list[Expr] = field(default_factory=list)  # an object literal's: their members are its own too


@dataclass(frozen=True)
class Call:
    scope: Scope
    callee: Expr
    name: str | None  # the called name; None when the callee is another expression
    file: str
    line: int
    column: int
    caller: Definition
    fate: str | None = None  # what the caller does with an error of this call; None: it passes to its own caller
    fate_line: int | None = None  # of the handler, or of the use
    handed: tuple[tuple[int, int], ...] = ()  # (line, column) of later calls that are given the error
    awaited: bool = False  # its errors arise here: awaited in place, or returned outside any guard
    # handlers given by name, with their lines and whether a promise's: each takes the error before `fate`, unless it
    # raises it again
    recoveries: tuple[tuple[Expr, int, bool], ...] = ()
    dropped: bool = False  # a promise or observable it gives is lost, so its failing reaches nothing that is read
    # no error shows here, so it gets no fact: a link of another call's chain, where its error surfaces or is handled
    # (no fate), or a result used as a plain value (a fate, for when what it runs or is `handed` to shows one after all)
    chained: bool = False
    # the functions written as arguments whose errors may come out of this call; filled as each is defined
    callbacks: list[Definition] = field(default_factory=list, compare=False)
    settled: bool = False  # of one with callbacks: they come out of it whether or not it gives a promise
    # of an `ignored` whose `_` takes the last result: the (fate, line, handed) if that is no error, and whether another
    # name is assigned that is named like one, which decides for an outside call
    discarded: tuple | None = None
