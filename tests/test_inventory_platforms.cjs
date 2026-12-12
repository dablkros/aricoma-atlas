const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const app = fs.readFileSync(require.resolve("../atlas/static/app.js"), "utf8");
const selects = [];
function element(tag) {
  const node = {
    options: [],
    append(...items) { this.options.push(...items); },
    replaceChildren() { this.options = []; },
    addEventListener(event, callback) { this[event] = callback; },
    choose(value) { this.value = value; this.change(); },
  };
  if (tag === "select") selects.push(node);
  return node;
}
const elements = {
  inventoryPlatformGroups: element(), inventoryPlatformResolution: element(),
  inventoryPlatformCount: element(),
};
const state = {
  inventoryPlatformOverrides: {},
  inventoryPlatformOptions: [
    { manufacturer: "Cisco", name: "NX-OS", slug: "cisco-nxos" },
    { manufacturer: "Cisco", name: "ACI", slug: "cisco-aci" },
    { manufacturer: "F5", name: "F5OS-A", slug: "f5os-a" },
  ],
};
const context = {
  state, elements, document: { createElement: element }, titleCase: String,
  Option: class { constructor(name, value) { this.value = value; } },
};
vm.runInNewContext(app.slice(app.indexOf("function renderInventoryPlatforms("),
  app.indexOf("async function applyInventory(")), context);
context.renderInventoryPlatforms(["Cisco", "F5", "Cisco", "F5"].map((manufacturer, i) => ({
  manufacturer, model: manufacturer === "Cisco" ? "Nexus" : "r4800",
  hostname: "device-" + i, row: i + 2, reason: "platform_not_selected",
})));
assert.equal(elements.inventoryPlatformGroups.options.length, 2);
assert.deepEqual(selects[0].options.map(option => option.value), ["", "cisco-nxos", "cisco-aci"]);
selects[0].choose("cisco-nxos");
selects[3].choose("f5os-a");
selects[2].choose("cisco-aci");
assert.equal(selects[0].value, "");
assert.deepEqual(state.inventoryPlatformOverrides, {
  2: "cisco-nxos", 3: "f5os-a", 4: "cisco-aci", 5: "f5os-a",
});
assert.equal(elements.inventoryPlatformCount.textContent, "4 of 4 devices selected");
selects[3].choose("");
assert.deepEqual(state.inventoryPlatformOverrides, { 2: "cisco-nxos", 4: "cisco-aci" });
