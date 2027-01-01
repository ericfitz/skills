/* The dependency report page: draws, filters, rolls up and navigates the data model.py built.
   Elements are built and given text; no value is ever parsed as HTML. */
"use strict";
const D = JSON.parse(document.getElementById("data").textContent);
const NAME = D.system.name;

/* ---------- wording ---------- */
const CATS = {
  package: { label: "App libraries", one: "Library", q: "Code written by others that your code is built with." },
  ospkg: { label: "OS packages", one: "OS package", q: "Packages the operating system image must have installed." },
  buildtool: { label: "Build and deploy tools", one: "Build or deploy tool", q: "Automation that builds, tests or deploys the system. Never part of the running app." },
  service: { label: "External services", one: "External service", q: "Databases, queues and outside APIs the system relies on." },
  config: { label: "Settings", one: "Setting", q: "Values the system reads to decide how it behaves." },
  security: { label: "Secrets and permissions", one: "Secret or permission", q: "Credentials and access rights the system must be given. Names only, never values." },
  network: { label: "Network connections", one: "Network connection", q: "Hosts, ports and network rules the system relies on." },
  platform: { label: "Compute and platform", one: "Platform need", q: "CPU, memory, operating system and language runtime the system expects." },
};
const CAT_IDS = Object.keys(CATS);
const KINDS = {
  database: "Databases", cache: "Caches", queue: "Message queues", "object-store": "File storage", search: "Search", api: "APIs",
  env: "Environment variables", file: "Config file entries", flag: "Command-line flags", remote: "Remote configuration",
  constant: "Constants in code", unknown: "Source not known",
  secret: "Secrets", "credential-ref": "Credential references", permission: "Permissions", role: "Roles", policy: "Policies",
  "certificate-ref": "Certificates",
  hostname: "Host names", ip: "IP addresses", port: "Ports", dns: "DNS records", egress: "Outgoing rules", proxy: "Proxies",
  ingress: "Incoming routes",
  cpu: "CPU", memory: "Memory", disk: "Disk", gpu: "Graphics processors", arch: "Processor type", os: "Operating system",
  "runtime-version": "Language runtimes", "cloud-service": "Cloud services", "github-actions": "GitHub Actions", terraform: "Terraform",
};
const FIELDS = {
  version: "Version", ecosystem: "Ecosystem", pinned: "Exact version locked", version_constraint: "Version asked for",
  resolution: "Version taken from", package_manager: "Package manager", purl: "Package URL", loading_sites: "Loaded by name at",
  kind: "Kind", protocol: "Protocol", client_library: "Client library", managed_by: "Managed by", config_keys: "Settings it reads",
  used_by: "Used by", key: "Key", mechanism: "Supplied through", required: "Required", default: "Default", consumed_by: "Read by",
  validated: "Checked when read", provider: "Provider", granted_to: "Granted to", rotation_declared: "Rotation declared",
  scope: "Scope", direction: "Direction", resolution_mechanism: "Resolved by", value: "Value", declared_value: "Declared value",
  source: "Declared in", component: "Component",
};
const COLS = ["Time limits and retries", "Error handling", "Logging and metrics", "Health check", "Alarms"];
const ST = {
  found: { label: "Found", v: "ok" }, partial: { label: "Partly found", v: "part" }, none: { label: "Not found", v: "none" },
  unknown: { label: "Could not check", v: "unk" }, na: { label: "Does not apply", v: "na" },
};
const HANDLING = {
  timeout: "Time limit", deadline: "Deadline", retry: "Retry", "circuit-breaker": "Circuit breaker", fallback: "Fallback",
  validation: "Validation", metric: "Metric", log: "Log", alarm: "Alarm", health_check: "Health check", other: "Other",
};
const RESULTS = { uncaught: "uncaught", ignored: "ignored", not_determined: "not determined", caught: "caught" };
const STOPS = { request: "the request", job: "the job", process: "the process" };
const THROUGH = { callback: "a callback", interface: "an interface" };
const WHY = {
  "unclear-caller": "the callers could not all be found", "unclear-handling": "what the code does with the error could not be read",
  "shared-package": "the calls go through a package that several dependencies share", "unseen-handler": "a handler whose code cannot be seen",
  "not-an-entry-point": "the path does not end at a known entry point", limit: "more paths than are checked", "no-client-call": "no call to it was found",
  "not-an-error": "the value that is dropped is not an error", "some-error-types": "the handler names only some error types, and where others go was not followed",
};
const PH = { build: "Needed to build", startup: "Needed to start", runtime: "Used while running" };
const CONFIDENCE = { high: "Scan complete", partial: "Scan partly complete", low: "Scan incomplete", null: "Scan completeness not recorded" };
const SEARCHED = { high: "complete", partial: "partly complete", low: "incomplete", null: "completeness not recorded" };
const CHECK_TXT = { upstream_health: "must be reachable and working", presence: "must be present", bound: "must stay within its limit" };

/* ---------- data ---------- */
const I = new Map(D.items.map(i => [i.id, i]));
const ITEMS = D.items;
const PARTS = new Map(D.parts.map(p => [p.id, p]));
const TYPE = new Map(D.types.map(t => [t.id, t]));
const nameOf = id => (I.get(id) || PARTS.get(id))?.name ?? id;
// The page types of the contract's one `package` category, with what to call one in a sentence.
const LIB_TYPES = { package: "A library", ospkg: "An operating system package", buildtool: "A build or deploy tool" };
const isLib = id => I.get(id)?.type in LIB_TYPES;
const NEEDED_BY = new Map();
const addBy = (b, a) => (NEEDED_BY.get(b) ?? NEEDED_BY.set(b, []).get(b)).push(a);
for (const [p, ids] of Object.entries(D.part_needs)) ids.forEach(b => addBy(b, p));
for (const it of ITEMS) it.needs.forEach(b => addBy(b, it.id));
const details = it => it.record.details || {};
// Never only behind another library's T: those a part is linked to and those the project names itself.
const TOP = new Set([...Object.values(D.part_needs).flat(), ...ITEMS.filter(i => details(i).direct === true).map(i => i.id)]);
const kindOf = it => {
  const d = details(it);
  if (it.type === "package" || it.type === "ospkg") {
    const [named, pulled] = it.type === "ospkg" ? ["Installed by a Dockerfile", "Found in the image"] : ["Used directly by your code", "Brought in by other libraries"];
    return d.direct === true ? named : d.direct === false ? pulled : "How it was asked for is not recorded";
  }
  const k = it.type === "config" ? d.mechanism : it.type === "buildtool" ? d.ecosystem : d.kind;
  return k ? KINDS[k] ?? String(k) : "Kind not recorded";
};
const inPart = (it, p) => p === "-" ? !it.parts.length : it.parts.includes(p);
const UNTIED = ITEMS.filter(i => !i.parts.length);

/* ---------- rollup: the one place a weakest status is worked out ---------- */
const RANK = ["na", "found", "unknown", "partial", "none"];  // weakest last
const weaker = (a, b) => RANK.indexOf(b) > RANK.indexOf(a) ? b : a;
const roll = its => COLS.map((_, i) => {
  const all = its.filter(x => x.protection).map(x => x.protection[i].status).filter(s => s !== "na");
  const status = all.reduce(weaker, "na");
  return { status, n: all.filter(s => s === status).length, of: all.length };
});
const worstOf = its => roll(its).map(r => r.status).reduce(weaker, "na");

