# tests/test_callgraph_ecmascript.py
import sys
from pathlib import Path
from textwrap import dedent

import pytest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "discover" / "scripts"))

from callgraphlib.engine import Program


def build(files):
    return Program({path: dedent(source).encode() for path, source in files.items()}).build()


def graph(files):
    """(file, callee) -> (outcome, reason, sorted target names); a callee called again is `name#2`."""
    built = build(files)
    names = {row[0]: row[3] for row in built.definitions}
    targets = {}
    for call, target in built.targets:
        targets.setdefault(call, []).append(names[target])
    found = {}
    for id_, _, file, _, _, callee, outcome, reason in built.calls:
        key, again = (file, callee), 1
        while key in found:
            again += 1
            key = (file, f"{callee}#{again}")
        found[key] = (outcome, reason, sorted(targets.get(id_, [])))
    return found


def check(source, expected, path="m.ts", **others):
    """`expected` is callee -> answer for the calls of `path`; in `others`, `a__b_d_ts` is the file `a/b.d.ts`."""
    files = {path: source}
    for name, text in others.items():
        stem, _, suffix = name.rpartition("_")
        files[f"{stem.replace('__', '/').replace('_d', '.d')}.{suffix}"] = text
    found = {callee: answer for (file, callee), answer in graph(files).items() if file == path}
    assert {callee: found.get(callee) for callee in expected} == expected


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


def test_rows_languages_and_definition_names():
    built = build(
        {
            "a.ts": "class A {\n  run() { this.run(); }\n}\nconst f = () => [1].map(x => x);\nf();\n",
            "b.js": "const api = { get() {}, post: () => {} };\napi.get();\n",
        }
    )
    assert [(row[2], row[3], row[5]) for row in built.definitions] == [
        ("module", "<module>", 1),
        ("class", "A", 1),
        ("method", "A.run", 2),
        ("function", "f", 4),
        ("function", "f.<anonymous>", 4),
        ("module", "<module>", 1),
        ("method", "api.get", 1),
        ("method", "api.post", 1),
    ]
    assert built.calls[0] == (1, 3, "a.ts", 2, 16, "run", "resolved", None)
    assert sorted(built.languages) == ["javascript", "typescript"]
    assert built.skipped == [] and built.syntax_errors == []


@pytest.mark.parametrize("suffix", ["js", "mjs", "cjs", "jsx", "ts", "mts", "cts", "tsx"])
def test_every_suffix_is_read_and_jsx_elements_are_not_calls(suffix):
    element = "<Panel onClick={go} />" if suffix.endswith("x") else "null"
    check(f"function go() {{}}\nconst view = {element};\ngo();\n", {"go": resolved("go")}, path=f"m.{suffix}")
    assert len(build({f"m.{suffix}": f"const view = {element};"}).calls) == 0


def test_a_syntax_error_leaves_the_calls_around_it():
    built = build({"m.ts": "function f() {}\nf();\nconst = ;\nf();\n"})
    assert [row[5] for row in built.calls] == ["f", "f"]
    assert built.syntax_errors == ["m.ts"]


def test_scopes_hoisting_and_closures():
    check(
        """
        import { run, save, load, find, send } from "./lib";
        early();
        function early() {}
        function shadows(run: () => void, { save }, ...load) {
          run(); save(); load();
          try {} catch (find) { find(); }
        }
        const holds = send;
        holds();
        let picked = one;
        picked = two;
        picked();
        function one() {}
        function two() {}
        { const inner = () => {}; inner(); }
        inner();
        function hoists() {
          { var kept = one; let dropped = one; }
          kept(); dropped();
          later = two;
          var later;
          later();
          return () => { early(); kept(); };
        }
        for (const send of items) send();
        const same = one || one;
        same();
        let typed: () => void = () => {};
        typed();
        setTimeout(() => {});
        """,
        {
            "early": resolved("early"),
            "run": FUNCTION_VALUE,
            "save": FUNCTION_VALUE,
            "load": FUNCTION_VALUE,
            "find": FUNCTION_VALUE,
            "holds": resolved("send"),
            "picked": ambiguous("several-values", "one", "two"),
            "inner": resolved("inner"),
            "inner#2": DECLARED,  # out of its block it is a global
            "kept": resolved("one"),
            "dropped": DECLARED,
            "later": resolved("two"),
            "early#2": resolved("early"),
            "kept#2": resolved("one"),
            "send": FUNCTION_VALUE,
            "same": resolved("one"),
            "typed": resolved("typed"),
            "setTimeout": DECLARED,
        },
        lib_ts="export function run() {} export function save() {} export function load() {}\n"
        "export function find() {} export function send() {}\n",
    )


def test_a_script_shares_its_names_with_other_files():
    check(
        "helper(); other();",
        {"helper": resolved("helper"), "other": DECLARED},
        path="m.js",
        script_js="function helper() {}",
    )


def test_es_modules():
    check(
        """
        import main, { a, b as renamed, gone } from "./lib";
        import * as ns from "./lib";
        import type { Shape } from "./lib";
        import { one, deep, space, fallback } from "./barrel";
        import other from "lodash";
        import { x } from "./nowhere";
        main(); a(); renamed(); gone(); ns.a(); ns.default(); other.debounce(); x();
        one(); deep(); space.two(); fallback();
        export function draw(shape: Shape) { shape.area(); }
        (await import("./lib")).a();
        """,
        {
            "main": resolved("main"),
            "a": resolved("a"),
            "renamed": resolved("b"),
            "gone": MODULE_NOT_FOUND,
            "a#2": resolved("a"),
            "default": resolved("main"),
            "debounce": DECLARED,
            "x": MODULE_NOT_FOUND,
            "one": resolved("one"),
            "deep": resolved("two"),
            "two": resolved("two"),
            "fallback": resolved("main"),
            "area": ambiguous("dispatch", "Square.area"),
            "a#3": resolved("a"),
        },
        lib_ts="""
        export default function main() {}
        export const a = () => {};
        function b() {}
        export { b };
        export interface Shape { area(): number }
        class Square { area() { return 1; } }
        """,
        barrel__index_ts="""
        export * from "./first";
        export * as space from "./second";
        export { two as deep } from "./through";
        export { default as fallback } from "../lib";
        """,
        barrel__first_ts="export function one() {} export default function hidden() {}",
        barrel__second_ts="export function two() {}",
        barrel__through_ts="export * from './second';",
    )


