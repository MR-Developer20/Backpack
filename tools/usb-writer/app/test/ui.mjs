// Drives the window's frontend in Chromium with a fake Go side:
//   NODE_PATH=$(npm root -g) node test/ui.mjs
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const { chromium } = createRequire(import.meta.url)("playwright");
const dist = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "frontend", "dist", "index.html");
const drive = (path, persistence = false, size = 32e9) => ({ path, display: path, name: "Stick " + path.slice(-1), id: "id" + path, bus: "USB", size, persistence, mounted: [] });
const iso = (n) => ({ path: "/h/" + n, name: n, size: 1e9, volume: "BACKPACK_LIVE" });

const mock = ({ drives, iso }) => {
  const h = {}, t = (window.T = { drives, writes: [], h, restart: 0 });
  window.runtime = { EventsOn: (n, f) => (h[n] = f), OnFileDrop: () => {} };
  window.go = { main: { App: {
    Info: async () => ({ os: "Linux", version: "v1.0.0", iso, elevated: false }),
    Drives: async () => t.drives,
    PickISO: async () => iso,
    CheckUpdate: async () => ({ current: "v1.0.0", latest: "v1.1.0", newer: true, isoName: "b.iso", isoSize: 1e9, extrasName: "e.iso", extrasSize: 2e9 }),
    InstallUpdate: async () => {}, DownloadISO: async (x) => { t.extras = x; },
    RestartApp: async () => { throw "a drive is being written"; },
    Inspect: async () => iso,
    Command: async (r) => `w --iso ${r.iso} ${r.keep ? "--keep-persistence" : `--size ${r.sizeGB}G`} ${r.device}`,
    Write: async (r) => { t.writes.push(r); },
  } } };
};

const browser = await chromium.launch();
let failed = 0;
async function test(name, setup, fn, size = { width: 560, height: 780 }) {
  const p = await browser.newPage({ viewport: size });
  const errors = [];
  p.on("pageerror", (e) => errors.push(String(e)));
  try {
    await p.addInitScript(mock, { iso: iso("old.iso"), ...setup });
    await p.goto("file://" + dist);
    await p.waitForFunction(() => document.getElementById("drive-meta").textContent === `${window.T.drives.length} FOUND` && document.getElementById("facts").textContent.includes("v1.0.0"));
    await fn(p);
    assert.deepEqual(errors, []);
    console.log("ok:", name);
  } catch (e) { failed++; console.log("FAIL:", name, "\n ", e.message, errors); }
  await p.close();
}
const text = (p, id) => p.textContent("#" + id);
const refresh = async (p, drives) => { await p.evaluate((d) => { window.T.drives = d; }, drives); await p.evaluate(() => refreshDrives(false)); };
const pick = async (p, n) => { await p.click("#drive-dd .dd-btn"); await p.click(`#drive-dd .dd-opt:nth-child(${n})`); };
const job = (p, e) => p.evaluate((x) => window.T.h.job(x), e);

