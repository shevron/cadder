// Keyboard and focus check of the studio shell: presses real keys through the Chrome DevTools
// protocol (no Playwright needed) and prints PASS or FAIL per behavior (tab order, the dock, the
// tree with its eyes and hardware filter, the divider, the radiogroups, the Settings popover, the Download menu, the phone More menu).
//
//   cadder studio --port 8767 --no-open     (in a project, e.g. tests/fixture with PYTHONPATH=src)
//   STUDIO_URL=http://127.0.0.1:8767/ node scripts/keyboard-check.mjs
//
// The project needs an assembly "slide" with a "sled/cover" part (the fixture project has them).
// Chrome: CHROME=/path/to/chrome (default: macOS Google Chrome). Exits 1 if a check fails.

import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
const dir = mkdtempSync(tmpdir() + "/chrome-");
const chrome = spawn(process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", ["--headless=new", "--remote-debugging-port=9335", `--user-data-dir=${dir}`, "--window-size=1440,900", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--hide-scrollbars", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let targets;
for (let i = 0; i < 50; i++) { try { targets = await (await fetch("http://127.0.0.1:9335/json")).json(); break; } catch { await sleep(200); } }
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => (ws.onopen = r));
let id = 0; const pending = new Map();
ws.onmessage = (m) => { const d = JSON.parse(m.data); if (d.id && pending.has(d.id)) { pending.get(d.id)(d); pending.delete(d.id); } };
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); setTimeout(() => { if (pending.has(i)) { pending.delete(i); r({}); } }, 60000); ws.send(JSON.stringify({ id: i, method, params })); });
const ev = async (expression) => (await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true })).result?.result?.value;
await send("Page.enable");
const BASE = process.env.STUDIO_URL ?? "http://127.0.0.1:8767/";
const VK = { Tab: 9, Enter: 13, Escape: 27, " ": 32, End: 35, Home: 36, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40 };
async function press(key, shift = false) {
  const vk = VK[key] ?? key.toUpperCase().charCodeAt(0);
  const code = key === " " ? "Space" : key.length === 1 ? "Key" + key.toUpperCase() : key;
  const text = key === " " ? " " : key === "Enter" ? "\r" : undefined;
  await send("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers: shift ? 8 : 0, text });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers: shift ? 8 : 0 });
  await sleep(150);
}
async function open(hash, w, h, theme = "light") {
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: BASE }); await sleep(800);
  await ev(`localStorage.setItem("cadder-studio-settings", JSON.stringify({theme:"${theme}"}))`);
  await send("Page.navigate", { url: BASE + hash }); await sleep(300); await ev("location.reload()"); await sleep(4500);
  await ev(`window.__area=(e)=>{if(!e)return 'none';const m=[['header.topbar','topbar'],['.column-bar','column'],['.column-open','column'],['.panel.tree','tree'],['.divider-h','divider'],['.panel.info','details'],['.dock-menu','menu'],['.dock','dock'],['.panel.params','params'],['wa-popover','popover'],['wa-dialog','dialog']];for(const [s,n] of m) if(e.closest(s)) return n;return 'other'};
    window.__ae=()=>{let e=document.activeElement;while(e&&e.shadowRoot&&e.shadowRoot.activeElement)e=e.shadowRoot.activeElement;return e};
    window.__d=()=>{const e=__ae();return e?__area(e.getRootNode().host||e)+':'+e.tagName.toLowerCase()+(e.id?'#'+e.id:'')+'['+((e.getAttribute&&e.getAttribute('aria-label'))||e.textContent||'').trim().slice(0,24)+']':'none'}`);
}
const results = [];
const check = (name, ok, detail = "") => { results.push([ok, name, detail]); console.log(ok ? "PASS" : "FAIL", name, detail); };
/** Wait (up to 6 s) until the page's `expression` is true: animations are slow in software rendering. */
const until = async (expression) => { for (let i = 0; i < 40; i++) { if (await ev(expression)) return true; await sleep(150); } return false; };
const area = () => ev("__area((()=>{let e=document.activeElement;while(e&&e.shadowRoot&&e.shadowRoot.activeElement)e=e.shadowRoot.activeElement;return e.getRootNode().host&&!e.closest?.('header')?e.getRootNode().host:e})())");
const desc = () => ev("__d()");