/* ---------- helpers ---------- */
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "on") for (const [ev, fn] of Object.entries(v)) e.addEventListener(ev, fn);
    else if (k === "css") e.style.cssText = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false && k !== "") e.append(k.nodeType ? k : String(k));
  return e;
}
const $ = id => document.getElementById(id);
const col = cat => `--c:var(--k-${cat})`;
const num = n => n.toLocaleString("en-US");
const plural = (n, s, p) => `${num(n)} ${n === 1 ? s : p ?? s + "s"}`;
const countBy = (arr, fn) => { const m = new Map(); arr.forEach(x => m.set(fn(x), (m.get(fn(x)) || 0) + 1)); return [...m].sort((a, b) => b[1] - a[1]); };
const list = names => names.length < 2 ? names.join("") : names.slice(0, -1).join(", ") + " and " + names.at(-1);
const glyph = status => h("i", { class: "pg " + ST[status].v, "aria-hidden": "true" });
// A label inside a sentence.
const lower = label => label.toLowerCase().replace(/\bos\b/, "OS");
const typeState = t => t.state === "failed" ? "Scan failed" : t.state === "missing" ? "Not scanned" : t.state === "not-applicable" ? "Does not apply to this system" : null;
// The package scan's confidence is about libraries loaded by name, so it says nothing about OS packages or tools.
const complete = t => t.state === "discovered" && (t.confidence === "high" || t.id === "ospkg" || t.id === "buildtool");
const scanText = id => {
  const t = TYPE.get(id);
  // Without a scanned image, OS packages come from Dockerfiles alone, so their list is never called a complete scan.
  return typeState(t) ?? (id === "ospkg" ? "Dockerfile installs only" : complete(t) ? CONFIDENCE.high : id === "package" ? "List complete; search for libraries loaded by name " + SEARCHED[t.confidence] : CONFIDENCE[t.confidence]);
};
// With a scanned image, OS packages that were listed carry no chip.
const scanChip = id => id === "ospkg" && D.system.image && !typeState(TYPE.get(id)) ? null : h("span", { class: "chip" + (TYPE.get(id).state === "not-applicable" || complete(TYPE.get(id)) ? "" : " warn") }, scanText(id));

/* Which types were not scanned, for a sentence that would otherwise read as "there are none". */
const notScanned = () => {
  const bad = D.types.filter(t => t.state === "failed" || t.state === "missing");
  return bad.length ? ` Not counted in full: ${list(bad.map(t => `${lower(CATS[t.id].label)} (${typeState(t).toLowerCase()})`))}.` : "";
};
/* " through x" when two ends are joined only by libraries the inventory does not list. */
const through = (a, b) => { const via = D.through[a]?.[b]; return via ? ` through ${via.join(", ")}` : ""; };

const NOF = { cat: "", comp: "", life: "", parts: "", prot: "", watch: false, q: "" };
const F = { ...NOF };
let G = "type", current = null, trail = [], cy = null, opener = null;
const open = { groups: new Set(), libs: new Set() };

/* ---------- groupings ---------- */
const lastStage = it => it.stages.at(-1) ?? "unknown";
const PIV = {
  type: { label: "type", key: i => i.type, keys: CAT_IDS, name: k => CATS[k].label, desc: k => CATS[k].q, c: k => "--k-" + k },
  life: {
    label: "lifecycle", key: lastStage, keys: ["build", "startup", "runtime", "unknown"],
    name: k => ({ build: "Needed only to build", startup: "Needed to start", runtime: "Used while running", unknown: "When needed is not known" })[k],
    desc: k => ({ build: "Needed to build, and not seen as needed to start or while running.", startup: "Needed to start, and not seen in use afterwards.", runtime: "Used while the system handles work.", unknown: "The contracts do not record when these are needed." })[k],
    c: () => "--k-component",
  },
  parts: {
    label: "how many parts rely on it", key: i => String(i.parts.length),
    keys: [...new Set(ITEMS.map(i => i.parts.length))].sort((a, b) => b - a).map(String),
    name: k => k === "0" ? "Not tied to a part" : k === "1" ? "One part relies on it" : `${k} parts rely on it`,
    desc: k => k === "0" ? "No part of the system was found to rely on these." : "Grouped by the number of parts that rely on each condition.",
    c: () => "--k-component",
  },
  prot: {
    label: "protection found", key: i => worstOf([i]), keys: ["none", "partial", "unknown", "found", "na"],
    name: k => ({ none: "Some protection not found", partial: "Some protection only partly found", unknown: "Some protection could not be checked", found: "All protection found", na: "Protection does not apply" })[k],
    desc: () => "Grouped by the weakest of the five kinds of protection.", c: k => "--s-" + ST[k].v,
  },
};

/* ---------- filters ---------- */
const protMatch = it => F.prot.startsWith("no:") ? it.protection?.[+F.prot.slice(3)].status === "none" : worstOf([it]) === F.prot;
const haystack = it => [it.name, kindOf(it), ...it.record.evidence || [], ...it.imports?.shown || [], ...Object.values(details(it)).map(v => typeof v === "object" ? JSON.stringify(v) : v)].join(" ").toLowerCase();
function match(it, noSearch) {
  if (F.cat && it.type !== F.cat) return false;
  if (F.comp && !inPart(it, F.comp)) return false;
  if (F.life && !it.stages.includes(F.life)) return false;
  if (F.parts && (F.parts === "2" ? it.parts.length < 2 : it.parts.length !== +F.parts)) return false;
  if (F.prot && !protMatch(it)) return false;
  if (F.watch && !it.can_fail) return false;
  return noSearch || !F.q || haystack(it).includes(F.q.toLowerCase());
}
function sync() {
  $("fComp").value = F.comp; $("fParts").value = F.parts; $("fProt").value = F.prot; $("fWatch").checked = F.watch; $("fQ").value = F.q; $("fGroup").value = G;
  document.querySelectorAll("#catBtns button").forEach(b => b.setAttribute("aria-pressed", String(F.cat === b.dataset.v)));
  document.querySelectorAll("#lifeBtns button").forEach(b => b.setAttribute("aria-pressed", String(F.life === b.dataset.v)));
}
function setFilter(patch, jump) {
  Object.assign(F, patch);
  if (jump && patch.cat) { if (G !== "type") { G = "type"; open.groups.clear(); } open.groups.add(patch.cat); }
  sync(); renderList(); drawGraph();
  if (jump) { $("explore").scrollIntoView(); $("fGroup").focus({ preventScroll: true }); }
}

/* ---------- title band, type cards, who needs what ---------- */
function renderTitle() {
  const header = document.querySelector("header"), h1 = header.querySelector("h1");
  h1.replaceChildren("What ", h("em", {}, NAME), " needs in order to run");
  header.after(header.querySelector("nav"));
  const count = type => ITEMS.filter(i => i.type === type).length;
  const libs = count("package"), tools = count("buildtool"), rest = ITEMS.length - libs - tools;
  const gaps = notScanned();
  const b = x => h("b", {}, x);
  const lede = h("p", { class: "lede" }, gaps ? "At least " : "", b(plural(ITEMS.length, "condition")), ` must be satisfied for ${NAME} to work.`,
    libs ? [" ", b(num(libs)), libs === 1 ? " is an app library, code written by others." : " are app libraries, code written by others."] : "",
    tools ? [" ", b(num(tools)), tools === 1 ? " is a tool that builds and deploys it." : " are tools that build and deploy it."] : "",
    rest ? [libs || tools ? " The other " : " ", b(num(rest)), " must be provided from outside: services, settings, secrets, network connections",
      count("ospkg") ? ", compute and operating system packages." : " and compute."] : "",
    gaps);
  [...header.querySelectorAll("p")].at(-1).before(lede);
}
function renderKinds() {
  $("kindCards").append(...CAT_IDS.map(c => {
    const t = TYPE.get(c), its = ITEMS.filter(i => i.type === c), w = its.filter(i => i.can_fail).length;
    const word = typeState(t) ?? (its.length ? null : "None found");
    return h("button", { class: "kind", "data-type": c, css: col(c), on: { click: () => setFilter({ ...NOF, cat: c }, true) } },
      h("span", { class: "kind-top" }, h("span", { class: "kind-name" }, CATS[c].label), h("span", { class: "kind-n num" + (word ? " word" : "") }, word ?? num(its.length))),
      h("span", { class: "kind-q" }, CATS[c].q),
      h("span", { class: "kind-split" }, countBy(its, kindOf).map(([k, n]) => h("span", {}, h("span", {}, k), h("span", { class: "num mute" }, num(n))))),
      h("span", { class: "chips" }, w ? h("span", { class: "chip watch" }, `${num(w)} can fail while running`) : null, t.state === "discovered" ? scanChip(c) : null));
  }));
}
function renderWho() {
  if (!D.parts.length) { $("who").querySelector(".sec-p").remove(); $("whoBox").replaceWith(h("p", { class: "note" }, "No parts of the system were identified, so this report cannot say which part needs what.")); return; }
  const row = (p, head, label) => h("tr", {}, h("th", { scope: "row" }, head), CAT_IDS.map(c => {
    const state = typeState(TYPE.get(c)), n = state ? 0 : ITEMS.filter(i => i.type === c && inPart(i, p)).length;
    return h("td", {}, h("button", { class: "cell num", disabled: !n, css: col(c), "aria-label": `${label}: ${n || state || "none"} ${CATS[c].label}`, on: { click: () => setFilter({ ...NOF, cat: c, comp: p }, true) } }, n ? num(n) : state ? state.toLowerCase() : "none"));
  }));
  $("whoTable").append(
    h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Part of " + NAME), CAT_IDS.map(c => h("th", { scope: "col" }, h("i", { class: "sw", css: col(c) }), " ", CATS[c].label)))),
    h("tbody", {}, D.parts.map(p => row(p.id, [h("button", { class: "link", on: { click: () => select(p.id, true) } }, p.name), h("small", {}, p.role)], p.name)),
      UNTIED.length ? row("-", "Not tied to a part", "Not tied to a part") : null));
}