def test_commonjs():
    check(
        """
        const whole = require("./whole");
        const named = require("./named");
        const { first, second: other } = require("./named");
        import { inside } from "./object";
        const object = require("./object");
        whole(); named.first(); first(); other(); inside(); object.inside(); require("fs").readFileSync();
        exports.mine = () => {};
        exports.mine();
        """,
        {
            "require": DECLARED,
            "whole": resolved("whole"),
            "first": resolved("first"),
            "first#2": resolved("first"),
            "other": resolved("second"),
            "inside": resolved("inside"),
            "inside#2": resolved("inside"),
            "readFileSync": DECLARED,
            "mine": UNKNOWN_RECEIVER,
        },
        path="m.js",
        whole_js="module.exports = function whole() {};",
        named_js="exports.first = function () {}; module.exports.second = () => {};",
        object_js="function inside() {} module.exports = { inside };",
    )


def test_tsconfig_paths_base_url_and_extends():
    check(
        """
        import { a } from "@app/a";
        import { b } from "lib/b";
        import { c } from "@app/missing";
        import { d } from "@org/shared";
        import { e } from "@/alias";
        import { f } from "rxjs";
        import { g } from "../src/app/a.js";
        a(); b(); c(); d(); e(); f(); g();
        """,
        {
            "a": resolved("a"),
            "b": resolved("b"),
            "c": MODULE_NOT_FOUND,
            "d": MODULE_NOT_FOUND,
            "e": MODULE_NOT_FOUND,
            "f": DECLARED,
            "g": MODULE_NOT_FOUND,
        },
        path="web/m.ts",
        web__tsconfig_json="""
        // comments, and a "//" inside a string
        { "extends": "../base/tsconfig", "compilerOptions": { "outDir": "./out//x", /* c */ }, }
        """,
        base__tsconfig_json="""
        { "compilerOptions": { "baseUrl": "../src",
          "paths": { "@app/*": ["nothing/*", "app/*",], "*": ["types/*"] } } }
        """,
        src__app__a_ts="export function a() {}",
        src__lib__b_ts="export function b() {}",
        packages__shared__package_json='{"name": "@org/shared"}',
    )


def test_classes():
    check(
        """
        import { Logger } from "outside";
        class Base {
          static make() { return new Base(); }
          shared() {}
          hook() {}
          run() { this.hook(); this.shared(); }
        }
        class Child extends Base {
          #secret() {}
          handler = () => {};
          callback: () => void;
          given: Handler;
          private logger = new Logger();
          constructor(private readonly repo: Repo, public other: any, plain: () => void) {
            super();
            this.stored = plain;
          }
          hook() { super.hook(); this.#secret(); }
          go() {
            this.handler(); this.callback(); this.given(); this.stored(); this.logger.info();
            this.repo.find(); this.other.find(); this.made.find();
            this.lazy.find(); this.lazy.nothing();
          }
          get lazy() { return new Repo(); }
        }
        class Repo { find() {} }
        type Handler = (x: number) => void;
        Base.make().run();
        new Child(r, o, p).go();
        """,
        {
            "hook": ambiguous("dispatch", "Base.hook", "Child.hook"),
            "shared": resolved("Base.shared"),
            "super": resolved("Base"),
            "hook#2": resolved("Base.hook"),
            "#secret": resolved("Child.#secret"),
            "handler": resolved("Child.handler"),
            "callback": FUNCTION_VALUE,
            "given": FUNCTION_VALUE,
            "stored": FUNCTION_VALUE,
            "info": DECLARED,
            "find": resolved("Repo.find"),
            "find#2": ambiguous("name-only", "Repo.find"),
            "find#3": ambiguous("name-only", "Repo.find"),
            "find#4": resolved("Repo.find"),
            "nothing": UNKNOWN_RECEIVER,
            "make": resolved("Base.make"),
            "run": resolved("Base.run"),
            "Child": resolved("Child.constructor"),
            "go": resolved("Child.go"),
        },
    )


def test_interfaces_abstract_classes_and_structure():
    check(
        """
        interface Store { save(): void; load(): void }
        interface Store { drop(): void }
        class Declared implements Store { save() {} }
        class Shaped { save() {} load() {} drop() {} }
        const literal = { save() {}, load() {}, drop() {} };
        abstract class Task { abstract work(): void; start() { this.work(); } }
        class Job extends Task { work() {} }
        class Real { send() {} }
        class Fake implements Real { send() {} }
        function use(store: Store, real: Real, only: Only) { store.save(); real.send(); only.never(); }
        interface Only { never(): void }
        """,
        {
            "work": ambiguous("dispatch", "Job.work"),
            "save": ambiguous("dispatch", "Declared.save", "Shaped.save", "literal.save"),
            "send": ambiguous("dispatch", "Fake.send", "Real.send"),
            "never": FUNCTION_VALUE,
        },
    )


def test_angular_inject_and_test_doubles():
    check(
        """
        import { inject } from "@angular/core";
        import { TestBed, ComponentFixture } from "@angular/core/testing";
        import { HttpClient } from "@angular/common/http";
        class Api { get() {} }
        class Page {
          private api = inject(Api);
          private http = inject(HttpClient);
          load() { this.api.get(); this.http.get(); TestBed.inject(Api).get(); }
        }
        function mocked(api: jasmine.SpyObj<Api>, other: Mocked<Api>) { api.get(); other.get(); }
        """,
        {
            "get": resolved("Api.get"),
            "get#2": DECLARED,
            "get#3": resolved("Api.get"),
            "get#4": ambiguous("name-only", "Api.get"),
            "get#5": ambiguous("name-only", "Api.get"),
        },
    )


@pytest.mark.parametrize(
    "declaration, expected",
    [
        ("x: any", ambiguous("name-only", "Repo.find", "Other.find")),
        ("x: unknown", ambiguous("name-only", "Repo.find", "Other.find")),
        ("x: Repo", resolved("Repo.find")),
        ("x?: Repo | null", resolved("Repo.find")),
        ("x: Readonly<Repo>", resolved("Repo.find")),
        ("x: Alias", resolved("Repo.find")),
        ("x: Repo | Other", ambiguous("several-values", "Repo.find", "Other.find")),
        ("x: Either", ambiguous("several-values", "Repo.find", "Other.find")),
        ("x: string", DECLARED),
        ("x: Repo[]", DECLARED),
        ("x: Map<string, Repo>", DECLARED),
        ("x: Date", DECLARED),
        ("x: Record<string, () => void>", ambiguous("name-only", "Repo.find", "Other.find")),
    ],
)
def test_declared_types(declaration, expected):
    check(
        f"""
        class Repo {{ find() {{}} }}
        class Other {{ find() {{}} }}
        type Alias = Repo;
        type Either = Repo | Other;
        function use({declaration}) {{ x?.find(); }}
        """,
        {"find": expected},
    )


