# tests/test_callgraph_go.py
import sys
import time
import tracemalloc
from pathlib import Path
from textwrap import dedent

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from callgraphlib import golang
from callgraphlib.engine import Program


def build(files):
    return Program({path: dedent(source).encode() for path, source in files.items()}).build()


def answers(files):
    """(file, callee) -> (outcome, reason, sorted targets)."""
    built = build({"go.mod": "module ex\n", **files})
    names = {row[0]: row[3] for row in built.definitions}
    targets = {}
    for call, target in built.targets:
        targets.setdefault(call, []).append(names[target])
    return {
        (file, callee): (outcome, reason, sorted(targets.get(id_, [])))
        for id_, _, file, _, _, callee, outcome, reason in built.calls
    }


def resolved(*names):
    return ("resolved", None, list(names))


def ambiguous(reason, *names):
    return ("ambiguous", reason, sorted(names))


DECLARED = ("external", "declared", [])
INHERITED = ("external", "inherited", [])
NO_SUCH_NAME = ("external", "no-such-name", [])
FUNCTION_VALUE = ("unresolved", "function-value", [])
MODULE_NOT_FOUND = ("unresolved", "module-not-found", [])

# One file of `package m`: source -> {callee: answer}. A callee is None when it has no name.
CASES = {
    "functions_and_builtins": (
        """
        func run() {}
        func f(xs []int) {
            run()
            _ = len(xs)
            panic("x")
        }
        """,
        {"run": resolved("run"), "len": DECLARED, "panic": DECLARED},
    ),
    "conversions_are_not_calls": (
        """
        type Name string
        type List[T any] []T
        type Fn func()
        func f[T ~int](x int, s string, p *Name) {
            _ = Name(s)
            _ = string(*p)
            _ = []byte(s)
            _ = (*Name)(&s)
            _ = List[int](nil)
            _ = T(x)
            _ = Fn(nil)
            _ = any(x)
        }
        """,
        {},
    ),
    "shadowed_builtins_are_the_definitions": (
        """
        func len(x int) int { return x }
        func f(string func()) {
            len(1)
            string()
        }
        """,
        {"len": resolved("len"), "string": FUNCTION_VALUE},
    ),
    "a_local_that_holds_a_function": (
        """
        import "time"
        type S struct{}
        func (s S) Go() {}
        func run() {}
        type T struct {
            hook func()
        }
        func f(t T, s S) {
            x := func() {}
            x()
            y := run
            y()
            z := s.Go
            z()
            now := time.Now
            now()
            t.hook()
        }
        """,
        dict.fromkeys(["x", "y", "z", "now", "hook"], FUNCTION_VALUE),
    ),
    "external_function_types_and_tables": (
        """
        import "context"
        type T struct {
            cancel context.CancelFunc
            all []context.CancelFunc
        }
        type U struct{}
        func (U) check() {}
        func f(t T) {
            t.cancel()
            t.all[0]()
            cases := []struct{ check func() }{}
            for _, c := range cases {
                c.check()
            }
        }
        """,
        {"cancel": FUNCTION_VALUE, None: FUNCTION_VALUE, "check": FUNCTION_VALUE},
    ),
    "a_local_shadows_a_function_and_only_after_it_is_declared": (
        """
        type A struct{}
        func (A) Do() {}
        func mk() A { return A{} }
        func g() {}
        func f() {
            mk := mk()
            mk.Do()
        }
        func h(g func()) { g() }
        """,
        {"g": FUNCTION_VALUE, "mk": resolved("mk"), "Do": resolved("A.Do")},
    ),
    "a_block_ends_what_it_declares": (
        """
        func g() {}
        func f(ok bool) {
            if ok {
                g := 1
                _ = g
            }
            g()
        }
        """,
        {"g": resolved("g")},
    ),
    "a_package_variable_of_function_type": (
        """
        func a() {}
        func b() {}
        var hook = a
        func init() { hook = b }
        func f() { hook() }
        """,
        {"hook": FUNCTION_VALUE},
    ),
    "methods_method_values_and_method_expressions": (
        """
        type A struct{ next *A }
        func (a *A) One() { a.Two(); a.next.Three() }
        func (a A) Two() {}
        func (a A) Three() {}
        func f(a *A) {
            (*A).One(a)
            A.Two(*a)
        }
        """,
        {"One": resolved("A.One"), "Two": resolved("A.Two"), "Three": resolved("A.Three")},
    ),
    "embedded_structs_by_shallowest_depth": (
        """
        type Deep struct{}
        func (Deep) M() {}
        func (Deep) N() {}
        type Mid struct{ Deep }
        func (Mid) M() {}
        type Top struct{ *Mid }
        func f(t Top) {
            t.M()
            t.N()
        }
        """,
        {"M": resolved("Mid.M"), "N": resolved("Deep.N")},
    ),
    "embedded_and_the_outer_type_does_not_override": (
        """
        type Base struct{}
        func (b *Base) Run() { b.step() }
        func (b *Base) step() {}
        type Sub struct{ Base }
        func (s *Sub) step() {}
        func f(s Sub) { s.Run() }
        """,
        {"step": resolved("Base.step"), "Run": resolved("Base.Run")},
    ),
    "ambiguity_at_equal_depth": (
        """
        type L struct{}
        func (L) M() {}
        type R struct{}
        func (R) M() {}
        type Both struct{ L; R }
        func f(b Both) { b.M() }
        """,
        {"M": ambiguous("name-only", "L.M", "R.M")},
    ),
    "an_embedded_outside_type": (
        """
        import "sync"
        type Box struct{ sync.Mutex }
        func (Box) Own() {}
        type T struct{ *Box }
        type Deeper struct{}
        func (Deeper) Wait() {}
        type inner struct{ Deeper }
        type U struct{ sync.Mutex; inner }
        func f(t T, u U) {
            t.Lock()
            t.Own()
            u.Wait()
        }
        """,
        # sync.Mutex is nearer than Deeper, so it may be what gives Wait
        {"Lock": INHERITED, "Own": resolved("Box.Own"), "Wait": ambiguous("name-only", "Deeper.Wait")},
    ),
    "interface_calls_reach_every_implementation": (
        """
        type Shape interface{ Area() int; Name() string }
        type Sq struct{}
        func (Sq) Area() int { return 0 }
        func (Sq) Name() string { return "" }
        type Base struct{}
        func (Base) Name() string { return "" }
        type Circle struct{ Base }
        func (*Circle) Area() int { return 0 }
        type Line struct{}
        func (Line) Area() int { return 0 }
        func f(s Shape) {
            s.Area()
            s.Name()
        }
        """,
        {
            "Area": ambiguous("dispatch", "Sq.Area", "Circle.Area"),
            "Name": ambiguous("dispatch", "Sq.Name", "Base.Name"),
        },
    ),
    "a_type_that_embeds_an_interface": (
        """
        type Store interface{ Get() }
        type Mem struct{}
        func (Mem) Get() {}
        type Cache struct{ Store }
        type Wider interface{ Store; Put() }
        type DB struct{}
        func (DB) Get() {}
        func (DB) Put() {}
        func f(c Cache) { c.Get() }
        func g(w Wider) { w.Put() }
        """,
        {"Get": ambiguous("dispatch", "Mem.Get", "DB.Get"), "Put": ambiguous("dispatch", "DB.Put")},
    ),
    "an_interface_nothing_implements_and_outside_interfaces": (
        """
        import "io"
        type N interface{ Missing() }
        type C interface{ io.Closer }
        func f(n N, c C, w io.Writer, err error) {
            n.Missing()
            c.Close()
            w.Write(nil)
            err.Error()
        }
        """,
        {"Missing": FUNCTION_VALUE, "Close": INHERITED, "Write": DECLARED, "Error": DECLARED},
    ),
    "generics": (
        """
        type Namer interface{ Name() }
        type A struct{}
        func (A) Name() {}
        type Box[T any] struct{ v T }
        func (b *Box[T]) Get() T { return b.v }
        func mk[T any]() *Box[T] { return nil }
        func use[T Namer](x T) { x.Name() }
        func f() {
            b := mk[int]()
            b.Get()
            use[A](A{})
        }
        """,
        {
            "Name": ambiguous("dispatch", "A.Name"),
            "mk": resolved("mk"),
            "Get": resolved("Box.Get"),
            "use": resolved("use"),
        },
    ),
    "type_switches_and_assertions": (
        """
        type I interface{ M() }
        type A struct{}
        func (A) M() {}
        func (A) OnlyA() {}
        type B struct{}
        func (B) M() {}
        func (B) OnlyB() {}
        func (B) Asserted() {}
        func f(i I, x any) {
            switch v := i.(type) {
            case A:
                v.OnlyA()
            case *B:
                v.OnlyB()
            default:
                v.M()
            }
            if b, ok := x.(*B); ok {
                b.Asserted()
            }
        }
        """,
        {
            "OnlyA": resolved("A.OnlyA"),
            "OnlyB": resolved("B.OnlyB"),
            "Asserted": resolved("B.Asserted"),
            "M": ambiguous("dispatch", "A.M", "B.M"),
        },
    ),
    "a_type_switch_reads_what_its_initializer_declares": (
        """
        type A struct{}
        func (A) M() {}
        func mk() any { return nil }
        var x int
        func f() {
            switch x := A{}; v := any(x).(type) {
            default:
                _ = v
                x.M()
            }
            switch y := (A{}); z := y.(type) {
            default:
                z.M()
            }
        }
        """,
        {"M": resolved("A.M")},
    ),
    "short_declarations_reuse_parameters_and_results": (
        """
        type I interface{ M(); N() }
        type A struct{}
        func (A) M() {}
        func (A) N() {}
        type B struct{}
        func (B) M() {}
        func (B) N() {}
        func mk() (A, int) { return A{}, 0 }
        func f(x I) {
            x, n := mk()
            x = B{}
            x.M()
        }
        func g() (y I) {
            y, n := mk()
            y.N()
            return
        }
        """,
        {"M": ambiguous("dispatch", "A.M", "B.M"), "N": ambiguous("dispatch", "A.N", "B.N")},
    ),
    "the_result_of_an_interface_call_is_what_the_interface_declares": (
        """
        import "bytes"
        type Conn interface{ Send() }
        type Client interface{ Conn() Conn }
        type mem struct{}
        func (mem) Conn() Conn { return nil }
        func (mem) Send() {}
        type raw struct{}
        func (*raw) Send() {}
        type pool struct{}
        func (pool) Conn() *raw { return nil }
        type Getter[T any] interface{ Get() T }
        type B struct{}
        func (*B) Reset() {}
        type bg struct{}
        func (bg) Get() *B { return nil }
        type holder struct{ Client }
        func f(c Client, g Getter[*bytes.Buffer], h holder) {
            c.Conn().Send()
            g.Get().Reset()
        }
        """,
        {"Send": ambiguous("dispatch", "mem.Send", "raw.Send"), "Reset": ambiguous("name-only", "B.Reset")},
    ),
    "an_interface_of_outside_interfaces_is_implemented_here": (
        """
        import (
            "io"
            "testing"
        )
        type Source interface{ io.Reader }
        type File struct{}
        func (File) Read([]byte) (int, error) { return 0, nil }
        type Helper interface{ testing.TB }
        type fake struct{ testing.TB }
        func (fake) Helper() {}
        type wrap struct{ Source }
        func f(s Source, h Helper, w wrap) {
            s.Read(nil)
            h.Helper()
            h.Cleanup(nil)
        }
        """,
        {
            "Read": ambiguous("dispatch", "File.Read"),
            "Helper": ambiguous("dispatch", "fake.Helper"),
            "Cleanup": INHERITED,
        },
    ),
    "methods_declared_on_an_alias": (
        """
        type E struct{}
        func (E) M() {}
        type T struct{ E }
        type A = T
        type AA = A
        func (AA) M() {}
        func f(t T) { t.M() }
        """,
        {"M": resolved("AA.M")},
    ),
    "a_defined_struct_keeps_fields_and_promotions_but_no_methods": (
        """
        type X struct{}
        func (X) M() {}
        func (X) N() {}
        type Base struct{ X; f W }
        func (Base) M() {}
        type W struct{}
        func (W) Run() {}
        type Mine Base
        type Mine2 Mine
        func f(m Mine2) {
            m.M()
            m.f.Run()
        }
        """,
        {"M": resolved("X.M"), "Run": resolved("W.Run")},
    ),
    "a_defined_interface_keeps_the_method_set": (
        """
        type X struct{}
        func (X) M() {}
        type I1 interface{ M() }
        type I2 I1
        type E struct{}
        func (E) M() {}
        type F struct{ E }
        type G struct{ F }
        type S struct {
            I2
            G
        }
        func f(s S, i I2) { s.M() }
        func g(i I2) { i.M() }
        """,
        {"M": ambiguous("dispatch", "E.M", "X.M")},
    ),
    "an_interface_in_an_interface_is_no_deeper": (
        """
        type A interface{ M() }
        type A1 interface{ A }
        type A2 interface{ A1 }
        type X struct{}
        func (X) M() {}
        type C struct{}
        func (C) M() {}
        type B struct{ C }
        type S struct {
            A2
            B
        }
        func f(s S) { s.M() }
        """,
        {"M": ambiguous("dispatch", "C.M", "X.M")},
    ),
    "an_outside_type_in_an_embedded_interface_is_as_near_as_the_interface": (
        """
        import "io"
        type Closer interface{ io.Reader }
        type C struct{}
        func (C) Read([]byte) (int, error) { return 0, nil }
        type B struct{ C }
        type S struct {
            Closer
            B
        }
        func f(s S) { s.Read(nil) }
        """,
        {"Read": ambiguous("name-only", "C.Read")},
    ),
    "partly_outside_types_implement": (
        """
        import "bytes"
        type Store interface{ Get(); Len() int }
        type DB struct{ *bytes.Buffer }
        func (DB) Get() {}
        type Mock struct{}
        func (Mock) Get() {}
        func (Mock) Len() int { return 0 }
        type Other struct{ *bytes.Buffer }
        func f(s Store) { s.Get() }
        """,
        {"Get": ambiguous("dispatch", "DB.Get", "Mock.Get")},
    ),
    "an_element_of_a_collection_has_no_name": (
        """
        func g[T any](v T) {}
        func f(m map[string]func()) {
            m["a"]()
            g[int](1)
        }
        """,
        {None: FUNCTION_VALUE, "g": resolved("g")},
    ),
    "an_interface_written_in_an_expression_has_no_definition": (
        """
        func f(x any, ch chan int) {
            x.(interface{ Close() }).Close()
            y := <-ch
            y.Close()
        }
        """,
        {"Close": ("unresolved", "unknown-receiver", [])},
    ),
    "what_an_outside_interface_provides_returns_nothing_known": (
        """
        import "net"
        type special struct{}
        func (*special) String() string { return "" }
        type notListener struct{}
        func (notListener) Addr() *special { return nil }
        func (notListener) LocalAddr() *special { return nil }
        type L interface{ net.Listener }
        type inner interface{ net.Conn }
        type wrap struct{ inner }
        func f(l L, w wrap) {
            l.Addr().String()
            a := w.LocalAddr()
            a.Network()
        }
        """,
        {
            "Addr": ambiguous("dispatch", "notListener.Addr"),
            "String": ambiguous("name-only", "special.String"),
            "LocalAddr": ambiguous("dispatch", "notListener.LocalAddr"),
            "Network": ("unresolved", "unknown-receiver", []),
        },
    ),
    "a_defined_pointer_type_has_the_fields": (
        """
        type U struct{ Run func() }
        type P *U
        type X struct{}
        func (X) Run() {}
        func f(p P) { p.Run() }
        """,
        {"Run": FUNCTION_VALUE},
    ),
    "results_collections_and_channels": (
        """
        type A struct{}
        func (A) One() {}
        func (A) Two() {}
        func (A) Three() {}
        func (A) Four() {}
        func (A) Five() {}
        func (A) Six() {}
        func pair() (int, *A) { return 0, nil }
        func named() (a, b A) { a.One(); return }
        func f(m map[string]A, ch chan A, list []*A) {
            _, p := pair()
            p.Two()
            v, ok := m["k"]
            v.Three()
            for _, e := range list {
                e.Four()
            }
            select {
            case r := <-ch:
                r.Five()
            }
            s := append(make([]A, 0), *new(A))
            s[0].Six()
            _ = ok
        }
        """,
        {
            "One": resolved("A.One"),
            "pair": resolved("pair"),
            "Two": resolved("A.Two"),
            "Three": resolved("A.Three"),
            "Four": resolved("A.Four"),
            "Five": resolved("A.Five"),
            "append": DECLARED,
            "make": DECLARED,
            "new": DECLARED,
            "Six": resolved("A.Six"),
        },
    ),
    "function_literals": (
        """
        func g() {}
        func f() {
            defer func() { g() }()
        }
        """,
        {None: resolved("f.<anonymous>"), "g": resolved("g")},
    ),
    "outside_results": (
        """
        import (
            "net/http"
            "github.com/redis/go-redis/v9"
            "github.com/google/go-cmp/cmp"
            "gopkg.in/yaml.v3"
        )
        type T struct{}
        func (T) Close() {}
        func f() {
            r, _ := http.Get("")
            r.Body.Close()
            r.Body.Read(nil)
            redis.NewClient(nil)
            cmp.Diff(1, 2)
            yaml.Marshal(1)
        }
        """,
        {
            "Get": DECLARED,
            "Close": ambiguous("name-only", "T.Close"),
            "Read": NO_SUCH_NAME,
            "NewClient": DECLARED,
            "Diff": DECLARED,
            "Marshal": DECLARED,
        },
    ),
}


