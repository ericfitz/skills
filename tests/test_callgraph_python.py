# tests/test_callgraph_python.py
import sys
import tracemalloc
from pathlib import Path
from textwrap import dedent

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from callgraphlib import engine, python
from callgraphlib.engine import Program


def build(files):
    return Program({path: dedent(source).encode() for path, source in files.items()}).build()


def graph(files):
    """(file, line, callee) -> (outcome, reason, sorted target names)."""
    built = build(files)
    names = {row[0]: row[3] for row in built.definitions}
    targets = {}
    for call, target in built.targets:
        targets.setdefault(call, []).append(names[target])
    return {
        (file, line, callee): (outcome, reason, sorted(targets.get(id_, [])))
        for id_, _, file, line, _, callee, outcome, reason in built.calls
    }


def calls(source, **others):
    """The calls of `m.py`, as callee -> answer; `others` are further files, `a__b` being `a/b.py`."""
    files = {"m.py": source} | {name.replace("__", "/") + ".py": text for name, text in others.items()}
    return {callee: answer for (file, _, callee), answer in graph(files).items() if file == "m.py"}


def resolved(*names):
    return ("resolved", None, list(names))


def ambiguous(reason, *names):
    return ("ambiguous", reason, sorted(names))


DECLARED = ("external", "declared", [])
INHERITED = ("external", "inherited", [])
NO_SUCH_NAME = ("external", "no-such-name", [])
UNKNOWN_RECEIVER = ("unresolved", "unknown-receiver", [])
FUNCTION_VALUE = ("unresolved", "function-value", [])
MODULE_NOT_FOUND = ("unresolved", "module-not-found", [])


def test_rows_are_in_column_order():
    built = build({"m.py": "class A:\n    def run(self):\n        self.run()\n\nA().run()\n"})
    assert built.definitions == [
        (1, "python", "module", "<module>", "m.py", 1, 5),
        (2, "python", "class", "A", "m.py", 1, 3),
        (3, "python", "method", "A.run", "m.py", 2, 3),
    ]
    assert built.calls == [
        (1, 3, "m.py", 3, 14, "run", "resolved", None),
        (2, 1, "m.py", 5, 5, "run", "resolved", None),  # outermost first
        (3, 1, "m.py", 5, 1, "A", "resolved", None),
    ]
    assert built.targets == [(1, 3), (2, 3), (3, 2)]
    outcomes = {"resolved": 3, "ambiguous": 0, "external": 0, "unresolved": 0}
    assert built.languages == {"python": {"files": 1, "definitions": 3, "calls": outcomes}}
    assert built.skipped == [] and built.syntax_errors == []


def test_scopes_and_definition_names():
    built = build(
        {
            "m.py": """
            def outer():
                def inner():
                    pass
                inner()
                f = lambda: inner()
                f()

            class A:
                def run(self):
                    run()
            """
        }
    )
    assert [row[3] for row in built.definitions] == [
        "<module>",
        "outer",
        "outer.inner",
        "outer.<anonymous>",
        "A",
        "A.run",
    ]
    # the class scope is not visible to the method
    assert [row[5:] for row in built.calls] == [
        ("inner", "resolved", None),
        ("inner", "resolved", None),
        ("f", "resolved", None),
        ("run", "unresolved", "function-value"),
    ]


def test_builtins_and_outside_imports_are_declared():
    found = calls(
        """
        import os, numpy as np
        from typing import cast

        def go(x: str, y: list[int]):
            print(os.path.join("a", "b"))
            np.zeros(3)
            cast(int, 1)
            "".join([])
            x.strip()
            y.append(1)
        """
    )
    assert found == dict.fromkeys(["print", "join", "zeros", "cast", "strip", "append"], DECLARED)


def test_a_parameter_or_expression_is_a_function_value():
    found = calls(
        """
        def go(callback, table):
            callback()
            table["x"]()
        """
    )
    assert found == {"callback": FUNCTION_VALUE, None: FUNCTION_VALUE}


def test_unknown_receiver_and_name_only():
    found = calls(
        """
        class A:
            def run(self): pass
        class B:
            def run(self): pass

        def go(thing):
            thing.run()
            thing.walk()
        """
    )
    assert found == {"run": ambiguous("name-only", "A.run", "B.run"), "walk": UNKNOWN_RECEIVER}


def test_name_only_with_one_target_stays_ambiguous():
    found = calls("class A:\n    def run(self): pass\n\ndef go(thing):\n    thing.run()\n")
    assert found == {"run": ambiguous("name-only", "A.run")}


def test_what_an_outside_call_returned():
    found = calls(
        """
        import logging

        class A:
            def close(self): pass

        log = logging.getLogger()
        log.debug("x")
        log.close()
        handler = log.handler
        handler.flush()
        handler()
        """
    )
    assert found["debug"] == NO_SUCH_NAME
    assert found["flush"] == NO_SUCH_NAME
    assert found["close"] == ambiguous("name-only", "A.close")
    assert found["handler"] == FUNCTION_VALUE


def test_inherited_from_an_outside_base():
    found = calls(
        """
        import unittest

        class T(unittest.TestCase):
            def go(self):
                self.assertTrue(1)
                self.helper()
                super().setUp()
                self.client.get()
                self.go()

            def __init__(self):
                super().__init__()
                super().go()

        class P:
            def go(self):
                self.__init__()
                self.missing()
        """
    )
    assert found["assertTrue"] == found["setUp"] == INHERITED
    assert found["helper"] == INHERITED
    assert found["get"] == NO_SUCH_NAME
    assert found["__init__"] == DECLARED  # object's own, for P
    assert found["missing"] == UNKNOWN_RECEIVER


def test_dispatch():
    found = calls(
        """
        import abc

        class Base:
            def run(self): pass
            def stop(self): pass
            def go(self):
                self.run()
                self.stop()
                self.extra()

        class Child(Base):
            def run(self): pass
            def extra(self): pass

        class Port(abc.ABC):
            @abc.abstractmethod
            def send(self): pass
            @abc.abstractmethod
            def recv(self): pass

        class Tcp(Port):
            def send(self): pass

        def use(port: Port):
            port.send()
            port.recv()
            Base().run()
            made = Child()
            made.stop()
        """
    )
    assert found["send"] == ambiguous("dispatch", "Tcp.send")
    assert found["recv"] == FUNCTION_VALUE  # nothing in the repository implements it
    assert found["extra"] == ambiguous("dispatch", "Child.extra")
    assert found["stop"] == resolved("Base.stop")


def test_overridden_method_and_exact_instance():
    source = """
    class Base:
        def run(self): pass
        def go(self):
            self.run()

    class Child(Base):
        def run(self):
            super().run()

    def use():
        Base().run()
    """
    answers = [answer for (_, _, callee), answer in graph({"m.py": source}).items() if callee == "run"]
    assert answers == [ambiguous("dispatch", "Base.run", "Child.run"), resolved("Base.run"), resolved("Base.run")]


def test_protocol_is_implemented_by_method_set():
    found = calls(
        """
        from typing import Protocol

        class Store(Protocol):
            def get(self): ...
            def put(self): ...

        class Memory:
            def get(self): pass
            def put(self): pass

        class Half:
            def get(self): pass

        def use(store: Store):
            store.get()
        """
    )
    assert found["get"] == ambiguous("dispatch", "Memory.get")