// ---- 1. tab order, wide and narrow
for (const [w, h, name] of [[1440, 900, "wide 1440"], [1024, 720, "narrow 1024"]]) {
  await open("#/assembly/slide/sled/cover", w, h);
  await ev("document.body.focus(); document.activeElement.blur && document.activeElement.blur()");
  const seq = [];
  for (let i = 0; i < 70; i++) { await press("Tab"); const a = await area(); if (a === "topbar" && seq.includes("dock")) break; if (seq[seq.length - 1] !== a) seq.push(a); if (a === "none" || (a === "other" && !(await ev("!!document.activeElement && document.activeElement !== document.body")))) break; }
  console.log("  sequence:", seq.join(" > "));
  const want = w >= 1280 ? ["topbar", "tree", "details", "dock"] : ["topbar", "tree", "divider", "details", "dock"];
  const filtered = seq.filter((a) => want.includes(a));
  check(`tab order ${name}`, JSON.stringify(filtered) === JSON.stringify(want), seq.join(">"));
  const trapped = await ev("document.activeElement === document.body") ;
  check(`no focus trap ${name}`, seq.includes("dock") && seq.length < 12, `${seq.length} areas, leaves the page after ${seq[seq.length - 1]}`);
}

// ---- 2. dock
for (const theme of ["light", "dark"]) {
  await open("#/assembly/slide/sled/cover", 1440, 900, theme);
  const stops = await ev("[...document.querySelectorAll('.workspace.browse .dock button, .workspace.browse .dock select')].filter(e=>e.tabIndex===0).length");
  check(`dock one tab stop (${theme})`, stops === 1, `${stops}`);
  for (let i = 0; i < 30 && (await area()) !== "dock"; i++) await press("Tab");
  check(`dock reachable by Tab (${theme})`, (await area()) === "dock");
  const first = await desc();
  await press("ArrowRight"); const second = await desc();
  check(`dock ArrowRight moves (${theme})`, second !== first, `${first} -> ${second}`);
  await press("End"); const last = await desc();
  await press("Home"); const home = await desc();
  check(`dock Home/End (${theme})`, home === first && last !== first, `${home} / ${last}`);
  await press("End"); await press("ArrowLeft"); // Ghost? pick a toggle
  await press("Home"); for (let i = 0; i < 4; i++) await press("ArrowRight"); // Handles
  const before = await ev("__ae().getAttribute('aria-pressed')");
  await press("Enter"); const afterEnter = await ev("__ae().getAttribute('aria-pressed')");
  await press(" "); const afterSpace = await ev("__ae().getAttribute('aria-pressed')");
  check(`dock Enter and Space toggle (${theme})`, before !== afterEnter && afterEnter !== afterSpace, `${before} ${afterEnter} ${afterSpace}`);
  const ring = await ev(`(()=>{const e=__ae();const s=getComputedStyle(e);const dock=getComputedStyle(document.querySelector('.dock')).backgroundColor;
    const lum=c=>{const m=c.match(/[\\d.]+/g).map(Number);const f=v=>{v/=255;return v<=0.03928?v/12.92:Math.pow((v+0.055)/1.055,2.4)};return 0.2126*f(m[0])+0.7152*f(m[1])+0.0722*f(m[2])};
    const a=lum(s.outlineColor),b=lum(dock);const r=(Math.max(a,b)+0.05)/(Math.min(a,b)+0.05);
    return {style:s.outlineStyle,width:s.outlineWidth,offset:s.outlineOffset,color:s.outlineColor,contrast:Math.round(r*10)/10}})()`);
  check(`dock focus ring visible (${theme})`, ring && ring.style === "solid" && parseFloat(ring.width) >= 2 && ring.contrast >= 3, JSON.stringify(ring));
}

// ---- 3. tree
await open("#/assembly/slide", 1440, 900);
for (let i = 0; i < 20 && (await area()) !== "tree"; i++) await press("Tab");
check("tree reachable by Tab", (await area()) === "tree", await desc());
// the filter input comes first; move into the tree items
for (let i = 0; i < 6 && !(await ev("__ae().tagName==='WA-TREE-ITEM'")); i++) await press("Tab");
const t0 = await ev("__ae().textContent.trim().split('\\n')[0].trim().slice(0,20)");
await press("ArrowDown"); const t1 = await ev("__ae().textContent.trim().split('\\n')[0].trim().slice(0,20)");
check("tree ArrowDown moves", t0 !== t1, `${t0} -> ${t1}`);
await press("ArrowUp"); const t2 = await ev("__ae().textContent.trim().split('\\n')[0].trim().slice(0,20)");
check("tree ArrowUp moves back", t2 === t0, `${t2}`);
// find a collapsed assembly item
await ev("[...document.querySelectorAll('wa-tree-item')].find(e=>e.expanded===false&&e.querySelector('wa-tree-item'))?.focus()");
const sel0 = await ev("__ae().tagName+':'+__ae().expanded");
await press("ArrowRight"); const e1 = await ev("__ae().expanded");
await press("ArrowLeft"); const e2 = await ev("__ae().expanded");
check("tree Right expands, Left collapses", sel0.endsWith("false") && e1 === true && e2 === false, `${sel0} ${e1} ${e2}`);
await ev("[...document.querySelectorAll('wa-tree-item')].find(e=>e.textContent.trim().startsWith('rail'))?.focus()");
await press("Enter"); const selected = await ev("document.querySelector('wa-tree-item[selected]')?.textContent.trim().slice(0,10)");
check("tree Enter selects", /rail/.test(selected || ""), selected);
const ringInfo = await ev("(()=>{const e=__ae();return getComputedStyle(e).getPropertyValue('--wa-focus-ring-offset')})()");
check("tree focus-ring offset is inside (-2px)", ringInfo.trim() === "-2px", ringInfo);