@pytest.mark.parametrize(
    "value, expected",
    [
        ("new Repo()", resolved("Repo.find")),
        ("make()", resolved("Repo.find")),
        ("await later()", resolved("Repo.find")),
        ("await declared()", resolved("Repo.find")),
        ("later()", UNKNOWN_RECEIVER),  # a promise has no `missing`; see the second call
        ("source as Repo", resolved("Repo.find")),
        ("source as any", ambiguous("name-only", "Repo.find")),
        ("loose()", ambiguous("name-only", "Repo.find")),
        ("new Map()", DECLARED),
        ("`text`", DECLARED),
        ("repos[0]", resolved("Repo.find")),
        ("generic(new Repo())", ambiguous("name-only", "Repo.find")),
    ],
)
def test_values(value, expected):
    check(
        f"""
        class Repo {{ find() {{}} }}
        function make() {{ return new Repo(); }}
        async function later() {{ return new Repo(); }}
        async function declared(): Promise<Repo> {{ return null; }}
        function loose(): any {{ return new Repo(); }}
        function generic<T>(item: T): T {{ return item; }}
        const repos: Repo[] = [];
        async function use(source) {{ const x = {value}; x.find(); }}
        """,
        {"find": DECLARED if value == "later()" else expected},
    )


def test_this_generics_tags_and_optional_calls():
    check(
        """
        class Box<T extends Item> {
          item: T;
          self(): this { return this; }
          open() {
            this.item.use();
            this.self().open?.();
            [1].forEach(() => this.open());
            [1].forEach(function () { this.open(); });
            tag`x`;
          }
        }
        class Item { use() {} }
        function tag(parts) {}
        const api = { a() { this.b(); }, b() {} };
        const spread = { c() {}, ...more };
        spread.c();
        api.toString();
        api.b = other;
        api.b();
        """,
        {
            "use": resolved("Item.use"),
            "self": resolved("Box.self"),
            "open": resolved("Box.open"),
            "open#2": resolved("Box.open"),
            "open#3": ambiguous("name-only", "Box.open"),
            "tag": resolved("tag"),
            "b": ambiguous("name-only", "api.b"),  # another object may run a literal's method
            "c": FUNCTION_VALUE,
            "toString": DECLARED,
            "b#2": ambiguous("several-values", "api.b"),
        },
    )


def test_types_declared_inside_a_block_stay_there():
    check(
        """
        import { Shape } from "outside";
        test("x", () => {
          interface Shape { area(): void }
          type Local = Shape;
          const s: Local = make();
          s.area();
        });
        function draw(shape: Shape) { shape.area(); }
        """,
        {"area": FUNCTION_VALUE, "area#2": DECLARED},
    )


def test_overloads_merging_namespaces_and_declaration_files():
    check(
        """
        import { built, typed, Ambient } from "./vendor";
        import { real } from "./both";
        function over(a: string): void;
        function over(a: any) {}
        over("");
        class C { m(a: string): void; m(a: any) {} }
        new C().m("");
        namespace N.Deep { export function f() {} function g() {} f(); g(); }
        N.Deep.f();
        interface C { extra(): void }
        new C().extra();
        declare function native(): void;
        native();
        built(); typed.go(); new Ambient().go(); real();
        document.title.trim();
        declare global { interface Window { boot(): void } }
        function start(w: Window) { w.boot(); w.alert(); }
        """,
        {
            "over": resolved("over"),
            "m": resolved("C.m"),
            "f": resolved("N.Deep.f"),
            "g": resolved("N.Deep.g"),
            "f#2": resolved("N.Deep.f"),
            "extra": FUNCTION_VALUE,
            "native": FUNCTION_VALUE,
            "built": FUNCTION_VALUE,
            "go": ambiguous("name-only", "Ambient.go"),  # an inline type is not followed
            "go#2": FUNCTION_VALUE,
            "real": resolved("real"),
            "trim": NO_SUCH_NAME,  # what a property of an outside object holds is not known
            "boot": FUNCTION_VALUE,
            "alert": INHERITED,
        },
        vendor_d_ts="""
        export declare function built(): void;
        export declare const typed: { go(): void };
        export declare class Ambient { go(): void }
        """,
        both_js="export function real() {}",
        both_d_ts="export declare function real(): void;",
    )


def test_outside_bases_decorators_and_calls_on_outside_results():
    check(
        """
        import { Component, Base } from "outside";
        function swap(target) { return other; }
        @Component({})
        class View extends Base {
          @swap() wrapped() {}
          @Component() kept() {}
          go() { this.wrapped(); this.kept(); this.missing(); super.ngOnInit(); }
        }
        expect(1).toBe(1);
        """,
        {
            "wrapped": ambiguous("several-values", "View.wrapped"),
            "kept": resolved("View.kept"),
            "missing": INHERITED,
            "ngOnInit": INHERITED,
            "toBe": NO_SUCH_NAME,
        },
    )


def test_name_only_stays_in_its_language_family():
    found = graph(
        {
            "a.py": "class A:\n    def fetch(self):\n        pass\n\ndef go(x):\n    x.fetch()\n",
            "b.ts": "class B { fetch() {} }\nfunction go(x) { x.fetch(); x.store(); }\n",
            "c.py": "def go(x):\n    x.store()\n",
            "d.py": "class D:\n    def store(self):\n        pass\n",
        }
    )
    assert found["a.py", "fetch"] == ambiguous("name-only", "A.fetch")
    assert found["b.ts", "fetch"] == ambiguous("name-only", "B.fetch")
    assert found["b.ts", "store"] == UNKNOWN_RECEIVER
    assert found["c.py", "store"] == ambiguous("name-only", "D.store")


def test_cycles_and_deep_nesting_end():
    check(
        """
        import { a } from "./other";
        a();
        class A extends B {} class B extends A { go() { this.stop(); } }
        function ping() { return pong(); } function pong() { return ping(); }
        ping().x();
        """,
        {"a": MODULE_NOT_FOUND, "stop": UNKNOWN_RECEIVER, "x": UNKNOWN_RECEIVER},
        other_ts="export * from './m';",
    )
    deep = "f(" * 3000 + ")" * 3000
    assert build({"m.ts": deep, "tsconfig.json": "[" * 100000}).skipped == [("m.ts", "too-deep")]
    long = "f()" + ".g()" * 300 + f";\nconst x = {'[' * 400}a{']' * 400};\n"
    assert build({"m.ts": long}).skipped == []


def test_static_and_instance_members_are_apart():
    check(
        """
        import { Model } from "orm";
        class P { static create() {} static m() {} make() {} }
        class C extends P { create() {} static t() { super.create(); this.m(); } }
        C.create(); new C().create();
        class U extends Model { find() {} }
        U.find();
        class Q { m() {} }
        class R extends Q { static m = () => 1; go() { this.m(); } }
        R.m(); R.make();
        """,
        {
            "create": resolved("P.create"),  # `super.create` in a static method
            "m": resolved("P.m"),
            "create#2": resolved("P.create"),
            "create#3": resolved("C.create"),
            "find": INHERITED,
            "m#2": resolved("Q.m"),
            "m#3": resolved("R.m"),
            "make": ambiguous("name-only", "P.make"),  # the class has no static `make`
        },
    )


