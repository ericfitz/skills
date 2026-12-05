# ruff: noqa: E501
"""The inline style and script. Both are pinned by SHA-256 in the page's Content-Security-Policy."""

STYLE = """:root{color-scheme:light dark;--bg:light-dark(#ffffff,#0e1513);--ink:light-dark(#14201d,#e7efec);--mute:light-dark(#55635f,#9aaba6);--rule:light-dark(#dbe3e0,#26332f);--panel:light-dark(#f4f8f6,#141f1c);--green:#00463c;--lime:#e6f5c8;--coral:light-dark(#d9432c,#ff7a63)}
*{box-sizing:border-box;min-width:0}
html{scroll-padding-top:72px}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;overflow-x:clip}
h1,h2,h3,.fig-n{letter-spacing:-.02em}
h1{font-size:clamp(32px,4.4vw,50px);line-height:1.05;margin:0 0 14px;text-wrap:balance;max-width:22ch}
h2{font-size:28px;line-height:1.1;margin:0 0 6px;text-wrap:balance}
h3{font-size:18px;line-height:1.2;margin:22px 0 8px}
p{margin:0 0 10px}
a{color:inherit}
.band{padding-block:clamp(28px,4vw,56px);padding-left:max(5vw,16px);padding-right:max(5vw,16px)}
.wrap{max-width:1240px;margin:0 auto}
.top{background:var(--green);color:#fff}
.top .lede{max-width:70ch;color:var(--lime);font-size:17px}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(10em,1fr));gap:18px 28px;margin-top:26px;border-top:1px solid rgba(230,245,200,.35);padding-top:18px}
.fig-n{font-size:clamp(26px,3.2vw,38px);font-weight:700;line-height:1}
.fig-l{color:var(--lime);font-size:14px;margin-top:6px}
.nav{display:flex;gap:6px 18px;flex-wrap:wrap;padding:12px max(5vw,16px);border-bottom:1px solid var(--rule);font-size:14px;background:var(--bg)}
.nav a{text-decoration:none;color:var(--mute);padding:6px 0}
.nav a:hover,.nav a:focus-visible{color:var(--ink);text-decoration:underline}
@media(min-width:900px){.nav{position:sticky;top:0;z-index:2}}
.sec-h{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 20px;margin-bottom:18px;border-bottom:2px solid var(--ink);padding-bottom:8px}
.summary{max-width:75ch;font-size:17px}
.cites{color:var(--mute);font-size:14px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,460px),1fr));gap:16px}
.card{border:1px solid var(--rule);border-left:6px solid var(--c);border-radius:8px;padding:16px 18px;background:var(--bg);--c:var(--ink)}
.c0{--c:light-dark(#00704a,#3ccf8e)}
.c1{--c:light-dark(#1f5fae,#6ea8ff)}
.c2{--c:light-dark(#7a4fb0,#b593f0)}
.c3{--c:light-dark(#8a6d1f,#d9b45a)}
.c4{--c:light-dark(#0e7c86,#4fd0db)}
.c5{--c:light-dark(#a03a7a,#e58bc3)}
.c6{--c:light-dark(#5b6b1e,#b4c85a)}
.c7{--c:light-dark(#7d7f84,#a9abb0)}
.cu{--c:var(--mute)}
.meta{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:14px;color:var(--mute);margin:6px 0 10px}
.crit-critical{color:var(--coral)}
.blurb{font-size:15px}
.legend{display:flex;flex-wrap:wrap;gap:8px 20px;font-size:14px;margin:4px 0 12px;color:var(--mute)}
.legend span::before{content:"";display:inline-block;width:22px;height:5px;border-radius:3px;background:var(--c);vertical-align:middle;margin-right:7px}
.mapbox{overflow-x:auto;border:1px solid var(--rule);border-radius:10px;background:var(--panel)}
.routemap{display:block}
.station{fill:var(--c);stroke:var(--bg);stroke-width:3}
.track{fill:none;stroke:var(--c,var(--mute));stroke-width:2;opacity:.7}
.track.back{stroke-dasharray:5 4}
.track.relates{stroke:var(--mute);stroke-dasharray:1 5;stroke-linecap:round}
.routemap text.name{font-size:12px;fill:var(--mute)}
.legend span.back::before{background:none;border-top:2px dashed var(--mute);height:0;border-radius:0}
svg text{font:13px system-ui,sans-serif;fill:var(--ink);paint-order:stroke;stroke:var(--panel);stroke-width:4px}
td.access{min-width:9em}
.access-allowed .access-value{color:light-dark(#00704a,#3ccf8e)}
.access-conditional .access-value{color:light-dark(#8a6d1f,#d9b45a)}
.access-denied .access-value,.flag{color:var(--coral)}
.access-unknown .access-value,.access-other .access-value{color:var(--mute)}
.access-value{font-weight:600}
.condition{display:block;font-size:13px;color:var(--mute)}
.finding,.conflict{border-bottom:1px solid var(--rule);padding:12px 0}
.finding .k,.conflict .k{font-size:13px;font-weight:600;color:var(--c);margin:0}
.finding h4{margin:2px 0 6px;font-size:16px}
.finding-gap{--c:var(--coral)}
.finding-drift{--c:light-dark(#8a6d1f,#d9b45a)}
.finding-policy{--c:light-dark(#7a4fb0,#b593f0)}
.finding-tooling{--c:light-dark(#1f5fae,#6ea8ff)}
.finding-other{--c:var(--mute)}
.conflict{--c:var(--coral)}
.pill{font-size:13px;font-weight:600;border-radius:99px;padding:1px 9px;border:1px solid currentColor;white-space:nowrap}
.trouble,.render-failure{color:var(--coral)}
.render-failure{border-left:3px solid var(--coral);padding:4px 0 4px 12px}
details{margin-top:10px;font-size:14px}
summary{cursor:pointer;color:var(--mute);padding:6px 0;min-height:32px}
summary:focus-visible,a:focus-visible{outline:2px solid var(--coral);outline-offset:2px}
code{overflow-wrap:anywhere;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
pre{overflow-x:auto;background:var(--panel);border:1px solid var(--rule);border-radius:6px;padding:10px;font-size:12.5px}
ul.tight{margin:6px 0;padding-left:18px}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:15px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--rule);vertical-align:top}
th{font-weight:600;font-size:14px;color:var(--mute)}
.raw-src{color:var(--mute);font-size:13px}
@media(min-width:900px){details.raw[open]>.raw-body{position:fixed;top:0;right:0;bottom:0;width:min(560px,45vw);overflow:auto;background:var(--panel);border-left:1px solid var(--rule);padding:56px 20px 18px;z-index:5;box-shadow:-8px 0 24px rgba(0,0,0,.18)}
details.raw[open]>summary{position:fixed;top:0;right:0;width:min(560px,45vw);height:44px;margin:0;padding:0 20px;display:flex;align-items:center;justify-content:flex-end;font-size:0;background:var(--panel);border-bottom:1px solid var(--rule);border-left:1px solid var(--rule);color:var(--ink);z-index:6}
details.raw[open]>summary::after{content:"Close";font-size:15px;font-weight:600;text-decoration:underline}}
footer{color:var(--mute);font-size:14px;border-top:1px solid var(--rule)}
@media(max-width:600px){table{font-size:13px}th,td{padding:6px 4px}}
"""

SCRIPT = """document.addEventListener("toggle",function(ev){var t=ev.target;if(!t.matches||!t.matches("details.raw")||!t.open){return}document.querySelectorAll("details.raw[open]").forEach(function(d){if(d!==t){d.removeAttribute("open")}})},true);
document.addEventListener("keydown",function(ev){if(ev.key!=="Escape"){return}document.querySelectorAll("details.raw[open]").forEach(function(d){d.removeAttribute("open")})});
function reveal(){var id;try{id=decodeURIComponent(location.hash.slice(1))}catch(err){return}if(!id){return}var t=document.getElementById(id);if(!t){return}var opened=false;for(var p=t.parentElement;p;p=p.parentElement){if(p.tagName==="DETAILS"&&!p.open&&!p.classList.contains("raw")){p.open=true;opened=true}}if(opened){t.scrollIntoView()}}
window.addEventListener("hashchange",reveal);document.addEventListener("click",function(ev){var a=ev.target&&ev.target.closest?ev.target.closest('a[href^="#"]'):null;if(a){setTimeout(reveal,0)}});reveal();
"""