/* ---------- list ---------- */
function renderButtons() {
  const fbtn = (v, key, kids) => h("button", { class: "fbtn", "data-v": v, css: v && key === "cat" ? col(v) : null, on: { click: () => setFilter({ [key]: v }) } }, kids);
  $("catBtns").append(fbtn("", "cat", "All types"), ...CAT_IDS.map(c => fbtn(c, "cat", [h("i", { class: "sw" }), CATS[c].label])));
  $("lifeBtns").append(...[["", "Any"], ["build", "Build"], ["startup", "Startup"], ["runtime", "Runtime"]].map(([v, l]) => fbtn(v, "life", l)));
  $("fComp").append(h("option", { value: "" }, "any part"), ...D.parts.map(p => h("option", { value: p.id }, p.name)),
    D.parts.length && UNTIED.length ? h("option", { value: "-" }, "Not tied to a part") : null);
}
function strip(it) {
  const text = COLS.map((l, i) => `${l}: ${ST[it.protection[i].status].label}`).join("; ");
  return h("span", { class: "strip", role: "img", "aria-label": text, title: text }, it.protection.map(p => glyph(p.status)));
}
function subtitle(it) {
  const d = details(it);
  if (isLib(it.id)) return [d.version, d.ecosystem].filter(Boolean).join(" · ");
  if (it.type === "config") return d.default == null ? "No default recorded" : "Default " + d.default;
  return d.declared_value ?? d.scope ?? d.protocol ?? d.direction ?? "";
}
function rowButton(it) {
  return h("button", { class: "row", css: col(it.type), "data-id": it.id, "aria-current": String(current === it.id), on: { click: () => select(it.id) } },
    h("i", { class: "dot" }), h("span", { class: "row-name" + (isLib(it.id) || it.type === "config" ? " mono" : "") }, it.name),
    h("span", { class: "chips" }, it.stages.join() === "build" ? h("span", { class: "chip" }, "build only") : null,
      it.can_fail ? h("span", { class: "chip watch" }, "can fail") : null, it.protection ? strip(it) : null),
    h("span", { class: "row-sub" }, subtitle(it)));
}
function renderList() {
  const pv = PIV[G], hit = ITEMS.filter(i => match(i)), groups = new Map();
  hit.forEach(it => { const k = JSON.stringify([pv.key(it), G === "type" ? kindOf(it) : ""]); (groups.get(k) ?? groups.set(k, []).get(k)).push(it); });
  const filtered = Object.keys(NOF).some(k => F[k]);
  $("count").replaceChildren(`Showing ${num(hit.length)} of ${num(ITEMS.length)}, grouped by ${pv.label}`,
    filtered ? h("button", { class: "link", on: { click: () => { setFilter({ ...NOF }); $("fQ").focus(); } } }, "Clear filters") : "");
  const order = [...groups].map(([k, its]) => [JSON.parse(k), its]).sort((a, b) => pv.keys.indexOf(a[0][0]) - pv.keys.indexOf(b[0][0]));
  $("list").replaceChildren(...order.map(([[g, kind], its]) => {
    its.sort((a, b) => a.name.localeCompare(b.name));
    const rows = h("div", { class: "rows" });
    const fill = n => {
      rows.replaceChildren(...its.slice(0, n).map(rowButton));
      if (its.length > n) rows.append(h("div", { class: "more" }, h("button", { class: "link", on: { click: () => { fill(its.length); rows.children[n].focus(); } } }, `Show all ${num(its.length)}`)));
    };
    fill(30);
    return h("details", { class: "grp", open: hit.length <= 40 || groups.size === 1 },
      h("summary", { css: `--c:var(${pv.c(g)})` }, h("i", { class: "dot" }), h("span", {}, kind || pv.name(g)), kind ? h("span", { class: "grp-cat" }, pv.name(g)) : null, h("span", { class: "grp-n num" }, num(its.length))), rows);
  }), ...(hit.length ? [] : [h("p", { class: "mute" }, "Nothing matches these filters. Clear a filter or shorten the search.")]));
}

/* ---------- graph ---------- */
const CW = 176, RH = 18, PAD = 18;  // a column, a row and a box's padding
const ARROW_GAP = 17, MIN_ZOOM = .7;
const libKids = id => I.get(id).needs.filter(isLib);
/* The libraries shown without opening anything: those in TOP, those no other library in
   the set needs, and one of each circle nothing else leads to. `from` records how the rest are reached. */