def test_a_field_holding_a_function_hides_a_method_of_a_subclass():
    check(
        """
        class B { m = () => 1; }
        class A extends B { m() {} }
        new A().m();
        """,
        {"m": resolved("B.m")},
    )


def test_a_name_written_through_an_outside_object_is_not_outside():
    check(
        """
        go(); window.go(); App.init(); window.App.init(); "a".cap(); helper(); made(); late();
        console.log();
        """,
        {
            "go": FUNCTION_VALUE,
            "go#2": UNKNOWN_RECEIVER,
            "init": ambiguous("name-only", "App.init"),
            "init#2": ambiguous("name-only", "App.init"),
            "cap": UNKNOWN_RECEIVER,
            "helper": FUNCTION_VALUE,
            "made": FUNCTION_VALUE,
            "late": FUNCTION_VALUE,
            "log": DECLARED,  # what is written there is from outside
        },
        path="m.mjs",
        writes_js="""
        window.go = function () {};
        window.App = { init() {} };
        String.prototype.cap = function () {};
        self.helper = () => 1;
        window["made"] = () => 1;
        this.late = () => 1;
        console.log = vi.fn();
        export {};
        """,
    )
    check("(window as any).go = () => 1; go();", {"go": FUNCTION_VALUE})


def test_script_files_share_globals_types_and_namespaces():
    check(
        """
        export function use(x: Foo, s: Svc) { x.m(); s.run(); App.f(); twice(); }
        """,
        {
            "m": resolved("Foo.m"),
            "run": ambiguous("dispatch", "Impl.run"),
            "f": resolved("App.f"),
            "twice": ambiguous("several-values", "twice", "twice"),
        },
        one_ts="""
        class Foo { m() {} }
        interface Svc { run(): void }
        class Impl implements Svc { run() {} }
        namespace App { export function f() {} }
        function twice() {}
        """,
        two_ts="function twice() {}",
    )


@pytest.mark.parametrize(
    "config, expected",
    [
        ('{"main": "main.js"}', MODULE_NOT_FOUND),
        ("{broken", MODULE_NOT_FOUND),
        ('{"exports": "./main.js"}', resolved("g")),  # a directory import does not read `exports`
        ('{"name": "x"}', resolved("g")),
    ],
)
def test_a_directory_with_a_package_json(config, expected):
    check(
        "import { g } from './a'; g();",
        {"g": expected},
        path="m.js",
        a__main_js="export function g() {}",
        a__index_js="export function g() {}",
        a__package_json=config,
    )


def test_aliases_and_workspace_packages():
    check(
        """
        import { a } from "@app/a";
        import { b } from "@org/u";
        import { c } from "@org/v";
        import { d } from "@org/u/sub";
        a(); b(); c(); d();
        """,
        {"a": MODULE_NOT_FOUND, "b": MODULE_NOT_FOUND, "c": MODULE_NOT_FOUND, "d": MODULE_NOT_FOUND},
        tsconfig_json='{"files": []}',
        tsconfig__app_json="{}",
        web__jsconfig_json='{"compilerOptions": {"paths": {"@app/*": ["app/*"]}}}',
        u__package_json='{"name": "@org/u", "source": "src/index.ts", "main": "dist/index.js"}',
        u__src__index_ts="export function b() {}",
        v__package_json='{"name": "@org/v"}',
    )


def test_a_function_of_a_block_in_a_script():
    source = "function f() {}\nif (x) { function f() {} }\nf();\nfunction h() { { function g() {} } g(); }\n"
    check(source, {"f": ambiguous("several-values", "f", "f"), "g": resolved("h.g")}, path="m.js")
    check(source + "export {};", {"f": resolved("f"), "g": DECLARED}, path="m.js")
    check("'use strict';\n" + source, {"f": resolved("f"), "g": DECLARED}, path="m.js")


def test_object_literals_whose_members_may_differ():
    check(
        """
        const k = "m";
        const o = { m() {}, go() { this.m(); }, [k]: other, n() {} };
        o.m(); o.n();
        class A { m() {} [k]() {} n() {} go() { this.m(); this.n(); } }
        class B { [Symbol.iterator]() {} m() {} go() { this.m(); } }
        class C { m() {} go() { this["m"] = other; this.m(); } }
        """,
        {
            "m": ambiguous("name-only", "A.m", "B.m", "C.m", "o.m"),
            "m#2": FUNCTION_VALUE,
            "n": resolved("o.n"),
            "m#3": FUNCTION_VALUE,
            "n#2": resolved("A.n"),
            "m#4": resolved("B.m"),
            "m#5": ambiguous("several-values", "C.m"),
        },
    )


def test_a_computed_member_may_replace_an_inherited_one():
    check(
        "class A { m() {} go() { this.m(); } }\nclass B extends A { [k]() {} }\nnew B().m();",
        {"m": ambiguous("name-only", "A.m"), "m#2": ambiguous("name-only", "A.m")},
    )


def test_a_class_decorator_of_the_repository():
    check(
        """
        function swap(c) { return other; }
        @swap
        class A { m() {} static s() {} }
        @swap() export class B { m() {} }
        new A().m(); A.s(); new B().m();
        """,
        {
            "A": ambiguous("several-values", "A"),
            "m": ambiguous("several-values", "A.m"),
            "s": ambiguous("several-values", "A.s"),
        },
    )


def test_a_member_of_an_outside_object_may_be_the_repositorys():
    check(
        """
        import fs from "fs";
        import { ComponentFixture } from "lib";
        class Page { onLink() {} }
        function use(fixture: ComponentFixture<Page>) {
          fixture.componentInstance.onLink();
          fixture.componentInstance.other();
          const page = fixture.componentInstance;
          page.onLink();
          fixture.detectChanges();
          fs.readFile();
        }
        """,
        {
            "onLink": ambiguous("name-only", "Page.onLink"),
            "other": NO_SUCH_NAME,
            "onLink#2": ambiguous("name-only", "Page.onLink"),
            "detectChanges": DECLARED,
            "readFile": DECLARED,
        },
    )


def test_fields_implement_interface_methods():
    check(
        """
        interface Api { get(): void }
        class Real { get() {} }
        function one() {}
        function two() {}
        function three() {}
        function four() {}
        const pair = { get: one };
        const get = two;
        const short = { get };
        class Field { get = three; }
        class Set { get; constructor() { this.get = four; } }
        function use(api: Api) { api.get(); }
        """,
        {"get": ambiguous("several-values", "Real.get", "four", "one", "three", "two")},
    )