def test_method_resolution_order():
    found = calls(
        """
        class A:
            def m(self): pass
        class B(A): pass
        class C(A):
            def m(self): pass
        class D(B, C): pass
        D().m()
        """
    )
    assert found["m"] == resolved("C.m")


def test_several_values():
    found = calls(
        """
        try:
            from fast import parse
        except ImportError:
            def parse(): pass

        try:
            import simplejson
        except ImportError:
            simplejson = None

        def one(): pass
        def two(): pass

        def go(flag):
            parse()
            simplejson.loads("")
            pick = one if flag else two
            pick()
        """
    )
    assert found["parse"] == ambiguous("several-values", "parse")
    assert found["loads"] == DECLARED  # None is not one of the values
    assert found["pick"] == ambiguous("several-values", "one", "two")


def test_one_unknown_value_makes_the_name_unknown():
    found = calls(
        """
        def one(): pass

        def go(flag, other):
            pick = one
            if flag:
                pick = other
            pick()
        """
    )
    assert found == {"pick": FUNCTION_VALUE}


def test_fields_and_declared_types():
    found = calls(
        """
        from dataclasses import dataclass

        class Client:
            def send(self): pass

        class Other:
            def send(self): pass

        @dataclass
        class Job:
            client: Client
            queue: "list[Client]"
            index: dict[str, Client]

            def go(self, key):
                self.client.send()
                self.queue[0].send()
                self.index[key].send()

        class Lazy:
            def __init__(self, client: Client):
                self.client = None
                self.held = client

            def set(self):
                self.client = Client()

            def go(self):
                self.client.send()
                self.held.send()
                self.held = None

        def go(job: Job):
            for client in job.queue:
                client.send()
            for key in job.index:
                key.send()
            Job(1, [], {}).go("x")
        """
    )
    assert found["send"] == ambiguous("name-only", "Client.send", "Other.send")  # the dict's keys, last
    assert found["Job"] == resolved("Job")
    assert found["go"] == resolved("Job.go")


def test_each_receiver_of_a_field():
    source = """
    class Client:
        def send(self): pass

    class Other:
        def send(self): pass

    class Lazy:
        def __init__(self, client: Client, index: dict[str, Client]):
            self.client = None
            self.held = client
            self.index = index

        def set(self):
            self.client = Client()

        def go(self, key):
            self.client.send()
            self.held.send()
            self.index[key].send()
            for each in self.index:
                pass
    """
    answers = [answer for (_, _, callee), answer in graph({"m.py": source}).items() if callee == "send"]
    assert answers == [resolved("Client.send")] * 3


def test_return_values():
    found = calls(
        """
        class A:
            def run(self): pass
        class B:
            def run(self): pass

        def make():
            return A()

        def either(flag):
            if flag:
                return A()
            return B()

        def maybe(flag):
            if flag:
                return None
            return B()

        def declared(x) -> "Optional[B]":
            return x

        def pair() -> tuple[A, B]: ...

        def go():
            make().run()
            a, b = pair()
            b.run()

        def two():
            maybe(1).run()

        def three():
            declared(1).run()

        def four():
            either(1).run()
        """
    )
    assert found["run"] == ambiguous("name-only", "A.run", "B.run")  # `either` does not agree, the last one
    assert found["make"] == resolved("make")
    by_line = graph({"m.py": "class A:\n    def run(self): pass\ndef make():\n    return A()\nmake().run()\n"})
    assert by_line[("m.py", 5, "run")] == resolved("A.run")


def test_each_way_to_a_return_type():
    source = """
    class A:
        def run(self): pass
    class B:
        def run(self): pass

    def make():
        return A()

    def maybe(flag):
        if flag:
            return None
        return B()

    def declared(x) -> "Optional[B]":
        return x

    def pair() -> tuple[A, B]: ...

    make().run()
    a, b = pair()
    b.run()
    maybe(1).run()
    declared(1).run()
    """
    answers = [answer for (_, _, callee), answer in graph({"m.py": source}).items() if callee == "run"]
    assert answers == [resolved("A.run"), resolved("B.run"), resolved("B.run"), resolved("B.run")]


def test_properties_classmethods_and_with():
    found = calls(
        """
        class Conn:
            def query(self): pass

        class Pool:
            @property
            def conn(self) -> Conn: ...

            @conn.setter
            def conn(self, value): pass

            @classmethod
            def shared(cls):
                return cls()

            def __enter__(self):
                return self

            def __call__(self): pass

        def go():
            Pool().conn.query()
            with Pool.shared() as pool:
                pool.conn.query()
            pool()
        """
    )
    assert found["query"] == resolved("Conn.query")
    assert found["cls"] == resolved("Pool")
    assert found["shared"] == resolved("Pool.shared")
    assert found["pool"] == resolved("Pool.__call__")


def test_constructor_targets_and_except():
    found = calls(
        """
        class Error(Exception):
            def __init__(self, why): pass
            def render(self): pass

        class Sub(Error): pass

        try:
            Sub(1)
        except Error as e:
            e.render()
        """
    )
    assert found == {"Sub": resolved("Error.__init__"), "render": resolved("Error.render")}


def test_enum_members_are_instances():
    found = calls(
        """
        from enum import Enum

        class Color(Enum):
            RED = "r"
            def paint(self): pass

        Color.RED.paint()
        """
    )
    assert found == {"paint": resolved("Color.paint")}


def test_global_assignment_reaches_the_module_name():
    found = calls(
        """
        class Client:
            def send(self): pass

        client = None

        def init():
            global client
            client = Client()

        def go():
            client.send()
        """
    )
    assert found["send"] == resolved("Client.send")


def test_relative_imports_and_reexports():
    files = {
        "pkg/__init__.py": "from .impl import run\nfrom . import tools\nfrom .stars import *\n",
        "pkg/impl.py": "def run(): pass\n",
        "pkg/tools.py": "def fix(): pass\n",
        "pkg/stars.py": "def shine(): pass\ndef _hidden(): pass\n",
        "pkg/sub/mod.py": "from .. import run, tools, shine, _hidden\nfrom ..impl import run as again\n"
        "run()\ntools.fix()\nshine()\n_hidden()\nagain()\n",
        "main.py": "import pkg\nimport pkg.impl\nfrom pkg import *\n"
        "pkg.run()\npkg.impl.run()\npkg.tools.fix()\npkg.nothing()\nshine()\n",
    }
    found = graph(files)
    mod = {callee: answer for (file, _, callee), answer in found.items() if file == "pkg/sub/mod.py"}
    assert mod == {
        "run": resolved("run"),
        "fix": resolved("fix"),
        "shine": resolved("shine"),
        "_hidden": MODULE_NOT_FOUND,
        "again": resolved("run"),
    }
    main = [answer for (file, _, _), answer in found.items() if file == "main.py"]
    assert main == [resolved("run"), resolved("run"), resolved("fix"), FUNCTION_VALUE, resolved("shine")]