function libraryEntries(set) {
  const below = new Set([...set].filter(isLib).flatMap(libKids));
  const entries = [...set].filter(i => isLib(i) && (TOP.has(i) || !below.has(i)));
  const from = new Map(entries.map(i => [i, null])), queue = [...entries];
  const walk = () => { while (queue.length) { const a = queue.shift(); libKids(a).forEach(b => { if (set.has(b) && !from.has(b)) { from.set(b, a); queue.push(b); } }); } };
  walk();
  for (const i of set) if (isLib(i) && !from.has(i)) { entries.push(i); from.set(i, null); queue.push(i); walk(); }
  return { entries, from };
}
const matching = () => ITEMS.filter(i => match(i, true));
const groupOf = id => PIV[G].key(I.get(id));
// The libraries an item's T shows: those it needs that pass the filters.
const teeKids = id => libKids(id).filter(k => match(I.get(k), true));
// Open while the item and all of them are drawn: a box can be closed by hand, or the T that led to the item.
const isOpen = id => open.libs.has(id) && cy.getElementById(id).length > 0 && teeKids(id).every(k => open.groups.has(groupOf(k)));
// Not grouped by type, what an item needs can sit in other boxes, which open with its T.
function openTee(id) { open.libs.add(id); teeKids(id).forEach(k => open.groups.add(groupOf(k))); }
// A `needs` arrow of an opened T.
const inTree = e => isOpen(e.data("source")) && isLib(e.data("target"));
const blindSay = id => I.get(id).type === "service" ? `${nameOf(id)} has dependencies of its own, but this report cannot see what they are.` : `This report cannot see what ${nameOf(id)} depends on.`;
function teeSay(id) {
  const n = teeKids(id).length;
  return n ? `${isOpen(id) ? "Hide" : "Show"} the ${plural(n, "library", "libraries")} ${nameOf(id)} needs` : blindSay(id);
}
function visible(shown) {
  const set = new Set(shown.map(i => i.id)), ok = id => open.groups.has(groupOf(id));
  const vis = new Set(shown.filter(i => !isLib(i.id) && ok(i.id)).map(i => i.id));
  libraryEntries(set).entries.filter(ok).forEach(i => vis.add(i));
  const queue = [...vis];
  while (queue.length) {
    const id = queue.pop();
    if (open.libs.has(id)) libKids(id).forEach(n => { if (set.has(n) && !vis.has(n) && ok(n)) { vis.add(n); queue.push(n); } });
  }
  return vis;
}
const SEP = "\u0001";
// A rollup's count, for a box: each item counts once per kind of protection that applies to it.
function weakLine(its) {
  const worst = worstOf(its), results = its.flatMap(i => i.protection || []).map(p => p.status).filter(s => s !== "na");
  return results.length ? `\nprotection ${ST[worst].label.toLowerCase()}: ${num(results.filter(s => s === worst).length)} of ${num(results.length)}` : "";
}
function elements(shown) {
  const pv = PIV[G], vis = visible(shown), els = [];
  D.parts.forEach(p => { const its = shown.filter(i => inPart(i, p.id)); els.push({ data: { id: p.id, label: p.name + weakLine(its), t: "part", ws: worstOf(its) } }); });
  pv.keys.forEach(g => {
    const its = shown.filter(i => pv.key(i) === g);
    if (!its.length) return;
    const boxOpen = open.groups.has(g), label = boxOpen ? pv.name(g) : `${pv.name(g)}\n${num(its.length)}${weakLine(its)}`;
    const d = { id: "grp:" + g, label, t: boxOpen ? "box" : "type", g, cv: pv.c(g), ws: worstOf(its) };
    // Tall enough for one number per counted arrow: a closed box only when its label is not already that tall.
    const h = (D.parts.filter(p => its.some(i => inPart(i, p.id))).length + 1) * ARROW_GAP;
    if (boxOpen) d.h = h;
    else if (h > label.split("\n").length * 16 + 22) d.mh = h;
    els.push({ data: d });
  });
  vis.forEach(id => {
    const it = I.get(id), d = { id, parent: "grp:" + pv.key(it), label: it.name, t: "item", cv: "--k-" + it.type };
    if (it.protection) d.p = it.protection.map(p => p.status);
    // A library used only to build and test is a hollow circle.
    els.push({ data: d, classes: it.type === "package" && it.stages.join() === "build" ? "buildonly" : "" });
  });
  const needs = (a, targets) => targets.forEach(b => { if (vis.has(b)) els.push({ data: { id: a + SEP + b, source: a, target: b, t: "needs" } }); });
  D.parts.forEach(p => needs(p.id, D.part_needs[p.id] || []));
  vis.forEach(a => needs(a, I.get(a).needs));
  vis.forEach(a => I.get(a).related.forEach(b => { if (vis.has(b) && a < b) els.push({ data: { id: a + SEP + "~" + b, source: a, target: b, t: "rel" } }); }));
  return els;
}
function graphStyle() {
  const css = getComputedStyle(document.documentElement), v = n => css.getPropertyValue(n).trim();
  const ink = v("--ink"), bg = v("--bg"), mute = v("--mute"), surface = v("--surface"), accent = v("--accent");
  const kind = e => v(e.data("cv")), status = s => v("--s-" + ST[s].v), tee = v("--k-package");
  const box = { shape: "round-rectangle", color: bg, "text-valign": "center", "text-halign": "center", width: "label", height: "label", "font-size": 13, "font-weight": "bold" };
  return [
    { selector: "node", style: { label: "data(label)", "font-family": "system-ui, sans-serif", "font-size": 11, color: ink, "text-wrap": "wrap", "text-max-width": 150 } },
    { selector: 'node[t="part"]', style: { ...box, "background-color": ink, padding: "12px" } },
    { selector: 'node[t="type"]', style: { ...box, "background-color": kind, padding: "14px" } },
    { selector: 'node[t="box"]', style: { shape: "round-rectangle", "background-color": kind, "background-opacity": .07, "border-width": 1.5, "border-color": kind, color: kind, "text-valign": "top", "text-halign": "center", "font-size": 13, "font-weight": "bold", padding: "18px", "text-margin-y": -4, height: "data(h)", "min-height": "data(h)", "min-height-bias-top": "0%", "min-height-bias-bottom": "100%" } },
    { selector: "node[mh]", style: { height: "data(mh)" } },
    { selector: 'node[t="item"]', style: { width: 14, height: 14, "background-color": kind, "text-valign": "center", "text-halign": "right", "text-margin-x": 4, "font-size": 10, "text-wrap": "ellipsis", "text-max-width": CW - 52, "min-zoomed-font-size": 7, "text-background-color": surface, "text-background-opacity": .85, "text-background-padding": "1px" } },
    { selector: "node[p]", style: { width: 15, height: 15, "border-width": 1, "border-color": kind, "pie-size": "100%", ...Object.fromEntries([1, 2, 3, 4, 5].flatMap(i => [[`pie-${i}-background-color`, e => status(e.data("p")[i - 1])], [`pie-${i}-background-size`, 20]])) } },
    { selector: 'node[t="part"],node[t="type"]', style: { "border-width": 4, "border-color": e => status(e.data("ws")) } },
    { selector: "edge", style: { width: 1, "line-color": mute, "target-arrow-color": mute, "target-arrow-shape": "triangle", "curve-style": "bezier", "arrow-scale": .8, opacity: .65 } },
    { selector: 'edge[t="agg"]', style: { "curve-style": "straight", "source-endpoint": "data(sp)", "target-endpoint": "data(tp)", "target-label": "data(label)", "target-text-offset": 26, width: "mapData(n,1,340,1.2,6)", "font-size": 11, color: ink, "text-background-color": surface, "text-background-opacity": 1, "text-background-padding": "1px", opacity: .85, "z-index-compare": "manual", "z-index": e => 2000 - e.data("n") } },
    { selector: 'edge[t="rel"]', style: { "line-style": "dashed", "target-arrow-shape": "none" } },
    { selector: "edge.fromtee", style: { "source-endpoint": "data(sp)" } },
    { selector: "node.buildonly", style: { "background-opacity": 0, "border-width": 2.5, "border-color": kind } },
    { selector: 'node[t="tee"]', style: { width: 13, height: 13, "font-size": 9, "font-weight": "bold", "text-valign": "center", "text-halign": "center", "min-zoomed-font-size": 5, "background-color": surface, "border-width": 1.5, "border-color": tee, color: tee } },
    { selector: 'node[t="tee"].on', style: { "background-color": tee, color: surface } },
    { selector: 'node[t="tee"].blind', style: { "border-style": "dashed", "border-color": mute, color: mute } },
    { selector: ".dim", style: { opacity: .35 } },
    { selector: "edge.path", style: { "line-color": accent, "target-arrow-color": accent, width: 3, opacity: 1 } },
    { selector: "edge.esel", style: { "line-color": ink, "target-arrow-color": ink, width: 3, opacity: 1 } },
    { selector: "node.sel", style: { "border-width": 3, "border-color": ink, "font-weight": "bold" } },
    { selector: 'node[t="part"].sel', style: { "border-width": 6, "border-color": accent } },
    { selector: 'node[t="item"].sel', style: { width: 22, height: 22 } },
    { selector: "edge.off", style: { display: "none" } },
  ];
}
/* The route's steps as graph edge ids; a related step has its own, undirected, arrow. */
function routeEdges(route) {
  return route.slice(1).map((b, i) => {
    const a = route[i];
    if (PARTS.has(a) || I.get(a).needs.includes(b)) return a + SEP + b;
    return a < b ? a + SEP + "~" + b : b + SEP + "~" + a;
  });
}
function mark(edgeId) {
  cy.elements().removeClass("sel path dim esel off");
  document.querySelectorAll(".row").forEach(r => r.setAttribute("aria-current", String(r.dataset.id === current)));
  const n = current && !edgeId ? cy.getElementById(current) : cy.collection();
  if (edgeId) cy.getElementById(edgeId).addClass("esel");
  else if (n.length) {
    n.addClass("sel");
    routeEdges(I.get(current)?.route || []).forEach(id => cy.getElementById(id).addClass("path"));
  }
  cy.nodes('[t="tee"]').forEach(placeTee);
  // An arrow to a single item is drawn for the chosen item or part, its route and an open T. Between two
  // libraries it takes the open T, or the route.
  const near = n.connectedEdges();
  const libLink = e => e.data("t") === "needs" && isLib(e.data("source")) && isLib(e.data("target"));
  cy.edges('[t="needs"],[t="rel"]').filter(e => !(e.hasClass("path") || e.hasClass("esel") || inTree(e) || near.contains(e) && !libLink(e))).addClass("off");
  if (!n.length) return;
  const lit = near.not(".off").union(cy.edges(".path")), keep = n.union(lit).union(lit.connectedNodes());
  cy.elements().not(keep).not('node[t="box"],node[t="part"],node[t="type"]').addClass("dim");
  cy.nodes('[t="tee"]').forEach(t => { t.toggleClass("dim", cy.getElementById(t.data("of")).hasClass("dim")); });
}
/* One layout at every size: parts at the left, boxes in one stack in the grouping's order, so none passes another
   when one opens. In a box, the libraries opened through a T are a tree and the rest are in columns by name. */
