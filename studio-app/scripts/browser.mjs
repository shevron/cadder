// What the checks of the studio in a browser share: a headless Chrome driven through the DevTools
// protocol (each script gets its own, so they can run side by side), keys, and PASS or FAIL lines.
// STUDIO_URL is the running studio (default: http://127.0.0.1:8767/), CHROME the browser.

import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
const dir = mkdtempSync(tmpdir() + "/chrome-");
const chrome = spawn(
  process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  [
    "--headless=new",
    "--remote-debugging-port=0",
    `--user-data-dir=${dir}`,
    "--window-size=1440,900",
    "--use-angle=swiftshader",
    "--enable-unsafe-swiftshader",
    "--hide-scrollbars",
    "about:blank",
  ],
  { stdio: "ignore" },
);
export function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}
let targets;
for (let i = 0; i < 50; i++) {
  try {
    targets = await (
      await fetch(`http://127.0.0.1:${readFileSync(dir + "/DevToolsActivePort", "utf8").split("\n")[0]}/json`)
    ).json();
    break;
  } catch {
    await sleep(200);
  }
}
const ws = new WebSocket(targets.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const pending = new Map();
/** Settle the call `i`, if it still waits. */
function answer(i, result) {
  pending.get(i)?.(result);
  pending.delete(i);
}
ws.addEventListener("message", (m) => {
  const d = JSON.parse(m.data);
  answer(d.id, d);
});
export function send(method, params = {}) {
  return new Promise((r) => {
    const i = ++id;
    pending.set(i, r);
    setTimeout(answer, 60000, i, {});
    ws.send(JSON.stringify({ id: i, method, params }));
  });
}
export async function ev(expression) {
  const reply = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  return reply.result?.result?.value;
}
await send("Page.enable");
const BASE = process.env.STUDIO_URL ?? "http://127.0.0.1:8767/";
const VK = {
  Tab: 9,
  Enter: 13,
  Escape: 27,
  " ": 32,
  End: 35,
  Home: 36,
  ArrowLeft: 37,
  ArrowUp: 38,
  ArrowRight: 39,
  ArrowDown: 40,
};
const CODES = { " ": "Space" };
const TEXTS = { " ": " ", Enter: "\r" };
export async function press(key, shift = false) {
  const vk = VK[key] ?? key.toUpperCase().charCodeAt(0);
  const code = CODES[key] ?? (key.length === 1 ? `Key${key.toUpperCase()}` : key);
  const text = TEXTS[key];
  await send("Input.dispatchKeyEvent", {
    type: text ? "keyDown" : "rawKeyDown",
    key,
    code,
    windowsVirtualKeyCode: vk,
    nativeVirtualKeyCode: vk,
    modifiers: shift ? 8 : 0,
    text,
  });
  await send("Input.dispatchKeyEvent", {
    type: "keyUp",
    key,
    code,
    windowsVirtualKeyCode: vk,
    nativeVirtualKeyCode: vk,
    modifiers: shift ? 8 : 0,
  });
  await sleep(150);
}
export async function open(hash, w, h, theme = "light") {
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: BASE });
  await sleep(800);
  await ev(`localStorage.setItem("cadder-studio-settings", JSON.stringify({theme:"${theme}"}))`);
  await send("Page.navigate", { url: BASE + hash });
  await sleep(300);
  await ev("location.reload()");
  await sleep(4500);
  await ev(`window.__area=(e)=>{if(!e)return 'none';const m=[['header.topbar','topbar'],['.column-bar','column'],['.column-open','column'],['.panel.tree','tree'],['.divider-h','divider'],['.panel.info','details'],['.dock-menu','menu'],['.dock','dock'],['.panel.params','params'],['wa-popover','popover'],['wa-dialog','dialog']];for(const [s,n] of m) if(e.closest(s)) return n;return 'other'};
    window.__ae=()=>{let e=document.activeElement;while(e&&e.shadowRoot&&e.shadowRoot.activeElement)e=e.shadowRoot.activeElement;return e};
    window.__d=()=>{const e=__ae();return e?__area(e.getRootNode().host||e)+':'+e.tagName.toLowerCase()+(e.id?'#'+e.id:'')+'['+((e.getAttribute&&e.getAttribute('aria-label'))||e.textContent||'').trim().slice(0,24)+']':'none'}`);
}
const results = [];
export function check(name, ok, detail = "") {
  results.push([ok, name, detail]);
  console.log(ok ? "PASS" : "FAIL", name, detail);
}
/** Wait (up to 6 s) until the page's `expression` is true: animations are slow in software rendering. */
export async function until(expression) {
  for (let i = 0; i < 40; i++) {
    if (await ev(expression)) {
      return true;
    }
    await sleep(150);
  }
  return false;
}
export function area() {
  return ev(
    "__area((()=>{let e=document.activeElement;while(e&&e.shadowRoot&&e.shadowRoot.activeElement)e=e.shadowRoot.activeElement;return e.getRootNode().host&&!e.closest?.('header')?e.getRootNode().host:e})())",
  );
}
export function desc() {
  return ev("__d()");
}

/** Print the summary and exit: 1 if a check failed. */
export function finish() {
  const failed = results.filter((r) => !r[0]);
  console.log(`\n${results.length - failed.length}/${results.length} passed`);
  ws.close();
  chrome.kill();
  process.exit(failed.length ? 1 : 0);
}
