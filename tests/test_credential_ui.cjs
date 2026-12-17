const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const app = fs.readFileSync(require.resolve("../atlas/static/app.js"), "utf8");
const html = fs.readFileSync(require.resolve("../atlas/static/index.html"), "utf8");
const dialog = html.split('id="credential-onboarding-dialog"')[1].split("</dialog>")[0];
assert.match(dialog, /id="credential-error"[^>]+role="alert"[^>]+tabindex="-1"/);
assert.ok(dialog.indexOf('id="credential-error"') < dialog.indexOf('id="credential-plan-result"'));

const alert = {
  focus() { this.focused = true; },
  scrollIntoView() { this.scrolled = true; },
};
const elements = {
  credentialError: alert,
  credentialPlanResult: {},
  credentialApplyConfirm: { checked: true },
  credentialApply: {},
  credentialDialog: { setAttribute() {} },
  credentialPlanButton: {},
  credentialActivity: {},
};
const state = { credentialPlan: { apply_allowed: true, plan_hash: "fixture" } };
let calls = 0;
const context = {
  state, elements, operatorHeaders: () => ({}), credentialPayload: () => ({}),
  async apiRequest() {
    calls += 1;
    throw { code: "credential_onboarding_netbox_device_failed", safeMessage: "NetBox returned HTTP 400." };
  },
};
vm.runInNewContext(
  app.slice(app.indexOf("function showCredentialError("), app.indexOf("function selectedCredentialDevices("))
    + app.slice(app.indexOf("function setCredentialBusy("), app.indexOf("function resetVPNAssignmentPlan(")),
  context,
);
(async () => {
  await context.applyCredentials();
  assert.equal(alert.hidden, false);
  assert.equal(alert.textContent, "NetBox returned HTTP 400.");
  assert.ok(alert.focused && alert.scrolled);
  assert.equal(state.credentialPlan, null);
  assert.equal(elements.credentialApplyConfirm.checked, false);
  assert.equal(elements.credentialApply.disabled, true);
  assert.equal(elements.credentialPlanButton.disabled, false);
  await context.applyCredentials();
  assert.equal(calls, 1);
  context.resetCredentialPlan();
  assert.equal(alert.hidden, true);
  assert.equal(alert.textContent, "");
})().catch(error => { console.error(error); process.exitCode = 1; });