def test_calls_inside_computed_names():
    built = build({"m.js": "function k() {}\nclass A { [k()]() {} [k()] = 1; }\nconst o = { [k()]: 1, [k()]() {} };"})
    assert [row[5:] for row in built.calls] == [("k", "resolved", None)] * 4


def test_many_writes_of_one_field_stay_cheap(monkeypatch):
    looked_up = []
    look_up = Program._look_up
    monkeypatch.setattr(Program, "_look_up", lambda self, *key: looked_up.append(key) or look_up(self, *key))
    built = build({"m.ts": "class A {}\nconst o = new A();\n" + "o.f = () => 1;\n" * 300 + "o.f();\n" * 300})
    assert len(built.calls) == 301 and len(looked_up) <= 3


def test_what_a_file_that_does_not_parse_may_have_declared():
    found = graph(
        {
            "base.ts": "export class Base { run() {} }\n",
            "broken.ts": "import { Base } from './base';\nexport class Sub extends Base { own() {} }\nconst = ;\n",
            "m.ts": """
                import { Sub } from './broken';
                export function g(s: Sub) { s.own(); s.run(); }
                """,
        }
    )
    assert found["m.ts", "own"] == resolved("Sub.own")
    assert found["m.ts", "run"] == ambiguous("name-only", "Base.run")


@pytest.mark.parametrize("name", ["@/x", "~/x", "#x", "$lib/x", "Components/x", "@App/x", "_x"])
def test_a_name_npm_does_not_allow_is_an_alias(name):
    check(f"import {{ f }} from '{name}'; f();", {"f": MODULE_NOT_FOUND})


@pytest.mark.parametrize("name", ["node:fs", "@scope/x/Sub", "lodash.get", "fs/promises"])
def test_a_name_from_outside(name):
    check(f"import {{ f }} from '{name}'; f();", {"f": DECLARED})


@pytest.mark.parametrize(
    ("literal", "expected"),
    [
        ("{ h: real, go() { this.h(); } }", ambiguous("name-only", "Z.h", "base.h", "real")),
        ("{ h: base.h, go() { this.h(); } }", ambiguous("name-only", "Z.h", "base.h")),
        ("{ real, go() { this.real(); } }", ambiguous("name-only", "real")),
        ("{ h: real, set(x) { this.h = x; }, go() { this.h(); } }", ambiguous("name-only", "Z.h", "base.h", "real")),
    ],
)
def test_this_in_a_literal_keeps_what_the_literal_holds(literal, expected):
    source = "function real() {}\nconst base = { h() {} };\nclass Z { h() {} }\n"
    callee = "real" if ".real()" in literal else "h"
    check(f"{source}export const o = {literal};", {callee: expected}, path="m.js")


@pytest.mark.parametrize(
    "source",
    [
        "window.go = function () {};\nwindow.run = window.go;\n",
        "function real() {}\nwindow.run = window.go;\nwindow.go = window.on;\nwindow.on = real;\n",
    ],
)
def test_writes_through_a_global_are_followed_to_the_end(source):
    check("run();", {"run": FUNCTION_VALUE}, path="m.js", setup_js=source)


def test_super_skips_what_each_instance_is_given():
    check(
        """
        class P { m() {} }
        class B extends P { m = () => 1; }
        class A extends B { go() { super.m(); } }
        class C extends P { m() {} n = 1; }
        class D extends C { m = () => 2; go() { super.m(); } }
        """,
        {"m": resolved("P.m"), "m#2": resolved("C.m")},
        path="m.js",
    )
    check(
        """
        class P { m() {} }
        class B extends P { [key]() {} }
        class A extends B { go() { super.m(); } }
        """,
        {"m": ("ambiguous", "name-only", ["P.m"])},
        path="m.js",
    )


def test_a_value_of_a_script_may_not_be_there_for_a_module():
    others = {"lib_js": "function load() {}\nclass A {}\n"}
    check(
        "load(); new A(); export {};",
        {"load": ambiguous("several-values", "load"), "A": ambiguous("several-values", "A")},
        path="m.js",
        **others,
    )
    check("load(); new A();", {"load": resolved("load"), "A": resolved("A")}, path="m.js", **others)


@pytest.mark.parametrize(
    ("body", "parameter"),
    [
        ("f(C: typeof A) { C.m(); }", "m"),
        ("f(c: unknown) { (c as typeof A).m(); }", "m"),
    ],
)
def test_the_type_of_a_class_may_be_a_subclass(body, parameter):
    source = f"class A {{ static m() {{}} }}\nclass B extends A {{ static m() {{}} }}\nfunction {body}"
    check(source, {parameter: ambiguous("dispatch", "A.m", "B.m")})


def test_the_constructor_of_this_may_be_a_subclass():
    check(
        """
        class A {
            static s() {}
            go() { (this.constructor as typeof A).s(); this.constructor.s(); }
        }
        class B extends A { static s() {} }
        """,
        {"s": ambiguous("dispatch", "A.s", "B.s"), "s#2": ambiguous("dispatch", "A.s", "B.s")},
    )


@pytest.mark.parametrize(
    "base",
    [
        "Mixin(Base)",
        "Outer(Mixin(Base))",
        "mix(getBase())",
        "mix(flag ? Base : Other)",
        "mix((Base))",
        "mix(Base || Other)",
        "mix(class extends Base {})",
    ],
)
def test_what_a_base_written_as_a_call_is_given_may_be_a_base(base):
    check(
        f"""
        function Mixin(B) {{ return class extends B {{}}; }}
        const Outer = Mixin;
        function getBase() {{ return Base; }}
        class Other {{}}
        class Base {{ foo() {{}} only() {{}} bar() {{ this.foo(); }} }}
        class A extends {base} {{ foo() {{}} }}
        new A().only();
        """,
        {"foo": ambiguous("dispatch", "A.foo", "Base.foo"), "only": ambiguous("name-only", "Base.only")},
        path="m.js",
    )


@pytest.mark.parametrize("value", ["consoleLogger", "console"])
def test_the_type_of_a_value_that_is_not_a_class_says_nothing(value):
    check(
        f"""
        const consoleLogger = {{ info() {{}} }};
        function work(logger: typeof {value}) {{ logger.info(); }}
        """,
        {"info": ambiguous("name-only", "consoleLogger.info")},
    )


