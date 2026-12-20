const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const app = fs.readFileSync(require.resolve("../atlas/static/app.js"), "utf8");
const elements = {
  prophylaxisExplorerJson: {}, prophylaxisExplorerText: {},
  prophylaxisExplorerRun: { value: "run-id" },
  prophylaxisExplorerReport: { value: "site.json" },
  prophylaxisExplorerDevice: { replaceChildren() {} },
  prophylaxisExplorerSummary: { replaceChildren() {} },
  prophylaxisExplorerCommands: { replaceChildren() {} },
  prophylaxisExplorerCategories: { replaceChildren() {} },
};
const files = [];
const context = {
  elements, state: {}, prophylaxisHeaders: () => ({}),
  setReportExplorerBusy() {}, renderReportSummary() {}, loadReportDevice() {},
  async apiRequest() { return { devices: [] }; },
  async fetch(url) {
    const type = url.endsWith(".zip") ? "application/zip" :
      (url.endsWith("/download") || url.endsWith(".json")) ? "application/json" : "text/plain; charset=utf-8";
    return { ok: true, headers: { get: () => type }, blob: async () => ({}) };
  },
  document: { createElement: () => ({ click() { files.push(this.download); } }) },
  URL: { createObjectURL: () => "blob:test", revokeObjectURL() {} },
  toast: assert.fail,
};
vm.runInNewContext(app.slice(app.indexOf("async function loadReportSummary("),
  app.indexOf("async function synchronizeInventory(")), context);
(async () => {
  await context.loadReportSummary();
  for (const target of [elements.prophylaxisExplorerJson, elements.prophylaxisExplorerText]) {
    const event = { currentTarget: target, preventDefault() {} };
    const pending = context.downloadProtectedReport(event);
    event.currentTarget = null;
    target.download = "changed";
    await pending;
  }
  for (const name of ["logs.zip", "manifest.json", "ltm.log"]) {
    const currentTarget = { href: "/logs/" + name, download: "42-" + name };
    await context.downloadProtectedReport({ currentTarget, preventDefault() {} });
  }
  assert.deepEqual(files, ["site.json", "run-id.txt", "42-logs.zip", "42-manifest.json", "42-ltm.log"]);
})().catch(error => { console.error(error); process.exitCode = 1; });
