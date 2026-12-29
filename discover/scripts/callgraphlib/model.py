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


@dataclass(frozen=True)
class Unknown(Expr):
    """A parameter or anything else whose value the source does not give."""


@dataclass(frozen=True)
class Nothing(Expr):
    """The empty value (`None`, `null`, `nil`): not one of the things a name holds."""


@dataclass(frozen=True)
class Literal(Expr):
    """A value of a built-in type written out in the source. Its elements are not followed."""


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
class InstanceRef(Expr):
    """`self`, `this`, or with `after` set `super`: members are looked up past the class's own."""

    cls: "Class"
    open: bool = True
    after: bool = False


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
    top: "Scope" = field(init=False)

    def __post_init__(self):
        self.top = Scope(self)


@dataclass(frozen=True)
class Binding:
    """One thing a name or field is given. A declared type outranks assigned values."""

    expr: Expr
    declared: bool = False


@dataclass(eq=False)
class Scope:
    module: Module
    parent: "Scope | None" = None
    names: dict[str, list[Binding]] = field(default_factory=dict)

    def bind(self, name: str, expr: Expr, declared: bool = False):
        self.names.setdefault(name, []).append(Binding(expr, declared))


@dataclass(eq=False)
class Function:
    definition: Definition
    declared: tuple[Expr, Scope] | None = None  # the declared return type and where its names are looked up
    returns: list[tuple[Expr, Scope]] = field(default_factory=list)
    accessor: bool = False  # reading the member calls it
    abstract: bool = False  # declares; another definition runs
    generator: bool = False


@dataclass(eq=False)
class Class:
    definition: Definition
    scope: Scope  # where the bases are looked up
    bases: list[Expr] = field(default_factory=list)
    methods: dict[str, list[Function]] = field(default_factory=dict)
    fields: dict[str, list[tuple[Binding, Scope]]] = field(default_factory=dict)
    interface: bool = False  # implemented by every class that has all its methods
    constructor: str | None = None  # the method that constructing runs
    call: str | None = None  # the method that calling an instance runs
    builtins: frozenset[str] = frozenset()  # members every class of the language has


@dataclass(frozen=True)
class Call:
    scope: Scope
    callee: Expr
    name: str | None  # the called name; None when the callee is another expression
    file: str
    line: int
    column: int
    caller: Definition
