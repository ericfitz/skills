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
        {"helper": FUNCTION_VALUE, "other": DECLARED},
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
            "b": ambiguous("several-values", "api.b"),  # it is written to from outside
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
            "trim": DECLARED,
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