@pytest.mark.parametrize("source,expected", CASES.values(), ids=CASES)
def test_one_file(source, expected):
    found = answers({"m.go": "package m\n" + dedent(source)})
    assert {callee: answer for (_, callee), answer in found.items() if callee in expected or not expected} == expected


def test_a_type_declared_inside_a_function_shadows_the_package_type():
    built = build(
        {
            "m.go": """
                package m
                type A struct{}
                func (A) Run() {}
                func f() {
                    type A struct{ Run func() }
                    var a A
                    a.Run()
                }
                func g(a A) { a.Run() }
                """
        }
    )
    assert [(row[6], row[7]) for row in built.calls] == [("unresolved", "function-value"), ("resolved", None)]


def test_packages_and_imports():
    found = answers(
        {
            "a/util/strings.go": "package text\nfunc Up() {}\n",
            "a/util/strings_test.go": 'package text_test\nimport "ex/a/util"\nfunc t() { text.Up() }\n',
            "a/other/o.go": "package other\nfunc Dot() {}\nvar Hook = Dot\n",
            "m.go": """
                package main
                import (
                    "ex/a/util"
                    alias "ex/a/util"
                    . "ex/a/other"
                    _ "ex/a/other"
                    gone "ex/a/nothing"
                )
                func f() {
                    text.Up()
                    alias.Up()
                    Dot()
                    Hook()
                    gone.Lost()
                }
                """,
        }
    )
    assert found == {
        ("a/util/strings_test.go", "Up"): resolved("Up"),
        ("m.go", "Up"): resolved("Up"),
        ("m.go", "Dot"): resolved("Dot"),
        ("m.go", "Hook"): FUNCTION_VALUE,
        ("m.go", "Lost"): MODULE_NOT_FOUND,
    }


