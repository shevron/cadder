// Check of the Download menu's PNG in a browser: the server's picture shows the same as the 3D view, for a
// part and an assembly, and follows the settings. Prints PASS or FAIL per behavior; exits 1 if one fails.
//
//   cadder studio --port 8767 --no-open     (in tests/fixture, with PYTHONPATH=src)
//   STUDIO_URL=http://127.0.0.1:8767/ node scripts/png-check.mjs [assembly | states | part] [folder for the pictures]
//
// Without an argument it checks everything; the parts can also run side by side.
// The project needs the assembly "slide" (with a "rail") and the part "plate".

import { writeFileSync } from "node:fs";
import { check, ev, finish, open, until } from "./browser.mjs";

const [, , only, folder] = process.argv;
const wanted = (part) => !only || only === part;
const PLAIN = { scale: 1, crop: false, transparent: false };

/** In the page: `__png(settings)` chooses PNG in the menu and gives the saved picture; `__compare` holds it against
 * the view: how much of what either shows, both show, and how far apart their colors are there. */
const setUp = () =>
  ev(`(()=>{
  const app = document.querySelector("cadder-studio");
  window.__app = app;
  HTMLAnchorElement.prototype.click = function () { window.__file = { name: this.download, href: this.href }; };
  window.__image = (source, width, height) => {
    const canvas = Object.assign(document.createElement("canvas"), { width, height });
    const context = canvas.getContext("2d");
    context.drawImage(source, 0, 0, width, height);
    return context.getImageData(0, 0, width, height);
  };
  window.__png = async (settings) => {
    app.store.updateSettings({ picture: settings });
    window.__file = null;
    const menu = document.querySelector(".ui-download");
    const item = [...menu.querySelectorAll("wa-dropdown-item")].find((i) => i.textContent.startsWith("PNG"));
    menu.dispatchEvent(new CustomEvent("wa-select", { detail: { item: { value: item.value } } }));
    for (let i = 0; i < 300 && !window.__file && !app.store.downloadError; i++) await new Promise((r) => setTimeout(r, 100));
    if (!window.__file) return { error: app.store.downloadError };
    const blob = await (await fetch(window.__file.href)).blob();
    window.__bitmap = await createImageBitmap(blob);
    const bytes = new Uint8Array(await blob.arrayBuffer());
    let text = ""; for (const b of bytes) text += String.fromCharCode(b);
    const { width, height } = window.__bitmap;
    return { name: window.__file.name, width, height, corner: [...window.__image(window.__bitmap, width, height).data.slice(0, 4)], data: btoa(text) };
  };
  window.__compare = () => {
    const viewer = app.viewer, canvas = viewer.renderer.domElement;
    const axis = viewer.axis; viewer.axis = { ...axis, visible: false };
    viewer.overlay.visible = viewer.outlineMaterial.visible = false; // marks of the selection: not in the picture
    viewer.render();
    const { width, height } = canvas;
    const view = window.__image(canvas, width, height).data;
    viewer.axis = axis; viewer.overlay.visible = viewer.outlineMaterial.visible = true;
    const file = window.__image(window.__bitmap, width, height).data;
    const drawn = (d, i) => Math.abs(d[i] - d[0]) + Math.abs(d[i + 1] - d[1]) + Math.abs(d[i + 2] - d[2]) > 12;
    let both = 0, either = 0, apart = 0;
    for (let i = 0; i < view.length; i += 4) {
      const a = drawn(view, i), b = drawn(file, i);
      if (a || b) either++;
      if (a && b) { both++; apart += (Math.abs(view[i] - file[i]) + Math.abs(view[i + 1] - file[i + 1]) + Math.abs(view[i + 2] - file[i + 2])) / 3; }
    }
    return { shared: both / either, apart: apart / both, pixels: either };
  };
})()`);

async function png(name, settings) {
  const { data, ...picture } = await ev(`__png(${JSON.stringify(settings)})`);
  if (folder && data) {
    writeFileSync(`${folder}/${name}.png`, Buffer.from(data, "base64"));
  }
  return picture;
}

async function matches(name) {
  const picture = await png(name, PLAIN);
  const found = await ev("__compare()");
  check(`png: the same as the view (${name})`, found?.shared > 0.97, JSON.stringify({ ...picture, ...found }));
}

async function show(hash, width, height) {
  await open(hash, width, height);
  await setUp();
  await until("!!__app.loadedScene && __app.loadedScene === __app.store.scene");
}

if (wanted("assembly")) {
  await show("#/assembly/slide", 1440, 900);
  await matches("slide");
  const plain = await png("plain", PLAIN);
  const cropped = await png("cropped", { ...PLAIN, crop: true });
  const clear = await png("clear", { scale: 2, crop: true, transparent: true });
  check("png: named after the view", plain.name === "slide.png", plain.name);
  check("png: cropped to the model", cropped.width < plain.width && cropped.height < plain.height);
  check("png: twice the resolution", Math.abs(clear.width / cropped.width - 2) < 0.05, `${clear.width}`);
  check(
    "png: background or none",
    plain.corner[3] === 255 && clear.corner[3] === 0,
    `${plain.corner} ${clear.corner}`,
  );
}

if (wanted("states")) {
  await show("#/assembly/slide", 1024, 768);
  await ev("__app.viewer.camera.position.set(-90, -160, 120); __app.viewer.controls.update(); 0");
  await matches("turned");
  await ev(`document.querySelector("#d-section-x").click()`);
  await matches("section");
  await ev(`document.querySelector("#d-section-x").click(); __app.store.toggleHidden(__app.store.nodeAt("rail"))`);
  await matches("without the rail");
  await ev(`__app.store.showAll(); document.querySelector("#d-edges").click(); __app.store.setTheme("dark")`);
  await matches("edges, dark");
  await ev(`document.querySelector("#d-edges").click(); __app.store.select("rail")`);
  await ev(`document.querySelector("#d-isolate").click()`);
  await matches("isolated");
}

if (wanted("part")) {
  await show("#/part/plate", 1024, 768);
  await matches("plate");
  await ev(`__app.store.updateSettings({ picture: { scale: 4, crop: true, transparent: true } })`);
  await ev("location.reload()");
  await until("!!document.querySelector('cadder-studio')?.store?.scene");
  const kept = await ev("JSON.stringify(document.querySelector('cadder-studio').store.settings.picture)");
  check("png: the settings are kept", kept === '{"scale":4,"crop":true,"transparent":true}', kept);
}

finish();