function place() {
  const links = cy.edges('[t="needs"]').filter(e => inTree(e) && e.source().data("parent") === e.target().data("parent"));
  const trees = links.connectedNodes(), rest = cy.nodes('[t="item"]').difference(trees).length;
  const wide = Math.max(5, Math.min(12, Math.round(Math.sqrt(rest * RH * 1.5 / CW))));
  const pos = new Map();
  let y = 0;
  PIV[G].keys.forEach(g => {
    const box = cy.getElementById("grp:" + g);
    if (!box.length) return;
    if (!box.isParent()) { pos.set(box.id(), { x: box.outerWidth() / 2, y: y + box.outerHeight() / 2 }); y += box.outerHeight() + 22; return; }
    y += 20;  // the box's title
    const tree = box.children().intersection(trees), cols = box.children().difference(tree).sort((a, b) => nameOf(a.id()).localeCompare(nameOf(b.id())));
    let high = 0;
    if (tree.length) {
      tree.union(links.filter(e => tree.contains(e.source()))).layout({ name: "dagre", rankDir: "LR", nodeSep: 6, edgeSep: 3, rankSep: 70, nodeDimensionsIncludeLabels: true, fit: false, animate: false }).run();
      const b = tree.boundingBox({ includeLabels: true });
      tree.forEach(n => { pos.set(n.id(), { x: PAD + n.position("x") - b.x1, y: y + PAD + n.position("y") - b.y1 }); });
      high = b.h + 24;
    }
    const rows = Math.ceil(cols.length / Math.min(wide, cols.length || 1));
    cols.forEach((n, i) => { pos.set(n.id(), { x: PAD + 8 + Math.floor(i / rows) * CW, y: y + PAD + 8 + high + (i % rows) * RH }); });
    y += Math.max(high + rows * RH, box.data("h")) + PAD * 2 + 22;
  });
  // The parts are centered on the stack, or on its first screenful when it is too tall to be fitted whole.
  const high = Math.min(y, cy.height() / MIN_ZOOM), gap = Math.max(110, Math.min(260, high / (D.parts.length + 1)));
  D.parts.forEach((p, i) => pos.set(p.id, { x: -300, y: high / 2 + (i - (D.parts.length - 1) / 2) * gap }));
  cy.nodes().filter(n => !n.isParent()).positions(n => pos.get(n.id()));
}
/* One counted arrow from each part to every box that holds something it relies on, open or closed. Each ends at its
   own point on the box's edge with its number beside the head. Parts and boxes are both listed from the top down,
   so the points are in the same order and the arrows do not cross where they end. */
function countArrows(shown) {
  const pv = PIV[G], all = pv.keys.flatMap(g => {
    const its = shown.filter(i => pv.key(i) === g);
    return D.parts.map(p => ({ source: p.id, g, n: its.filter(i => inPart(i, p.id)).length })).filter(a => a.n);
  });
  const nth = (a, key) => { const peers = all.filter(b => b[key] === a[key]); return [peers.indexOf(a), peers.length]; };
  cy.add(all.map(a => {
    const [i, ins] = nth(a, "g"), [j, outs] = nth(a, "source");
    const sp = `50% ${((j + 1) / (outs + 1) * 100 - 50).toFixed(1)}%`, tp = `-50% ${Math.round((i - (ins - 1) / 2) * ARROW_GAP)}px`;
    return { data: { ...a, id: a.source + SEP + "grp:" + a.g, target: "grp:" + a.g, t: "agg", label: num(a.n), sp, tp } };
  }));
}
/* A T sits just past its item's label, which is wider while the item is chosen. A tree's arrows start at it. */
function placeTee(t) {
  const n = cy.getElementById(t.data("of")), dx = n.boundingBox({ includeLabels: true, includeOverlays: false }).x2 - n.position("x") + 8;
  t.data("dx", dx).position({ x: n.position("x") + dx, y: n.position("y") });
  n.outgoers('edge[t="needs"]').filter(inTree).forEach(e => { e.data("sp", `${dx + 7}px 0px`).addClass("fromtee"); });
}
/* A T after an item's label: solid when it has libraries to show, dashed when what it needs cannot be seen. It is
   a node of its own, so a tap on it does not reach the item. */
function addTees() {
  cy.nodes('[t="item"]').forEach(n => {
    const id = n.id(), solid = teeKids(id).length > 0;
    if (solid || I.get(id).needs_unknown) placeTee(cy.add({ data: { id: "T:" + id, label: "T", t: "tee", of: id, parent: n.data("parent") }, classes: !solid ? "blind" : isOpen(id) ? "on" : "", grabbable: false, selectable: false }));
  });
}
// Nodes only, here and wherever the view is fitted: measuring an arrow before it is routed caches an empty box,
// and the arrow is then not painted.
function fitAll() {
  cy.fit(cy.nodes(), 36);
  if (cy.zoom() >= MIN_ZOOM) return true;
  cy.zoom(MIN_ZOOM);
  const b = cy.nodes().boundingBox();
  cy.pan({ x: 30 - b.x1 * MIN_ZOOM, y: 60 - b.y1 * MIN_ZOOM });
}
function drawGraph() {
  const shown = matching();
  cy.elements().remove();
  cy.add(elements(shown));
  place();
  countArrows(shown);
  addTees();
  const whole = fitAll();
  $("cy").title = "";
  $("openNote").hidden = !cy.nodes('[t="box"]').length;
  mark();
  // The open inspector's T button follows what is drawn; the reader's place in the panel stays.
  if (current) { const at = $("detail").scrollTop; renderDetail(); $("detail").scrollTop = at; }
  document.querySelectorAll("#detail [data-box]").forEach(b => { b.textContent = boxSay(b.dataset.box); });
  return whole;  // all of the graph is in view
}
// Where an item, or a box that grows as it opens, is held on screen.
const center = n => ({ ...n.renderedPosition() });
const corner = n => { const b = n.renderedBoundingBox({ includeLabels: false, includeOverlays: false }); return { x: b.x1, y: b.y1 }; };
/* Notes where a node is, and returns what puts it back there, at the same zoom, after a redraw. */
function hold(id, spot) {
  const was = cy.getElementById(id), at = was.length ? spot(was) : null, zoom = cy.zoom();
  return () => {
    const n = cy.getElementById(id);
    if (!at || !n.length) return;
    cy.zoom(zoom);
    const p = spot(n);
    cy.panBy({ x: at.x - p.x, y: at.y - p.y });
  };
}
/* Opens or closes an item's T. An opened tree is brought into view; on closing, the item stays where the reader
   had it. */
function toggleLib(id) {
  if (!teeKids(id).length) return;
  const opening = !isOpen(id);
  if (opening && !cy.getElementById(id).length) reveal(id);  // the inspector can ask for an item that is not drawn
  const back = hold(id, center);
  if (opening) openTee(id); else open.libs.delete(id);
  drawGraph();
  const n = cy.getElementById(id);
  if (opening && n.length) {
    const seen = n.union(n.outgoers("node"));
    cy.fit(seen, 50);
    if (cy.zoom() > 1.1) { cy.zoom(1.1); cy.center(seen); }
    if (cy.zoom() < MIN_ZOOM) { cy.zoom(.8); const p = n.renderedPosition(); cy.panBy({ x: 80 - p.x, y: cy.height() / 2 - p.y }); }
  } else back();
}
function toggleGroup(g) {
  const back = hold("grp:" + g, corner);
  open.groups.has(g) ? open.groups.delete(g) : open.groups.add(g);
  if (!drawGraph()) back();  // a graph that fits whole is fitted; in a bigger one the box stays put
  showGroup(g);
}
function initGraph() {
  cy = cytoscape({ container: $("cy"), elements: [], style: graphStyle(), minZoom: .03, maxZoom: 3, userZoomingEnabled: false, boxSelectionEnabled: false });
  cy.on("tap", "node", e => { const d = e.target.data(); if (d.t === "type") toggleGroup(d.g); else if (d.t === "box") showGroup(d.g); else if (d.t === "item" || d.t === "part") select(d.id, false, true); else if (d.t === "tee") teeKids(d.of).length ? toggleLib(d.of) : select(d.of, false, true); });
  cy.on("dbltap", 'node[t="item"]', e => toggleLib(e.target.id()));
  cy.on("tap", "edge", e => showEdge(e.target));
  cy.on("mouseover", 'node[t="tee"]', e => { $("cy").title = teeSay(e.target.data("of")); });
  cy.on("mouseout", 'node[t="tee"]', () => { $("cy").title = ""; });
  cy.on("position", 'node[t="item"]', e => {
    const n = e.target, t = cy.getElementById("T:" + n.id());
    if (t.length) t.position({ x: n.position("x") + t.data("dx"), y: n.position("y") });
  });
  const box = $("cy");
  box.addEventListener("pointerdown", () => cy.userZoomingEnabled(true));
  box.addEventListener("pointerleave", () => cy.userZoomingEnabled(false));
  const zoom = f => cy.zoom({ level: cy.zoom() * f, renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 } });
  $("gIn").onclick = () => zoom(1.3);
  $("gOut").onclick = () => zoom(1 / 1.3);
  $("gFit").onclick = () => cy.fit(cy.nodes(), 36);
  $("gOpen").onclick = () => { PIV[G].keys.forEach(k => open.groups.add(k)); drawGraph(); };
  $("gClose").onclick = () => { open.groups.clear(); open.libs.clear(); drawGraph(); };
  matchMedia("(prefers-color-scheme:dark)").addEventListener("change", () => cy.style(graphStyle()));
  drawGraph();
}