def test_missing_modules_and_names():
    found = calls(
        """
        from . import nothing
        from pkg.gone import thing
        from pkg import absent
        import pkg.lost as lost

        nothing()
        thing.run()
        absent()
        lost.run()
        """,
        pkg__here="",
    )
    assert found == {"nothing": MODULE_NOT_FOUND, "run": MODULE_NOT_FOUND, "absent": MODULE_NOT_FOUND}


def test_absolute_import_order():
    files = {
        "a/util.py": "def f(): pass\n",
        "a/b/util.py": "def f(): pass\n",
        "a/b/near.py": "import util\nutil.f()\n",
        "a/b/c/above.py": "import util\nutil.f()\n",
        "other/twice.py": "import util\nutil.f()\n",
        "other/once.py": "import only\nonly.f()\n",
        "lib/only.py": "def f(): pass\n",
        "lib/json.py": "def f(): pass\n",
        "other/std.py": "import json\njson.f()\n",
    }
    built = build(files)
    file_of = {row[0]: row[4] for row in built.definitions}
    targets = {call: file_of[target] for call, target in built.targets}
    got = {row[2]: targets.get(row[0], row[7]) for row in built.calls}
    assert got == {
        "a/b/near.py": "a/b/util.py",
        "a/b/c/above.py": "a/b/util.py",
        "other/twice.py": "module-not-found",
        "other/once.py": "lib/only.py",
        "other/std.py": "declared",  # a standard library name is not looked for across the repository
    }


def test_a_star_import_from_outside_may_supply_the_name():
    found = calls(
        """
        from outside import *
        from helpers import *

        here()
        there()
        """,
        helpers="def here(): pass\n",
    )
    assert found == {"here": ambiguous("several-values", "here"), "there": DECLARED}


def test_mutual_recursion_and_cyclic_inheritance_end():
    files = {
        "a.py": """
        from b import B, pong

        class A(B):
            def go(self):
                self.walk()

        def ping(n):
            x = pong(n)
            x.go()
            return pong(n)
        """,
        "b.py": """
        from a import A, ping

        class B(A):
            pass

        def pong(n):
            return ping(n)

        node = node.parent
        node.go()
        """,
    }
    found = graph(files)
    assert found[("a.py", 6, "walk")] == UNKNOWN_RECEIVER
    assert found[("a.py", 10, "go")] == ambiguous("name-only", "A.go")
    assert found[("b.py", 11, "go")] == ambiguous("name-only", "A.go")


def test_the_result_does_not_depend_on_file_order():
    files = {
        "a.py": "from b import g\ndef f(n):\n    if n:\n        return g(n)\n    return A()\nclass A:\n"
        "    def run(self): pass\nf(1).run()\n",
        "b.py": "from a import f, A\ndef g(n):\n    if n:\n        return f(n)\n    return A()\ng(1).run()\n",
    }
    forward = build(files)
    backward = build(dict(reversed(files.items())))
    assert (forward.definitions, forward.calls, forward.targets) == (
        backward.definitions,
        backward.calls,
        backward.targets,
    )
    # both functions of the cycle answer alike, whichever is asked first
    assert [row[6] for row in forward.calls if row[5] == "run"] == ["ambiguous", "ambiguous"]


def test_a_long_chain_answers_the_same_however_it_is_reached():
    chain = "class A:\n    def run(self): pass\nx0 = A()\n" + "".join(f"x{i} = x{i - 1}\n" for i in range(1, 100))
    near_first = graph({"m.py": chain + "x20.run()\nx99.run()\n"})
    far_first = graph({"m.py": chain + "x99.run()\nx20.run()\n"})
    assert near_first[("m.py", 103, "run")] == far_first[("m.py", 104, "run")] == resolved("A.run")
    assert near_first[("m.py", 104, "run")] == far_first[("m.py", 103, "run")] == ambiguous("name-only", "A.run")


def test_calls_around_a_syntax_error_are_recorded():
    source = "def f(): pass\nf()\nx = = )\nf()\n"
    built = build({"m.py": source})
    assert [(row[3], row[6]) for row in built.calls] == [(2, "resolved"), (4, "resolved")]
    assert built.syntax_errors == ["m.py"]


def test_a_deeply_nested_file_is_left_out():
    deep = "x = " + "[" * 3000 + "]" * 3000 + "\n"
    built = build({"deep.py": deep, "m.py": "import deep\ndeep.f()\n"})
    assert built.skipped == [("deep.py", "too-deep")]
    assert built.languages["python"]["files"] == 1
    assert [row[7] for row in built.calls] == ["module-not-found"]


def test_long_chains_within_the_depth_limit_end():
    chain = "a" + ".b()" * 400
    nested = "f(" * 400 + ")" * 400
    built = build({"m.py": f"x = {chain}\nx.c()\n{nested}\n"})
    assert built.skipped == [] and len(built.calls) == 801


def test_a_member_of_either_of_two_outside_values_is_outside():
    found = calls(
        """
        import os

        def parse(): pass

        def go(raw: dict):
            data = raw.get("cats") or {}
            data.pop("x")
            data.parse()
            (os.sep or "").strip()
        """
    )
    assert found["pop"] == NO_SUCH_NAME
    assert found["parse"] == UNKNOWN_RECEIVER  # the repository has the name, but no method of it
    assert found["strip"] == DECLARED  # both are of declared types


def test_a_field_declared_with_a_type_we_cannot_follow():
    found = calls(
        """
        from typing import Callable

        class Other:
            def hook(self): pass

        class A:
            hook: Callable

            def go(self):
                self.hook()
        """
    )
    assert found == {"hook": FUNCTION_VALUE}


