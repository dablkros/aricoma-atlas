const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const app = fs.readFileSync(require.resolve("../atlas/static/app.js"), "utf8");

function element() {
  return {
    children: [], value: "",
    add(option) { this.children.push(option); if (!this.value) this.value = option.value; },
    append(...items) { this.children.push(...items); },
    addEventListener() {},
    replaceChildren(...items) { this.children = items; this.value = items[0]?.value || ""; },
  };
}
const elements = { prophylaxisExplorerFilter: element() };
for (const key of ["Run", "Report", "Device", "Summary", "Categories", "Commands", "Text", "Json"]) {
  elements["prophylaxisExplorer" + key] = element();
}
const facts = {hostname: "aruba-lab", os_version: "FL.10.13.1000", serial_number: "CX01", uptime_seconds: 0};
const run = { run_id: "run", raw_reports: [], results: [
  {device_id: 1, check: "device_facts", status: "success", platform: "aruba-aos-cx", device_name: "lab", facts},
  {device_id: 2, check: "device_facts", status: "failed", facts},
]};
const state = {};
const context = {
  elements, state, document: {createElement: element},
  Option: class { constructor(text, value) { this.text = text; this.value = String(value); } },
  reportExplorerRun: () => run, titleCase: value => value,
  formatUptimeSeconds: value => value + " s", toast: assert.fail,
};
vm.runInNewContext(app.slice(app.indexOf("function afiSection("),
  app.indexOf("function renderProphylaxisRun(")), context);
{
  const row = {lookup: {data: {evaluation: {status: "UNKNOWN"}}},
    display: {"Inventory warning": "Stale catalog", "Reason": "stale_inventory"}};
  const afi = {status: "DONE", devices: {1: row}};
  const section = context.afiSection(afi, 1);
  assert.equal(section.children[0].children[1].textContent, "UNKNOWN");
  assert.equal(section.children[1].children[1].className, "afi-warning");
  row.followup = {data: {evaluation: {status: "UPDATE_AVAILABLE"}}};
  assert.equal(context.afiSection(afi, 1).children[0].children[1].textContent, "UPDATE AVAILABLE");
  const tenant = context.afiSection({devices: {1: {deployment: "Tenant",
    display: {"Identity warning": "Catalog lookup only"}}}}, 1);
  assert.match(tenant.children[0].textContent, /BIG-IP Tenant · Read only/);
  assert.equal(tenant.children[1].children[1].className, "afi-warning");
  delete row.followup;
  delete row.lookup.data.evaluation;
  assert.equal(context.afiSection(afi, 1).children[0].children.length, 0);
}
vm.runInNewContext(app.slice(app.indexOf("function renderReportCommands("),
  app.indexOf("async function openReportExplorer(")), context);
function overview() {
  return Object.fromEntries(elements.prophylaxisExplorerCommands.children[0].children.map(
    pair => pair.children.map(cell => cell.textContent)));
}
(async () => {
  run.results.push(
    {device_id: 1, check: "serial_inventory", values: {state: "populated"}},
    {device_id: 1, check: "hostname_inventory", values: {metrics: {state: "mismatch",
      netbox_hostname: "lab", collected_hostname: "aruba-lab"}}},
    {device_id: 2, check: "model_inventory", values: {state: "matched"}},
  );
  await context.selectExplorerRun();
  assert.equal(overview()["NetBox SN"], "populated");
  assert.equal(overview()["NetBox hostname"], "mismatch · NetBox lab · Device aruba-lab");
  assert.equal(overview()["NetBox model"], undefined);
  assert.equal(elements.prophylaxisExplorerDevice.children.length, 1);
  assert.equal(elements.prophylaxisExplorerJson.hidden, true);
  assert.equal(elements.prophylaxisExplorerText.hidden, false);
  assert.equal(overview()["Software version"], "FL.10.13.1000");
  assert.equal(overview()["Serial number"], "CX01");
  assert.equal(overview()["Uptime"], "0 s");
  assert.equal(overview()["Reported hostname"], "aruba-lab");
  state.prophylaxisExplorerDevice = {device: {hostname: "unit"}, mode: "full_collection",
    identity: {os_version: "17.5.1.11", os_build: "0.0.12"}, outputs: [{parsing_status: "success"}]};
  context.renderReportCommands();
  assert.equal(overview()["Build"], "0.0.12");
  assert.equal(overview()["Parser coverage"], "1/1 parsed");
  assert.equal(overview()["Uptime"], "Not collected");
  state.prophylaxisExplorerDevice = {device: {platform: "cisco-nxos"}, mode: "full_collection",
    identity: {os_version: "10.4(5)", boot_image: "nxos.bin", serial_number: "CHASSIS01", uptime: "405 days"},
    outputs: [{parsing_status: "success"}, {parsing_status: "success"}, {parsing_status: "skipped"}]};
  context.renderReportCommands();
  assert.equal(overview()["Boot image"], "nxos.bin");
  assert.equal(overview()["Software version"], "10.4(5)");
  assert.equal(overview()["Parser coverage"], "2/2 parsed");
  assert.equal(overview()["Hardware EoX"], undefined);
  state.prophylaxisExplorerDevice.cisco_support = {
    pid: "N9K-C93360YC-FX2", hardware_eox: "No EoX record (SSA_ERR_026)",
    software_eox: "No dates (SSA_ERR_022)", software_suggestion: "10.5(6), 10.6(4)",
    guide: "https://www.cisco.com/guide",
  };
  context.renderReportCommands();
  assert.equal(overview()["Hardware EoX"], undefined);
  assert.equal(overview()["Software Suggestion"], undefined);
})().catch(err => {console.error(err); process.exitCode = 1;});