def test_methods_in_another_file_than_their_type_and_build_tagged_duplicates():
    found = answers(
        {
            "a.go": "package m\nfunc (t T) Run() {}\nfunc f(t T) {\n t.Run()\n open()\n t.Sys()\n}\n",
            "t.go": "package m\ntype T struct{}\n",
            "open_linux.go": "//go:build linux\n\npackage m\nfunc open() {}\nfunc (T) Sys() {}\n",
            "open_darwin.go": "//go:build darwin\n\npackage m\nfunc open() {}\nfunc (T) Sys() {}\n",
        }
    )
    assert found == {
        ("a.go", "Run"): resolved("T.Run"),
        ("a.go", "open"): ambiguous("several-values", "open", "open"),
        ("a.go", "Sys"): ambiguous("several-values", "T.Sys", "T.Sys"),
    }


@pytest.mark.parametrize(
    "files",
    [
        {"app/go.mod": "module ex/app\nrequire ex/lib v0.0.0\nreplace ex/lib => ../shared\n"},
        {"app/go.mod": "module ex/app\nreplace (\n\tex/lib v0.0.0 => ../shared // local\n)\n"},
        {"app/go.mod": "module ex/app\n", "go.work": "go 1.24\nuse ./app\nreplace ex/lib => ./shared\n"},
        {"app/go.mod": "module ex/app\n", "shared/go.mod": "module ex/lib\n"},
    ],
    ids=["replace", "replace_block", "workspace_replace", "module_path"],
)
def test_two_modules(files):
    found = answers(
        {
            "shared/pkg/p.go": "package pkg\nfunc Do() {}\n",
            "app/main.go": 'package main\nimport "ex/lib/pkg"\nfunc main() { pkg.Do() }\n',
            **files,
        }
    )
    assert found == {("app/main.go", "Do"): resolved("Do")}