// ---- 3b. hiding parts, and the hardware filter (the sled holds a cover and two screws)
const row = (path) => `document.querySelector('wa-tree-item[data-node="${path}"]')`;
const visibility = (path) => ev(`${row(path)}?.dataset.visibility`);
const showAll = "[...document.querySelectorAll('.tree-options wa-button')].find(e=>e.textContent.trim().startsWith('Show all'))";
const clickOn = async (element, modifiers = 0) => {
  const at = await ev(`(()=>{const r=${element}.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()`);
  for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x: at[0], y: at[1], button: "left", clickCount: 1, modifiers });
  await sleep(300);
};
await open("#/assembly/slide/sled/cover", 1440, 900);
await ev(`${row("sled/cover")}.focus()`);
await press("h");
check("tree H hides the part", (await visibility("sled/cover")) === "hidden" && (await visibility("sled")) === "partly", `${await visibility("sled/cover")} in ${await visibility("sled")}`);
await press("h");
check("tree H shows it again", (await visibility("sled/cover")) === "shown" && (await visibility("sled")) === "shown");
await clickOn(`${row("sled")}.querySelector(":scope > .row-eye")`);
check("an assembly's eye hides all its parts", (await visibility("sled/cover")) === "hidden" && (await visibility("sled/screw_0")) === "hidden" && (await visibility("rail")) === "shown");
check("the eye leaves the selection alone", (await ev("location.hash")) === "#/assembly/slide/sled/cover", await ev("location.hash"));
await clickOn(`${row("sled/cover")}.querySelector(":scope > .row-eye")`);
check("a part of a hidden assembly can be shown alone", (await visibility("sled/cover")) === "shown" && (await visibility("sled")) === "partly");
await clickOn(showAll);
check("Show all shows everything and goes away", (await visibility("")) === "shown" && !(await ev(`!!${showAll}`)));
// show only: Cmd+click (4 is Meta) or Shift+H
const eyeOf = (path) => `${row(path)}.querySelector(":scope > .row-eye")`;
const drawn = async () => (await Promise.all(["sled/cover", "sled/screw_0", "rail"].map(async (path) => ((await visibility(path)) === "shown" ? path : "")))).filter(Boolean).join(" ");
await clickOn(eyeOf("sled/cover"), 4);
check("Cmd+click on an eye shows only its part", (await drawn()) === "sled/cover", await drawn());
check("Cmd+click leaves the selection alone", (await ev("location.hash")) === "#/assembly/slide/sled/cover", await ev("location.hash"));
await clickOn(eyeOf("sled/cover"), 4);
check("Cmd+click again shows everything", (await visibility("")) === "shown", await drawn());
await clickOn(eyeOf("sled/screw_0"));
await clickOn(eyeOf("rail"), 4);
await clickOn(eyeOf("sled"), 4);
check("Cmd+click on an assembly's eye shows all its parts, hidden ones too", (await drawn()) === "sled/cover sled/screw_0", await drawn());
await clickOn(eyeOf("sled"), 4);
check("Cmd+click again goes back to what was hidden before the first", (await drawn()) === "sled/cover rail", await drawn());
await clickOn(eyeOf("rail"), 4);
await clickOn(eyeOf("sled/cover"));
await clickOn(eyeOf("rail"), 4);
await clickOn(eyeOf("rail"), 4);
check("a part shown in between is part of the state to go back to", (await drawn()) === "sled/cover rail", await drawn());
await clickOn(showAll);
await clickOn(eyeOf("sled"));
for (const path of ["sled/cover", "rail"]) await clickOn(eyeOf(path));
await clickOn(eyeOf("sled/cover"), 4);
check("Cmd+click shows everything when the others were hidden by hand", (await visibility("")) === "shown", await drawn());
await ev(`${row("rail")}.focus()`);
await press("H", true);
check("tree Shift+H shows only the row's part", (await drawn()) === "rail", await drawn());
await press("H", true);
check("tree Shift+H again goes back", (await visibility("")) === "shown", await drawn());
await clickOn("document.querySelector('.tree-options wa-checkbox')");
check("List hardware off: the screws leave the tree, not the view", !(await ev(`!!${row("sled/screw_0")}`)) && (await ev(`!!${row("sled/cover")}`)) && (await visibility("sled")) === "shown");
await ev("location.reload()"); await sleep(4500);
check("List hardware is remembered", !(await ev(`!!${row("sled/screw_0")}`)) && (await ev(`!!${row("sled/cover")}`)));