# `resolved` means nothing else can run. Each case: source, callee, the answers for the calls of that name in order.
CASES = {
    "mixin ahead of the base in a subclass": (
        """
        class Base:
            def save(self): pass
        class Repo(Base):
            def go(self):
                self.save()
        class Mixin:
            def save(self): pass
        class Full(Mixin, Repo): pass
        """,
        "save",
        [ambiguous("dispatch", "Base.save", "Mixin.save")],
    ),
    "cooperative super": (
        """
        class B:
            def save(self): pass
        class M(B):
            def save(self):
                super().save()
        class O(B):
            def save(self): pass
        class C(M, O): pass
        """,
        "save",
        [ambiguous("dispatch", "B.save", "O.save")],
    ),
    "super in a mixin that has no base": (
        """
        class M:
            def setup(self):
                super().setup()
        class B:
            def setup(self): pass
        class C(M, B): pass
        """,
        "setup",
        [ambiguous("dispatch", "B.setup")],
    ),
    "a sibling supplies what an outside base may": (
        """
        import unittest
        class Mixin(unittest.TestCase):
            def go(self):
                self.helper()
        class A:
            def helper(self): pass
        class C(Mixin, A): pass
        """,
        "helper",
        [ambiguous("dispatch", "A.helper")],
    ),
    "an instance field wins over a subclass method": (
        """
        class Base:
            def __init__(self):
                self.run = self.fast
            def fast(self): pass
        class Child(Base):
            def run(self): pass
        Child().run()
        """,
        "run",
        [ambiguous("several-values", "Base.fast", "Child.run")],
    ),
    "a subclass field overrides the method": (
        """
        class Base:
            def hook(self): pass
            def go(self):
                self.hook()
        def other(): pass
        class Child(Base):
            def __init__(self):
                self.hook = other
        """,
        "hook",
        [ambiguous("several-values", "Base.hook", "other")],
    ),
    "an outside base ahead": (
        """
        import threading
        class Runner:
            def run(self): pass
        class A(threading.Thread, Runner): pass
        A().run()
        """,
        "run",
        [ambiguous("dispatch", "Runner.run")],
    ),
    "an outside constructor ahead": (
        """
        import threading
        class Runner:
            def __init__(self): pass
        class A(threading.Thread, Runner): pass
        A()
        """,
        "A",
        [ambiguous("several-values", "Runner.__init__")],
    ),
    "a base from try/except": (
        """
        try:
            from fast import Base
        except ImportError:
            class Base:
                def run(self): pass
                def go(self):
                    self.run()
        class C(Base):
            def run(self): pass
        """,
        "run",
        [ambiguous("dispatch", "Base.run", "C.run")],
    ),
    "a declared parameter given another value": (
        """
        class Repo:
            def walk(self): pass
        def go(root: str):
            root = Repo()
            root.walk()
        """,
        "walk",
        [ambiguous("several-values", "Repo.walk")],
    ),
    "a declared type and a value that disagrees": (
        """
        class A:
            def run(self): pass
        class B:
            def run(self): pass
        x: A
        x = B()
        x.run()
        """,
        "run",
        [ambiguous("several-values", "A.run", "B.run")],
    ),
    "a declared type and values that agree": (
        """
        class A:
            def run(self): pass
        class B(A): pass
        def go(x: A, other):
            x = B()
            x = None
            x.run()
        """,
        "run",
        [resolved("A.run")],
    ),
    "self.__class__": (
        """
        class A:
            def make(self):
                self.__class__.build()
            @staticmethod
            def build(): pass
        """,
        "build",
        [resolved("A.build")],
    ),
    "calling self.__class__": (
        "class A:\n    def make(self):\n        self.__class__()\n",
        "__class__",
        [resolved("A")],
    ),
    "a write through another receiver": (
        """
        def default(): pass
        def other(): pass
        class A:
            def __init__(self):
                self.hook = default
        a = A()
        a.hook = other
        a.hook()
        """,
        "hook",
        [ambiguous("several-values", "default", "other")],
    ),
    "a method replaced on the class": (
        """
        def other(): pass
        class A:
            def run(self): pass
        A.run = other
        A().run()
        """,
        "run",
        [ambiguous("several-values", "A.run", "other")],
    ),
    "a write to a subclass of an outside class": (
        """
        import argparse
        def work(): pass
        class S(argparse.Namespace): pass
        s = S()
        s.handler = work
        s.handler()
        """,
        "handler",
        [ambiguous("several-values", "work")],
    ),
    "a dataclass default is not the value": (
        """
        from dataclasses import dataclass
        from typing import Callable
        def noop(): pass
        @dataclass
        class Job:
            done: Callable = noop
            def go(self):
                self.done()
        """,
        "done",
        [FUNCTION_VALUE],
    ),
    "a capture of a class pattern": (
        """
        def handler(): pass
        def go(v):
            match v:
                case Box(handler):
                    handler()
        """,
        "handler",
        [FUNCTION_VALUE],
    ),
    "a capture of a keyword pattern": (
        """
        def handler(): pass
        def go(v):
            match v:
                case Box(fn=handler):
                    handler()
        """,
        "handler",
        [FUNCTION_VALUE],
    ),
    "a decorator of the repository": (
        """
        def other(): pass
        def swap(f):
            return other
        @swap
        def run(): pass
        run()
        """,
        "run",
        [ambiguous("several-values", "run")],
    ),
    "a decorator of unknown origin": (
        "def go(swap):\n    @swap\n    def run(): pass\n    run()\n",
        "run",
        [ambiguous("several-values", "go.run")],
    ),
    "singledispatch": (
        "from functools import singledispatch\n@singledispatch\ndef show(x): pass\nshow(1)\n",
        "show",
        [ambiguous("several-values", "show")],
    ),
    "an outside decorator keeps the function": (
        "import functools\n@functools.lru_cache(maxsize=1)\ndef run(): pass\nrun()\n",
        "run",
        [resolved("run")],
    ),
    "a comprehension does not see class names": (
        """
        def f(): pass
        class A:
            def f(self): pass
            x = [f() for _ in range(3)]
        """,
        "f",
        [resolved("f")],
    ),
    "but its first iterable does": (
        "class A:\n    def f(): pass\n    x = [1 for _ in f()]\n",
        "f",
        [resolved("A.f")],
    ),
    "a walrus in a comprehension": (
        """
        def pick(): pass
        def go(items):
            [pick := each for each in items]
            pick()
        """,
        "pick",
        [FUNCTION_VALUE],
    ),
    "nonlocal reaches past the parent": (
        """
        def one(): pass
        def a(other):
            x = one
            def b():
                def c():
                    nonlocal x
                    x = other
            x()
        """,
        "x",
        [FUNCTION_VALUE],
    ),
    "super with a class named": (
        """
        class A:
            def run(self): pass
        class B(A):
            def run(self): pass
        class C(B):
            def run(self):
                super(B, self).run()
        """,
        "run",
        [resolved("A.run")],
    ),
    "positions after a starred target": (
        """
        class A:
            def run(self): pass
        class B:
            def run(self): pass
        def make():
            return A(), A(), A(), B()
        x, *mid, last = make()
        last.run()
        """,
        "run",
        [resolved("B.run")],
    ),
    "unpacking a mapping gives its keys": (
        """
        class A:
            def run(self): pass
        def go(d: dict[str, A]):
            a, b = d
            a.run()
        """,
        "run",
        [ambiguous("name-only", "A.run")],
    ),
    "a Protocol method with a body": (
        """
        from typing import Protocol
        class P(Protocol):
            def helper(self):
                return 1
            def go(self):
                self.helper()
        class X(P): pass
        class Y(P):
            def helper(self): pass
        """,
        "helper",
        [ambiguous("dispatch", "P.helper", "Y.helper")],
    ),
    "augmented assignment": (
        "def one(): pass\ndef go(extra):\n    h = one\n    h += extra\n    h()\n",
        "h",
        [FUNCTION_VALUE],
    ),
    "a repository generic named like a builtin one": (
        """
        from typing import Generic, TypeVar
        T = TypeVar("T")
        class Collection(Generic[T]):
            def add(self): pass
        def go(c: Collection[int]):
            c.add()
        """,
        "add",
        [resolved("Collection.add")],
    ),
    "an operator on a repository instance": (
        """
        class V:
            def __neg__(self): return self
            def norm(self): pass
        (-V()).norm()
        """,
        "norm",
        [ambiguous("name-only", "V.norm")],
    ),
    "a caught outside class may be a subclass": (
        """
        class E(Exception):
            def render(self): pass
        try:
            pass
        except Exception as e:
            e.render()
        """,
        "render",
        [ambiguous("name-only", "E.render")],
    ),
    "a walrus in a function": (
        """
        class A:
            def run(self): pass
        def go(x: A, make):
            if (x := make()):
                x.run()
        """,
        "run",
        [ambiguous("name-only", "A.run")],
    ),
    "the order is C3": (
        """
        class A:
            def m(self): pass
        class B:
            def m(self): pass
        class X(A, B): pass
        class Y(X, A): pass
        Y().m()
        """,
        "m",
        [resolved("A.m")],
    ),
    "an order Python rejects": (
        """
        class A:
            def m(self): pass
        class B(A): pass
        class X(A, B): pass
        X().m()
        """,
        "m",
        [ambiguous("name-only", "A.m")],
    ),
    "branches that leave at different classes": (
        """
        import ext
        class C:
            def m(self): pass
        class L(ext.Base, C):
            pass
        class R(ext.Base):
            def m(self): pass
        class X(L, R): pass
        X().m()
        """,
        "m",
        [ambiguous("name-only", "C.m", "R.m")],
    ),
    "super past an outside base listed early": (
        """
        import ext
        class Top:
            def m(self): pass
        class L(ext.Base, Top): pass
        class R(Top):
            def go(self):
                super().m()
        class X(L, R): pass
        """,
        "m",
        [ambiguous("dispatch", "Top.m")],
    ),
    "a function the body names is found by name": (
        """
        class A:
            run = lambda self: 1
        def go(x):
            x.run()
        """,
        "run",
        [ambiguous("name-only", "A.<anonymous>")],
    ),
    "a parameter assigned an unknown value": (
        """
        class A:
            def walk(self): pass
        def go(x: A, other):
            x = other
            x.walk()
        """,
        "walk",
        [ambiguous("name-only", "A.walk")],
    ),
    "an outside type assigned an unknown value": (
        """
        class Repo:
            def walk(self): pass
        def go(root: str, table):
            root = table["x"]
            root.walk()
        """,
        "walk",
        [ambiguous("name-only", "Repo.walk")],
    ),
    "a declaration's own unknown value": (
        """
        class A:
            def run(self): pass
        def go(make):
            x: A = make()
            x.run()
        """,
        "run",
        [resolved("A.run")],
    ),
    "a field assigned an unknown value later": (
        """
        class A:
            def run(self): pass
        class S:
            def __init__(self):
                self.a: A = make()
            def set(self, a):
                self.a = a
            def go(self):
                self.a.run()
        """,
        "run",
        [ambiguous("name-only", "A.run")],
    ),
    "a conditional field over an outside base": (
        """
        import threading
        def work(): pass
        class S(threading.Thread):
            def __init__(self, fast):
                if fast:
                    self.run = work
        S(False).run()
        """,
        "run",
        [ambiguous("several-values", "work")],
    ),
    "a subclass's field over an outside base": (
        """
        import threading
        def work(): pass
        class Base(threading.Thread):
            def go(self):
                self.run()
        class Child(Base):
            def __init__(self):
                self.run = work
        """,
        "run",
        [ambiguous("several-values", "work")],
    ),
    "a subclass's attribute, its sibling over an outside base": (
        """
        import ext
        class Base:
            def go(self):
                self.handle()
        class Child(Base):
            handle = lambda self: 1
        class Other(Base, ext.Thing): pass
        """,
        "handle",
        [ambiguous("several-values", "Child.<anonymous>")],
    ),
    "a class under a repository decorator": (
        """
        def swap(cls): return cls
        @swap
        class A:
            def run(self): pass
        A()
        """,
        "A",
        [ambiguous("several-values", "A")],
    ),
    "an instance of a class under an unknown decorator": (
        """
        @registry
        class A:
            def run(self): pass
        A().run()
        """,
        "run",
        [ambiguous("several-values", "A.run")],
    ),
    "a subclass of a decorated class": (
        """
        def swap(cls): return cls
        @swap
        class A:
            def run(self): pass
        class B(A): pass
        B().run()
        """,
        "run",
        [ambiguous("several-values", "A.run")],
    ),
    "a class under an outside decorator": (
        """
        import functools
        @functools.total_ordering
        class A:
            def run(self): pass
        A().run()
        """,
        "run",
        [resolved("A.run")],
    ),
}