def test_rows_definitions_and_languages():
    built = build({"go.mod": "module ex\n", "m.go": "package m\ntype A struct{}\nfunc (a A) Run() { a.Run() }\n"})
    assert built.definitions == [
        (1, "go", "module", "<module>", "m.go", 1, 3),
        (2, "go", "class", "A", "m.go", 2, 2),
        (3, "go", "method", "A.Run", "m.go", 3, 3),
    ]
    assert built.calls == [(1, 3, "m.go", 3, 22, "Run", "resolved", None)]
    outcomes = {"resolved": 1, "ambiguous": 0, "external": 0, "unresolved": 0}
    assert built.languages == {"go": {"files": 1, "definitions": 3, "calls": outcomes}}


def test_recursive_declarations_end():
    found = answers(
        {
            "m.go": """
                package m
                type A struct{ *B }
                type B struct{ *A }
                type C = D
                type D = C
                type I interface{ I; M() }
                func f(a A, c C, i I) {
                    a.Gone()
                    c.Gone()
                    i.M()
                }
                """
        }
    )
    assert found[("m.go", "M")] == FUNCTION_VALUE


def test_unexported_names_belong_to_their_package():
    found = answers(
        {
            "a/a.go": """
                package a
                type T struct{}
                func (T) run() {}
                func (T) Name() {}
                type I interface{ run(); Name() }
                func Use(i I) { i.run() }
                """,
            "m.go": """
                package main
                import "ex/a"
                type inner struct{}
                func (inner) run() {}
                type mid struct{ inner }
                type S struct {
                    a.T
                    mid
                }
                type W struct{}
                func (W) run() {}
                func (W) Name() {}
                func f(s S) { s.run() }
                """,
        }
    )
    assert found == {("a/a.go", "run"): ambiguous("dispatch", "T.run"), ("m.go", "run"): resolved("inner.run")}


def test_a_guessed_package_name_never_hides_another():
    found = answers(
        {
            "translator/t.go": "package translator\nfunc Do() {}\n",
            "m.go": """
                package main
                import (
                    "github.com/go-playground/universal-translator"
                    "ex/translator"
                    "github.com/a/go-auth"
                    "github.com/b/auth-go"
                    "time"
                    "github.com/c/go-time"
                )
                type T struct{}
                func (T) Check() {}
                func main() {
                    translator.Do()
                    auth.Check()
                    time.Now()
                }
                """,
        }
    )
    assert found == {
        ("m.go", "Do"): resolved("Do"),
        ("m.go", "Check"): ambiguous("name-only", "T.Check"),  # two guesses compete: `auth` is unknown
        ("m.go", "Now"): DECLARED,
    }


def test_what_a_file_that_does_not_parse_may_have_declared():
    files = {
        "a.go": """
            package m
            type E struct{}
            func (E) M() {}
            func (E) N() {}
            type S struct{ E }
            func (S) Own() {}
            """,
        "broken.go": "package m\nfunc (S) M( {\n",
        "b.go": """
            package m
            import "sync"
            type L struct{ sync.Mutex }
            type I interface{ Gone() }
            func g(s S, l L, i I) {
                s.M()
                s.Own()
                s.N()
                l.Lock()
                i.Gone()
                panic(len("x"))
            }
            """,
    }
    assert {callee: answer for (file, callee), answer in answers(files).items() if file == "b.go"} == {
        "M": ambiguous("name-only", "E.M"),
        "Own": resolved("S.Own"),
        "N": ambiguous("name-only", "E.N"),
        "Lock": ("unresolved", "unknown-receiver", []),
        "Gone": FUNCTION_VALUE,
        "panic": FUNCTION_VALUE,
        "len": FUNCTION_VALUE,
    }


def test_new_of_an_expression_is_read():
    found = answers(
        {
            "m.go": "package m\ntype A struct{}\nfunc (A) M() {}\nfunc mk() A { return A{} }\n"
            "func f() {\n\tp := new(mk())\n\tp.M()\n}\n"
        }
    )
    assert found == {("m.go", "new"): DECLARED, ("m.go", "mk"): resolved("mk"), ("m.go", "M"): resolved("A.M")}


def test_a_field_of_that_name_keeps_the_answer_from_no_such_name():
    found = answers(
        {"m.go": 'package m\nimport "os"\ntype T struct{ Fd func() }\nfunc f() { x, _ := os.Open(""); x.Fd() }\n'}
    )
    assert found[("m.go", "Fd")] == ("unresolved", "unknown-receiver", [])


def test_every_owner_an_implementation_has_is_a_candidate():
    found = answers(
        {
            "a.go": "package m\ntype conn struct{}\nfunc (conn) Close() {}\n",
            "b.go": "//go:build never\n\npackage m\ntype conn struct{}\nfunc (conn) Close() {}\n",
            "m.go": """
                package m
                type C interface{ Close(); Name() }
                type Wrapper struct{ conn }
                func (Wrapper) Name() {}
                type Other struct{}
                func (Other) Close() {}
                func (Other) Name() {}
                func f(c C) { c.Close() }
                """,
        }
    )
    assert found["m.go", "Close"] == ambiguous("dispatch", "Other.Close", "conn.Close", "conn.Close")


def test_a_method_whose_type_was_not_read_stays_a_candidate():
    found = answers(
        {
            "types.go": "package m\nfunc (\n",  # T's declaration is lost
            "m.go": """
                package m
                type I interface{ M() }
                func (T) M() {}
                type U struct{}
                func (U) M() {}
                func f(i I, t T) {
                    i.M()
                }
                func g(t T) { t.M() }
                """,
        }
    )
    assert found["m.go", "M"] == ambiguous("name-only", "I.M", "T.M", "U.M")  # the call in g
    built = build(
        {
            "types.go": "package m\nfunc (\n",  # T's declaration is lost
            "m.go": "package m\ntype I interface{ M() }\nfunc (T) M() {}\nfunc f(i I) { i.M() }\n",
        }
    )
    assert [row[6:] for row in built.calls] == [("ambiguous", "dispatch")] and len(built.targets) == 1