// ---- 4. divider
await open("#/assembly/slide/sled/cover", 1024, 720);
for (let i = 0; i < 30 && (await area()) !== "divider"; i++) await press("Tab");
check("divider reachable by Tab", (await area()) === "divider");
const h0 = await ev("document.querySelector('.panel.tree').offsetHeight");
await press("ArrowDown"); await press("ArrowDown"); await press("ArrowDown");
const h1 = await ev("document.querySelector('.panel.tree').offsetHeight");
check("divider ArrowDown moves 24px steps", h1 - h0 === 72 || h1 - h0 === 48 || h1 - h0 === 24, `${h0} -> ${h1} (+${h1 - h0})`);
await press("ArrowUp"); const h2 = await ev("document.querySelector('.panel.tree').offsetHeight");
check("divider ArrowUp moves back 24px", h1 - h2 === 24, `${h1} -> ${h2}`);
const rect = await ev("(()=>{const r=document.querySelector('.divider-h').getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()");
for (const [type, cc] of [["mousePressed", 1], ["mouseReleased", 1], ["mousePressed", 2], ["mouseReleased", 2]]) await send("Input.dispatchMouseEvent", { type, x: rect[0], y: rect[1], button: "left", clickCount: cc });
await sleep(400);
const ui = await ev("JSON.stringify(JSON.parse(localStorage.getItem('cadder-studio-settings')).ui)");
check("divider double-click resets to automatic", /"dividerPx":null/.test(ui), ui);

// ---- 5. radiogroups: view modes (Changes) and Appearance
await open("#/assembly/slide", 1440, 900);
await ev("[...document.querySelectorAll('.ui-segment')].find(b=>b.textContent.trim()==='Changes').click()"); await sleep(800);
const tabStops = await ev("[...document.querySelectorAll('.mode-bar [role=radio]')].filter(e=>e.tabIndex===0).length");
check("view modes: one tab stop", tabStops === 1, `${tabStops}`);
await ev("document.querySelector('.mode-bar [role=radio][tabindex=\"0\"]').focus()");
await press("ArrowRight"); const m1 = await ev("[...document.querySelectorAll('.mode-bar [role=radio]')].map(e=>e.getAttribute('aria-checked')).join()");
check("view modes: ArrowRight moves and selects", /false,true,false/.test(m1), m1);
await press("End"); const m2 = await ev("[...document.querySelectorAll('.mode-bar [role=radio]')].map(e=>e.getAttribute('aria-checked')).join()");
await press("Home"); const m3 = await ev("[...document.querySelectorAll('.mode-bar [role=radio]')].map(e=>e.getAttribute('aria-checked')).join()");
check("view modes: Home and End jump", /true$/.test(m2) && /^true/.test(m3), `${m2} | ${m3}`);
const focusKept = await ev("__ae().getAttribute('role')");
check("view modes: focus stays on the radio group", focusKept === "radio", focusKept);
await ev("[...document.querySelectorAll('.ui-segment')].find(b=>b.textContent.trim()==='Browse').click()");
await ev("document.querySelector('#settings-cog').focus()");
await press("Enter"); await sleep(1500);
const inPopover = await area();
check("settings opens by Enter and focus moves in", inPopover === "popover", inPopover + " " + (await desc()));
const rg = await ev("[...document.querySelectorAll('.settings [role=radio]')].filter(e=>e.tabIndex===0).length");
check("appearance radiogroup: one tab stop", rg === 1, `${rg}`);
await ev("document.querySelector('.settings [role=radio][tabindex=\"0\"]').focus()");
await press("ArrowRight"); const th = await ev("document.documentElement.dataset.theme");
await press("Home"); const th2 = await ev("document.documentElement.dataset.theme");
check("appearance: arrows and Home change the theme", th !== th2, `${th} -> ${th2}`);
// ---- 7. settings: invalid reverts, Esc closes and returns focus
await ev("(()=>{const i=document.querySelector('.settings wa-input'); i.focus();})()");
await send("Input.insertText", { text: "" });
await ev("(()=>{const i=document.querySelector('.settings wa-input'); i.value='-5'; i.dispatchEvent(new Event('input',{bubbles:true})); i.dispatchEvent(new Event('change',{bubbles:true})); i.dispatchEvent(new Event('blur'));})()");
await sleep(300);
const err = await ev("!!document.querySelector('.settings .ui-message.danger')");
await press("Escape"); await sleep(900);
const closed = await ev("!document.querySelector('wa-popover').open");
const back = await ev("__ae().id");
check("settings: Esc closes and returns focus to the cog", closed && back === "settings-cog", `closed=${closed} focus=${back}`);
check("settings: invalid value showed an error", err === true);
await ev("document.querySelector('#settings-cog').click()"); await sleep(700);
const val = await ev("document.querySelector('.settings wa-input').value");
check("settings: invalid value reverted after close", val === "220", val);