@pytest.mark.parametrize(
    "made",
    [
        "const M = mix(Base);",
        "let M; M = mix(Base);",
        "const M = mix(Other).with(Base);",
        "import M from './made';",
        "import { N as M } from './made';",
        "const M = require('./common');",
        "const { M } = require('./object');",
        "const { S: M } = require('./object');",
        "const c = require('./object'); const M = c.S;",
        "import { M } from './object';",
        "import { M } from './both';",
        "import M = require('./equals');",
        "import M from './equals';",
        "const ns = { M: mix(Base) }; const M = ns.M;",
        "const { M } = require('./both');",
        "const c = require('./both'); const M = c.M;",
        "const { S: M } = require('./spread');",
        "const c = require('./spread'); const M = c.S;",
        "class Holder { static M = mix(Base) } const M = Holder.M;",
        "class DB { Model = mix(Base) } const db = new DB(); const M = db.Model;",
        "class DB { constructor() { this.Model = mix(Base); } } const M = new DB().Model;",
    ],
)
def test_a_base_that_is_a_name_made_by_a_call(made):
    source = f"""
    import {{ mix }} from 'ext';
    import {{ Base }} from './base';
    class Other {{}}
    {made}
    class C extends M {{ label() {{}} }}
    new C().describe();
    """
    found = graph(
        {
            "m.ts": source,
            "base.ts": "export class Base { describe() { this.label(); } label() {} }\n",
            "made.ts": "import { mix } from 'ext';\nimport { Base } from './base';\n"
            "export default mix(Base);\nexport const N = mix(Base);\n",
            "common.js": "const { Base } = require('./base');\nmodule.exports = require('ext').mix(Base);\n",
            "object.js": "const { mix } = require('ext');\nconst { Base } = require('./base');\n"
            "const S = mix(Base);\nmodule.exports = { S, M: mix(Base) };\n",
            "both.js": "const { mix } = require('ext');\nconst { Base } = require('./base');\n"
            "module.exports = require('ext')();\nmodule.exports.M = mix(Base);\n",
            "spread.js": "const { mix } = require('ext');\nconst { Base } = require('./base');\n"
            "const o = { S: mix(Base) };\nconst p = { ...o, ...p };\nmodule.exports = { ...p };\n",
            "equals.ts": "import { mix } from 'ext';\nimport { Base } from './base';\nexport = mix(Base);\n",
        }
    )
    assert found["base.ts", "label"] == ambiguous("dispatch", "Base.label", "C.label")
    assert found["m.ts", "describe"] == ambiguous("name-only", "Base.describe")


def test_brackets_the_parser_would_crash_on_leave_the_file_out():
    assert build({"m.js": "{x:" * 100_000}).skipped == [("m.js", "too-deep")]


def test_a_base_written_as_a_chain_of_calls():
    check(
        """
        class Base { foo() {} bar() { this.foo(); } }
        class A extends mix(Base).with(Other) { foo() {} }
        """,
        {"foo": ambiguous("dispatch", "A.foo", "Base.foo")},
    )


def test_the_package_of_an_outside_call():
    source = """
        import { inject } from '@angular/core';
        import { HttpClient } from '@angular/common/http';
        import * as fs from 'fs';
        import { join } from 'node:path';
        import each from 'lodash/each';
        class S {
          private other = inject(HttpClient);
          constructor(private http: HttpClient) {}
          run(items: Array<HttpClient>) {
            this.http.get('x').subscribe();
            this.other.post('x');
            fs.readFileSync('x');
            join();
            each();
            fetch('x');
            items.map(x => x);
            for (const i of items) { i.put('x'); }
            [1].forEach(x => x);
          }
        }
    """
    built = build({"m.ts": source})
    found = {row[0]: row[1] for row in built.facts}
    assert {row[5]: found.get(row[0]) for row in built.calls if row[6] == "external"} == {
        "inject": "@angular/core",
        "get": "@angular/common/http",
        "subscribe": None,
        "post": "@angular/common/http",
        "readFileSync": "node:fs",
        "join": "node:path",
        "each": "lodash",
        "fetch": "<global>.fetch",
        "map": "<global>.Array",
        "put": "@angular/common/http",
        "forEach": None,
    }


# Errors


def facts(source, **others):
    """callee -> (fate, the line of what gives it), for the calls of `m.ts` that have a fate."""
    built = build({"m.ts": source, **{f"{name}.ts": text for name, text in others.items()}})
    names = {row[0]: row[5] for row in built.calls if row[2] == "m.ts"}
    return {names[call]: (fate, line) for call, _, fate, line in built.facts if fate and call in names}


@pytest.mark.parametrize(
    ("handler", "fate"),
    [
        ("catch {}", ("caught", 3)),
        ("catch (error) { log(error); }", ("caught", 3)),
        ("catch (error) { throw error; }", None),
        ("catch (error) { log(); throw new Gone(error); }", None),
        ("catch (error) { if (x) throw error; }", ("unclear", 3)),
        ("catch (error) { for (;;) break; throw error; }", ("unclear", 3)),
        ("catch (error) { process.exit(1); }", ("unclear", 3)),
        ("catch (error) { reject(error); }", ("unclear", 3)),
        ("catch (error) { return Promise.reject(error); }", ("unclear", 3)),
        ("catch (error) { return throwError(() => error); }", ("unclear", 3)),
        ("catch (error) { return new Promise((a, b) => b(error)); }", ("unclear", 3)),
        ("catch (error) { later(() => { throw error; }); }", ("caught", 3)),
        ("finally {}", None),
    ],
)
def test_what_a_try_does_with_an_error_of_its_body(handler, fate):
    assert facts(f"try {{\n  JSON.parse(x);\n}} {handler}\n").get("parse") == fate


@pytest.mark.parametrize(
    ("statement", "fate"),
    [
        # inside `try { ... } catch {}` on line 3, with `fetch` a global
        ("await fetch(u);", ("caught", 3)),
        ("fetch(u);", ("unclear", 3)),
        ("const p = fetch(u);", ("unclear", 3)),
        ("return fetch(u);", ("unclear", 3)),
        ("return await fetch(u);", ("caught", 3)),
        ("(await fetch(u)) as Response;", ("caught", 3)),
        ("await (fetch(u) as Promise<Response>);", ("caught", 3)),
        ("(() => fetch(u))();", None),
        ("on(async () => { await fetch(u); });", None),
        ("class A { x = fetch(u); }", ("unclear", 2)),  # not guarded
        ("const o = { x: await fetch(u) };", ("caught", 3)),
        # chains
        ("await fetch(u).then(a);", ("caught", 3)),
        ("fetch(u).then(a);", ("unclear", 3)),
        ("return fetch(u).finally(a);", ("unclear", 3)),
        ("fetch(u).catch(report);", ("caught", 2)),
        ("fetch(u).catch(this.report);", ("caught", 2)),
        ("fetch(u).catch(() => null);", ("caught", 2)),
        ("fetch(u).then(a).catch(function (e) { log(e); }).then(b);", ("caught", 2)),
        ("fetch(u).then(a, b);", ("caught", 2)),
        ("fetch(u).catch(reject);", ("unclear", 2)),
        ("fetch(u).catch(make());", ("unclear", 2)),
        ("fetch(u).catch(undefined);", ("unclear", 2)),
        ("fetch(u).catch();", ("unclear", 2)),
        ("fetch(u).catch((e) => Promise.reject(e));", ("unclear", 2)),
        ("fetch(u).catch((e) => { if (e) throw e; });", ("unclear", 2)),
        ("fetch(u).catch((e) => { throw e; });", ("unclear", 3)),
        ("await fetch(u).catch((e) => { throw e; });", ("caught", 3)),
        ("fetch(u).catch((e) => { throw e; }).catch(report);", ("caught", 2)),
        ("await fetch(u).pipe(map(a));", ("unclear", 2)),
        ("fetch(u).then(a).toPromise();", ("unclear", 2)),
        ("fetch(u)!.other().catch(report);", ("unclear", 2)),
    ],
)
def test_what_becomes_of_a_call_that_may_give_a_promise(statement, fate):
    assert facts(f"async function f() {{ try {{\n{statement}\n}} catch {{}} }}\n").get("fetch") == fate