@pytest.mark.parametrize("how", ["too_deep", "by_the_caller"])
def test_a_file_left_out_may_have_declared_more(how):
    files = {
        "m.go": "package m\ntype E struct{}\nfunc (E) M() {}\ntype S struct{ E }\nfunc f(s S) { s.M() }\n",
    }
    lost = "package m\nfunc (S) M() {}\nvar deep = " + "(" * 1100 + "1" + ")" * 1100 + "\n"
    if how == "too_deep":
        built = Program({**{k: v.encode() for k, v in files.items()}, "lost.go": lost.encode()}).build()
        assert built.skipped == [("lost.go", "too-deep")]
    else:
        built = Program({k: v.encode() for k, v in files.items()}, left_out=["lost.go"]).build()
        assert built.skipped == []
    assert [row[6:] for row in built.calls] == [("ambiguous", "name-only")]


def test_a_long_import_path_is_not_copied_once_per_element():
    files = {"go.mod": b"module m\n", "a.go": ('package a\nimport "' + "x/" * 20_000 + 'y"\n').encode()}
    tracemalloc.start()
    try:
        Program(files).build()
        assert tracemalloc.get_traced_memory()[1] < 40_000_000
    finally:
        tracemalloc.stop()


def test_a_go_mod_of_blank_lines_is_read_in_linear_time():
    started = time.monotonic()
    build({"go.mod": "\n" * 200_000, "m.go": 'package m\nimport "ex/a"\n'})
    assert time.monotonic() - started < 5


def test_the_package_of_an_outside_call():
    source = """
        package m
        import (
            "context"
            "database/sql"
            "net/http"
            "github.com/jackc/pgx/v5/pgxpool"
        )
        type Server struct { db *sql.DB; pool *pgxpool.Pool }
        type Wrapped struct{ *http.Client }
        func open() (*pgxpool.Pool, error) { return nil, nil }
        func (s *Server) Run(ctx context.Context, w Wrapped) {
            s.db.Query("x")
            s.pool.Exec(ctx)
            opened, err := open()
            opened.Ping(ctx)
            err.Error()
            made, _ := pgxpool.New(ctx, "")
            made.Close()
            w.Do(nil)
            for _, c := range []*http.Client{} { c.Head("") }
            _ = len("")
        }
    """
    built = build({"go.mod": "module ex\n", "m.go": source})
    found = {row[0]: row[1] for row in built.facts}
    pgx = "github.com/jackc/pgx/v5/pgxpool"
    assert {row[5]: found.get(row[0]) for row in built.calls if row[6] == "external"} == {
        "Query": "database/sql",
        "Exec": pgx,
        "Ping": pgx,
        "Error": None,
        "New": pgx,
        "Close": pgx,
        "Do": "net/http",
        "Head": "net/http",
        "len": None,
    }


def fates(body, head="func f() error {"):
    """callee -> (fate, the line of what gives it) for the calls of `body`, whose first line is line 1; a call without a
    row is left out."""
    source = f'package m; import ("errors"; "fmt"; "io"; "log"; "os"; "x.io/db"); {head}\n{body}\n}}\nfunc keep(err error) {{}}\n'
    built = build({"go.mod": "module ex\n", "m.go": source})
    assert not built.skipped  # a file that is left out has no calls, which would read as no facts
    names = {row[0]: row[5] for row in built.calls}
    return {names[call]: (fate, line and line - 1) for call, _, fate, line in built.facts}


UNCLEAR, PASSED = "unclear", None


