// Layout check of the Parameters panel in a browser: its sliders can be used at every width, and on
// wide screens it stays below the tree. Prints PASS or FAIL per behavior; exits 1 if one fails.
//
//   cadder studio --port 8767 --no-open     (in tests/fixture, with PYTHONPATH=src)
//   STUDIO_URL=http://127.0.0.1:8767/ node scripts/params-check.mjs [sliders | 1600x1000 | 1440x500]
//
// Without an argument it checks everything; the parts can also run side by side.
// The project needs the assemblies "stack" and "slide" (with parameters and a "sled").

import { check, ev, finish, open, sleep, until } from "./browser.mjs";

const part = process.argv[2];
const paramsPanel = "document.querySelector('.workspace.browse .panel.params')";
for (const [w, h] of part && part !== "sliders"
  ? []
  : [
      [1440, 900],
      [1024, 768],
      [375, 700],
    ]) {
  await open("#/assembly/slide", w, h);
  await until(`!!${paramsPanel}?.querySelector('wa-slider')`);
  // the fixture's assembly has one parameter: more rows are copies of it
  for (const rows of [1, 7]) {
    await ev(
      `(()=>{const b=${paramsPanel}.querySelector('.panel-body');const l=b.querySelector('label');while(b.querySelectorAll('label').length<${rows})b.append(l.cloneNode(true))})()`,
    );
    await sleep(300);
    const seen = await ev(
      `(()=>{const b=${paramsPanel}.querySelector('.panel-body');const hit=[...b.querySelectorAll('label')].map((l)=>{l.scrollIntoView({block:'nearest'});const s=l.querySelector('wa-slider');const r=s.getBoundingClientRect();return document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)?.closest('wa-slider')===s});return {height:b.clientHeight,content:b.scrollHeight,reached:hit.filter(Boolean).length}})()`,
    );
    check(
      `parameters: every slider can be reached (${w} px, ${rows} rows)`,
      seen?.reached === rows && (rows > 1 || seen.height >= seen.content),
      JSON.stringify(seen),
    );
  }
}
const gap = `(()=>{const t=document.querySelector('.workspace.browse .panel.tree').getBoundingClientRect();const p=${paramsPanel}?.getBoundingClientRect();return p?Math.round(p.top-t.bottom):null})()`;
const treeHeight = "document.querySelector('.workspace.browse .tree wa-tree').offsetHeight";
/** Do `action` in the page, wait until the tree has grown or shrunk and come to rest, and check the panel's place. */
const below = async (name, action) => {
  const before = await ev(treeHeight);
  await ev(action);
  const moved = await until(`${treeHeight} !== ${before} && !!${paramsPanel}`);
  for (let last = -1, now = await ev(treeHeight); now !== last; now = await ev(treeHeight)) {
    last = now;
    await sleep(400);
  }
  const at = await ev(
    `({gap:${gap},inset:parseFloat(getComputedStyle(document.querySelector('.workspace.browse')).getPropertyValue('--inset')),bottom:Math.round(innerHeight-${paramsPanel}.getBoundingClientRect().bottom)})`,
  );
  check(
    `parameters: below the tree ${name}`,
    moved && at && Math.abs(at.gap - at.inset) <= 1 && at.bottom >= 0,
    JSON.stringify({ moved, ...at }),
  );
};
for (const [w, h] of [
  [1600, 1000],
  [1440, 500],
].filter((size) => !part || part === size.join("x"))) {
  await open("#/assembly/stack", w, h);
  await below(`after switching by the address (${w} x ${h})`, "location.hash = '#/assembly/slide?position=40'");
  await open("#/assembly/stack", w, h);
  await below(
    `after switching by the tree (${w} x ${h})`,
    "(()=>{const i=document.querySelector('wa-tree-item[data-assembly=slide]');i.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,composed:true}));i.click()})()",
  );
  for (const item of ["[data-path=sled]", "[data-group]"]) {
    for (const step of ["first", "second"]) {
      await below(
        `after the ${step} toggle of ${item} (${w} x ${h})`,
        `(()=>{const i=document.querySelector('wa-tree-item${item}');i.expanded=!i.expanded})()`,
      );
    }
  }
}

finish();