@pytest.mark.parametrize(
    ("statement", "fate"),
    [
        ("await fetch(u);", None),
        ("return fetch(u);", None),
        ("return await fetch(u);", None),
        ("return fetch(u).then(a);", None),
        ("await fetch(u).then(a);", None),
        ("fetch(u);", ("unclear", 2)),
        ("fetch(u).then(a);", ("unclear", 2)),
    ],
)
def test_what_passes_to_the_caller_outside_any_try(statement, fate):
    assert facts(f"async function f() {{\n{statement}\n}}\n").get("fetch") == fate


def test_a_body_that_runs_elsewhere_is_not_guarded():
    body = "on(() => JSON.parse(a)); class A { x = Object.keys(b); static { String(c); } m() { Number(d); } }"
    assert set(facts(f"try {{\n{body}\n}} catch {{}}\n")) == {"on"}


def test_the_links_of_a_chain_have_no_facts_of_their_own():
    built = build({"m.ts": "import { get } from 'x';\nget().then(a).catch(b).finally(c);\nfetch(u).pipe(d);\n"})
    names = {row[0]: row[5] for row in built.calls}
    assert sorted((names[call], package, fate) for call, package, fate, _ in built.facts) == [
        ("fetch", "<global>.fetch", "unclear"),
        ("get", "x", "caught"),
    ]


@pytest.mark.parametrize(
    ("definition", "call", "fate"),
    [
        ("async function g() {}", "g();", ("unclear", 3)),
        ("async function g() {}", "await g();", ("caught", 3)),
        ("function g() {}", "g();", ("caught", 3)),
        ("function g() { return 1; }", "g();", ("caught", 3)),
        ("function g() { return fetch(u); }", "g();", ("unclear", 3)),
        ("function g() { return other(); }\nasync function other() {}", "g();", ("unclear", 3)),
        ("function g(): Promise<void> { return h; }", "g();", ("unclear", 3)),
        ("type R = Promise<void>;\nfunction g(): R { return h; }", "g();", ("unclear", 3)),
        ("function g(): AxiosPromise | null { return h; }", "g();", ("unclear", 3)),
        ("function g(): string { return h; }", "g();", ("caught", 3)),
        ("function* g() {}", "g();", ("unclear", 3)),
        ("const g = 1;", "JSON.parse(x).g();", ("unclear", 2)),
    ],
)
def test_whether_what_the_repository_gives_may_be_a_promise(definition, call, fate):
    source = f"async function f() {{ try {{\n{call}\n}} catch {{}} }}\n{definition}\n"
    assert facts(source).get("g" if "parse" not in call else "parse") == fate


@pytest.mark.parametrize(
    ("call", "fate"),
    [
        ("JSON.parse(x);", ("caught", 3)),
        ("new Date();", ("caught", 3)),
        ("fs.readFileSync(p);", ("caught", 3)),
        ("Array.fromAsync(x);", ("unclear", 3)),
        ("new Client();", ("unclear", 3)),
        ("const JSON = load(); JSON.stringify(x);", ("unclear", 3)),
    ],
)
def test_which_outside_calls_surely_give_no_promise(call, fate):
    name = call.split("(")[-2].split(".")[-1].split()[-1]
    assert facts(f"try {{\n{call}\n}} catch {{}}\n").get(name) == fate


@pytest.mark.parametrize(
    ("chain", "fate"),
    [
        ("subscribe();", ("stops", 2)),
        ("subscribe(r => r);", ("stops", 2)),
        ("subscribe({ next: a, complete() {} });", ("stops", 2)),
        ("subscribe(a);", ("unclear", 2)),
        ("subscribe(...a);", ("unclear", 2)),
        ("subscribe({ ...a });", ("unclear", 2)),
        ("subscribe({ [a]: b });", ("unclear", 2)),
        ("subscribe(a, b);", ("caught", 2)),
        ("subscribe(null, e => log(e));", ("caught", 2)),
        ("subscribe(a, undefined);", ("unclear", 2)),
        ("subscribe({ error });", ("caught", 2)),
        ("subscribe({ error: this.onError });", ("caught", 2)),
        ("subscribe({ error: e => log(e) });", ("caught", 2)),
        ("subscribe({ error(e) { log(e); } });", ("caught", 2)),
        ("subscribe({ error: e => { throw e; } });", ("unclear", 2)),
        ("subscribe({ error: e => observer.error(e) });", ("unclear", 2)),
        ("subscribe(a, this.subscriber.error);", ("unclear", 2)),
        ("subscribe({ error: e => this.logger.error(e) });", ("caught", 2)),
        ("pipe(map(a), tap(b)).subscribe();", ("stops", 2)),
        ("pipe(map(a), other).subscribe();", ("unclear", 2)),
        ("pipe(...a).subscribe();", ("unclear", 2)),
        ("pipe(catchError(() => of(1))).subscribe();", ("caught", 2)),
        ("pipe(catchError(() => EMPTY)).subscribe();", ("caught", 2)),
        ("pipe(catchError((e, source$) => source$)).subscribe();", ("caught", 2)),
        ("pipe(catchError(e => e)).subscribe();", ("unclear", 2)),
        ("pipe(catchError(e => { const err$ = throwError(() => e); return err$; })).subscribe();", ("unclear", 2)),
        ("pipe(catchError(e => { log(e); return []; })).subscribe();", ("caught", 2)),
        ("pipe(catchError(e => throwError(() => e))).subscribe();", ("stops", 2)),
        ("pipe(catchError(e => { throw e; })).subscribe();", ("stops", 2)),
        ("pipe(catchError(e => { if (e) return of(1); return throwError(() => e); })).subscribe();", ("unclear", 2)),
        ("pipe(catchError(e => { log(e); })).subscribe();", ("unclear", 2)),
        ("pipe(catchError(() => null)).subscribe();", ("unclear", 2)),
        ("pipe(catchError(make())).subscribe();", ("unclear", 2)),
        ("pipe(catchError(this.rethrow)).subscribe();", ("stops", 2)),
        ("pipe(catchError(e => this.rethrow(e))).subscribe();", ("stops", 2)),
        ("pipe(catchError(e => this.branches(e))).subscribe();", ("stops", 2)),
        ("pipe(catchError(this.swallow)).subscribe();", ("caught", 2)),
        ("pipe(catchError(this.forward)).subscribe();", ("unclear", 2)),
        ("pipe(catchError(this.missing)).subscribe();", ("unclear", 2)),
        ("pipe(map(a));", ("unclear", 2)),
    ],
)
def test_what_an_observable_chain_does_with_an_error(chain, fate):
    source = f"""class A {{ f() {{ try {{
this.api.get(u).{chain}
}} catch {{}} }}
rethrow(e) {{ return throwError(() => e); }}
branches(e) {{ if (e) {{ return throwError(() => e); }} else {{ throw e; }} }}
swallow(e) {{ return of(e); }}
forward(e) {{ return this.swallow(e); }}
}}
"""
    assert facts(source).get("get") == fate


