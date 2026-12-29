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
  const ev = {status: "UPDATE_AVAILABLE", latest_in_train: "10.4(8)", latest_known: "10.7(1)",
    compatibility: "CONFIRMED", vendor_suggested: ["NXOS-10.5(6)", "10.6(4)"],
    recommendation_source: "vendor", recommended: "NX-OS-10.6(4)"};
  const data = {evaluation: ev, recommendations: {vendor: {version: "10.5(6)"}},
    observations: [
      {source: "cisco-software", finished_at: "2026-12-29T11:43:20+01:00"},
      {source: "cisco-software", finished_at: "2026-12-28T10:43:00Z"},
      {source: "cisco-software", finished_at: "bad"},
      {source: "cisco-eox", finished_at: "2026-12-30T10:43:00Z"}]};
  const row = {model: "N9K-C93360YC-FX2", platform: "NX-OS", installed: "10.4(5)",
    lookup: {status: "OK", data}, display: {"AFI model ID": "7", "Follow-up · Lookup": "HTTP_503"}};
  function render(device = row) {
    const section = context.afiSection({status: "DONE", devices: {1: device}}, 1);
    const [heading, grid] = section.children;
    const technical = section.children.at(-1);
    assert.equal(technical.children[0].textContent, "Technical details");
    assert.ok(!technical.open);
    const fields = Object.fromEntries(grid.children.map(pair => pair.children.map(cell => cell.textContent)));
    return {fields, badge: heading.children[1]?.textContent, heading: heading.textContent,
      note: section.children.length === 4 ? section.children[2].textContent : "", technical};
  }
  const compact = render();
  assert.equal(compact.badge, "UPDATE AVAILABLE");
  assert.deepEqual(Object.keys(compact.fields), ["Hardware model", "Operating system", "Installed version",
    "Latest in current train", "Latest known", "Vendor recommended", "Aricoma recommended",
    "Compatibility", "Last synchronized"]);
  assert.deepEqual(Object.values(compact.fields), ["N9K-C93360YC-FX2", "NX-OS", "10.4(5)", "10.4(8)",
    "10.7(1)", "10.5(6), 10.6(4)", "—", "Confirmed", "29.12.2026 10:43 UTC"]);
  assert.match(compact.note, /upgrade path/);
  assert.equal(compact.technical.children[1].children.length, 3);
  data.recommendations.aricoma = {version: "10.5(6)"};
  assert.equal(render().fields["Aricoma recommended"], "10.5(6)");
  data.recommendations.aricoma.historical_only = true;
  data.recommendations.vendor = {version: "10.6(4)", historical_only: true};
  assert.equal(render().fields["Aricoma recommended"], "—");
  assert.equal(render().fields["Vendor recommended"], "10.5(6)");
  row.followup = {status: "HTTP_503"};
  assert.match(render().note, /earlier results/);
  assert.equal(render().badge, "UPDATE AVAILABLE");
  row.lookup = {status: "NO_DATA"};
  row.followup = {status: "OK", data: {evaluation: {status: "UNKNOWN", reason: "stale_inventory",
    recommendation_source: "aricoma", recommended: "17.3.2", vendor_suggested: ["IOSXE-17.3.1a",
      "IOS-XE-17.3.1a", "17.3.1"]}, installed_compatibility: "UNKNOWN"}};
  row.platform = "IOS-XE";
  assert.equal(render().badge, "UNKNOWN");
  assert.match(render().note, /stale/);
  assert.equal(render().fields["Vendor recommended"], "17.3.1a, 17.3.1");
  assert.equal(render().fields["Aricoma recommended"], "17.3.2");
  assert.equal(render().fields.Compatibility, "Unverified");
  assert.equal(render().fields["Last synchronized"], "—");
  delete row.followup;
  assert.equal(render().badge, "NO DATA");
  assert.equal(Object.keys(render().fields).length, 3);
  const tenant = render({platform: "BIG-IP", deployment: "Tenant", lookup: {status: "OK", data: {
    release_inventory: {latest_known: "17.5.1.11", coverage: "unverified_pairing"},
    installed_compatibility: "UNKNOWN"}}});
  assert.match(tenant.heading, /BIG-IP Tenant · Read only/);
  assert.match(tenant.note, /identity unverified.*compatibility/);
  assert.equal(tenant.fields["Latest known"], "17.5.1.11");
  assert.equal(tenant.fields.Compatibility, "Unverified");
  assert.equal(tenant.badge, "LOOKUP OK");
  assert.match(render({platform: "BIG-IP", lookup: {status: "OK", data: {
    release_inventory: {coverage: "documented_subset"}}}}).note, /Partial hardware coverage/);
  assert.equal(render({platform: "BIG-IP", reason: "IDENTITY_UNVERIFIED"}).badge, "IDENTITY UNVERIFIED");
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

{
  const elements = {prophylaxisExplorerCategories: element(), prophylaxisExplorerCommands: element()};
  const local = {elements, document: {createElement: element}, titleCase: value => value,
    state: {prophylaxisExplorerDevice: {f5_health: {}, weekly_logs: {}}}};
  vm.runInNewContext(app.slice(app.indexOf("function structuredTable("),
    app.indexOf("function savedDeviceFacts(")), local);
  local.renderReportCategories();
  assert.deepEqual(elements.prophylaxisExplorerCategories.children.map(b => b.textContent),
    ["overview", "system_health", "HA Status", "certificates", "pool_stability", "weekly_logs"]);
  const data = {system: {CPU: "5%"}, ha: {groups: [], total: 0}, certificates: {rows: [], total: 0},
    pools: {rows: [{pool: "demo"}], total: 1, duplicates: [], duplicate_groups: 0, observed: 1}};
  for (const key of ["system_health", "ha_status", "certificates", "pool_stability", "weekly_logs"]) {
    local.renderDeviceHealth(data, key, "");
    assert.ok(elements.prophylaxisExplorerCommands.children.at(-1).children.length);
  }
  local.renderDeviceHealth(data, "pool_stability", "not-present");
  const panel = elements.prophylaxisExplorerCommands.children.at(-1);
  assert.match(panel.children[1].textContent, /predates/);
  assert.equal(panel.children.at(-1).textContent, "No matching rows.");
  const nexus = {system: {CPU: "5%"}, sensors: [], certificates: data.certificates,
    vpc: {summary: {Assessment: "OK"}, rows: [], total: 0},
    ports: {rows: [{port: "Eth1/1", counters: "FCS-Err=2"}], total: 1, groups: [], group_count: 0}};
  local.state.prophylaxisExplorerDevice = {nxos_health: nexus, outputs: [{category: "ha_status"}]};
  local.renderReportCategories();
  assert.deepEqual(elements.prophylaxisExplorerCategories.children.map(b => b.textContent),
    ["overview", "system_health", "vPC Health", "certificates", "port_stability", "HA Status"]);
  for (const key of ["system_health", "vpc_health", "certificates", "port_stability", "weekly_logs"]) {
    local.renderDeviceHealth(nexus, key, "");
    assert.ok(elements.prophylaxisExplorerCommands.children.at(-1).children.length);
  }
}