@pytest.mark.parametrize(
    ("body", "fate"),
    [
        # what a call is assigned to, and returned
        ("_ = db.Do()", ("ignored", 1)),
        ("x, _ := db.Do()", ("ignored", 1)),
        ("_ = db.Do().Error", ("ignored", 1)),
        ("return db.Do()", (PASSED, None)),
        ("return 1, db.Do().Error", (PASSED, None)),
        ("db.Do()", (UNCLEAR, 1)),
        ("defer db.Do()", (UNCLEAR, 1)),
        ("go db.Do()", (UNCLEAR, 1)),
        ("keep(db.Do())", (UNCLEAR, 1)),
        ("s.err = db.Do()", (UNCLEAR, 1)),
        ("var err = db.Do()", (UNCLEAR, 1)),
        ("return wrap(db.Do())", (UNCLEAR, 1)),
        # the first use of the name
        ("err := db.Do()\nreturn err", (PASSED, None)),
        ("x, err := db.Do()\nuse(x)\nreturn x, err", (PASSED, None)),
        ("err := db.Do()\nreturn wrap(err)", (UNCLEAR, 1)),
        ("err := db.Do()\nkeep(err)", (UNCLEAR, 2)),
        ("err := db.Do()\nerr = other()\nif err != nil {\n}", (UNCLEAR, 2)),
        ("err := db.Do()\nif done {\n\treturn nil\n}\nif err != nil {\n}", (UNCLEAR, 1)),
        ("err := db.Do()\nif err == nil {\n}", (UNCLEAR, 2)),
        ("err := db.Do()\nif err != nil && retry {\n}", (UNCLEAR, 2)),
        ("err := db.Do()\nif errors.Is(err, io.EOF) {\n}", (UNCLEAR, 2)),
        # what the body of the check does
        ("err := db.Do()\nif err != nil {\n}", ("caught", 2)),
        ("err := db.Do()\nif nil != err {\n} else {\n\treturn err\n}", ("caught", 2)),
        ('if err := db.Do(); err != nil {\n\tlog.Printf("%v", err)\n}', ("caught", 1)),
        ("if err := db.Do().Error; err != nil {\n\treturn nil\n}", ("caught", 1)),
        (
            'err := db.Do().Error\nif err != nil {\n\tlog.Print(500, H{"e": err.Error()})\n\treturn nil\n}',
            ("caught", 2),
        ),
        ("r := db.Do()\nif r.Error != nil {\n\tlog.Print(r.Error)\n\treturn nil\n}", ("caught", 2)),
        ("r := db.Do()\nif r.Error != nil {\n\treturn r.Error\n}", (PASSED, None)),
        ("r := db.Do()\nif r.Error != nil {\n\treturn r\n}", (PASSED, None)),
        ("r := db.Do()\nuse(r)\nif r.Error != nil {\n}", (UNCLEAR, 2)),
        ('err := db.Do()\nif err != nil {\n\tlog.Fatalf("%v", err)\n}', ("stops", 3)),
        ("err := db.Do()\nif err != nil {\n\tpanic(err)\n}", ("stops", 3)),
        ("err := db.Do()\nif err != nil {\n\tlog.Print(err)\n\tos.Exit(1)\n}", ("stops", 4)),
        ("err := db.Do()\nif err != nil {\n\tif bad {\n\t\tlog.Panic(err)\n\t}\n}", (UNCLEAR, 2)),
        ('err := db.Do()\nif err != nil {\n\treturn fmt.Errorf("%w", err)\n}', (PASSED, None)),
        ("err := db.Do()\nif err != nil {\n\tif bad {\n\t\treturn err\n\t}\n}", (PASSED, None)),
        ("err := db.Do()\nif err != nil {\n\tif bad {\n\t\treturn nil\n\t}\n\tlog.Print(err)\n}", ("caught", 2)),
        ('err := db.Do()\nif err != nil {\n\tw := fmt.Errorf("%w", err)\n\treturn w\n}', (PASSED, None)),
        ("err := db.Do()\nif err != nil {\n\tlast = err\n}", (UNCLEAR, 2)),
        ("err := db.Do()\nif err != nil {\n\terrs = append(errs, err)\n}", (UNCLEAR, 2)),
        ("err := db.Do()\nif err != nil {\n\tch <- err\n}", (UNCLEAR, 2)),
        ("err := db.Do()\nif err != nil {\n\tlogger.With(err).Info()\n}", (UNCLEAR, 2)),
        ("err := db.Do()\nif err != nil {\n\trun(func() error { return err })\n}", (UNCLEAR, 2)),
        # a function of the repository that cannot end the process handles it
        ("err := db.Do()\nif err != nil {\n\tkeep(err)\n}", ("caught", 2)),
        ("err := db.Do()\nif err != nil {\n\tlog.Print(keep(err))\n}", ("caught", 2)),
        # what sees the error after the check, or keeps it from before
        ("err := db.Do()\nif err != nil {\n}\nreturn err", (UNCLEAR, 2)),
        ("err := db.Do()\nif err != nil {\n}\ny, err := other()\nreturn err", ("caught", 2)),
        ("var err error\nif ok {\n\terr = db.Do()\n\tif err != nil {\n\t}\n}\nreturn err", (UNCLEAR, 4)),
        ("var err error\nfor again() {\n\terr = db.Do()\n\tif err != nil {\n\t}\n}", (UNCLEAR, 4)),
        ("for again() {\n\terr := db.Do()\n\tif err != nil {\n\t\tcontinue\n\t}\n}", ("caught", 3)),
        (
            "var err error\nswitch {\ndefault:\n\terr = db.Do()\n\tif err != nil {\n\t\tif x {\n\t\t\tbreak\n\t\t}\n"
            "\t\treturn nil\n\t}\n}\nreturn err",
            (UNCLEAR, 5),
        ),
        ("switch {\ncase a:\n\terr := db.Do()\n\tif err != nil {\n\t}\n\tfallthrough\ndefault:\n}", (UNCLEAR, 4)),
        ("if err = db.Do(); err != nil {\n}", (UNCLEAR, 1)),  # `err` is the package's
        ("var err error\ndefer func() { keep(err) }()\nerr = db.Do()\nif err != nil {\n\treturn nil\n}", (UNCLEAR, 4)),
        # a `:=` that declares another `err` leaves the old one to be seen
        (
            "err := db.Do()\nif err != nil {\n}\nif err := other(); err != nil {\n\treturn err\n}\nreturn err",
            (UNCLEAR, 2),
        ),
        (
            "var err error\nif a {\n\terr = db.Do()\n\tif err != nil {\n\t}\n\tx, err := other()\n\tuse(x, err)\n}\nreturn err",
            (UNCLEAR, 4),
        ),
        # another error, or any value but `nil` in its place, is the failure passed on
        ("err := db.Do()\nif err != nil {\n\treturn &E{}\n}", (PASSED, None)),
        ("err := db.Do()\nif err != nil {\n\treturn nil\n}", ("caught", 2)),
        # leaving the block before the check
        ("for {\n\terr := db.Do()\n\tif stop {\n\t\tbreak\n\t}\n\tif err != nil {\n\t}\n}", (UNCLEAR, 2)),
        ("for {\n\terr := db.Do()\n\tif stop {\n\t\tcontinue\n\t}\n\tif err != nil {\n\t}\n}", (UNCLEAR, 2)),
        ("err := db.Do()\nfor {\n\tbreak\n}\nif err != nil {\n}", ("caught", 5)),
        # named like an error
        ("cerr := db.Do()\nif cerr != nil {\n}", ("caught", 2)),
    ],
)
def test_what_is_done_with_the_error_of_a_call(body, fate):
    assert fates(body)["Do"] == fate


@pytest.mark.parametrize(
    ("body", "fate"),
    [
        ("err = db.Do()\nif err != nil {\n\treturn\n}", (UNCLEAR, 2)),  # a bare return gives the named result
        ("err = db.Do()\nif err != nil {\n}\nreturn", (UNCLEAR, 2)),
        ("err = db.Do()\nif err != nil {\n}\nreturn nil", ("caught", 2)),
    ],
)
def test_the_error_of_a_call_with_named_results(body, fate):
    assert fates(body, "func f() (err error) {")["Do"] == fate


def test_the_receiver_of_another_call_has_no_fact():
    found = fates("_ = db.Where(1).Table.First(2).Error\nreturn db.Pool().QueryRow().Scan()")
    assert found == {"First": ("ignored", 1), "Scan": (PASSED, None)}


@pytest.mark.parametrize(
    "body",
    [
        "use(1, db.Do())",
        "log.Println(db.Do())",
        "errs = append(errs, db.Do())",
        "x := db.Do()\nuse(x.Name)",
        "var x = db.Do()",
        "n += db.Do()",
        "if db.Do() {\n}",
        "if !db.Do() {\n}",
        "if db.Do() == 1 {\n}",
        "for db.Do() {\n}",
        "for range db.Do() {\n}",
        "switch db.Do() {\n}",
        "switch {\ncase db.Do():\n}",
        "_ = xs[db.Do()]",
        "_ = []byte(db.Do())",
        "_ = T{x: db.Do()}",
        "_ = []T{db.Do()}",
        "if x := db.Do(); x != nil {\n}",
    ],
)
def test_a_plain_value_has_no_fact(body):
    assert "Do" not in fates(body)


@pytest.mark.parametrize(
    "body",
    [
        "db.Do()",
        "defer db.Do()",
        "go db.Do()",
        "keep(db.Do())",  # the repository may be given the error
        "log.Fatal(db.Do())",
        "r := db.Do()\nuse(r.Error)",
        "it := db.Do()\nfor it.Next() {\n}\nif it.Err() != nil {\n}",
        "r := db.Do()\nreturn r",
        "r := db.Do()\ns.last = r",
        "r := db.Do()\nreturn &T{r: r}",
        "s.last = db.Do()",
        "_ = T{Err: db.Do()}",
        "ch <- db.Do()",
        "_ = errors.Join(nil, db.Do())",
        "if db.Do() != nil {\n}",
        "ok := nil == db.Do()",
        "cerr := db.Do()\nuse(cerr)",
        "dbError := db.Do()\nuse(dbError)",
        "if check() != nil {\n}\n}\nfunc check() error { db.Do()",
    ],
)
def test_what_may_still_hold_an_error_keeps_its_fact(body):
    assert "Do" in fates(body)