/* ---------- inspector ---------- */
function dock(on) {
  if ($("stage").classList.contains("has-panel") === on) return;
  $("stage").classList.toggle("has-panel", on);
  cy.resize();
  // A graph that fits is fitted again; a bigger one stays where the reader left it.
  const zoom = cy.zoom(), pan = { ...cy.pan() };
  cy.fit(cy.nodes(), 40);
  if (cy.zoom() < MIN_ZOOM) cy.viewport({ zoom, pan });
}
function closePanel() {
  $("detail").hidden = true; dock(false); current = null; mark();
  if (opener?.isConnected) opener.focus();
}
function panel(...kids) {
  const d = $("detail"), inside = d.contains(document.activeElement);
  if (d.hidden) opener = document.activeElement;
  d.hidden = false; dock(true);
  d.replaceChildren(h("button", { class: "gbtn pclose", on: { click: closePanel } }, "Close"), ...kids.flat().filter(Boolean));
  d.scrollTop = 0;
  if (inside) d.focus({ preventScroll: true });
}
const block = (title, ...kids) => h("div", { class: "d-block" }, h("h3", {}, title), ...kids);
function chip(id, prefix) {
  const it = I.get(id), cat = it?.type ?? "component";
  return h("button", { class: "fbtn", css: col(cat), on: { click: () => select(id) } }, h("i", { class: "sw" }), prefix ? `${CATS[cat].one}: ${it.name}` : nameOf(id));
}
function chips(title, ids) {
  if (!ids.length) return null;
  const box = h("div", { class: "frow" });
  const fill = n => box.replaceChildren(...ids.slice(0, n).map(i => chip(i)), ...(ids.length > n ? [h("button", { class: "link", on: { click: () => { fill(ids.length); box.children[n].focus(); } } }, `Show ${ids.length - n} more`)] : []));
  fill(8);
  return block(`${title} (${num(ids.length)})`, box);
}
const evidenceList = lines => h("ul", { class: "ev" }, lines.map(e => h("li", { class: "mono" }, e)));
const rawRecord = record => {
  const pre = h("pre", {});
  return h("details", { class: "raw", on: { toggle: () => { pre.textContent = JSON.stringify(record, null, 2); } } }, h("summary", {}, "Show the raw record"), pre);
};
const rollLine = r => r.of ? `${num(r.n)} of ${num(r.of)} ${ST[r.status].label.toLowerCase()}` : "does not apply";
const rollBlock = its => {
  const r = roll(its);
  return h("div", { class: "prot" }, COLS.map((l, i) => [glyph(r[i].status), h("div", {}, h("b", {}, l), " ", h("span", { class: "mute" }, rollLine(r[i])))]));
};
function handlingLines(entries) {
  return entries.map(e => h("div", { class: "small" }, `${HANDLING[e.kind] ?? e.kind}${e.text ? ": " + e.text : " declared"} `, h("span", { class: "mono mute" }, e.evidence.join(", "))));
}
function errorLines(e) {
  const why = Object.entries(e.reasons).map(([k, n]) => (WHY[k] ?? k) + (n ? ` (${plural(n, "call")})` : "")).join("; ");
  const elsewhere = e.counted_at.length ? h("div", { class: "small" }, `Calls through the same package are counted at ${list(e.counted_at.map(nameOf))}.`) : null;
  if (!e.calls) return elsewhere ?? h("div", { class: "small" }, `Not determined: ${why || WHY["no-client-call"]}.`);
  const counts = Object.entries(e.results).filter(([, n]) => n).map(([k, n]) => `${num(n)} ${RESULTS[k]}`);
  return [h("div", { class: "small" }, `Of the ${plural(e.calls, "call")} found: ${list(counts)}.`),
    h("ul", { class: "ev small" }, e.paths.map(p => h("li", {},
      h("b", {}, p.result === "uncaught" ? `Uncaught: stops ${STOPS[p.stops]}` : "Ignored"), ` (${plural(p.calls, "call")}`,
      p.through.length ? `, through ${list(p.through.map(t => THROUGH[t]))}` : "", ") ",
      h("div", { class: "mono mute" }, p.steps.join(" \u2192 ")),
      p.cite === p.steps.at(-1) ? null : h("div", {}, "Shown at ", h("span", { class: "mono mute" }, p.cite))))),
    why ? h("div", { class: "small" }, `Not determined: ${why}.`) : null, elsewhere];
}
function protectionBlock(it) {
  const grid = h("div", { class: "prot" }, it.protection.map((p, i) => [glyph(p.status), h("div", {}, h("b", {}, COLS[i]), " ",
    h("span", { class: "mute" }, ST[p.status].label.toLowerCase() + (p.low_confidence ? ", low confidence" : "")),
    p.status === "unknown" ? h("div", { class: "small" }, isLib(it.id) ? "The protection analysis does not cover libraries, OS packages or build tools." : "The protection analysis did not assess this.") : null,
    handlingLines(p.evidence))]));
  return [grid, it.protection.some(p => p.low_confidence)
    ? h("p", { class: "mute small" }, "Low confidence means the result rests on the model reading the code or on a doubtful match, not on a pattern the scan recognizes.") : null];
}
function describe(it) {
  const who = it.parts.length ? list(it.parts.map(nameOf)) : null, d = details(it);
  const relies = what => who ? `${what} that ${who} ${it.parts.length > 1 ? "rely" : "relies"} on.` : `${what}. No part of the system was found to rely on it.`;
  const [named, pulled] = { package: ["Your code asks for it by name.", "It is here because another library needs it."], ospkg: ["A Dockerfile installs it by name.", "It was found in the scanned image."] }[it.type] ?? [];
  if (isLib(it.id)) return [`${LIB_TYPES[it.type]}${d.ecosystem ? " from " + d.ecosystem : ""}${d.version ? ", version " + d.version : ""}.`,
    d.direct === true ? named : d.direct === false ? pulled : "",
    // A build tool is never part of the running app, whatever the service does with it.
    it.type === "buildtool" ? "It is used to build, test or deploy, and is not part of the running app."
      : it.record.lifecycle === "run" ? "It is part of the running app." : it.record.lifecycle === "build" ? "It is used to build and test, and is not part of the running app." : "",
    it.can_fail ? "Code loads it by name." : "", it.needs_unknown ? blindSay(it.id) : "", who ? "" : "No part of the system was found to rely on it."].filter(Boolean).join(" ");
  if (it.type === "service") return relies("An external service") + " It has dependencies of its own that this report cannot see.";
  if (it.type === "config") return [relies("A setting"),
    d.required === false ? "It is optional." : d.required !== true ? "" : d.default == null ? "It is required and no default was found, so someone must supply it." : "It is required and has a default."].filter(Boolean).join(" ");
  if (it.type === "security") return relies("A secret or permission") + " It must be granted. This report records its name and where it is read, never its value.";
  if (it.type === "network") return relies("A network connection");
  return relies("A compute or platform expectation");
}
function factRows(it) {
  const show = v => v === true ? "Yes" : v === false ? "No" : Array.isArray(v) ? v.map(x => x?.evidence ? `${x.kind ?? nameOf(x.component_id)} (${x.evidence.join(", ")})` : String(x)).join(", ") : typeof v === "object" ? JSON.stringify(v) : String(v);
  const rows = Object.entries(details(it)).filter(([k, v]) => !["depends_on", "direct", "kind", "mechanism"].includes(k) && v != null && v !== "" && !(Array.isArray(v) && !v.length)).map(([k, v]) => [FIELDS[k] ?? k, show(v)]);
  if (it.lockfiles?.length) rows.push(["Pinned by", it.lockfiles.join(", ")]);
  return rows;
}
function checkLine(c, perspective) {
  const subject = I.has(c.subject) || PARTS.has(c.subject) ? h("button", { class: "link", on: { click: () => select(c.subject) } }, nameOf(c.subject)) : c.subject;
  return h("li", {}, perspective === c.subject ? [`For ${nameOf(c.anchor)}, this ${CHECK_TXT[c.kind]}`] : [subject, " " + CHECK_TXT[c.kind]],
    c.kind === "bound" ? [": ", c.limit ? h("b", {}, c.limit) : h("span", { class: "none" }, "No limit found in source")] : null,
    " ", h("span", { class: "mono mute" }, c.evidence.join(", ")));
}
function checksBlock(id) {
  const found = D.checks.filter(c => c.subject === id || c.anchor === id);
  return found.length ? block("What must stay true while the app runs", h("ul", { class: "ev" }, found.map(c => checkLine(c, id)))) : null;
}
function renderDetail() {
  const d = $("detail");
  if (PARTS.has(current)) {
    const p = PARTS.get(current), its = ITEMS.filter(i => inPart(i, p.id)), role = p.role ? p.role[0].toUpperCase() + p.role.slice(1).replace(/\.?$/, ". ") : "";
    d.style.cssText = col("component");
    panel(trailRow(),
      h("div", { class: "d-block" }, h("div", { class: "d-kind" }, h("i", { class: "sw" }), "Part of the system"), h("div", { class: "d-name" }, p.name),
        h("p", { class: "d-say" }, `${role}One of the ${plural(D.parts.length, "part")} of ${NAME}. It relies on ${plural(its.length, "condition")} in total.`)),
      chips("Needs", D.part_needs[p.id] || []),
      its.some(i => i.protection) ? block("Protection across everything this part relies on", rollBlock(its)) : null,
      checksBlock(p.id), block("Where this was found", evidenceList(p.evidence)), rawRecord(p));
    return;
  }
  const it = I.get(current), kids = teeKids(it.id).length, facts = factRows(it);
  d.style.cssText = col(it.type);
  let route = null;
  if (it.route) {
    const first = it.imports && it.imports.shown.length ? h("div", { class: "small" }, it.route[1] === it.id ? "Named in " : `${nameOf(it.route[1])} is named in `, h("span", { class: "mono" }, it.imports.shown.join(", ")),
      it.imports.total > it.imports.shown.length ? ` and ${num(it.imports.total - it.imports.shown.length)} more` : "") : null;
    route = block("How your code reaches this", first, h("div", { class: "pathline" }, chip(it.route[0]), it.route.slice(1).map((b, i) => [
      h("span", { class: "mute" }, PARTS.has(it.route[i]) || I.get(it.route[i]).needs.includes(b) ? "needs" + (through(it.route[i], b) && `,${through(it.route[i], b)},`) : "linked to"),
      b === it.id ? h("b", { class: isLib(it.id) ? "mono" : "" }, it.name) : chip(b)])),
      it.route.length > 2 ? h("span", { class: "mute small" }, "Shortest route. It is highlighted in the graph.") : null);
  }
  panel(trailRow(),
    h("div", { class: "d-block" }, h("div", { class: "d-kind" }, h("i", { class: "sw" }), CATS[it.type].one, h("span", { class: "mute" }, kindOf(it))),
      h("div", { class: "d-name" + (isLib(it.id) || it.type === "config" ? " mono" : "") }, it.name), h("p", { class: "d-say" }, describe(it)),
      h("div", { class: "chips" }, it.stages.length ? it.stages.map(s => h("span", { class: "chip" }, PH[s])) : h("span", { class: "chip" }, "When it is needed is not known"),
        it.can_fail ? h("span", { class: "chip watch" }, "Can fail while running") : null,
        complete(TYPE.get(it.type)) ? null : scanChip(it.type))),
    route,
    kids ? h("div", { class: "frow" }, h("button", { class: "gbtn", on: { click: () => toggleLib(it.id) } }, `${isOpen(it.id) ? "Hide" : "Show in the graph"} the ${it.type === "ospkg" ? plural(kids, "package") : plural(kids, "library", "libraries")} it brings in`)) : null,
    chips("Needed by", NEEDED_BY.get(it.id) || []), chips("Needs", it.needs),
    it.related.length ? block("Other facts about the same thing", h("div", { class: "frow" }, it.related.map(r => chip(r, true)))) : null,
    facts.length ? block("Details", h("dl", {}, facts.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]))) : null,
    it.protection ? block("Protection found in the code", protectionBlock(it)) : null,
    it.errors ? block("What happens to its errors", errorLines(it.errors)) : null,
    it.other_handling.length ? block("Other handling found", handlingLines(it.other_handling)) : null,
    checksBlock(it.id), block("Where this was found", evidenceList(it.record.evidence || [])), rawRecord(it.record));
}
function trailRow() {
  return trail.length ? h("div", { class: "trail" }, "You came from", trail.map(t => h("button", { class: "link", on: { click: () => select(t) } }, nameOf(t)))) : null;
}
// Says what it does to the box now; `drawGraph` says it again, as the graph's own buttons open and close boxes too.
const boxSay = g => open.groups.has(g) ? "Close this box in the graph" : "Open this box in the graph";
const boxButton = g => h("button", { class: "gbtn", "data-box": g, on: { click: () => toggleGroup(g) } }, boxSay(g));
function showGroup(g) {
  current = null; mark();
  const pv = PIV[G], its = matching().filter(i => pv.key(i) === g);
  $("detail").style.cssText = `--c:var(${pv.c(g)})`;
  panel(h("div", { class: "d-block" }, h("div", { class: "d-kind" }, h("i", { class: "sw" }), G === "type" ? "Type of condition" : "Grouped by " + pv.label), h("div", { class: "d-name" }, pv.name(g)),
    h("p", { class: "d-say" }, `${pv.desc(g)} ${plural(its.length, "condition")} here.`), G === "type" ? h("div", { class: "chips" }, scanChip(g)) : null),
    block("What is inside", h("dl", {}, countBy(its, G === "type" ? kindOf : i => CATS[i.type].label).map(([k, n]) => [h("dt", {}, k), h("dd", { class: "num" }, num(n))]))),
    its.some(i => i.protection) ? block("Protection inside", rollBlock(its)) : null,
    h("div", { class: "frow" }, boxButton(g),
      G === "type" ? h("button", { class: "gbtn", on: { click: () => { setFilter({ cat: g }); $("list").scrollIntoView(); } } }, "List these below") : null));
}
function showEdge(edge) {
  const d = edge.data();
  current = null; mark(d.id);
  $("detail").style.cssText = col("component");
  if (d.t === "agg") {
    panel(h("div", { class: "d-block" }, h("div", { class: "d-kind" }, "Arrow to a box"), h("div", { class: "d-name" }, `${nameOf(d.source)} relies on ${num(d.n)} of “${PIV[G].name(d.g)}”`),
      h("p", { class: "d-say" }, "This counts everything in that box the part is linked to, plus anything those need in turn.")),
      h("div", { class: "frow" }, boxButton(d.g)));
    return;
  }
  const rel = d.t === "rel", from = PARTS.has(d.source), target = I.get(d.target), via = through(d.source, d.target);
  const say = rel ? `Two facts about the same thing: ${lower(CATS[I.get(d.source).type].one)} and ${lower(CATS[target.type].one)}. Each says something different.`
    : via ? `The link goes${via}, which the list of libraries does not have.`
    : from ? "This part of the system is linked to it directly." : "The contracts record that the first needs the second.";
  panel(h("div", { class: "d-block" }, h("div", { class: "d-kind" }, rel ? "Link between two facts" : "Arrow"),
    h("div", { class: "d-name" }, rel ? `${nameOf(d.source)} and ${target.name} describe the same thing` : `${nameOf(d.source)} needs ${target.name}`), h("p", { class: "d-say" }, say)),
    block("The two ends", h("div", { class: "frow" }, chip(d.source), chip(d.target))),
    block(`Evidence for ${target.name}, the item ${rel ? "at the second end" : "the arrow points to"}`, evidenceList(target.record.evidence || [])));
}
/* Open whatever hides an item, clearing the filters first if they exclude it. */
function reveal(id) {
  if (!match(I.get(id), true)) { Object.assign(F, NOF); sync(); renderList(); }
  const it = I.get(id), chain = it.route ? it.route.slice(1) : [id];
  if (isLib(id)) {  // the way the graph itself leads there, which a route need not be: a cycle, a filtered step
    const { from } = libraryEntries(new Set(matching().map(i => i.id)));
    for (let a = from.get(id); a; a = from.get(a)) chain.unshift(a);
  }
  chain.forEach(n => { open.groups.add(groupOf(n)); if (n !== id && isLib(n)) openTee(n); });
  drawGraph();
}
// Brings the selected item and its route into view, or only the item when the route is too long to read.
function zoomToSelection() {
  const item = cy.nodes(".sel"), seen = item.union(cy.edges(".path").connectedNodes());
  if (!item.length) return;
  cy.fit(seen, 60);
  if (cy.zoom() > 1.2) { cy.zoom(1.2); cy.center(seen); }
  if (cy.zoom() < MIN_ZOOM) { cy.zoom(1); cy.center(item); }
}
function select(id, jump, keepView) {
  if (current && current !== id) trail = [...trail.filter(t => t !== id && t !== current), current].slice(-4);
  current = id;
  if (I.has(id) && !cy.getElementById(id).length) reveal(id);
  renderDetail();
  mark();
  if (!keepView) zoomToSelection();
  else {  // the panel narrows the graph, which must not hide what was just chosen
    const n = cy.getElementById(id), v = cy.extent(), at = n.length && n.position();
    if (at && (at.x < v.x1 || at.x > v.x2 || at.y < v.y1 || at.y > v.y2)) cy.center(n);
  }
  if (jump) { $("explore").scrollIntoView(); $("detail").focus({ preventScroll: true }); }
  else if (matchMedia("(max-width:759px)").matches) $("detail").scrollIntoView({ block: "start" });
}