await test("writes what the sheet shows, whatever changes behind it", { drives: [drive("/dev/sdb", true)] }, async (p) => {
  await p.click("#write");
  assert.match(await text(p, "c-ok-cmd"), /old\.iso --keep-persistence \/dev\/sdb/);
  await p.evaluate((i) => window.T.h.update({ kind: "iso", ready: true, iso: i }), iso("new.iso"));
  await refresh(p, [drive("/dev/sdb", false), drive("/dev/sdc")]);
  await p.click("#c-ok");
  const [w] = await p.evaluate(() => window.T.writes);
  assert.equal(w.iso, "/h/old.iso"); assert.equal(w.keep, true); assert.equal(w.device, "/dev/sdb"); assert.equal(w.expectSize, 32e9);
});
await test("a new stick after a finished write starts over", { drives: [drive("/dev/sdb")] }, async (p) => {
  await p.click("#write"); await p.click("#c-ok");
  await p.evaluate(() => { window.T.drives = []; });
  await job(p, { phase: "done", end: true });
  assert.match(await text(p, "status"), /Finished/);
  await p.waitForFunction(() => document.getElementById("drive-meta").textContent.startsWith("0"));
  await refresh(p, [drive("/dev/sdc")]);
  assert.match(await text(p, "status"), /Ready\. Everything on \/dev\/sdc/);
});
await test("Refresh keeps the chosen mode and drive", { drives: [drive("/dev/sdb"), drive("/dev/sdc", true)] }, async (p) => {
  await pick(p, 2);
  await p.click("#mode-dd .dd-btn"); await p.click("#mode-dd .dd-opt:nth-child(1)");
  await refresh(p, [drive("/dev/sdb"), drive("/dev/sdc", true)]);
  await p.waitForTimeout(50);
  assert.match(await text(p, "cmdline"), /--size 5G \/dev\/sdc/);
});
for (const [n, mode, line] of [[2, "Update", /--keep-persistence/], [1, "Fresh install", /--size 5G/]])
await test(`${mode} stays chosen when persistence was out of sight after a failed write`, { drives: [drive("/dev/sdb", true)] }, async (p) => {
  await p.click("#mode-dd .dd-btn"); await p.click("#mode-dd .dd-opt:nth-child(" + n + ")");
  await p.click("#write"); await p.click("#c-ok");
  await p.evaluate((d) => { window.T.drives = d; }, [drive("/dev/sdb")]);
  await job(p, { error: "no", end: true });
  await p.waitForTimeout(100);
  await refresh(p, [drive("/dev/sdb", true)]);
  await p.waitForTimeout(50);
  assert.match(await text(p, "cmdline"), line);
});
await test("Refresh offers Update once persistence shows up", { drives: [drive("/dev/sdb")] }, async (p) => {
  await refresh(p, [drive("/dev/sdb", true)]);
  await p.waitForTimeout(50);
  assert.match(await text(p, "cmdline"), /--keep-persistence/);
});
await test("after a fresh write the next Refresh offers Update", { drives: [drive("/dev/sdb", true)] }, async (p) => {
  await p.click("#mode-dd .dd-btn"); await p.click("#mode-dd .dd-opt:nth-child(1)");
  await p.click("#write"); await p.click("#c-ok");
  await job(p, { phase: "done", end: true });
  await p.waitForTimeout(100);
  await refresh(p, [drive("/dev/sdb", true)]);
  await p.waitForTimeout(50);
  assert.match(await text(p, "cmdline"), /--keep-persistence/);
});
await test("another drive under the same name is not kept selected", { drives: [drive("/dev/sdb")] }, async (p) => {
  await refresh(p, [drive("/dev/sdb", false, 64e9), drive("/dev/sdc")]);
  assert.equal(await p.isDisabled("#write"), true);
});
await test("a warning reads as one sentence, an error is shown", { drives: [drive("/dev/sdb")] }, async (p) => {
  await job(p, { phase: "done", end: true, warning: "could not eject /dev/sdb: unmount or eject it yourself before you remove it" });
  assert.match(await text(p, "status"), /^Written, but could not eject/);
  await job(p, { error: "input/output error", end: true });
  assert.match(await text(p, "status"), /^Failed: input\/output error/);
});
await test("Restart during a write says why not", { drives: [drive("/dev/sdb")] }, async (p) => {
  await p.evaluate(() => window.T.h.update({ kind: "app", ready: true }));
  await p.click("#upd");
  await p.waitForFunction(() => document.getElementById("out").textContent.includes("a drive is being written"));
});
await test("the highlighted drive stays in view", { drives: [..."bcdefghij"].map((c) => drive("/dev/sd" + c)) }, async (p) => {
  await p.focus("#drive-dd .dd-btn"); await p.keyboard.press("Enter");
  for (let i = 0; i < 8; i++) await p.keyboard.press("ArrowDown");
  const [o, l] = await p.evaluate(() => { const o = document.querySelector("#drive-dd .dd-opt.hl"); return [o, o.parentElement].map((e) => { const r = e.getBoundingClientRect(); return [r.top, r.bottom]; }); });
  assert.ok(o[0] >= l[0] - 1 && o[1] <= l[1] + 1, `${o} in ${l}`);
});
await test("everything is reachable at the smallest window", { drives: [drive("/dev/sdb")] }, async (p) => {
  await job(p, { error: "x ".repeat(150), end: true });
  await p.evaluate(() => { const m = document.querySelector("main"); m.scrollTop = 1e6; });
  const b = await p.evaluate(() => document.getElementById("out").getBoundingClientRect().bottom);
  assert.ok(b <= 660, "output ends at " + b);
}, { width: 480, height: 660 });
await test("+ extras download", { drives: [] }, async (p) => {
  await p.click("#iso-dl-x");
  assert.equal(await p.evaluate(() => window.T.extras), true);
});
await browser.close();
process.exit(failed ? 1 : 0);
