const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const app = fs.readFileSync(require.resolve("../atlas/static/app.js"), "utf8");
const html = fs.readFileSync(require.resolve("../atlas/static/index.html"), "utf8");
assert.match(html, /id="prophylaxis-run"[^>]+disabled/);
const select = {
  options: [],
  replaceChildren(...options) { this.options = options; this.value = options[0].value; },
};
const elements = {
  prophylaxisToken: { value: "fixture" }, prophylaxisTenant: select,
  prophylaxisLoadTenants: {}, prophylaxisRun: {},
};
const state = { authenticated: false, tenantRequest: 0, prophylaxisBusy: false };
const requests = [];
const context = {
  elements, state, window: { setTimeout() {} }, location: { protocol: "http:" },
  Option: class { constructor(text, value) { this.text = text; this.value = value; } },
  toast() {}, renderProphylaxisRun() {},
  async apiRequest(path, options) {
    requests.push({ path, options });
    if (options.method === "POST") return { run_id: "fixture", status: "PENDING" };
    return [{ id: 9, name: "Lab", device_count: 2 }];
  },
};
vm.runInNewContext(app.slice(app.indexOf("function prophylaxisHeaders("),
  app.indexOf("function setReportExplorerBusy(")), context);

(async () => {
  await context.loadProphylaxisTenants();
  assert.equal(requests[0].options.headers.Authorization, "Bearer fixture");
  assert.equal(select.value, "");
  assert.equal(elements.prophylaxisRun.disabled, true);
  assert.match(select.options[1].text, /Lab.*2 devices/);
  await context.launchProphylaxisRun();
  assert.equal(requests.length, 1);
  select.value = "9";
  context.setProphylaxisBusy(false);
  await context.launchProphylaxisRun();
  assert.equal(requests.at(-1).path, "/api/prophylaxis/tenants/9/runs");
  assert.equal(select.disabled, true);
  assert.equal(elements.prophylaxisRun.disabled, true);
  state.authenticated = true;
  select.value = "all";
  context.setProphylaxisBusy(false);
  await context.launchProphylaxisRun();
  assert.equal(requests.at(-1).path, "/api/prophylaxis/runs");
  assert.equal(requests.at(-1).options.headers.Authorization, undefined);
  context.setProphylaxisBusy(false);
  context.apiRequest = async () => { throw Error("offline"); };
  await context.loadProphylaxisTenants();
  assert.equal(select.value, "");
  assert.equal(elements.prophylaxisRun.disabled, true);
  assert.equal(elements.prophylaxisLoadTenants.disabled, false);
})().catch(error => { console.error(error); process.exitCode = 1; });