@pytest.mark.parametrize("result", ["error", "(int, error)"])
def test_a_function_that_declares_an_error_keeps_its_fact_as_a_plain_value(result):
    assert "load" in fates(f"if load() != nil {{\n}}\n}}\nfunc load() {result} {{ return nil")


@pytest.mark.parametrize(
    ("head", "body", "fate"),
    [
        ("func f() (int, error) {", "return 0, &E{}", (PASSED, None)),
        ("func f() (int, error) {", "return 1, nil", ("caught", 2)),
        ("func f() int {", "return 1", ("caught", 2)),
        ("func f() error { g := func() int {", "return 1", ("caught", 2)),  # a literal has results of its own
    ],
)
def test_what_a_return_in_the_check_passes_on(head, body, fate):
    tail = "\n}\nreturn 0" if "g :=" in head else ""
    assert fates(f"err := db.Do()\nif err != nil {{\n\t{body}\n}}{tail}", head)["Do"] == fate


@pytest.mark.parametrize(
    ("body", "given"),
    [
        ("err := keep2(func() error { return db.Do() })\nreturn err", True),
        ("return keep2(1, func() (int, error) { return 0, nil })", True),
        ("if err := keep2(func() error { return nil }); err != nil {\nreturn err\n}\nreturn nil", True),
        ("_ = db.Transaction(func(tx int) error { return nil })", True),
        ("err := db.Transaction(func(tx int) error { return nil }).Error\nreturn err", True),
        ("g.Go(func() error { return nil })", False),
        ("defer keep2(func() error { return nil })", False),
        ("go keep2(func() error { return nil })", False),
        ("return keep2(func() { })", False),
        ("return keep2(func() (error, int) { return nil, 0 })", False),
        ("use(keep2(func() error { return nil }))", False),
        ("return keep2(func() error { return nil }).Wrap()", False),
    ],
)
def test_which_function_literals_give_their_error_to_the_call(body, given):
    source = (
        f'package m; import "x.io/db"; func f() error {{\n{body}\n}}\nfunc keep2(x ...any) error {{ return nil }}\n'
    )
    built = build({"go.mod": "module ex\n", "m.go": source})
    names = {row[0]: row[3] for row in built.definitions}
    assert [names[definition] for definition, _ in built.callbacks] == (["f.<anonymous>"] if given else [])


def check(body, tail=""):
    """An `err` from `db.Do` checked with `body`; `tail` declares what follows the function."""
    return f"err := db.Do()\nif err != nil {{\n\t{body}\n}}" + (f"\nreturn nil\n}}\n{tail}" if tail else "")


DIE = "func die(e error) { log.Fatal(e)"
STOPPER = "type S interface{ Stop(error) }\ntype s struct{}\nfunc (s) Stop(e error) { os.Exit(1) }\n"
LOGGER = (
    "type L interface {\n Error(error)\n Stop(error)\n }\ntype l struct{}\nfunc (l) Error(e error) {}\n"
    "func (l) Stop(e error) { os.Exit(1)"
)


@pytest.mark.parametrize(
    ("body", "fate"),
    [
        # compared, an argument anywhere, or the receiver of a method
        (check("if err == io.EOF {\n\t} else if errors.Is(err, x) {\n\t}"), "caught"),
        (check("switch err {\n\tcase x:\n\t}"), "caught"),
        (check("c.Set(1)\n\tif n := fmt.Sprint(err.Error()); n > 1 {\n\t}"), "caught"),
        (check("log.Print(&E{Message: err.Error()})"), "caught"),
        # what is made from it, followed inside the check
        (check("mapped := errors.Unwrap(err)\n\tif mapped.Code > 1 {\n\t\tlog.Print(mapped)\n\t}"), "caught"),
        (check("var target *E\n\tif errors.As(err, &target) {\n\t\tlog.Print(target.Code)\n\t}"), "caught"),
        (check("mapped := errors.Unwrap(err)\n\ts.last = mapped"), "unclear"),
        (check("errors.As(err, &outer)"), "unclear"),
        # kept
        (check('if first == nil {\n\t\tfirst = fmt.Errorf("%w", err)\n\t}'), "unclear"),
        (check("s.last = &E{Message: err.Error()}"), "unclear"),
        (check("seen[err.Error()] = true"), "unclear"),
        (check("x := []error{err}\n\ts.all = x"), "unclear"),
        (check("defer log.Print(err)"), "unclear"),
        (check("go log.Print(err)"), "unclear"),
        (check("copy(s.all, []error{err})"), "unclear"),
        # the function given it may end the process, or is not known
        (check("die(err)", DIE), "unclear"),
        # written as a type conversion is, or given it through a method of what is made from it
        (check("die[int](err)", "func die[T any](e error) { log.Fatal(e)"), "unclear"),
        (
            check(
                "h.With(err).Die()",
                "var h H\ntype H struct{}\nfunc (H) With(error) H { return h }\nfunc (H) Die() { panic(1)",
            ),
            "unclear",
        ),
        (check("relay(err)", "func relay(e error) { die(e) }\n" + DIE), "unclear"),
        (check("wait(err)", "func wait(e error) { once.Run(func() { panic(e) }) }\nfunc other() {"), "unclear"),
        (check("handler := pick()\n\thandler(err)", "func other() {"), "unclear"),
        # an exit further down counts through calls that are certain
        (check("report(err)", STOPPER + "func report(e error) { var x S = s{}; x.Stop(e) }\nfunc other() {"), "caught"),
        (check("report(err)", STOPPER + "func report(e error) { pick().Stop(e) }\nfunc other() {"), "caught"),
        (check("var out L = l{}\n\tout.Error(err)", LOGGER), "caught"),
        (check("var out L = l{}\n\tout.Stop(err)", LOGGER), "unclear"),
    ],
)
def test_a_check_that_only_looks_at_the_error_or_hands_it_on(body, fate):
    assert fates(body)["Do"] == (fate, 2)


@pytest.mark.parametrize(
    ("body", "fate"),
    [
        ("m := wrap(err)\n\treturn m", UNCLEAR),
        ("mappedErr := wrap(err)\n\treturn mappedErr", PASSED),
        ("m := wrap(err)\n\treturn m.Code", UNCLEAR),
    ],
)
def test_returning_what_is_made_from_the_error(body, fate):
    assert fates(f"err := db.Do()\nif err != nil {{\n\t{body}\n}}\nreturn 0", "func f() int {")["Do"][0] == fate