/* ---------- protection tree ---------- */
function renderProtect() {
  const failing = ITEMS.filter(i => i.can_fail);
  const cell = (status, i, count) => {
    return h("span", { class: "pcol", title: `${COLS[i]}: ${ST[status].label}${count ? ", " + count : ""}` }, glyph(status),
      h("span", { class: "sr" }, `${COLS[i]}: ${ST[status].label}. `), count ? h("span", { class: "num", "data-roll": i }, count) : null);
  };
  const cells = its => roll(its).map((r, i) => cell(r.status, i, r.of ? `${num(r.n)} of ${num(r.of)}` : null));
  const node = (label, its, children, level) => {
    const sub = h("div", { hidden: true });
    let built = false;
    const button = h("button", { class: "prow lvl" + level, "aria-expanded": "false", on: { click: () => {
      if (!built) { sub.append(...children()); built = true; }
      sub.hidden = !sub.hidden;
      button.setAttribute("aria-expanded", String(!sub.hidden));
    } } }, h("span", { class: "pname" }, h("span", { class: "tw", "aria-hidden": "true" }), label), cells(its));
    return h("div", {}, button, sub);
  };
  const leaf = it => h("button", { class: "prow lvl2", css: col(it.type), on: { click: () => select(it.id, true) } },
    h("span", { class: "pname" }, h("i", { class: "dot" }), it.name), it.protection.map((p, i) => cell(p.status, i)));
  const types = (its, level) => CAT_IDS.filter(c => its.some(i => i.type === c)).map(c => {
    const of = its.filter(i => i.type === c);
    return node([h("i", { class: "sw", css: col(c) }), CATS[c].label, h("span", { class: "mute num" }, num(of.length))], of, () => of.map(leaf), level);
  });
  if (!failing.length) { $("protTree").replaceWith(h("p", { class: "note" }, "Nothing was found that can fail while the app runs." + notScanned())); return; }
  const untied = failing.filter(i => !i.parts.length);
  $("protTree").append(h("div", { class: "prow phead" }, h("span", { class: "pname" }, "Weakest result beneath each row"), COLS.map(l => h("span", { class: "pcol" }, l))),
    ...(D.parts.length ? [...D.parts.map(p => { const its = failing.filter(i => inPart(i, p.id)); return node(h("b", {}, p.name), its, () => types(its, 1), 0); }),
      ...(untied.length ? [node(h("b", {}, "Not tied to a part"), untied, () => types(untied, 1), 0)] : [])] : types(failing, 0)));
}