@pytest.mark.parametrize(("source", "callee", "expected"), CASES.values(), ids=list(CASES))
def test_nothing_else_can_run(source, callee, expected):
    found = graph({"m.py": source})
    assert [answer for (_, _, name), answer in found.items() if name == callee] == expected


def test_an_operand_on_the_right_does_not_prove_the_result_outside():
    found = calls("class A:\n    def walk(self): pass\ndef go(root):\n    (root / 'x').open()\n")
    assert found["open"] == UNKNOWN_RECEIVER


def test_an_unknown_base_ahead_is_not_resolved_past():
    found = graph(
        {
            "a/mixins.py": "class Fast:\n    def run(self): pass\n",
            "b/mixins.py": "class Fast:\n    def run(self): pass\n",
            "c/m.py": "from mixins import Fast\nclass Slow:\n    def run(self): pass\n"
            "class C(Fast, Slow): pass\nC().run()\n",
        }
    )
    assert found[("c/m.py", 5, "run")] == ambiguous("name-only", "Fast.run", "Fast.run", "Slow.run")


def test_a_class_with_an_unresolved_base_still_counts_as_a_subclass():
    found = graph(
        {
            "a/base.py": "class Base:\n    def run(self): pass\n    def go(self):\n        self.run()\n",
            "b/base.py": "x = 1\n",
            "c/m.py": "from base import Base as Parent\nclass C(Parent):\n    def run(self): pass\n",
        }
    )
    assert found[("a/base.py", 4, "run")] == ambiguous("dispatch", "Base.run", "C.run")


@pytest.mark.parametrize(
    ("listed", "expected"),
    [
        ("['other']", DECLARED),
        ("['open']", resolved("open")),
        ("['other'] + extra", FUNCTION_VALUE),
        ("['other']\n__all__.append('open')", FUNCTION_VALUE),
    ],
)
def test_a_star_import_honors_all(listed, expected):
    helpers = f"__all__ = {listed}\ndef other(): pass\ndef open(p): pass\n"
    assert calls("from helpers import *\nopen('x')\n", helpers=helpers)["open"] == expected


def test_a_package_does_not_look_in_itself_for_an_absolute_import():
    found = graph(
        {
            "top/pkg/__init__.py": "",
            "top/pkg/logging.py": "def getLogger(): pass\n",
            "top/pkg/sub/__init__.py": "",
            "top/pkg/sub/m.py": "import logging\nimport near\nlogging.getLogger()\nnear.f()\n",
            "top/near.py": "def f(): pass\n",
            "top/pkg/near.py": "def f(): pass\n",
        }
    )
    assert found[("top/pkg/sub/m.py", 3, "getLogger")] == DECLARED
    built = build(
        {
            "p/__init__.py": "",
            "p/near.py": "def f(): pass\n",
            "p/m.py": "import near\nnear.f()\n",
            "near.py": "def f(): pass\n",
        }
    )
    assert [row[4] for row in built.definitions if row[0] == built.targets[0][1]] == ["near.py"]