THEN = "\nif err != nil {\n}"


@pytest.mark.parametrize(
    ("body", "fate"),
    [
        ("if v {\n\terr = db.Do()\n} else {\n\terr = other()\n}" + THEN, ("caught", 7)),
        ("if v {\n} else if w {\n\terr = db.Do()\n}" + THEN, ("caught", 6)),
        ("switch {\ncase v:\n\terr = db.Do()\n}" + THEN, ("caught", 6)),
        ("if v {\n\tif w {\n\t\terr = db.Do()\n\t}\n}" + THEN, ("caught", 7)),
        ("if v {\n\terr := db.Do()\n}" + THEN, (UNCLEAR, 3)),
        ("if v {\n\terr = db.Do()\n\treturn nil\n}" + THEN, (UNCLEAR, 3)),
        ("for w {\n\tif v {\n\t\terr = db.Do()\n\t}\n}" + THEN, (UNCLEAR, 4)),
        ("switch {\ncase v:\n\terr = db.Do()\n\tfallthrough\ndefault:\n}" + THEN, (UNCLEAR, 4)),
        ("if v {\n\terr = db.Do()\n}\nerr = other()" + THEN, (UNCLEAR, 5)),
    ],
)
def test_an_assignment_in_a_branch_is_followed_past_it(body, fate):
    assert fates("var err error\n" + body)["Do"] == (fate[0], fate[1])


@pytest.mark.parametrize(
    ("body", "fate"),
    [
        ("_ = count()", (UNCLEAR, 1)),
        ("n, _ := pair()", (UNCLEAR, 1)),
        ("_ = fail()", ("ignored", 1)),
        ("_ = db.Do().Error", ("ignored", 1)),
        ("v, err, _ := db.Do()\nif err != nil {\n}\nuse(v)", ("caught", 2)),
        ("errBody, _ := db.Do()\nif errBody != nil {\n}", ("ignored", 1)),
    ],
)
def test_a_blank_that_may_take_no_error(body, fate):
    tail = "\nreturn nil\n}\nfunc count() int { return 0 }\nfunc pair() (int, bool) { return 0, true }\nfunc fail() error {"
    found = fates(body + tail)
    assert next(found[name] for name in ("count", "pair", "fail", "Do") if name in found) == fate


def through_interface(declared, given, receiver="T"):
    """What `i.M()` reaches, where `i` asks for `M<declared>` and the one type that has an `M` gives `M<given>`."""
    source = f"""
        package m
        import ("io/fs"; "os"; "ex/other"; "x.io/alt"; "x.io/db")
        type User struct{{}}
        type Asset struct{{}}
        type A = User
        type IDs = []int
        type List[E any] struct{{}}
        type G[E any] struct{{}}
        type I interface{{ M{declared} }}
        type T struct{{}}
        func (t {receiver}) M{given} {{}}
        func f(i I) {{ i.M() }}
        """
    return answers({"a.go": source, "other/o.go": "package other\ntype User struct{}\n"})["a.go", "M"]


@pytest.mark.parametrize(
    ("declared", "given"),
    [
        ("(int)", "()"),
        ("(a, b int)", "(a int)"),
        ("() error", "()"),
        ("(...int)", "([]int)"),
        ("() User", "() Asset"),
        ("(User)", "(other.User)"),
        ("(User)", "(db.User)"),
        ("(db.User)", "(db.Asset)"),
        ("(User)", "(string)"),
        ("() error", "() string"),
        ("(int, string)", "(string, int)"),
        ("(*User)", "(User)"),
        ("([]int)", "(map[int]int)"),
        ("([]int)", "([2]int)"),
        ("(User)", "([]int)"),
        ("([]*User)", "([]*Asset)"),
        ("(map[string]int)", "(map[int]int)"),
        ("(chan int)", "(<-chan int)"),
        ("(func(int))", "(func(string))"),
    ],
)
def test_a_method_of_another_signature_does_not_implement_an_interface(declared, given):
    outcome, _, targets = through_interface(declared, given)
    assert (outcome, targets) == ("unresolved", [])  # and no falling back to the name


@pytest.mark.parametrize(
    ("declared", "given"),
    [
        ("(id string) (n int, err error)", "(string) (int, error)"),
        ("(a, b int)", "(int, int)"),
        ("(any)", "(int)"),
        ("(interface{})", "(User)"),
        ("(byte, rune)", "(uint8, int32)"),
        ("(A)", "(User)"),
        ("(IDs)", "([]int)"),
        ("(List[int])", "(List[string])"),
        ("([2]User)", "([3]A)"),
        ("(Missing)", "(int)"),
        ("(struct{})", "(struct{ n int })"),
        ("(os.FileInfo)", "(fs.FileInfo)"),
        ("(db.User)", "(alt.User)"),  # either may be the other's own name for it
        ("(func(...any) *db.User)", "(func(...int) *db.User)"),
    ],
)
def test_types_that_may_be_one_do_not_tell_signatures_apart(declared, given):
    assert through_interface(declared, given)[2] == ["T.M"]


def test_a_type_parameter_may_be_any_type():
    assert through_interface("(User) int", "(E) E", "G[E]")[2] == ["G.M"]
    found = answers(
        {
            "a.go": """
            package m
            type Repo[E any] interface{ Get() E }
            type Users interface{ Repo[int] }
            type T struct{}
            func (T) Get() string { return "" }
            func f(r Users) { r.Get() }
            """
        }
    )
    assert found["a.go", "Get"][2] == ["T.Get"]


def test_a_promoted_method_is_compared_and_one_of_an_outside_type_may_be_nearer():
    found = answers(
        {
            "a.go": """
            package m
            import "x.io/db"
            type I interface{ M(int) }
            type J interface{ N(int) }
            type inner struct{}
            func (inner) M(string) {}
            type deep struct{}
            func (deep) N(string) {}
            type near struct{ deep }
            type T struct{ inner }
            type U struct{ near; db.Base }
            func f(i I, j J) { i.M(); j.N() }
            """
        }
    )
    assert found["a.go", "M"][2] == []
    assert found["a.go", "N"][2] == ["deep.N"]


def test_aliases_that_name_one_another_are_each_read_once(monkeypatch):
    # each declared twice, as a pair of build-tag files would: the ways through them double with each step
    reads = []

    def counted(*args, read=golang._identity):
        reads.append(args)
        assert len(reads) < 100  # not a hang where each way is followed
        return read(*args)

    monkeypatch.setattr(golang, "_identity", counted)
    found = answers(
        {
            "a.go": """
            package m
            type A0 = A1
            type A0 = A1
            type A1 = A0
            type A1 = A0
            type I interface{ M(A0) }
            type T struct{}
            func (T) M(int) {}
            func f(i I, x A0) { i.M(x) }
            """
        }
    )
    assert found["a.go", "M"][2] == ["T.M"]