// ---- 8. the Download menu, wide and at phone width
for (const [w, h, name] of [[1440, 900, "wide 1440"], [375, 700, "phone 375"]]) {
  await open("#/assembly/slide/sled/cover", w, h);
  if (w < 700) await ev("document.querySelector('.column-open button')?.click()");
  const trigger = "document.querySelector('.panel.info .ui-download wa-button')";
  const onItem = (text) => `document.activeElement.tagName === 'WA-DROPDOWN-ITEM' && document.activeElement.textContent.trim().startsWith('${text}')`;
  await ev("window.__saved=[]; HTMLAnchorElement.prototype.click=function(){__saved.push(this.download)}");
  await until(`(${trigger}?.focus(), document.activeElement === ${trigger})`);
  await press("Enter");
  check(`download menu: Enter opens it on the first format (${name})`, await until(onItem("STL")), await desc());
  const inView = "(()=>{const r=document.activeElement.getBoundingClientRect();return r.width>0&&r.left>=0&&r.right<=innerWidth&&r.top>=0&&r.bottom<=innerHeight&&!!document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.closest('.ui-download')})()";
  check(`download menu: it is in view, over the panel (${name})`, await until(inView));
  await press("ArrowDown");
  check(`download menu: ArrowDown moves (${name})`, await until(onItem("STEP")), await desc());
  await press("Escape");
  check(`download menu: Esc closes and returns focus (${name})`, await until(`!document.querySelector('.ui-download').open && document.activeElement === ${trigger}`), await desc());
  await press("Enter"); await until(onItem("STL"));
  await press("ArrowDown"); await until(onItem("STEP"));
  await press("Enter"); await until("__saved.length > 0");
  const saved = await ev("__saved.join()");
  check(`download menu: Enter saves the chosen file (${name})`, saved === "cover.step", saved);
}

// ---- 6. More menu at 375
await open("#/assembly/slide/sled/cover", 375, 700);
await ev("document.querySelector('#d-more').focus()");
await press("Enter"); await sleep(400);
const opened = await ev("!!document.querySelector('.dock-menu')");
check("more menu: Enter opens", opened);
await press("ArrowDown"); const f1 = await desc();
await press("ArrowDown"); const f2 = await desc();
check("more menu: ArrowDown moves between items", f1 !== f2, `${f1} -> ${f2}`);
await press("End"); const fe = await desc(); await press("Home"); const fh = await desc();
check("more menu: Home and End", fe !== fh, `${fh} / ${fe}`);
await press(" "); await sleep(300);
const stillOpen = await ev("!!document.querySelector('.dock-menu')");
const pressed = await ev("document.querySelectorAll('.dock-menu [aria-checked=true]').length");
check("more menu: a toggle keeps the menu open", stillOpen && pressed >= 1, `open=${stillOpen} pressed=${pressed}`);
await press("Escape"); await sleep(300);
const gone = await ev("!document.querySelector('.dock-menu')"); const ret = await ev("__ae().id");
check("more menu: Esc closes and returns focus to More", gone && ret === "d-more", `closed=${gone} focus=${ret}`);

const failed = results.filter((r) => !r[0]);
console.log(`\n${results.length - failed.length}/${results.length} passed`);
ws.close(); chrome.kill();
process.exit(failed.length ? 1 : 0);