@pytest.mark.parametrize(
    "source",
    [
        "nonlocal x\nx = 1\n",
        'with as`",\n "",l[:',
        "(" * 900 + "a" + ",)" * 900 + " = f()\na()\n",
        "[" * 900 + "a" + "]" * 900 + " = f()\na()\n",
    ],
    ids=["nonlocal at module level", "broken with", "deep tuple target", "deep list target"],
)
def test_no_source_makes_the_build_raise(source):
    built = Program({"m.py": source.encode()}).build()  # as written: dedenting would change it
    assert built.skipped == []


def test_a_file_that_cannot_be_extracted_is_left_out_whole(monkeypatch):
    real = python.extract

    def fail_late(program, path, tree):
        real(program, path, tree)
        if path == "bad.py":
            raise ValueError("anything")

    monkeypatch.setattr(python, "extract", fail_late)
    built = build({"bad.py": "class A:\n    def run(self): pass\nA().run()\n", "m.py": "import bad\nbad.f()\n"})
    assert built.skipped == [("bad.py", "unreadable")]
    assert [row[4] for row in built.definitions] == ["m.py"]
    assert [row[7] for row in built.calls] == ["module-not-found"]
    assert built.languages["python"]["files"] == 1


def test_a_star_import_after_a_definition_may_rebind_it():
    found = graph(
        {
            "m.py": "def f(): pass\nfrom helpers import *\nfrom helpers import *\nf()\n",
            "helpers.py": "def f(): pass\n",
            "n.py": "from helpers import *\ndef f(): pass\nf()\n",
        }
    )
    assert found[("m.py", 4, "f")] == ambiguous("several-values", "f", "f")
    assert found[("n.py", 3, "f")] == resolved("f")  # the definition comes later, so it is the one


def test_an_enforced_type_wins_over_an_unknown_value(monkeypatch):
    monkeypatch.setattr(python, "TYPES_ENFORCED", True)  # as for a compiled language
    found = calls("class A:\n    def walk(self): pass\ndef go(x: A, other):\n    x = other\n    x.walk()\n")
    assert found["walk"] == resolved("A.walk")


def test_what_a_file_that_does_not_parse_may_have_declared():
    found = graph(
        {
            "base.py": """
            class Base:
                def run(self): pass
            """,
            "broken.py": """
            from base import Base
            class Sub(Base):
                def own(self): pass
                def run(self:
            def f(:
            """,
            "m.py": """
            from broken import Sub, gone
            def g(s: Sub):
                s.own()
                s.run()
            """,
        }
    )
    answers = {callee: answer for (file, _, callee), answer in found.items() if file == "m.py"}
    assert answers == {"own": resolved("Sub.own"), "run": ambiguous("name-only", "Base.run")}


def test_a_name_missing_from_a_file_that_does_not_parse_is_not_a_builtin():
    assert calls("print()\ndef f(:\n")["print"] == FUNCTION_VALUE


def test_an_import_of_a_file_the_caller_left_out_is_not_outside():
    built = Program({"m.py": b"import big\nbig.run()\n"}, left_out=["big.py"]).build()
    assert [row[6:] for row in built.calls] == [("unresolved", "module-not-found")]


def test_a_module_is_not_the_outside_module_it_is_named_for():
    files = {
        "utils/__init__.py": "",
        "utils/yaml.py": "import yaml\ndef safe_load(path):\n    return yaml.safe_load(path)\n",
        "m.py": "from utils.yaml import safe_load\nsafe_load(1)\n",
    }
    found = graph(files)
    assert found["utils/yaml.py", 3, "safe_load"] == DECLARED
    assert found["m.py", 2, "safe_load"] == resolved("safe_load")


@pytest.mark.parametrize("hook", ["__getattr__", "__getattribute__"])
def test_a_class_that_answers_for_any_name(hook):
    found = calls(
        f"""
        import ext
        class Inner:
            def foo(self): pass
        class Wrapper(ext.Base):
            def {hook}(self, name): return getattr(self._inner, name)
            def own(self): pass
        Wrapper().foo()
        Wrapper().own()
        """
    )
    assert found["foo"] == ambiguous("name-only", "Inner.foo")
    assert found["own"] == resolved("Wrapper.own")


@pytest.mark.parametrize(
    "base",
    [
        "with_trace(Base)",
        "six.with_metaclass(Meta, Base)",
        "outer(with_trace(Base))",
        "six.mix(get_base())",
        "six.mix(Base if six else Meta)",
        "six.mix((Base))",
        "six.mix(Base or Meta)",
    ],
)
def test_what_a_base_written_as_a_call_is_given_may_be_a_base(base):
    found = calls(
        f"""
        import six
        def with_trace(cls): return cls
        def outer(cls): return cls
        def get_base(): return Base
        class Meta(type): pass
        class Base:
            def foo(self): pass
            def only(self): pass
            def bar(self): self.foo()
        class A({base}):
            def foo(self): pass
        A().only()
        """
    )
    assert found["foo"] == ambiguous("dispatch", "A.foo", "Base.foo")
    assert found["only"] == ambiguous("name-only", "Base.only")


@pytest.mark.parametrize(
    ("returned", "expected"),
    [
        ("Store()", resolved("Store.save")),
        ("self.cached", resolved("Store.save")),
        ("None", resolved("Store.save")),
        ("FakeStore()", ambiguous("name-only", "FakeStore.save", "Store.save")),
    ],
)
def test_a_return_type_is_checked_against_what_is_returned(returned, expected):
    found = calls(
        f"""
        class Store:
            def save(self): pass
        class FakeStore:
            def save(self): pass
        class Factory:
            def make(self) -> Store:
                return {returned}
        Factory().make().save()
        """
    )
    assert found["save"] == expected


def test_an_unknown_base_is_looked_for_in_its_own_language():
    files = {
        "web/base.ts": "export class Base { save() {} go() { this.save(); } }\n",
        "py/models.py": "from gone import Base\nclass User(Base):\n    def save(self): pass\n",
        "gone/x.py": "",
    }
    assert graph(files)["web/base.ts", 1, "save"] == resolved("Base.save")


def test_too_many_targets_are_refused(monkeypatch):
    source = "class A:\n    def m(self): pass\nclass B:\n    def m(self): pass\ndef f(x):\n    x.m()\n    x.m()\n"
    monkeypatch.setattr(engine, "_TARGETS", 4)
    assert len(build({"m.py": source}).targets) == 4
    monkeypatch.setattr(engine, "_TARGETS", 3)
    with pytest.raises(engine.TooLarge, match="targets"):
        build({"m.py": source})


def peak(files) -> int:
    tracemalloc.start()
    try:
        build(files)
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_bases_of_one_unknown_name_do_not_each_list_all_the_others():
    assert peak({"a.py": "class B(q.B): pass\n" * 3000}) < 40_000_000