@pytest.mark.parametrize(
    ("statement", "fate"),
    [
        # inside `try { ... } catch {}` on line 3
        ("return get().pipe(map(a));", None),
        ("await firstValueFrom(get());", ("caught", 3)),
        ("await lastValueFrom(get().pipe(map(a)));", ("caught", 3)),
        ("firstValueFrom(get()).catch(log);", ("caught", 2)),
        ("firstValueFrom(get());", ("unclear", 3)),
        ("of(1).pipe(switchMap(() => get())).subscribe();", ("stops", 2)),
        ("of(1).pipe(switchMap(() => { return get(); }), catchError(() => of(2))).subscribe();", ("caught", 2)),
        ("this.items$.pipe(mergeMap(x => get())).subscribe({ error: log });", ("caught", 2)),
        ("return of(1).pipe(switchMap(() => get()));", ("unclear", 2)),
        ("await firstValueFrom(of(1).pipe(switchMap(() => get())));", ("caught", 3)),
        ("a().pipe(mergeMap(x => b().pipe(concatMap(() => get())))).subscribe();", ("stops", 2)),
        ("a().pipe(map(x => b().pipe(concatMap(() => get())))).subscribe();", ("unclear", 2)),
    ],
)
def test_where_an_observable_takes_its_error(statement, fate):
    assert facts(f"async function f() {{ try {{\n{statement}\n}} catch {{}} }}\n").get("get") == fate


def test_a_pipe_of_what_is_no_call_reads_its_own_operators():
    source = "this.a$.pipe(catchError(() => of(1))).subscribe();\nthis.b$.subscribe();\n"
    assert facts(source) == {
        "pipe": ("caught", 1),
        "of": ("stops", 1),
        "catchError": ("unclear", 1),
        "subscribe": ("unclear", 2),
    }


@pytest.mark.parametrize(
    ("statement", "fate"),
    [
        ("a$.pipe(map(() => fetch(u)), catchError(() => of(1))).subscribe();", ("unclear", 1)),
        ("a$.pipe(finalize(() => fetch(u))).subscribe({ error: log });", ("unclear", 1)),
        ("a$.pipe(tap(() => fetch(u).then(b))).subscribe({ error: log });", ("unclear", 1)),
        ("a$.pipe(tap(() => b$.pipe(switchMap(() => fetch(u))))).subscribe({ error: log });", ("unclear", 1)),
        ("a$.pipe(tap(() => save())).subscribe({ error: log });", ("unclear", 1)),
        ("a$.pipe(map(() => shape())).subscribe({ error: log });", ("caught", 1)),
        ("a$.pipe(map(() => JSON.parse(u))).subscribe();", ("stops", 1)),
        ("a$.pipe(mergeMap(() => fetch(u))).subscribe({ error: log });", ("caught", 1)),
    ],
)
def test_only_a_flattening_operator_hears_what_its_function_returns(statement, fate):
    source = f"{statement}\nasync function save() {{}}\nfunction shape() {{ return 1; }}\n"
    found = facts(source)
    assert found.get("fetch", found.get("save", found.get("shape", found.get("parse")))) == fate


@pytest.mark.parametrize(
    ("statement", "fate"),
    [
        ("fetch(u).catch(rethrow);", ("unclear", 3)),
        ("await fetch(u).catch(rethrow);", ("caught", 3)),
        ("await fetch(u).then(a, rethrow);", ("caught", 3)),
        ("await fetch(u).catch(report);", ("caught", 2)),
        ("await fetch(u).catch(some);", ("unclear", 2)),
        ("await fetch(u).catch(outside);", ("caught", 2)),
    ],
)
def test_a_repository_function_given_to_a_promise_by_name_is_judged(statement, fate):
    functions = (
        "function rethrow(e) { throw e; }\nfunction report(e) { log(e); }\nfunction some(e) { if (e) throw e; }\n"
    )
    source = f"async function f() {{ try {{\n{statement}\n}} catch {{}} }}\n{functions}"
    assert facts(source).get("fetch") == fate


@pytest.mark.parametrize(
    ("statement", "given"),
    [
        ("await run(() => 1);", True),
        ("return run(1, function () {});", True),
        ("await new Promise((resolve) => resolve());", True),
        ("return run(() => 1).catch(log);", True),
        ("const a = Array.from(x, (y) => y);", True),
        ("return setTimeout(() => 1);", False),
        ("return window.setTimeout(() => 1, 5);", False),
        ("const a = run(() => 1);", False),
        ("run(() => 1);", False),
        ("run(() => 1).then(log);", False),
        ("await p.then((y) => y);", False),
        ("await o.pipe((y) => y);", False),
        ("o.subscribe((y) => y);", False),
    ],
)
def test_which_functions_give_their_error_to_the_call(statement, given):
    built = build({"m.ts": f"async function f() {{\n{statement}\n}}\n"})
    lines = {row[0]: row[3] for row in built.calls}
    assert [lines[call] for _, call in built.callbacks] == ([2] if given else [])


def test_a_function_given_to_a_base_class_call_is_tied_to_that_call():
    built = build({"m.ts": "const A = class extends Object.assign(() => 1) {};\n"})
    names = {row[0]: row[3] for row in built.definitions}
    assert [names[definition] for definition, _ in built.callbacks] == ["<anonymous>"]