{
  const rows = [];
  const table = {
    createTHead: () => ({insertRow: element}),
    createTBody: () => ({insertRow() {
      const row = [];
      rows.push(row);
      return {insertCell() { const cell = element(); row.push(cell); return cell; }};
    }}),
  };
  const weekly = {elements, downloadProtectedReport() {},
    document: {createElement: tag => tag === "table" ? table : element()}};
  vm.runInNewContext(app.slice(app.indexOf("function renderWeeklyLogs("),
    app.indexOf("function renderReportCommands(")), weekly);
  weekly.renderWeeklyLogs({collection_window: {}, files: [
    {log_type: "tmm", status: "success", query_result: "no_matches", size_bytes: 58, filename: "tmm.log"},
    {log_type: "ltm", status: "truncated", truncated: true, query_result: "records_observed",
      first_timestamp_in_output: "12-15 09:00:00", last_timestamp_in_output: "12-14 08:00:00"},
  ]}, "");
  assert.equal(rows[0][1].textContent, "Success");
  assert.equal(rows[0][2].textContent, "No matching records");
  assert.equal(rows[1][1].textContent, "Incomplete");
  weekly.renderWeeklyLogs({collection_window: {}, files: [
    {log_type: "logging", status: "success", query_result: "output_received",
      severity_counts: [0, 0, 0, 32, 9, 809, 0, 0].reduce(
        (counts, count, level) => ({...counts, [level]: count}), {unclassified: 0})},
  ]}, "");
  assert.equal(rows[2][2].textContent, "41 at levels 0–4");
  const panel = elements.prophylaxisExplorerCommands.children.at(-1);
  assert.match(panel.children[3].textContent, /3 Error · 32.*4 Warning · 9/);
  assert.match(panel.children[4].textContent, /Dropped 809/);
  weekly.renderWeeklyLogs({collection_window: {severity_filter: "0-4"}, files: [
    {log_type: "ltm", status: "success", query_result: "records_observed",
      filter_fallback: "severity_filter_rejected",
      severity_counts: {0:0, 1:0, 2:0, 3:1, 4:0, 5:2, 6:0, 7:0, unclassified:0}},
  ]}, "");
  assert.match(rows[3][1].textContent, /F5 rejected grep · Atlas filter/);
  assert.doesNotMatch(elements.prophylaxisExplorerCommands.children.at(-1).children[4].textContent,
    /before transfer/);
  assert.equal(rows[1][3].textContent, "12-15 09:00:00 / 12-14 08:00:00");
}

(async () => {
  const full = "Ethernet1/1 is up\n".repeat(65000) + "FINAL-LINE";
  let requested;
  const rawContext = {
    elements, state: {prophylaxisExplorerDevice: {nxos_window: {lookback_hours: 168}}},
    prophylaxisHeaders: () => ({}), toast: assert.fail,
    apiRequest: async url => { requested = url; return {raw_output: full, raw_response_truncated: false}; },
  };
  vm.runInNewContext(app.slice(app.indexOf("async function loadRawCommand("),
    app.indexOf("function renderWeeklyLogs(")), rawContext);
  const pre = element();
  await rawContext.loadRawCommand(element(), pre, {command_id: "interfaces_detail"});
  assert.match(requested, /full=true/);
  assert.equal(pre.textContent, full);
})().catch(err => {console.error(err); process.exitCode = 1;});