@pytest.mark.parametrize(
    "made",
    [
        "Base = declarative_base(cls=CustomBase)",
        "Mixed = ext.mix(CustomBase)\nBase = Mixed",
        "Base = ext.mix(CustomBase).using(Other)",
        "Base = ext.mix(Other).using(CustomBase)",
        "from made import Base",
        "import made\nBase = made.Base",
        "from made import *",
        "from two import *",
        "from pkg import *",
        "from listed import *",
        "Base = None\nfrom made import *",
        "from other import *\nfrom made import *",
        "class DB:\n    Model = ext.mix(CustomBase)\ndb = DB()\nBase = db.Model",
        "class Holder:\n    from made import Base\nBase = Holder().Base",
        "if (Base := ext.mix(CustomBase)):\n    pass",
        "kept = (Base := ext.mix(CustomBase))",
    ],
)
def test_a_base_that_is_a_name_made_by_a_call(made):
    source = """
import ext
from ext import declarative_base
from custom import CustomBase
class Other: pass
MADE
class User(Base):
    def label(self): pass
User().describe()
""".replace("MADE", made)
    files = {
        "m.py": source,
        "custom.py": "class CustomBase:\n    def describe(self): self.label()\n    def label(self): pass\n",
        "made.py": "import ext\nfrom custom import CustomBase\nBase = ext.mix(base=CustomBase)\n",
        "two.py": "Base = None\nfrom made import *\n",
        "pkg/__init__.py": "from made import *\n",
        "listed.py": "from made import Base\n__all__ = ['Base']\n",
        "other.py": "Base = object\n",
    }
    found = graph(files)
    assert found["custom.py", 2, "label"] == ambiguous("dispatch", "CustomBase.label", "User.label")
    line = source.split("\n").index("User().describe()") + 1
    assert found["m.py", line, "describe"] == ambiguous("name-only", "CustomBase.describe")


def test_the_base_of_a_nested_class_is_a_name_of_the_class_body():
    found = calls(
        """
        import ext
        class Base:
            def foo(self): pass
            def bar(self): self.foo()
        class Holder:
            Mixed = ext.mix(Base)
            class Inner(Mixed):
                def foo(self): pass
        """
    )
    assert found["foo"] == ambiguous("dispatch", "Base.foo", "Holder.Inner.foo")


@pytest.mark.parametrize("base", ["ext.mix(Base)", "ext.mix(base=Base)", "Mixed", "gone.Base"])
def test_an_unknown_base_may_bring_the_constructor(base):
    found = calls(
        f"""
        import ext
        class Base:
            def __init__(self): pass
        Mixed = ext.mix(Base)
        class D({base}): pass
        D()
        """
    )
    assert found["D"] == ambiguous("several-values", "D")


def facts(source):
    """callee -> (fate, the line of what gives it), for the calls of `m.py` that have one."""
    built = build({"m.py": source})
    names = {row[0]: row[5] for row in built.calls}
    return {names[call]: (fate, line) for call, _, fate, line in built.facts if fate}