/* ---------- checks and gaps ---------- */
function renderChecks() {
  const anchors = [...new Set(D.checks.map(c => c.anchor))].sort((a, b) => PARTS.has(b) - PARTS.has(a));
  $("watchList").append(...anchors.map(a => {
    const mine = D.checks.filter(c => c.anchor === a);
    return h("div", { class: "watch-grp" }, h("h3", {}, `${nameOf(a)} · ${plural(mine.length, "check")}`), h("div", { class: "tbl-scroll", tabindex: "0", role: "region", "aria-label": "Checks for " + nameOf(a) }, h("table", {},
      h("thead", {}, h("tr", {}, ["What", "Type", "Check", "Declared limit", "Found at"].map(t => h("th", { scope: "col" }, t)))),
      h("tbody", {}, mine.map(c => {
        const it = I.get(c.subject), part = PARTS.has(c.subject);
        return h("tr", {}, h("td", {}, it || part ? h("button", { class: "link", on: { click: () => select(c.subject, true) } }, nameOf(c.subject)) : c.subject),
          h("td", {}, it || part ? [h("i", { class: "sw", css: col(it?.type ?? "component") }), " " + (it ? CATS[it.type].one : "Part of the system")] : h("span", { class: "mute" }, "Not a listed condition")),
          h("td", {}, CHECK_TXT[c.kind].replace(/^m/, "M")),
          h("td", {}, c.kind !== "bound" ? h("span", { class: "mute" }, "Not applicable") : c.limit ?? h("span", { class: "none" }, "No limit found in source")),
          h("td", { class: "mono" }, c.evidence.join(", ")));
      })))));
  }), ...(anchors.length ? [] : [h("p", { class: "mute" }, "No checks were derived." + notScanned())]),
    ...CAT_IDS.filter(c => D.checks_left_out[c]).map(c => { const n = D.checks_left_out[c]; return h("p", { class: "mute" },
      `${plural(n, "check")} ${c === "config" ? "on settings read at startup" : `under “${CATS[c].label}”, on what cannot fail while the app runs,`} ${n === 1 ? "is" : "are"} left out. `,
      h("button", { class: "link", on: { click: () => setFilter({ ...NOF, cat: c }, true) } }, "See " + CATS[c].label)); }));
}
function renderGaps() {
  const column = (title, intro, items) => h("div", { class: "gap-col" }, h("h3", {}, title), h("p", { class: "mute small" }, intro), ...items);
  const circles = D.cycles.map(c => h("div", { class: "frow" }, c.map((id, i) => [i ? "needs" : null, h("button", { class: "link mono", on: { click: () => select(id, true) } }, nameOf(id))]), "needs the first again"));
  $("gapCols").append(
    column("How complete each scan was", "A scan that is not complete may have missed items. An empty list from such a scan means none were found, not that none exist.",
      CAT_IDS.map(c => h("div", { class: "gap-item" }, h("div", {}, h("i", { class: "sw", css: col(c) }), " ", h("b", {}, CATS[c].label)), h("div", {}, scanChip(c))))),
    column(`${plural(D.assumptions.length, "thing")} assumed but not confirmed`, "Statements the report relies on that the source code could not prove.",
      D.assumptions.map(a => h("div", { class: "gap-item" }, h("b", {}, a.claim), h("span", { class: "mute" }, (a.from_protection ? "Protection analysis. " : a.type ? (a.type === "package" ? "Libraries, OS packages and tools" : CATS[a.type].label) + ". " : "") + "Not confirmed because: " + a.why)))),
    column("Circular references", `${plural(D.cycles.length, "circular reference")} ${D.cycles.length === 1 ? "was" : "were"} recorded. This list may not be complete.`, circles));
}

/* ---------- start ---------- */
$("cy").setAttribute("aria-label", `Graph of the parts of ${NAME} and what they need. The same conditions are in the list below the graph.`);
renderTitle(); renderKinds(); renderWho(); renderButtons();
$("fComp").addEventListener("change", e => setFilter({ comp: e.target.value }));
$("fParts").addEventListener("change", e => setFilter({ parts: e.target.value }));
$("fProt").addEventListener("change", e => setFilter({ prot: e.target.value }));
$("fWatch").addEventListener("change", e => setFilter({ watch: e.target.checked }));
$("fGroup").addEventListener("change", e => { G = e.target.value; open.groups.clear(); open.libs.clear(); renderList(); drawGraph();
  if (!current) { $("detail").hidden = true; dock(false); }  // a box's or an arrow's panel is of the old grouping
});
$("fQ").addEventListener("input", e => { F.q = e.target.value; renderList(); });
$("detail").addEventListener("keydown", e => { if (e.key === "Escape") closePanel(); });
sync(); renderList(); renderProtect(); renderChecks(); renderGaps();
initGraph();