@pytest.mark.parametrize(
    ("handlers", "fate"),
    [
        ("except:\n    pass", ("caught", 3)),
        ("except Exception:\n    pass", ("caught", 3)),
        ("except (ValueError, BaseException) as error:\n    pass", ("caught", 3)),
        ("except ValueError:\n    pass\nexcept Exception:\n    pass", ("caught", 5)),
        ("except Exception:\n    pass\nexcept ValueError:\n    raise", ("caught", 3)),
        ("except ValueError:\n    pass", ("named", 3)),
        ("except* ValueError:\n    pass", ("named", 3)),
        ("except (ValueError, OSError) as e:\n    log(e)\nexcept KeyError:\n    pass", ("named", 3)),
        ("except ValueError:\n    raise\nexcept OSError:\n    pass", ("unclear", 5)),
        ("except ValueError:\n    sys.exit(1)", ("unclear", 3)),
        ("except ValueError:\n    raise\nexcept Exception:\n    pass", ("unclear", 5)),
        ("except ValueError:\n    pass\nexcept Exception:\n    raise", ("unclear", 3)),
        ("except Exception:\n    if x:\n        raise", ("unclear", 3)),
        ("except Exception:\n    for x in y:\n        break\n    raise", ("unclear", 3)),
        ("except Exception:\n    log()\n    raise", None),
        ("except ValueError:\n    raise", None),
        ("except Exception as error:\n    raise Gone() from error  # why", None),
        ("finally:\n    pass", None),
        # a handler that ends the process does not take the error, nor pass it on
        ("except Exception:\n    sys.exit(1)", ("unclear", 3)),
        ("except:\n    exit()", ("unclear", 3)),
        ("except BaseException:\n    if x:\n        quit()", ("unclear", 3)),
        ("except Exception:\n    os._exit(1)", ("unclear", 3)),
        ("except Exception:\n    raise SystemExit(1)", ("unclear", 3)),
        ("except Exception:\n    raise SystemExit", ("unclear", 3)),
        ("except Exception:\n    raise KeyboardInterrupt", ("unclear", 3)),
        ("except Exception:\n    raise GeneratorExit()", ("unclear", 3)),
        ("except Exception:\n    assert x", ("unclear", 3)),
        ("except Exception:\n    os.abort()", ("unclear", 3)),
    ],
)
def test_what_a_try_does_with_an_error_of_its_body(handlers, fate):
    assert facts(f"try:\n    fetch()\n{handlers}\n").get("fetch") == fate


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        # a handler, `else` and `finally` are guarded only by an outer `try`
        (
            """
            try:
                pass
            except Exception:
                a()
            else:
                b()
            finally:
                c()
            """,
            {},
        ),
        (
            """
            try:
                try:
                    pass
                except Exception:
                    a()
                else:
                    b()
                finally:
                    c()
            except Exception:
                pass
            """,
            {"a": ("caught", 11), "b": ("caught", 11), "c": ("caught", 11)},
        ),
        # the innermost `try` that keeps errors decides
        (
            """
            try:
                try:
                    a()
                except ValueError:
                    pass
                try:
                    b()
                except Exception:
                    raise
            except Exception:
                pass
            """,
            {"a": ("named", 5), "b": ("caught", 11)},
        ),
        # a function or lambda body is not guarded by what surrounds its definition; a class body and a default are
        (
            """
            try:
                def f(x=a()):
                    b()
                g = lambda: c()
                class A:
                    d()
                [e() for x in y]
            except Exception:
                pass
            """,
            {"a": ("caught", 9), "d": ("caught", 9), "e": ("caught", 9)},
        ),
        (
            """
            import contextlib
            from contextlib import suppress as quiet

            with a(), contextlib.suppress(Exception), b():
                c()
            with quiet(OSError, BaseException) as kept:
                d()
            with quiet(OSError):
                e()
            with quiet(*errors):
                f()
            with quiet():
                g()
            with other.suppress(Exception):
                h()
            """,
            {
                "b": ("caught", 5),
                "c": ("caught", 5),
                "d": ("caught", 7),
                "e": ("named", 9),
                "f": ("named", 11),
            },
        ),
        # a generator expression may be consumed after the guard has ended
        ("try:\n    g = (a() for x in y)\nexcept Exception:\n    pass\n", {"a": ("unclear", 3)}),
        ("import contextlib\nwith contextlib.suppress(Exception):\n    g = (a() for x in y)\n", {"a": ("unclear", 2)}),
        ("import contextlib\nwith (contextlib.suppress(Exception)):\n    a()\n", {"a": ("caught", 2)}),
        # what is given to a task or a gathering is raised elsewhere, unless the gathering is awaited here
        (
            """
            try:
                create_task(a())
                asyncio.ensure_future(b())
                asyncio.run_coroutine_threadsafe(c(), loop)
                asyncio.gather(*[d(x) for x in y])
            except Exception:
                pass
            asyncio.gather(e())
            """,
            {
                "create_task": ("caught", 7),
                "ensure_future": ("caught", 7),
                "run_coroutine_threadsafe": ("caught", 7),
                "gather": ("caught", 7),
                "a": ("unclear", 3),
                "b": ("unclear", 4),
                "c": ("unclear", 5),
                "d": ("unclear", 6),
                "e": ("unclear", 9),
            },
        ),
        (
            """
            async def main():
                try:
                    await asyncio.gather(a(), *[b(x) for x in y])
                    await gather(c(), return_exceptions=True)
                except Exception:
                    pass
            """,
            {"gather": ("caught", 6), "a": ("caught", 6), "b": ("caught", 6), "c": ("unclear", 5)},
        ),
        # so is what `asyncio.run` and an awaited `wait_for` run
        (
            """
            async def a(): pass
            async def b(): pass
            async def c(): pass
            async def d(): pass
            def f():
                try:
                    asyncio.run(a())
                except Exception:
                    pass
                asyncio.run(wait_for(b(), 1))
            async def g():
                try:
                    return await asyncio.wait_for(c(), timeout=1)
                except Exception:
                    t = wait_for(d(), 1)
            """,
            {"run": ("caught", 9), "a": ("caught", 9), "wait_for": ("caught", 15), "c": ("caught", 15)}
            | {"d": ("unclear", 16)},
        ),
        # a coroutine of the repository raises where it is awaited, which the source gives only for one in place
        (
            """
            async def fetch(): pass
            async def awaited(): pass
            async def gathered(): pass
            async def bare(): pass
            async def stream(): yield
            def plain(): pass
            async def main():
                try:
                    fetch()
                    await (awaited())
                    await gather(gathered())
                    stream()
                    plain()
                except Exception:
                    pass
                bare()
            """,
            {
                "fetch": ("unclear", 15),
                "awaited": ("caught", 15),
                "gather": ("caught", 15),
                "gathered": ("caught", 15),
                "stream": ("unclear", 15),
                "plain": ("caught", 15),
                "bare": ("unclear", 17),
            },
        ),
        (
            """
            async def passed(): pass
            async def held(): pass
            async def kept(): pass
            async def one():
                return (passed())
            async def two():
                try:
                    return held()
                except Exception:
                    pass
            def three():
                value = kept()
                return value
            """,
            {"held": ("unclear", 10), "kept": ("unclear", 13)},
        ),
        # a generator raises where it is iterated, which may be after the guard
        ("def rows(): yield\ntry:\n    g = rows()\nexcept Exception:\n    pass\n", {"rows": ("unclear", 4)}),
        ("async def rows(): yield\ntry:\n    g = rows()\nexcept Exception:\n    pass\n", {"rows": ("unclear", 4)}),
        ("try:\n    g = (a() for x in y)\nexcept ValueError:\n    pass\n", {"a": ("unclear", 3)}),
        ("def rows(): yield\ntry:\n    g = rows()\nexcept ValueError:\n    pass\n", {"rows": ("unclear", 4)}),
        ("async def a(): pass\ntry:\n    a()\nexcept ValueError:\n    pass\n", {"a": ("unclear", 4)}),
        # a `suppress` that is not `contextlib`'s
        ("def suppress(x): pass\nwith suppress(Exception):\n    a()\n", {}),
    ],
)
def test_which_calls_a_guard_covers(source, expected):
    assert facts(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import requests\nrequests.get()\n", {"get": "requests"}),
        ("from sqlalchemy.orm import Session\ndef f(db: Session):\n    db.commit()\n", {"commit": "sqlalchemy"}),
        (
            "from urllib.request import urlopen\nurlopen().read()\n",
            dict.fromkeys(["urlopen", "read"], "urllib.request"),
        ),
        # a field a base class sets, and a method of a base outside the repository
        (
            """
            import requests
            class Base:
                def __init__(self):
                    self.session = requests.Session()
            class Api(Base):
                def fetch(self):
                    self.session.get_it()
            class Client(requests.Session):
                def go(self):
                    self.mount()
            """,
            {"Session": "requests", "get_it": "requests", "mount": "requests"},
        ),
        # what a function of the repository returns, one of several too
        (
            """
            import requests, subprocess
            def make() -> requests.Session: ...
            def pair():
                return subprocess.Popen(), requests.Session()
            make().send()
            a, b = pair()
            a.kill()
            b.close()
            """,
            {
                "send": "requests",
                "Popen": "subprocess",
                "Session": "requests",
                "kill": "subprocess",
                "close": "requests",
            },
        ),
        (
            """
            import requests
            items: list[requests.Session] = []
            items.append(1)
            for each in items:
                each.commit()
            """,
            {"append": None, "commit": "requests"},
        ),
        # a standard submodule that is a client of its own, however it is imported
        (
            """
            import urllib.request
            import http.client
            urllib.request.urlopen().read()
            http.client.HTTPSConnection().request()
            urllib.parse.quote()
            """,
            {
                "urlopen": "urllib.request",
                "read": "urllib.request",
                "HTTPSConnection": "http.client",
                "request": "http.client",
                "quote": "urllib",
            },
        ),
        (
            "from urllib import request\nrequest.urlopen().read()\n",
            dict.fromkeys(["urlopen", "read"], "urllib.request"),
        ),
        # two packages, and no package
        (
            """
            import requests, subprocess
            (requests.a() if q else subprocess.run()).mixed()
            print()
            """,
            {"a": "requests", "run": "subprocess", "mixed": None, "print": None},
        ),
    ],
)
def test_the_package_of_an_outside_call(source, expected):
    assert packages({"m.py": dedent(source)}) == expected


def packages(files):
    """callee -> package, for the external calls."""
    built = build(files)
    found = {row[0]: row[1] for row in built.facts}
    return {row[5]: found.get(row[0]) for row in built.calls if row[6] == "external"}


@pytest.mark.parametrize(
    ("source", "given"),
    [
        ("def f():\n    return run(lambda: g())", True),
        ("def f():\n    x = run(key=(lambda: g()))", True),
        ("async def f():\n    await run(lambda: g())", True),
        ("def f():\n    run(lambda: g())", False),
        ("def f():\n    x = Thread(target=lambda: g())", False),
        ("def f():\n    return threading.Timer(1, lambda: g())", False),
        ("def f():\n    return pool.submit(lambda: g())", False),
        ("def f():\n    x = signal.signal(2, lambda *_: g())", False),
        ("def f():\n    return atexit.register(lambda: g())", False),
        ("def f():\n    return app.register(lambda: g())", True),
        ("async def run(a):\n    pass\ndef f():\n    x = run(lambda: g())", False),
    ],
)
def test_which_lambdas_give_their_error_to_the_call(source, given):
    built = build({"m.py": source + "\n"})
    names = {row[0]: row[3] for row in built.definitions}
    assert [names[definition] for definition, _ in built.callbacks] == (["f.<anonymous>"] if given else [])
