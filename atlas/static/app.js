"use strict";

const state = {
  devices: [],
  syncing: false,
  backupsInProgress: new Set(),
  prophylaxisToken: "",
  prophylaxisRun: null,
  tenantRequest: 0,
  prophylaxisBusy: false,
  prophylaxisExplorerRuns: [],
  prophylaxisExplorerSummary: null,
  prophylaxisExplorerDevice: null,
  prophylaxisExplorerCategory: "overview",
  monitoringDevices: [],
  monitoringToken: "",
  monitoringJobs: new Map(),
  monitoringBusy: new Map(),
  monitoringPolling: new Set(),
  monitoringBulkPlans: [],
  monitoringBulkActive: false,
  operatorToken: "",
  inventoryPlan: null,
  inventoryBusy: false,
  inventoryActivityTimer: null,
  inventoryActivityStarted: 0,
  inventoryActivityKind: null,
  inventoryPlatformOptions: [],
  inventoryPlatformOverrides: {},
  inventoryStructurePlan: null,
  credentialOptions: null,
  credentialPlan: null,
  credentialBusy: false,
  credentialSelectedDeviceIds: new Set(),
  vpnAssignmentOptions: null,
  vpnAssignmentPlan: null,
  vpnAssignmentBusy: false,
  vpnAssignmentSelectedIds: new Set(),
  vpnTestOptions: null,
  vpnTestBusy: false,
  vpnTestOTPResolve: null,
  authenticated: false,
  principal: null,
  adminExpiryTimer: null,
};

const elements = {
  connection: document.querySelector("#connection-state"),
  refreshButton: document.querySelector("#refresh-button"),
  pageMessage: document.querySelector("#page-message"),
  lastRefreshed: document.querySelector("#last-refreshed"),
  inventoryHealth: document.querySelector("#inventory-health"),
  netboxCount: document.querySelector("#netbox-device-count"),
  runtimeCount: document.querySelector("#runtime-device-count"),
  issueCount: document.querySelector("#inventory-issue-count"),
  syncButton: document.querySelector("#sync-button"),
  resultEmpty: document.querySelector("#result-empty"),
  resultContent: document.querySelector("#result-content"),
  resultStatus: document.querySelector("#result-status"),
  resultEvents: document.querySelector("#result-events"),
  resultAdded: document.querySelector("#result-added"),
  resultUpdated: document.querySelector("#result-updated"),
  resultRemoved: document.querySelector("#result-removed"),
  resultUnchanged: document.querySelector("#result-unchanged"),
  resultSkipped: document.querySelector("#result-skipped"),
  resultErrors: document.querySelector("#result-errors"),
  deviceFilter: document.querySelector("#device-filter"),
  deviceSort: document.querySelector("#device-sort"),
  deviceTotal: document.querySelector("#device-total"),
  deviceTableBody: document.querySelector("#device-table-body"),
  toastRegion: document.querySelector("#toast-region"),
  prophylaxisToken: document.querySelector("#prophylaxis-token"),
  prophylaxisTenant: document.querySelector("#prophylaxis-tenant"),
  prophylaxisLoadTenants: document.querySelector("#prophylaxis-load-tenants"),
  prophylaxisRun: document.querySelector("#prophylaxis-run"),
  prophylaxisStatus: document.querySelector("#prophylaxis-status"),
  prophylaxisSuccess: document.querySelector("#prophylaxis-success"),
  prophylaxisWarning: document.querySelector("#prophylaxis-warning"),
  prophylaxisUnknown: document.querySelector("#prophylaxis-unknown"),
  prophylaxisFailure: document.querySelector("#prophylaxis-failure"),
  prophylaxisSkipped: document.querySelector("#prophylaxis-skipped"),
  prophylaxisReport: document.querySelector("#prophylaxis-report"),
  prophylaxisResults: document.querySelector("#prophylaxis-results"),
  prophylaxisCharts: document.querySelector("#prophylaxis-charts"),
  prophylaxisExplorerOpen: document.querySelector("#prophylaxis-explorer-open"),
  prophylaxisExplorerDialog: document.querySelector("#prophylaxis-explorer-dialog"),
  prophylaxisExplorerClose: document.querySelector("#prophylaxis-explorer-close"),
  prophylaxisExplorerRun: document.querySelector("#prophylaxis-explorer-run"),
  prophylaxisExplorerReport: document.querySelector("#prophylaxis-explorer-report"),
  prophylaxisExplorerDevice: document.querySelector("#prophylaxis-explorer-device"),
  prophylaxisExplorerStatus: document.querySelector("#prophylaxis-explorer-status"),
  prophylaxisExplorerSummary: document.querySelector("#prophylaxis-explorer-summary"),
  prophylaxisExplorerCategories: document.querySelector("#prophylaxis-explorer-categories"),
  prophylaxisExplorerFilter: document.querySelector("#prophylaxis-explorer-filter"),
  prophylaxisExplorerCommands: document.querySelector("#prophylaxis-explorer-commands"),
  prophylaxisExplorerJson: document.querySelector("#prophylaxis-explorer-json"),
  prophylaxisExplorerText: document.querySelector("#prophylaxis-explorer-text"),
  monitoringToken: document.querySelector("#monitoring-token"),
  monitoringMode: document.querySelector("#monitoring-mode"),
  monitoringLoad: document.querySelector("#monitoring-load"),
  monitoringBulk: document.querySelector("#monitoring-bulk"),
  monitoringBulkPreview: document.querySelector("#monitoring-bulk-preview"),
  monitoringBulkPreviewSummary: document.querySelector("#monitoring-bulk-preview-summary"),
  monitoringBulkPreviewMode: document.querySelector("#monitoring-bulk-preview-mode"),
  monitoringBulkPreviewBody: document.querySelector("#monitoring-bulk-preview-body"),
  monitoringBulkCancel: document.querySelector("#monitoring-bulk-cancel"),
  monitoringBulkApply: document.querySelector("#monitoring-bulk-apply"),
  monitoringTotal: document.querySelector("#monitoring-total"),
  monitoringPlan: document.querySelector("#monitoring-plan"),
  monitoringActivity: document.querySelector("#monitoring-activity"),
  monitoringActivityTitle: document.querySelector("#monitoring-activity-title"),
  monitoringActivityDetail: document.querySelector("#monitoring-activity-detail"),
  monitoringTableBody: document.querySelector("#monitoring-table-body"),
  operatorToken: document.querySelector("#operator-token"),
  operatorStatus: document.querySelector("#operator-status"),
  operatorResult: document.querySelector("#operator-result"),
  afiTest: document.querySelector("#afi-test"),
  zabbixSync: document.querySelector("#zabbix-sync"),
  inventoryImportOpen: document.querySelector("#inventory-import-open"),
  inventoryImportDialog: document.querySelector("#inventory-import-dialog"),
  inventoryImportClose: document.querySelector("#inventory-import-close"),
  inventoryTenant: document.querySelector("#inventory-tenant"),
  inventorySite: document.querySelector("#inventory-site"),
  inventoryTable: document.querySelector("#inventory-table"),
  inventoryExample: document.querySelector("#inventory-example"),
  inventoryClear: document.querySelector("#inventory-clear"),
  inventoryPlanButton: document.querySelector("#inventory-plan"),
  inventoryPlanLabel: document.querySelector("#inventory-plan-label"),
  inventoryActivity: document.querySelector("#inventory-activity"),
  inventoryActivityTitle: document.querySelector("#inventory-activity-title"),
  inventoryActivityDetail: document.querySelector("#inventory-activity-detail"),
  inventoryActivityTime: document.querySelector("#inventory-activity-time"),
  inventoryPlanResult: document.querySelector("#inventory-plan-result"),
  inventoryPlanStatus: document.querySelector("#inventory-plan-status"),
  inventoryCreateCount: document.querySelector("#inventory-create-count"),
  inventoryUpdateCount: document.querySelector("#inventory-update-count"),
  inventoryUnchangedCount: document.querySelector("#inventory-unchanged-count"),
  inventoryInvalidCount: document.querySelector("#inventory-invalid-count"),
  inventoryConflictCount: document.querySelector("#inventory-conflict-count"),
  inventoryErrorCount: document.querySelector("#inventory-error-count"),
  inventoryPlanMessage: document.querySelector("#inventory-plan-message"),
  inventoryPlanRows: document.querySelector("#inventory-plan-rows"),
  inventoryPlatformResolution: document.querySelector("#inventory-platform-resolution"),
  inventoryPlatformGroups: document.querySelector("#inventory-platform-groups"),
  inventoryPlatformCount: document.querySelector("#inventory-platform-count"),
  inventoryPlatformAssign: document.querySelector("#inventory-platform-assign"),
  inventoryDeviceTypeResolution: document.querySelector("#inventory-device-type-resolution"),
  inventoryDeviceTypeMessage: document.querySelector("#inventory-device-type-message"),
  inventoryDeviceTypeModel: document.querySelector("#inventory-device-type-model"),
  inventoryDeviceTypeFilename: document.querySelector("#inventory-device-type-filename"),
  inventoryDeviceTypeYaml: document.querySelector("#inventory-device-type-yaml"),
  inventoryDeviceTypeError: document.querySelector("#inventory-device-type-error"),
  inventoryDeviceTypeReplace: document.querySelector("#inventory-device-type-replace"),
  inventoryDeviceTypeUpload: document.querySelector("#inventory-device-type-upload"),
  inventoryRetry: document.querySelector("#inventory-retry"),
  inventoryApplyConfirm: document.querySelector("#inventory-apply-confirm"),
  inventoryApply: document.querySelector("#inventory-apply"),
  inventoryStructureOpen: document.querySelector("#inventory-structure-open"),
  inventoryStructureDialog: document.querySelector("#inventory-structure-dialog"),
  inventoryStructureClose: document.querySelector("#inventory-structure-close"),
  inventoryStructureKind: document.querySelector("#inventory-structure-kind"),
  inventoryStructureTenantField: document.querySelector("#inventory-structure-tenant-field"),
  inventoryStructureTenant: document.querySelector("#inventory-structure-tenant"),
  inventoryStructureName: document.querySelector("#inventory-structure-name"),
  inventoryStructureSlugField: document.querySelector("#inventory-structure-slug-field"),
  inventoryStructureSlug: document.querySelector("#inventory-structure-slug"),
  inventoryStructureGroupField: document.querySelector("#inventory-structure-group-field"),
  inventoryStructureGroup: document.querySelector("#inventory-structure-group"),
  inventoryStructureResult: document.querySelector("#inventory-structure-result"),
  inventoryStructureConfirm: document.querySelector("#inventory-structure-confirm"),
  inventoryStructurePlan: document.querySelector("#inventory-structure-plan"),
  inventoryStructureApply: document.querySelector("#inventory-structure-apply"),
  credentialOpen: document.querySelector("#credential-onboarding-open"),
  credentialDialog: document.querySelector("#credential-onboarding-dialog"),
  credentialClose: document.querySelector("#credential-onboarding-close"),
  credentialMode: document.querySelector("#credential-mode"),
  credentialTenant: document.querySelector("#credential-tenant"),
  credentialSite: document.querySelector("#credential-site"),
  credentialManufacturer: document.querySelector("#credential-manufacturer"),
  credentialDeviceFilter: document.querySelector("#credential-device-filter"),
  credentialDeviceList: document.querySelector("#credential-device-list"),
  credentialDeviceCount: document.querySelector("#credential-device-count"),
  credentialPlatform: document.querySelector("#credential-platform"),
  credentialPreservePlatforms: document.querySelector("#credential-preserve-platforms"),
  credentialProfile: document.querySelector("#credential-profile"),
  credentialProfileOptions: document.querySelector("#credential-profile-options"),
  credentialAuth: document.querySelector("#credential-fortios-auth"),
  credentialProphylaxisEnabled: document.querySelector("#credential-prophylaxis-enabled"),
  credentialProphylaxisModes: document.querySelector("#credential-prophylaxis-modes"),
  credentialCheckIdentity: document.querySelector("#credential-check-identity"),
  credentialCheckFull: document.querySelector("#credential-check-full"),
  credentialProphylaxisSshFields: document.querySelector("#credential-prophylaxis-ssh-fields"),
  credentialProphylaxisApiFields: document.querySelector("#credential-prophylaxis-api-fields"),
  credentialProphylaxisUsername: document.querySelector("#credential-prophylaxis-username"),
  credentialProphylaxisPassword: document.querySelector("#credential-prophylaxis-password"),
  credentialProphylaxisEnable: document.querySelector("#credential-prophylaxis-enable"),
  credentialProphylaxisApiToken: document.querySelector("#credential-prophylaxis-api-token"),
  credentialFortiosApiPort: document.querySelector("#credential-fortios-api-port"),
  credentialOxidizedEnabled: document.querySelector("#credential-oxidized-enabled"),
  credentialOxidizedFields: document.querySelector("#credential-oxidized-fields"),
  credentialOxidizedUsername: document.querySelector("#credential-oxidized-username"),
  credentialOxidizedPassword: document.querySelector("#credential-oxidized-password"),
  credentialMonitoringEnabled: document.querySelector("#credential-monitoring-enabled"),
  credentialSnmpFields: document.querySelector("#credential-snmp-fields"),
  credentialSnmpCommunity: document.querySelector("#credential-snmp-community"),
  credentialReplace: document.querySelector("#credential-replace"),
  credentialReplaceRow: document.querySelector("#credential-replace-row"),
  credentialClear: document.querySelector("#credential-clear"),
  credentialPlanButton: document.querySelector("#credential-plan"),
  credentialError: document.querySelector("#credential-error"),
  credentialActivity: document.querySelector("#credential-activity"),
  credentialPlanResult: document.querySelector("#credential-plan-result"),
  credentialPlanStatus: document.querySelector("#credential-plan-status"),
  credentialPlanOperations: document.querySelector("#credential-plan-operations"),
  credentialApplyConfirm: document.querySelector("#credential-apply-confirm"),
  credentialApply: document.querySelector("#credential-apply"),
  vpnAssignmentOpen: document.querySelector("#vpn-assignment-open"),
  vpnAssignmentDialog: document.querySelector("#vpn-assignment-dialog"),
  vpnAssignmentClose: document.querySelector("#vpn-assignment-close"),
  vpnAssignmentTenant: document.querySelector("#vpn-assignment-tenant"),
  vpnAssignmentConnection: document.querySelector("#vpn-assignment-connection"),
  vpnAssignmentTargetType: document.querySelector("#vpn-assignment-target-type"),
  vpnAssignmentFilter: document.querySelector("#vpn-assignment-filter"),
  vpnAssignmentSelectAll: document.querySelector("#vpn-assignment-select-all"),
  vpnAssignmentTargets: document.querySelector("#vpn-assignment-targets"),
  vpnAssignmentCount: document.querySelector("#vpn-assignment-count"),
  vpnAssignmentPlanButton: document.querySelector("#vpn-assignment-plan"),
  vpnAssignmentActivity: document.querySelector("#vpn-assignment-activity"),
  vpnAssignmentPlanResult: document.querySelector("#vpn-assignment-plan-result"),
  vpnAssignmentPlanStatus: document.querySelector("#vpn-assignment-plan-status"),
  vpnAssignmentOperations: document.querySelector("#vpn-assignment-operations"),
  vpnAssignmentConfirm: document.querySelector("#vpn-assignment-confirm"),
  vpnAssignmentApply: document.querySelector("#vpn-assignment-apply"),
  vpnTestOpen: document.querySelector("#vpn-test-open"),
  vpnTestDialog: document.querySelector("#vpn-test-dialog"),
  vpnTestClose: document.querySelector("#vpn-test-close"),
  vpnTestTenant: document.querySelector("#vpn-test-tenant"),
  vpnTestConnection: document.querySelector("#vpn-test-connection"),
  vpnTestSite: document.querySelector("#vpn-test-site"),
  vpnTestDevice: document.querySelector("#vpn-test-device"),
  vpnTestPort: document.querySelector("#vpn-test-port"),
  vpnTestTunnelType: document.querySelector("#vpn-test-tunnel-type"),
  vpnTestStability: document.querySelector("#vpn-test-stability"),
  vpnTestTransport: document.querySelector("#vpn-test-transport"),
  vpnTestIKE: document.querySelector("#vpn-test-ike"),
  vpnTestIPsec: document.querySelector("#vpn-test-ipsec"),
  vpnTestBrowserGroup: document.querySelector("#vpn-test-browser-group"),
  vpnTestBrowser: document.querySelector("#vpn-test-browser"),
  vpnTestBrowserSave: document.querySelector("#vpn-test-browser-save"),
  vpnTestPortHelp: document.querySelector("#vpn-test-port-help"),
  vpnTestCancel: document.querySelector("#vpn-test-cancel"),
  vpnTestRun: document.querySelector("#vpn-test-run"),
  vpnTestMessage: document.querySelector("#vpn-test-message"),
  vpnTestActivity: document.querySelector("#vpn-test-activity"),
  vpnTestActivityTitle: document.querySelector("#vpn-test-activity-title"),
  vpnTestActivityDetail: document.querySelector("#vpn-test-activity-detail"),
  vpnTestOTP: document.querySelector("#vpn-test-otp"),
  vpnTestOTPCode: document.querySelector("#vpn-test-otp-code"),
  vpnTestOTPSubmit: document.querySelector("#vpn-test-otp-submit"),
  vpnTestResult: document.querySelector("#vpn-test-result"),
  vpnTestResultTitle: document.querySelector("#vpn-test-result-title"),
  vpnTestStatus: document.querySelector("#vpn-test-status"),
  vpnTestTunnel: document.querySelector("#vpn-test-tunnel"),
  vpnTestTarget: document.querySelector("#vpn-test-target"),
  vpnTestAddress: document.querySelector("#vpn-test-address"),
  vpnTestCleanup: document.querySelector("#vpn-test-cleanup"),
  vpnTestDiagnostics: document.querySelector("#vpn-test-diagnostics"),
  vpnTestRoute: document.querySelector("#vpn-test-route"),
  vpnTestCounters: document.querySelector("#vpn-test-counters"),
  vpnTestProbes: document.querySelector("#vpn-test-probes"),
  vpnTestDetail: document.querySelector("#vpn-test-detail"),
  vpnTestDomainReview: document.querySelector("#vpn-test-domain-review"),
  vpnTestDomain: document.querySelector("#vpn-test-domain"),
  vpnTestDomainAdd: document.querySelector("#vpn-test-domain-add"),
  vpnTestDomainStatus: document.querySelector("#vpn-test-domain-status"),
  adminSessionButton: document.querySelector("#admin-session-button"),
  adminSessionIdentity: document.querySelector("#admin-session-identity"),
  adminLoginDialog: document.querySelector("#admin-login-dialog"),
  adminLoginForm: document.querySelector("#admin-login-form"),
  adminUsername: document.querySelector("#admin-username"),
  adminPassword: document.querySelector("#admin-password"),
  adminLoginError: document.querySelector("#admin-login-error"),
  adminLoginSubmit: document.querySelector("#admin-login-submit"),
};

const MONITORING_TERMINAL = new Set(["COMPLETED", "FAILED", "PARTIAL"]);
const MONITORING_VERIFICATION_TIMEOUT_MS = 120000;

class ApiError extends Error {
  constructor(status, data) {
    super("Atlas API request failed");
    this.status = status;
    this.data = data;
    this.code = data?.error?.code || "request_failed";
    this.safeMessage = data?.error?.message || "The operation could not be completed.";
    this.requestId = data?.error?.request_id || null;
  }
}

async function apiRequest(path, options = {}) {
  let response;
  try {
    const method = options.method || "GET";
    const csrf = document.cookie.split("; ").find((value) => value.startsWith("atlas_csrf="));
    response = await fetch(path, {
      method,
      headers: {
        Accept: "application/json",
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(!["GET", "HEAD", "OPTIONS"].includes(method) && csrf
          ? { "X-CSRF-Token": decodeURIComponent(csrf.split("=").slice(1).join("=")) }
          : {}),
        ...(options.headers || {}),
      },
      body: options.body ? JSON.stringify(options.body) : undefined,
      credentials: "same-origin",
    });
  } catch (_error) {
    throw new ApiError(0, {
      error: {
        code: "connection_failed",
        message: "Atlas API is not reachable.",
      },
    });
  }

  let data = null;
  try {
    data = await response.json();
  } catch (_error) {
    if (!response.ok) {
      throw new ApiError(response.status, null);
    }
  }
  if (!response.ok) {
    throw new ApiError(response.status, data);
  }
  return data;
}

function monitoringHeaders() {
  if (state.authenticated) return {};
  return { Authorization: `Bearer ${state.monitoringToken}` };
}

function operatorHeaders() {
  if (state.authenticated) return {};
  return { Authorization: `Bearer ${state.operatorToken}` };
}

function requireOperatorToken() {
  if (state.authenticated) return true;
  const token = elements.operatorToken.value.trim();
  if (!token) {
    toast("Enter the operator token.", "warning");
    return false;
  }
  state.operatorToken = token;
  state.prophylaxisToken = token;
  state.monitoringToken = token;
  elements.prophylaxisToken.value = token;
  elements.monitoringToken.value = token;
  setPill(elements.operatorStatus, "healthy", "Ready");
  return true;
}

function renderAdminSession() {
  resetProphylaxisTenants();
  if (state.authenticated) void loadProphylaxisTenants();
  window.syncWorkstations?.(state.authenticated && state.principal?.role === "admin");
  if (state.authenticated) {
    elements.adminSessionIdentity.textContent = state.principal.username;
    elements.adminSessionIdentity.hidden = false;
    elements.adminSessionButton.textContent = "Log out";
    setPill(elements.operatorStatus, "healthy", `Admin: ${state.principal.username}`);
  } else {
    elements.adminSessionIdentity.textContent = "";
    elements.adminSessionIdentity.hidden = true;
    elements.adminSessionButton.textContent = "Sign in";
    setPill(elements.operatorStatus, "neutral", "Login required");
  }
}

function scheduleAdminExpiry(expiresIn) {
  if (state.adminExpiryTimer) window.clearTimeout(state.adminExpiryTimer);
  state.adminExpiryTimer = null;
  if (!Number.isFinite(expiresIn) || expiresIn <= 0) return;
  state.adminExpiryTimer = window.setTimeout(() => {
    state.authenticated = false;
    state.principal = null;
    state.adminExpiryTimer = null;
    renderAdminSession();
    toast("Administrator session expired. Sign in again to continue.", "warning");
  }, expiresIn * 1000);
}

async function refreshAdminSession({ prompt = false } = {}) {
  try {
    state.principal = await apiRequest("/api/auth/me");
    state.authenticated = true;
    scheduleAdminExpiry(state.principal.expires_in);
  } catch (_error) {
    scheduleAdminExpiry(0);
    state.principal = null;
    state.authenticated = false;
  }
  renderAdminSession();
  if (prompt && !state.authenticated && !elements.adminLoginDialog.open) {
    elements.adminLoginDialog.showModal();
    elements.adminUsername.focus();
  }
  return state.authenticated;
}

async function submitAdminLogin(event) {
  event.preventDefault();
  elements.adminLoginSubmit.disabled = true;
  elements.adminLoginError.hidden = true;
  try {
    const principal = await apiRequest("/api/auth/login", {
      method: "POST",
      body: { username: elements.adminUsername.value, password: elements.adminPassword.value },
    });
    state.principal = principal;
    state.authenticated = true;
    scheduleAdminExpiry(principal.expires_in);
    elements.adminPassword.value = "";
    elements.adminLoginDialog.close();
    renderAdminSession();
    toast(`Signed in as ${principal.username}.`, "success");
    if (location.protocol === "https:") void loadDashboard();
  } catch (error) {
    elements.adminLoginError.textContent = error.safeMessage || "Sign in failed.";
    elements.adminLoginError.hidden = false;
  } finally {
    elements.adminLoginSubmit.disabled = false;
  }
}

async function toggleAdminSession() {
  if (!state.authenticated) {
    elements.adminLoginDialog.showModal();
    elements.adminUsername.focus();
    return;
  }
  try { await apiRequest("/api/auth/logout", { method: "POST" }); } catch (_error) { /* local state still clears */ }
  state.authenticated = false;
  state.principal = null;
  scheduleAdminExpiry(0);
  renderAdminSession();
  toast("Administrator session ended.", "info");
  if (location.protocol === "https:") location.reload();
}

async function testAfiConnection() {
  if (!requireOperatorToken()) return;
  elements.afiTest.disabled = true;
  try {
    const result = await apiRequest("/api/integrations/afi/test", {
      method: "POST", headers: operatorHeaders(),
    });
    elements.operatorResult.textContent = result.enabled
      ? [`AFI ${result.version || ""}`, result.origin, `Health ${result.health}`,
         `Read ${result.read}`, `Discovery ${result.discovery_enabled ? result.discovery : "off"}`]
          .filter(Boolean).join(" · ")
      : "AFI is disabled.";
  } catch (error) {
    elements.operatorResult.textContent = error.safeMessage || "AFI connection test failed.";
  } finally {
    elements.afiTest.disabled = false;
  }
}

async function synchronizeZabbix() {
  if (!requireOperatorToken()) return;
  elements.zabbixSync.disabled = true;
  try {
    const result = await apiRequest("/api/zabbix/sync", {
      method: "POST",
      headers: operatorHeaders(),
    });
    const summary = result.summary || {};
    elements.operatorResult.textContent = `Zabbix sync: ${titleCase(result.status)} · created ${summary.created ?? 0}, updated ${summary.updated ?? 0}, disabled ${summary.disabled ?? 0}`;
    toast("Zabbix synchronization completed.", "success");
  } catch (error) {
    elements.operatorResult.textContent = error.safeMessage || "Zabbix synchronization failed.";
    toast(elements.operatorResult.textContent, "error");
  } finally {
    elements.zabbixSync.disabled = false;
  }
}

function inventoryPayload() {
  const tenant = elements.inventoryTenant.value.trim();
  const site = elements.inventorySite.value.trim();
  return {
    table: elements.inventoryTable.value,
    ...(tenant ? { tenant } : {}),
    ...(site ? { site } : {}),
    platform_overrides: { ...state.inventoryPlatformOverrides },
  };
}

function inventoryOption(value, label) {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = label;
  return option;
}

function resetInventorySiteOptions(label = "Select a tenant to override site") {
  elements.inventorySite.replaceChildren(inventoryOption("", label));
  elements.inventorySite.disabled = true;
}

async function loadInventoryImportSites(preferredSite = "") {
  const tenant = elements.inventoryTenant.value;
  if (!tenant) {
    resetInventorySiteOptions();
    return;
  }
  resetInventorySiteOptions("Loading sites…");
  const sites = await apiRequest(
    `/api/inventory/sites?tenant=${encodeURIComponent(tenant)}`,
    { headers: operatorHeaders() },
  );
  const options = [inventoryOption("", "Use table or configured default")];
  for (const site of sites.filter(
    (value) => value && typeof value.slug === "string" && typeof value.name === "string",
  ).sort((left, right) => (
    String(left.name || left.slug).localeCompare(String(right.name || right.slug))
  ))) {
    options.push(inventoryOption(site.slug, `${site.name} (${site.slug})`));
  }
  elements.inventorySite.replaceChildren(...options);
  elements.inventorySite.disabled = false;
  if ([...elements.inventorySite.options].some((option) => option.value === preferredSite)) {
    elements.inventorySite.value = preferredSite;
  } else if (preferredSite) {
    resetInventoryPlan();
  }
}

async function loadInventoryImportTenants() {
  const preferredTenant = elements.inventoryTenant.value;
  const preferredSite = elements.inventorySite.value;
  elements.inventoryTenant.replaceChildren(inventoryOption("", "Loading tenants…"));
  elements.inventoryTenant.disabled = true;
  resetInventorySiteOptions("Select a tenant to override site");
  const tenants = await apiRequest("/api/inventory/tenants", {
    headers: operatorHeaders(),
  });
  const options = [inventoryOption("", "Use table or configured default")];
  for (const tenant of tenants.filter(
    (value) => value && typeof value.slug === "string" && typeof value.name === "string",
  ).sort((left, right) => (
    String(left.name || left.slug).localeCompare(String(right.name || right.slug))
  ))) {
    options.push(inventoryOption(tenant.slug, `${tenant.name} (${tenant.slug})`));
  }
  elements.inventoryTenant.replaceChildren(...options);
  elements.inventoryTenant.disabled = false;
  if ([...elements.inventoryTenant.options].some((option) => option.value === preferredTenant)) {
    elements.inventoryTenant.value = preferredTenant;
  } else if (preferredTenant) {
    resetInventoryPlan();
  }
  await loadInventoryImportSites(preferredSite);
}

async function loadInventoryPlatforms() {
  const values = await apiRequest("/api/inventory/platforms", {
    headers: operatorHeaders(),
  });
  state.inventoryPlatformOptions = values.filter(
    (value) => value && typeof value.slug === "string" && typeof value.name === "string",
  );
}

async function openInventoryImport() {
  if (!requireOperatorToken()) return;
  elements.inventoryImportDialog.showModal();
  elements.inventoryTable.focus();
  try {
    await loadInventoryImportTenants();
  } catch (error) {
    elements.inventoryTenant.replaceChildren(
      inventoryOption("", "Tenant list unavailable"),
    );
    elements.inventoryTenant.disabled = true;
    resetInventorySiteOptions("Site list unavailable");
    toast(error.safeMessage || "Tenant and site lists are unavailable.", "error");
  }
  try {
    await loadInventoryPlatforms();
  } catch (error) {
    state.inventoryPlatformOptions = [];
    toast(error.safeMessage || "Platform list is unavailable.", "error");
  }
}

function clearCredentialSecrets() {
  for (const input of [
    elements.credentialProphylaxisPassword,
    elements.credentialProphylaxisEnable,
    elements.credentialProphylaxisApiToken,
    elements.credentialOxidizedPassword,
    elements.credentialSnmpCommunity,
  ]) input.value = "";
  resetCredentialPlan();
}

function showCredentialError(message) {
  resetCredentialPlan();
  const alert = elements.credentialError;
  alert.textContent = message;
  alert.hidden = false;
  alert.focus({ preventScroll: true });
  alert.scrollIntoView({ block: "center" });
}

function resetCredentialPlan() {
  elements.credentialError.hidden = true;
  elements.credentialError.textContent = "";
  state.credentialPlan = null;
  elements.credentialPlanResult.hidden = true;
  elements.credentialApplyConfirm.checked = false;
  elements.credentialApplyConfirm.disabled = true;
  elements.credentialApply.disabled = true;
}

function selectedCredentialDevices() {
  return (state.credentialOptions?.devices || []).filter(
    (device) => state.credentialSelectedDeviceIds.has(device.id),
  );
}

function selectedCredentialPlatform() {
  return state.credentialOptions?.platforms?.find(
    (platform) => platform.slug === elements.credentialPlatform.value,
  ) || null;
}

function selectedCredentialPlatforms() {
  if (!elements.credentialPreservePlatforms.checked) {
    const platform = selectedCredentialPlatform();
    return platform ? [platform] : [];
  }
  const slugs = new Set(selectedCredentialDevices().map((device) => device.platform));
  if (slugs.has(null) || slugs.has(undefined) || slugs.has("")) return [];
  return [...slugs].map((slug) => (
    state.credentialOptions?.platforms?.find((platform) => platform.slug === slug)
  )).filter(Boolean);
}

function renderCredentialSiteOptions() {
  const tenantId = elements.credentialTenant.value;
  const sites = new Map();
  for (const device of state.credentialOptions?.devices || []) {
    if (String(device.tenant?.id ?? "") !== tenantId || !device.site?.id) continue;
    sites.set(String(device.site.id), device.site.name);
  }
  elements.credentialSite.replaceChildren(
    new Option("All sites in tenant", ""),
    ...[...sites.entries()]
      .sort((left, right) => left[1].localeCompare(right[1]))
      .map(([id, name]) => new Option(name, id)),
  );
  elements.credentialSite.disabled = !tenantId;
}

function renderCredentialManufacturerOptions() {
  const tenantId = elements.credentialTenant.value;
  const siteId = elements.credentialSite.value;
  const manufacturers = [...new Set(
    (state.credentialOptions?.devices || [])
      .filter((device) => (
        String(device.tenant?.id ?? "") === tenantId
        && (!siteId || String(device.site?.id ?? "") === siteId)
      ))
      .map((device) => device.manufacturer?.name)
      .filter(Boolean),
  )].sort((left, right) => left.localeCompare(right));
  elements.credentialManufacturer.replaceChildren(
    new Option(tenantId ? "Select a manufacturer" : "Select a tenant first", ""),
    ...manufacturers.map((manufacturer) => new Option(manufacturer, manufacturer)),
  );
  elements.credentialManufacturer.disabled = !tenantId;
}

function renderCredentialProfileOptions() {
  const tenantId = elements.credentialTenant.value;
  const profiles = [...new Set(
    (state.credentialOptions?.devices || [])
      .filter((device) => String(device.tenant?.id ?? "") === tenantId)
      .map((device) => device.credential_profile)
      .filter(Boolean),
  )].sort((left, right) => left.localeCompare(right));
  elements.credentialProfileOptions.replaceChildren(
    ...profiles.map((profile) => new Option(profile)),
  );
}

function renderCredentialPlatformOptions() {
  const manufacturer = elements.credentialManufacturer.value;
  const devices = selectedCredentialDevices();
  const previous = elements.credentialPlatform.value;
  const platforms = (state.credentialOptions?.platforms || []).filter(
    (platform) => platform.manufacturer === manufacturer,
  );
  elements.credentialPlatform.replaceChildren(
    new Option(
      elements.credentialPreservePlatforms.checked
        ? "Existing platform on each device"
        : (manufacturer ? "Select platform" : "Select a manufacturer first"),
      "",
    ),
    ...platforms.map((platform) => new Option(platform.name, platform.slug)),
  );
  elements.credentialPlatform.disabled = elements.credentialPreservePlatforms.checked;
  const selectedPlatforms = new Set(devices.map((device) => device.platform).filter(Boolean));
  const preferred = selectedPlatforms.size === 1 ? [...selectedPlatforms][0] : previous;
  if (platforms.some((item) => item.slug === preferred)) {
    elements.credentialPlatform.value = preferred;
  }
  const profiles = new Set(devices.map((device) => device.credential_profile).filter(Boolean));
  if (profiles.size === 1) elements.credentialProfile.value = [...profiles][0];
  elements.credentialProphylaxisEnabled.checked = devices.length > 0
    && devices.every((device) => device.prophylaxis_enabled === true);
  elements.credentialOxidizedEnabled.checked = devices.length > 0
    && devices.every((device) => device.oxidized_enabled === true);
  elements.credentialMonitoringEnabled.checked = devices.length > 0
    && devices.every((device) => device.monitoring_enabled === true);
  const checkSelections = devices.map((device) => (device.profylaxia_checks || [])
    .map((item) => (typeof item === "string" ? item : item?.value))
    .filter(Boolean)
    .sort()
    .join(","));
  const sharedChecks = checkSelections.length > 0
    && checkSelections.every((value) => value === checkSelections[0])
    ? new Set(checkSelections[0].split(",").filter(Boolean))
    : new Set(["identity"]);
  elements.credentialCheckIdentity.checked = sharedChecks.has("identity")
    || sharedChecks.size === 0;
  elements.credentialCheckFull.checked = sharedChecks.has("full_collection");
  renderCredentialAuthOptions();
}

function renderCredentialDeviceOptions() {
  const tenantId = elements.credentialTenant.value;
  const siteId = elements.credentialSite.value;
  const manufacturer = elements.credentialManufacturer.value;
  const query = elements.credentialDeviceFilter.value.trim().toLocaleLowerCase();
  const selected = state.credentialSelectedDeviceIds;
  const devices = (state.credentialOptions?.devices || []).filter((device) => (
    String(device.tenant?.id ?? "") === tenantId
    && (!siteId || String(device.site?.id ?? "") === siteId)
    && device.manufacturer?.name === manufacturer
    && (!query || device.name.toLocaleLowerCase().includes(query))
  ));
  if (!tenantId) {
    elements.credentialDeviceList.replaceChildren(
      Object.assign(document.createElement("p"), {
        className: "field-help", textContent: "Select a tenant first.",
      }),
    );
  } else if (!manufacturer) {
    elements.credentialDeviceList.replaceChildren(
      Object.assign(document.createElement("p"), {
        className: "field-help", textContent: "Select a manufacturer first.",
      }),
    );
  } else if (!devices.length) {
    elements.credentialDeviceList.replaceChildren(
      Object.assign(document.createElement("p"), {
        className: "field-help", textContent: "No matching active devices.",
      }),
    );
  } else {
    elements.credentialDeviceList.replaceChildren(...devices.map((device) => {
      const checkbox = Object.assign(document.createElement("input"), {
        type: "checkbox", value: String(device.id), checked: selected.has(device.id),
      });
      const label = document.createElement("label");
      label.className = "credential-device-option";
      const name = document.createElement("span");
      name.textContent = `${device.name}${device.platform ? ` — ${device.platform}` : ""}`;
      label.append(checkbox, name);
      return label;
    }));
  }
  elements.credentialDeviceCount.textContent = `${selected.size} selected`;
}

function credentialDeviceSelectionChanged() {
  const count = selectedCredentialDevices().length;
  elements.credentialDeviceCount.textContent = `${count} selected`;
  renderCredentialPlatformOptions();
  resetCredentialPlan();
}

function renderCredentialAuthOptions() {
  const platforms = selectedCredentialPlatforms();
  const choices = platforms.length
    ? platforms
      .map((platform) => new Set(platform.prophylaxis_auth || []))
      .reduce((common, values) => new Set([...common].filter((value) => values.has(value))))
    : new Set();
  elements.credentialAuth.replaceChildren(
    ...[...choices].map((value) => new Option(value === "api_token" ? "HTTPS API token" : "SSH", value)),
  );
  if (!choices.size) elements.credentialAuth.append(new Option("Unsupported", ""));
  elements.credentialProphylaxisEnabled.disabled = !choices.size;
  elements.credentialOxidizedEnabled.disabled = !platforms.length
    || !platforms.every((platform) => platform.oxidized_supported);
  renderCredentialAuthFields();
}

function renderCredentialAuthFields() {
  const reuse = elements.credentialMode.value === "reuse";
  const api = elements.credentialAuth.value === "api_token";
  elements.credentialProphylaxisSshFields.hidden = reuse || api;
  elements.credentialProphylaxisApiFields.hidden = !api;
  elements.credentialProphylaxisApiToken.hidden = reuse;
  elements.credentialOxidizedFields.hidden = reuse;
  elements.credentialSnmpFields.hidden = reuse;
  elements.credentialReplaceRow.hidden = reuse;
  elements.credentialProphylaxisModes.disabled = !elements.credentialProphylaxisEnabled.checked;
  if (reuse) elements.credentialReplace.checked = false;
}

function selectedProfylaxiaChecks() {
  return [
    [elements.credentialCheckIdentity, "identity"],
    [elements.credentialCheckFull, "full_collection"],
  ].filter(([input]) => input.checked).map(([, value]) => value);
}

async function openCredentialOnboarding() {
  if (!requireOperatorToken()) return;
  elements.credentialOpen.disabled = true;
  try {
    state.credentialOptions = await apiRequest("/api/credentials/options", {
      headers: operatorHeaders(),
    });
    elements.credentialTenant.replaceChildren(
      new Option("Select a tenant", ""),
      ...(state.credentialOptions.tenants || []).map(
        (tenant) => new Option(tenant.name, String(tenant.id)),
      ),
    );
    renderCredentialSiteOptions();
    renderCredentialManufacturerOptions();
    renderCredentialProfileOptions();
    state.credentialSelectedDeviceIds.clear();
    elements.credentialDeviceFilter.value = "";
    renderCredentialDeviceOptions();
    renderCredentialPlatformOptions();
    elements.credentialDialog.showModal();
    elements.credentialTenant.focus();
  } catch (error) {
    toast(error.safeMessage || "Could not load credential onboarding options.", "error");
  } finally {
    elements.credentialOpen.disabled = false;
  }
}

function credentialPayload() {
  const prophylaxis = elements.credentialProphylaxisEnabled.checked;
  const oxidized = elements.credentialOxidizedEnabled.checked;
  const monitoring = elements.credentialMonitoringEnabled.checked;
  const auth = elements.credentialAuth.value;
  const enablePassword = elements.credentialProphylaxisEnable.value;
  const payload = {
    device_ids: selectedCredentialDevices().map((device) => device.id),
    platform: elements.credentialPreservePlatforms.checked
      ? null
      : elements.credentialPlatform.value,
    preserve_device_platforms: elements.credentialPreservePlatforms.checked,
    credential_profile: elements.credentialProfile.value.trim(),
    credential_mode: elements.credentialMode.value,
    prophylaxis_enabled: prophylaxis,
    ...(prophylaxis ? { profylaxia_checks: selectedProfylaxiaChecks() } : {}),
    oxidized_enabled: oxidized,
    monitoring_enabled: monitoring,
    replace_existing: elements.credentialReplace.checked,
  };
  if (prophylaxis) {
    payload.prophylaxis_auth = auth;
    if (elements.credentialMode.value === "reuse") {
      if (auth === "api_token") {
        payload.fortios_api_port = Number(elements.credentialFortiosApiPort.value);
      }
    } else if (auth === "api_token") {
      payload.prophylaxis_api = { api_token: elements.credentialProphylaxisApiToken.value };
      payload.fortios_api_port = Number(elements.credentialFortiosApiPort.value);
    } else {
      payload.prophylaxis_ssh = {
        username: elements.credentialProphylaxisUsername.value,
        password: elements.credentialProphylaxisPassword.value,
        ...(enablePassword ? { enable_password: enablePassword } : {}),
      };
    }
  }
  if (oxidized && elements.credentialMode.value !== "reuse") payload.oxidized = {
    username: elements.credentialOxidizedUsername.value,
    password: elements.credentialOxidizedPassword.value,
  };
  if (monitoring && elements.credentialMode.value !== "reuse") {
    payload.snmp = { community: elements.credentialSnmpCommunity.value };
  }
  return payload;
}

function renderCredentialPlan(result) {
  state.credentialPlan = result;
  elements.credentialPlanResult.hidden = false;
  setPill(
    elements.credentialPlanStatus,
    result.apply_allowed ? "healthy" : "warning",
    result.apply_allowed ? "Ready to apply" : "Action required",
  );
  elements.credentialPlanOperations.replaceChildren(...result.operations.map((operation) => {
    const row = document.createElement("tr");
    for (const value of [
      operation.device?.name || `${result.tenant?.name || "Selected tenant"} — shared profile`,
      operation.target,
      operation.purpose || operation.object || "—",
      operation.action,
      operation.reason ? titleCase(operation.reason) : "—",
    ]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    return row;
  }));
  elements.credentialApplyConfirm.disabled = !result.apply_allowed;
  elements.credentialApplyConfirm.checked = false;
  elements.credentialApply.disabled = true;
}

function setCredentialBusy(busy) {
  state.credentialBusy = busy;
  if (busy) elements.credentialError.hidden = true;
  elements.credentialActivity.hidden = !busy;
  elements.credentialPlanButton.disabled = busy;
  elements.credentialApply.disabled = busy || !elements.credentialApplyConfirm.checked;
  elements.credentialDialog.setAttribute("aria-busy", String(busy));
}

async function planCredentials() {
  if (!requireOperatorToken()) return;
  if (!elements.credentialTenant.value) {
    showCredentialError("Select a tenant for this credential batch.");
    return;
  }
  if (!selectedCredentialDevices().length) {
    showCredentialError("Select at least one device.");
    return;
  }
  if (!elements.credentialPreservePlatforms.checked && !elements.credentialPlatform.value) {
    showCredentialError("Select the platform for this device batch.");
    return;
  }
  if (!elements.credentialProfile.value.trim()) {
    showCredentialError("Enter a shared credential profile.");
    return;
  }
  if (![
    elements.credentialProphylaxisEnabled,
    elements.credentialOxidizedEnabled,
    elements.credentialMonitoringEnabled,
  ].some((input) => input.checked)) {
    showCredentialError("Select at least one credential purpose to verify or store.");
    return;
  }
  if (
    elements.credentialProphylaxisEnabled.checked
    && !selectedProfylaxiaChecks().length
  ) {
    showCredentialError("Select Identity & inventory, Full collection, or both.");
    return;
  }
  setCredentialBusy(true);
  try {
    const result = await apiRequest("/api/credentials/plan", {
      method: "POST", headers: operatorHeaders(), body: credentialPayload(),
    });
    renderCredentialPlan(result);
    toast(
      result.credential_mode === "reuse"
        ? "Existing profile assignment plan is ready for review."
        : "Credential onboarding plan is ready for review.",
      result.apply_allowed ? "success" : "warning",
    );
  } catch (error) {
    showCredentialError(error.safeMessage || "Credential planning failed.");
  } finally {
    setCredentialBusy(false);
  }
}

async function applyCredentials() {
  if (!state.credentialPlan?.apply_allowed || !elements.credentialApplyConfirm.checked) return;
  setCredentialBusy(true);
  try {
    const result = await apiRequest("/api/credentials/apply", {
      method: "POST",
      headers: operatorHeaders(),
      body: { ...credentialPayload(), plan_hash: state.credentialPlan.plan_hash },
    });
    renderCredentialPlan(result);
    clearCredentialSecrets();
    elements.credentialPlanResult.hidden = false;
    setPill(elements.credentialPlanStatus, "healthy", "Applied");
    toast(
      result.credential_mode === "reuse"
        ? "The existing OpenBao profile was assigned in NetBox."
        : "Credentials and NetBox selections were applied.",
      "success",
    );
  } catch (error) {
    showCredentialError(error.safeMessage || "Apply failed. Create a new dry-run plan.");
  } finally {
    setCredentialBusy(false);
  }
}

function resetVPNAssignmentPlan() {
  state.vpnAssignmentPlan = null;
  elements.vpnAssignmentPlanResult.hidden = true;
  elements.vpnAssignmentConfirm.checked = false;
  elements.vpnAssignmentConfirm.disabled = true;
  elements.vpnAssignmentApply.disabled = true;
}

function vpnAssignmentTargets() {
  if (!state.vpnAssignmentOptions) return [];
  return elements.vpnAssignmentTargetType.value === "device"
    ? state.vpnAssignmentOptions.devices || []
    : state.vpnAssignmentOptions.sites || [];
}

function filteredVPNAssignmentTargets() {
  const query = elements.vpnAssignmentFilter.value.trim().toLocaleLowerCase();
  return vpnAssignmentTargets().filter((target) => {
    const searchable = `${target.name || ""} ${target.site_name || ""}`.toLocaleLowerCase();
    return !query || searchable.includes(query);
  });
}

function updateVPNAssignmentControls() {
  const ready = Boolean(
    elements.vpnAssignmentTenant.value
    && elements.vpnAssignmentConnection.value
    && state.vpnAssignmentSelectedIds.size,
  );
  elements.vpnAssignmentPlanButton.disabled = state.vpnAssignmentBusy || !ready;
  elements.vpnAssignmentCount.textContent = `${state.vpnAssignmentSelectedIds.size} selected`;
}

function renderVPNAssignmentTargets() {
  const targets = filteredVPNAssignmentTargets();
  const selected = state.vpnAssignmentSelectedIds;
  const targetType = elements.vpnAssignmentTargetType.value;
  elements.vpnAssignmentFilter.placeholder = targetType === "device"
    ? "Filter Devices by name or Site" : "Filter Sites by name";
  elements.vpnAssignmentSelectAll.textContent = targetType === "device"
    ? "Select all Devices" : "Select all Sites";
  if (!elements.vpnAssignmentTenant.value) {
    elements.vpnAssignmentTargets.replaceChildren(
      Object.assign(document.createElement("p"), {
        className: "field-help", textContent: "Select a tenant first.",
      }),
    );
  } else if (!targets.length) {
    elements.vpnAssignmentTargets.replaceChildren(
      Object.assign(document.createElement("p"), {
        className: "field-help", textContent: "No matching targets.",
      }),
    );
  } else {
    elements.vpnAssignmentTargets.replaceChildren(...targets.map((target) => {
      const checkbox = Object.assign(document.createElement("input"), {
        type: "checkbox", value: String(target.id), checked: selected.has(target.id),
      });
      const label = document.createElement("label");
      label.className = "credential-device-option";
      const text = document.createElement("span");
      const site = targetType === "device" && target.site_name ? ` — ${target.site_name}` : "";
      const current = target.connection_id ? ` · ${target.connection_id}` : " · no assignment";
      text.textContent = `${target.name || target.id}${site}${current}`;
      label.append(checkbox, text);
      return label;
    }));
  }
  elements.vpnAssignmentSelectAll.disabled = !targets.length;
  updateVPNAssignmentControls();
}

function renderVPNAssignmentOptions() {
  const options = state.vpnAssignmentOptions;
  elements.vpnAssignmentConnection.replaceChildren(
    new Option("Select a VPN connection", ""),
    ...(options?.connections || []).map((connection) => new Option(
      `${connection.name} (${connection.connection_id})`, connection.connection_id,
    )),
    new Option("Remove assignment / use Site inheritance", "__remove__"),
  );
  const enabled = Boolean(options);
  elements.vpnAssignmentConnection.disabled = !enabled;
  elements.vpnAssignmentTargetType.disabled = !enabled;
  elements.vpnAssignmentFilter.disabled = !enabled;
  renderVPNAssignmentTargets();
}

async function openVPNAssignment({ tenantId = null, connectionId = null } = {}) {
  if (!requireOperatorToken()) return;
  if (connectionId) elements.vpnAssignmentTargetType.value = "site";
  elements.vpnAssignmentDialog.showModal();
  elements.vpnAssignmentOpen.disabled = true;
  resetVPNAssignmentPlan();
  state.vpnAssignmentOptions = null;
  state.vpnAssignmentSelectedIds.clear();
  try {
    const tenants = await apiRequest("/api/inventory/tenants", {
      headers: operatorHeaders(),
    });
    elements.vpnAssignmentTenant.replaceChildren(
      new Option("Select a tenant", ""),
      ...tenants.map((tenant) => new Option(
        `${tenant.name} (${tenant.slug})`, String(tenant.id),
      )),
    );
    renderVPNAssignmentOptions();
    if (tenantId && [...elements.vpnAssignmentTenant.options].some((option) => option.value === String(tenantId))) {
      elements.vpnAssignmentTenant.value = String(tenantId);
      await loadVPNAssignmentOptions();
      if (connectionId && [...elements.vpnAssignmentConnection.options].some((option) => option.value === connectionId)) {
        elements.vpnAssignmentConnection.value = connectionId;
        updateVPNAssignmentControls();
      }
    }
    elements.vpnAssignmentTenant.focus();
  } catch (error) {
    toast(error.safeMessage || "Could not load VPN assignment tenants.", "error");
  } finally {
    elements.vpnAssignmentOpen.disabled = false;
  }
}

async function loadVPNAssignmentOptions() {
  resetVPNAssignmentPlan();
  state.vpnAssignmentOptions = null;
  state.vpnAssignmentSelectedIds.clear();
  elements.vpnAssignmentFilter.value = "";
  const tenantId = elements.vpnAssignmentTenant.value;
  if (!tenantId) {
    renderVPNAssignmentOptions();
    return;
  }
  setVPNAssignmentBusy(true);
  try {
    state.vpnAssignmentOptions = await apiRequest(
      `/api/v1/vpn/assignments/options?tenant_id=${encodeURIComponent(tenantId)}`,
      { headers: operatorHeaders() },
    );
    renderVPNAssignmentOptions();
  } catch (error) {
    renderVPNAssignmentOptions();
    toast(error.safeMessage || "Could not load tenant VPN assignments.", "error");
  } finally {
    setVPNAssignmentBusy(false);
  }
}

function vpnAssignmentPayload() {
  const selectedConnection = elements.vpnAssignmentConnection.value;
  return {
    tenant_id: Number(elements.vpnAssignmentTenant.value),
    connection_id: selectedConnection === "__remove__" ? null : selectedConnection,
    target_type: elements.vpnAssignmentTargetType.value,
    target_ids: [...state.vpnAssignmentSelectedIds].sort((left, right) => left - right),
  };
}

function renderVPNAssignmentPlan(result) {
  state.vpnAssignmentPlan = result;
  elements.vpnAssignmentPlanResult.hidden = false;
  setPill(elements.vpnAssignmentPlanStatus, "healthy", "Ready to apply");
  elements.vpnAssignmentOperations.replaceChildren(...result.operations.map((operation) => {
    const row = document.createElement("tr");
    for (const value of [
      operation.target_name,
      operation.current_connection_id || "—",
      operation.desired_connection_id || "Site inheritance / none",
      operation.action,
    ]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    return row;
  }));
  elements.vpnAssignmentConfirm.disabled = false;
  elements.vpnAssignmentConfirm.checked = false;
  elements.vpnAssignmentApply.disabled = true;
}

function setVPNAssignmentBusy(busy) {
  state.vpnAssignmentBusy = busy;
  elements.vpnAssignmentActivity.hidden = !busy;
  elements.vpnAssignmentDialog.setAttribute("aria-busy", String(busy));
  updateVPNAssignmentControls();
  elements.vpnAssignmentApply.disabled = busy
    || !state.vpnAssignmentPlan
    || !elements.vpnAssignmentConfirm.checked;
}

async function planVPNAssignment() {
  if (!requireOperatorToken()) return;
  setVPNAssignmentBusy(true);
  try {
    const result = await apiRequest("/api/v1/vpn/assignments/plan", {
      method: "POST", headers: operatorHeaders(), body: vpnAssignmentPayload(),
    });
    renderVPNAssignmentPlan(result);
    toast("VPN assignment plan is ready for review.", "success");
  } catch (error) {
    resetVPNAssignmentPlan();
    toast(error.safeMessage || "VPN assignment planning failed.", "error");
  } finally {
    setVPNAssignmentBusy(false);
  }
}

async function applyVPNAssignment() {
  if (!state.vpnAssignmentPlan || !elements.vpnAssignmentConfirm.checked) return;
  setVPNAssignmentBusy(true);
  try {
    const result = await apiRequest("/api/v1/vpn/assignments/apply", {
      method: "POST",
      headers: operatorHeaders(),
      body: { ...vpnAssignmentPayload(), plan_hash: state.vpnAssignmentPlan.plan_hash },
    });
    renderVPNAssignmentPlan(result);
    setPill(elements.vpnAssignmentPlanStatus, "healthy", "Applied");
    for (const operation of result.operations) {
      const target = vpnAssignmentTargets().find(
        (item) => item.id === operation.target_id,
      );
      if (target) target.connection_id = operation.desired_connection_id;
    }
    renderVPNAssignmentTargets();
    state.vpnAssignmentPlan = null;
    elements.vpnAssignmentConfirm.disabled = true;
    elements.vpnAssignmentApply.disabled = true;
    toast("VPN assignments were applied to NetBox.", "success");
  } catch (error) {
    if (error.code === "vpn_assignment_plan_stale") resetVPNAssignmentPlan();
    toast(error.safeMessage || "VPN assignment apply failed.", "error");
  } finally {
    setVPNAssignmentBusy(false);
  }
}

function resetInventoryPlan() {
  state.inventoryPlan = null;
  elements.inventoryPlanResult.hidden = true;
  elements.inventoryApplyConfirm.checked = false;
  elements.inventoryApplyConfirm.disabled = true;
  elements.inventoryApply.disabled = true;
}

function resetInventoryStructurePlan() {
  state.inventoryStructurePlan = null;
  elements.inventoryStructureResult.textContent = "No plan created.";
  elements.inventoryStructureConfirm.checked = false;
  elements.inventoryStructureConfirm.disabled = true;
  elements.inventoryStructureApply.disabled = true;
}

function inventoryStructurePayload() {
  const kind = elements.inventoryStructureKind.value;
  const payload = { name: elements.inventoryStructureName.value.trim() };
  if (kind === "tenant") {
    const slug = elements.inventoryStructureSlug.value.trim();
    if (slug) payload.slug = slug;
    const group = elements.inventoryStructureGroup.value.trim();
    if (group) payload.group = group;
  } else {
    payload.tenant = elements.inventoryStructureTenant.value;
  }
  return payload;
}

function renderInventoryStructureFields() {
  const site = elements.inventoryStructureKind.value === "site";
  elements.inventoryStructureTenantField.hidden = !site;
  elements.inventoryStructureSlugField.hidden = site;
  elements.inventoryStructureGroupField.hidden = site;
  resetInventoryStructurePlan();
}

async function loadInventoryTenants() {
  const tenants = await apiRequest("/api/inventory/tenants", {
    headers: operatorHeaders(),
  });
  elements.inventoryStructureTenant.replaceChildren(...tenants.map((tenant) => {
    const option = document.createElement("option");
    option.value = tenant.slug;
    option.textContent = `${tenant.name} (${tenant.slug})`;
    return option;
  }));
}

async function openInventoryStructure() {
  if (!requireOperatorToken()) return;
  try {
    await loadInventoryTenants();
    elements.inventoryStructureDialog.showModal();
    elements.inventoryStructureName.focus();
  } catch (error) {
    toast(error.safeMessage || "Tenant list is unavailable.", "error");
  }
}

async function runInventoryStructure(apply) {
  if (!requireOperatorToken()) return;
  const kind = elements.inventoryStructureKind.value;
  const payload = inventoryStructurePayload();
  if (!payload.name || (kind === "site" && !payload.tenant)) {
    toast("Enter the required name and tenant.", "warning");
    return;
  }
  elements.inventoryStructurePlan.disabled = true;
  elements.inventoryStructureApply.disabled = true;
  try {
    if (apply) payload.plan_hash = state.inventoryStructurePlan?.plan_hash;
    const result = await apiRequest(`/api/inventory/${kind}s/${apply ? "apply" : "plan"}`, {
      method: "POST", headers: operatorHeaders(), body: payload,
    });
    state.inventoryStructurePlan = result;
    const target = result.object?.slug || result.object?.name || payload.name;
    const managementVrf = kind === "tenant" ? result.management_vrf?.name : null;
    elements.inventoryStructureResult.textContent = managementVrf
      ? `${titleCase(result.operation)} ${kind}: ${target}; management VRF: ${managementVrf}`
      : `${titleCase(result.operation)} ${kind}: ${target}`;
    elements.inventoryStructureConfirm.checked = false;
    elements.inventoryStructureConfirm.disabled = apply;
    if (apply) {
      toast(`${titleCase(kind)} operation applied.`, "success");
      await loadInventoryTenants();
    }
  } catch (error) {
    resetInventoryStructurePlan();
    toast(error.safeMessage || `${titleCase(kind)} operation failed.`, "error");
  } finally {
    elements.inventoryStructurePlan.disabled = false;
  }
}

function inventoryFilename(model) {
  const slug = String(model || "device-type")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 100);
  return `${slug || "device-type"}.yaml`;
}

function updateInventoryDeviceTypeFilename() {
  elements.inventoryDeviceTypeFilename.value = inventoryFilename(
    elements.inventoryDeviceTypeModel.value,
  );
}

function setInventoryDeviceTypeError(message = "") {
  elements.inventoryDeviceTypeError.textContent = message;
  elements.inventoryDeviceTypeError.hidden = !message;
  elements.inventoryDeviceTypeYaml.setAttribute("aria-invalid", message ? "true" : "false");
}

function inventoryStatusTone(status) {
  if (["CREATE", "UPDATE", "UNCHANGED"].includes(status)) return "healthy";
  if (status === "INVALID") return "degraded";
  return "unhealthy";
}

function renderInventoryPlan(result) {
  state.inventoryPlan = result;
  const report = result.report || {};
  const summary = report.summary || {};
  const issues = result.device_type_issues || [];
  const platformIssues = result.platform_issues || [];
  const uploadable = issues.filter((issue) => issue.yaml_upload_allowed);
  const blocked = (summary.INVALID || 0) + (summary.CONFLICT || 0) + (summary.ERROR || 0);

  elements.inventoryPlanResult.hidden = false;
  elements.inventoryCreateCount.textContent = String(summary.CREATE || 0);
  elements.inventoryUpdateCount.textContent = String(summary.UPDATE || 0);
  elements.inventoryUnchangedCount.textContent = String(summary.UNCHANGED || 0);
  elements.inventoryInvalidCount.textContent = String(summary.INVALID || 0);
  elements.inventoryConflictCount.textContent = String(summary.CONFLICT || 0);
  elements.inventoryErrorCount.textContent = String(summary.ERROR || 0);
  setPill(
    elements.inventoryPlanStatus,
    result.apply_allowed ? "healthy" : "degraded",
    result.apply_allowed ? "Ready to apply" : "Action required",
  );
  elements.inventoryPlanMessage.textContent = result.apply_allowed
    ? `${summary.total_rows || 0} rows were checked. The exact plan can now be approved.`
    : `${blocked} rows require attention. Apply remains locked until the plan has no invalid, conflicting, or failed rows.`;

  elements.inventoryPlanRows.replaceChildren(...(report.rows || []).map((entry) => {
    const row = document.createElement("tr");
    for (const value of [
      entry.row,
      entry.hostname || "—",
      entry.model || "—",
      entry.platform || "—",
      entry.management_ip || "—",
      titleCase(entry.operation || "none"),
    ]) {
      const cell = document.createElement("td");
      cell.textContent = String(value);
      row.append(cell);
    }
    const status = document.createElement("td");
    const pill = document.createElement("span");
    pill.className = `status-pill status-pill-${inventoryStatusTone(entry.status)}`;
    pill.textContent = titleCase(entry.status);
    status.append(pill);
    row.append(status);
    const reason = document.createElement("td");
    reason.textContent = entry.reason ? titleCase(entry.reason) : "—";
    row.append(reason);
    return row;
  }));

  renderInventoryPlatforms(platformIssues);

  elements.inventoryDeviceTypeResolution.hidden = issues.length === 0;
  elements.inventoryDeviceTypeUpload.hidden = uploadable.length === 0;
  elements.inventoryDeviceTypeModel.replaceChildren(...issues.map((issue) => {
    const option = document.createElement("option");
    option.value = issue.model;
    option.textContent = `${issue.model} — ${titleCase(issue.reason)}`;
    option.disabled = !issue.yaml_upload_allowed;
    return option;
  }));
  if (uploadable.length) {
    elements.inventoryDeviceTypeModel.value = uploadable[0].model;
    updateInventoryDeviceTypeFilename();
    elements.inventoryDeviceTypeMessage.textContent = `${uploadable.length} Device Type definition${uploadable.length === 1 ? " is" : "s are"} missing. Upload one YAML at a time; Atlas validates it and automatically retries the plan.`;
  } else if (issues.length) {
    elements.inventoryDeviceTypeMessage.textContent = "The Device Type issue cannot be fixed by upload. Review the reported catalog or ambiguity error, then retry the plan.";
  }

  elements.inventoryApplyConfirm.checked = false;
  elements.inventoryApplyConfirm.disabled = !result.apply_allowed;
  elements.inventoryApply.disabled = true;
}

function setInventoryBusy(busy) {
  state.inventoryBusy = busy;
  elements.inventoryPlatformGroups.inert = busy;
  for (const button of [
    elements.inventoryPlanButton,
    elements.inventoryRetry,
    elements.inventoryPlatformAssign,
    elements.inventoryDeviceTypeUpload,
    elements.inventoryApply,
  ]) button.disabled = busy || (button === elements.inventoryApply && !elements.inventoryApplyConfirm.checked);
}

function inventoryElapsed(seconds) {
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

function renderInventoryActivity() {
  if (!state.inventoryActivityKind) {
    elements.inventoryActivity.hidden = true;
    return;
  }
  const seconds = Math.max(0, Math.floor((Date.now() - state.inventoryActivityStarted) / 1000));
  let title = "Working with NetBox";
  let detail = "Atlas is processing the inventory operation.";
  if (state.inventoryActivityKind === "plan") {
    title = seconds < 8 ? "Validating device table" : seconds < 25 ? "Resolving Device Types" : "Building dry-run plan";
    detail = seconds < 8
      ? "Checking rows, tenant, site and management addresses."
      : seconds < 25
        ? "Comparing hardware models with NetBox, the Atlas catalog and the pinned upstream library."
        : "Reading the current NetBox inventory and calculating changes. Large Device Types can take a few minutes.";
  } else if (state.inventoryActivityKind === "upload") {
    title = "Validating Device Type YAML";
    detail = "Atlas is checking and storing the definition before retrying the plan.";
  } else if (state.inventoryActivityKind === "apply") {
    title = "Applying approved inventory plan";
    detail = "Atlas is validating the plan again and writing the approved changes to NetBox.";
  }
  elements.inventoryActivityTitle.textContent = title;
  elements.inventoryActivityDetail.textContent = detail;
  elements.inventoryActivityTime.textContent = inventoryElapsed(seconds);
  elements.inventoryActivity.hidden = false;
}

function startInventoryActivity(kind) {
  if (state.inventoryActivityTimer) window.clearInterval(state.inventoryActivityTimer);
  state.inventoryActivityKind = kind;
  state.inventoryActivityStarted = Date.now();
  elements.inventoryPlanButton.classList.toggle("is-busy", kind === "plan");
  elements.inventoryPlanLabel.textContent = kind === "plan" ? "Creating plan…" : "Create dry-run plan";
  elements.inventoryImportDialog.setAttribute("aria-busy", "true");
  renderInventoryActivity();
  state.inventoryActivityTimer = window.setInterval(renderInventoryActivity, 1000);
}

function stopInventoryActivity() {
  if (state.inventoryActivityTimer) window.clearInterval(state.inventoryActivityTimer);
  state.inventoryActivityTimer = null;
  state.inventoryActivityKind = null;
  elements.inventoryPlanButton.classList.remove("is-busy");
  elements.inventoryPlanLabel.textContent = "Create dry-run plan";
  elements.inventoryImportDialog.removeAttribute("aria-busy");
  renderInventoryActivity();
}

async function planInventory() {
  if (!requireOperatorToken()) return;
  if (!elements.inventoryTable.value.trim()) {
    toast("Paste the device table first.", "warning");
    return;
  }
  setInventoryBusy(true);
  startInventoryActivity("plan");
  try {
    const result = await apiRequest("/api/inventory/import/plan", {
      method: "POST",
      headers: operatorHeaders(),
      body: inventoryPayload(),
    });
    renderInventoryPlan(result);
    toast(
      result.apply_allowed ? "Inventory dry-run is ready for review." : "Inventory plan contains issues that must be resolved.",
      result.apply_allowed ? "success" : "warning",
    );
  } catch (error) {
    resetInventoryPlan();
    toast(error.safeMessage || "Inventory planning failed.", "error");
  } finally {
    stopInventoryActivity();
    setInventoryBusy(false);
  }
}

async function uploadInventoryDeviceType() {
  if (!requireOperatorToken()) return;
  const filename = elements.inventoryDeviceTypeFilename.value.trim();
  const yamlContent = elements.inventoryDeviceTypeYaml.value;
  if (!filename || !yamlContent.trim()) {
    setInventoryDeviceTypeError("Enter the YAML filename and content.");
    toast("Enter the YAML filename and content.", "warning");
    return;
  }
  setInventoryDeviceTypeError();
  setInventoryBusy(true);
  startInventoryActivity("upload");
  try {
    const result = await apiRequest("/api/inventory/device-types/upload", {
      method: "POST",
      headers: operatorHeaders(),
      body: {
        filename,
        yaml_content: yamlContent,
        replace: elements.inventoryDeviceTypeReplace.checked,
      },
    });
    toast(`${result.model} YAML was validated and stored. Retrying the plan.`, "success");
    elements.inventoryDeviceTypeYaml.value = "";
    elements.inventoryDeviceTypeReplace.checked = false;
  } catch (error) {
    const message = error.safeMessage || "Device Type YAML upload failed.";
    setInventoryDeviceTypeError(message);
    elements.inventoryDeviceTypeYaml.focus();
    toast("Device Type YAML is invalid. Review the message below the editor.", "error");
    stopInventoryActivity();
    setInventoryBusy(false);
    return;
  }
  stopInventoryActivity();
  setInventoryBusy(false);
  await planInventory();
}

function renderInventoryPlatforms(issues) {
  elements.inventoryPlatformResolution.hidden = !issues.length;
  const container = elements.inventoryPlatformGroups;
  container.replaceChildren();
  const groups = new Map();
  for (const issue of issues) {
    const key = JSON.stringify([issue.manufacturer, issue.model.trim().toLowerCase()]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(issue);
  }
  const overrides = state.inventoryPlatformOverrides;
  function updateCount() {
    const selected = issues.filter(({ row }) => overrides[row]).length;
    elements.inventoryPlatformCount.textContent = selected + " of " + issues.length + " devices selected";
  }
  for (const rows of groups.values()) {
    const { manufacturer, model } = rows[0];
    const options = state.inventoryPlatformOptions.filter((option) =>
      !manufacturer || option.manufacturer?.toLowerCase() === manufacturer.toLowerCase());
    const group = document.createElement("div");
    group.className = "field-group";
    function addSelect(parent, label, onChange) {
      const field = document.createElement("label");
      field.className = "field-group";
      field.textContent = label;
      const select = document.createElement("select");
      select.append(new Option(options.length ? "Select a platform" : "No matching platform in NetBox", ""));
      for (const option of options) select.append(new Option(option.name + " (" + option.slug + ")", option.slug));
      select.disabled = !options.length;
      select.addEventListener("change", () => {
        onChange(select.value);
        updateCount();
      });
      field.append(select);
      parent.append(field);
      return select;
    }
    function assign(row, value) {
      if (value) overrides[row] = value;
      else delete overrides[row];
    }
    const children = [];
    const master = addSelect(group, model + " · " + (rows.length === 1 ? rows[0].hostname : rows.length + " devices"), (value) => {
      for (const issue of rows) assign(issue.row, value);
      for (const child of children) child.value = value;
      master.options[0].textContent = "Select a platform";
    });
    function syncMaster() {
      const values = new Set(rows.map(({ row }) => overrides[row] || ""));
      master.value = values.size === 1 ? overrides[rows[0].row] || "" : "";
      if (options.length) master.options[0].textContent = values.size > 1 ? "Mixed platforms" : "Select a platform";
    }
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = rows.length > 1 ? "Review devices and set exceptions" : rows[0].hostname;
    details.append(summary);
    for (const issue of rows) {
      const child = addSelect(details, "Row " + issue.row + " · " + issue.hostname + " · " + titleCase(issue.reason), (value) => {
        assign(issue.row, value);
        syncMaster();
      });
      child.value = overrides[issue.row] || "";
      children.push(child);
    }
    syncMaster();
    if (rows.length > 1) group.append(details);
    container.append(group);
  }
  updateCount();
}

async function applyInventory() {
  if (!requireOperatorToken()) return;
  if (!state.inventoryPlan?.apply_allowed || !elements.inventoryApplyConfirm.checked) {
    toast("Review and confirm a valid dry-run plan first.", "warning");
    return;
  }
  setInventoryBusy(true);
  startInventoryActivity("apply");
  try {
    const result = await apiRequest("/api/inventory/import/apply", {
      method: "POST",
      headers: operatorHeaders(),
      body: { ...inventoryPayload(), plan_hash: state.inventoryPlan.plan_hash },
    });
    renderInventoryPlan(result);
    setPill(elements.inventoryPlanStatus, "healthy", "Applied");
    elements.inventoryPlanMessage.textContent = `${result.report?.summary?.total_rows || 0} rows were processed. The result below reflects the completed NetBox operation.`;
    state.inventoryPlan = null;
    elements.inventoryApplyConfirm.checked = false;
    elements.inventoryApplyConfirm.disabled = true;
    elements.inventoryApply.disabled = true;
    toast("Approved inventory plan was applied to NetBox.", "success");
    await loadDashboard();
  } catch (error) {
    if (error.code === "inventory_plan_stale" || error.code === "inventory_plan_blocked") {
      resetInventoryPlan();
    }
    toast(error.safeMessage || "Inventory apply failed.", "error");
  } finally {
    stopInventoryActivity();
    setInventoryBusy(false);
  }
}

function monitoringMessage(message) {
  const row = document.createElement("tr");
  const cell = document.createElement("td");
  cell.colSpan = 5;
  cell.className = "table-message";
  cell.textContent = message;
  row.append(cell);
  elements.monitoringTableBody.replaceChildren(row);
}

function monitoringPresentation(job) {
  if (!job) return null;
  if (job.status === "INSPECTING") {
    return { label: "Inspecting", detail: "Reading device and Zabbix state.", tone: "neutral" };
  }
  if (job.status === "PLANNING") {
    return { label: "Planning", detail: "Calculating safe changes.", tone: "neutral" };
  }
  if (job.status === "PENDING") {
    return { label: "Queued", detail: "Atlas accepted the job.", tone: "neutral" };
  }
  if (job.status === "VALIDATING") {
    return { label: "Validating", detail: "Checking the approved plan and current state.", tone: "neutral" };
  }
  if (job.status === "CONFIGURING_DEVICE") {
    return { label: "Configuring device", detail: "Applying and reading back the SNMP policy.", tone: "neutral" };
  }
  if (job.status === "CONFIGURING_ZABBIX") {
    return { label: "Configuring Zabbix", detail: "Creating or updating the monitored host.", tone: "neutral" };
  }
  if (job.status === "VERIFYING") {
    return { label: "Verifying", detail: "Waiting for a fresh SNMP sysObjectID sample.", tone: "degraded" };
  }
  if (job.status === "COMPLETED" && job.verification === "VERIFIED") {
    return { label: "Verified", detail: "Zabbix collected a fresh SNMP sample.", tone: "healthy" };
  }
  if (job.status === "COMPLETED" && job.verification === "PENDING") {
    return { label: "Waiting for SNMP data", detail: "Zabbix is configured; the first successful sample is still pending.", tone: "degraded" };
  }
  if (job.status === "PARTIAL") {
    return { label: "Partially applied", detail: titleCase(job.error_code || "operation stopped"), tone: "unhealthy" };
  }
  if (job.status === "FAILED") {
    return { label: "Failed", detail: titleCase(job.error_code || "operation failed"), tone: "unhealthy" };
  }
  return { label: titleCase(job.status), detail: titleCase(job.current_step || "processing"), tone: "neutral" };
}

function renderMonitoringActivity() {
  const busy = [...state.monitoringBusy.entries()].map(([deviceId, status]) => ({ deviceId, status }));
  const polling = [...state.monitoringPolling].map((deviceId) => ({
    deviceId,
    status: state.monitoringJobs.get(deviceId),
  }));
  const active = busy.length ? busy : polling;
  if (!active.length) {
    elements.monitoringActivity.hidden = true;
    return;
  }
  const current = active[0];
  const device = state.monitoringDevices.find((candidate) => candidate.id === current.deviceId);
  const presentation = monitoringPresentation(current.status);
  elements.monitoringActivityTitle.textContent = active.length === 1
    ? `${device?.name || `Device ${current.deviceId}`}: ${presentation.label}`
    : `${active.length} monitoring operations in progress`;
  elements.monitoringActivityDetail.textContent = active.length === 1
    ? presentation.detail
    : "Atlas is processing the selected devices and will report each result.";
  elements.monitoringActivity.hidden = false;
}

function setMonitoringBusy(deviceId, status = null) {
  if (status) state.monitoringBusy.set(deviceId, { status });
  else state.monitoringBusy.delete(deviceId);
  renderMonitoringDevices();
  renderMonitoringActivity();
}

function renderMonitoringDevices() {
  elements.monitoringTotal.textContent = `${state.monitoringDevices.length} devices`;
  elements.monitoringBulk.disabled = state.monitoringBulkActive
    || !state.monitoringDevices.some((device) => !device.error_code);
  if (!state.monitoringDevices.length) {
    monitoringMessage("No monitoring-enabled devices were returned by NetBox.");
    return;
  }
  const rows = state.monitoringDevices.map((device) => {
    const row = document.createElement("tr");
    for (const value of [device.name || `Device ${device.id}`, device.address || "—", device.platform || "—"]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    const status = document.createElement("td");
    const currentJob = state.monitoringBusy.get(device.id) || state.monitoringJobs.get(device.id);
    const presentation = monitoringPresentation(currentJob);
    if (device.error_code) {
      status.textContent = titleCase(device.error_code);
    } else if (presentation) {
      const wrapper = document.createElement("div");
      wrapper.className = "monitoring-status";
      const pill = document.createElement("span");
      pill.className = `status-pill status-pill-${presentation.tone}`;
      pill.textContent = presentation.label;
      const detail = document.createElement("p");
      detail.className = "monitoring-status-detail";
      detail.textContent = presentation.detail;
      wrapper.append(pill, detail);
      status.append(wrapper);
    } else {
      status.textContent = titleCase(device.provisioning_status);
    }
    row.append(status);
    const action = document.createElement("td");
    action.className = "action-cell monitoring-actions";
    const inspectButton = document.createElement("button");
    inspectButton.type = "button";
    inspectButton.className = "button button-compact";
    inspectButton.textContent = "Inspect";
    const operationActive = state.monitoringBusy.has(device.id) || state.monitoringPolling.has(device.id);
    inspectButton.disabled = Boolean(device.error_code) || operationActive;
    inspectButton.addEventListener("click", () => inspectMonitoringDevice(device));
    const applyButton = document.createElement("button");
    applyButton.type = "button";
    applyButton.className = "button button-compact button-primary";
    applyButton.textContent = "Plan & reconcile";
    applyButton.disabled = Boolean(device.error_code) || operationActive;
    applyButton.addEventListener("click", () => planMonitoringDevice(device));
    action.append(inspectButton, applyButton);
    const savedJob = state.monitoringJobs.get(device.id);
    if (
      savedJob?.status === "COMPLETED"
      && savedJob.verification === "PENDING"
      && !state.monitoringPolling.has(device.id)
    ) {
      const verifyButton = document.createElement("button");
      verifyButton.type = "button";
      verifyButton.className = "button button-compact";
      verifyButton.textContent = "Check verification";
      verifyButton.addEventListener("click", () => {
        state.monitoringPolling.add(device.id);
        renderMonitoringDevices();
        renderMonitoringActivity();
        toast(`${device.name}: checking for a fresh SNMP sample.`, "info");
        pollMonitoringJob(
          device,
          savedJob.job_id,
          Date.now() + MONITORING_VERIFICATION_TIMEOUT_MS,
        );
      });
      action.append(verifyButton);
    }
    row.append(action);
    return row;
  });
  elements.monitoringTableBody.replaceChildren(...rows);
}

async function monitoringRequest(path, options = {}) {
  return apiRequest(path, { ...options, headers: monitoringHeaders() });
}

function showMonitoringPlan(value) {
  elements.monitoringPlan.hidden = false;
  elements.monitoringPlan.textContent = JSON.stringify(value, null, 2);
}

function clearMonitoringBulkPreview() {
  state.monitoringBulkPlans = [];
  elements.monitoringBulkPreview.hidden = true;
  elements.monitoringBulkPreviewBody.replaceChildren();
  elements.monitoringBulkApply.disabled = true;
}

function appendMonitoringPlanDetail(container, label, value) {
  if (!value) return;
  const row = document.createElement("p");
  const term = document.createElement("strong");
  term.textContent = `${label}: `;
  row.append(term, document.createTextNode(String(value)));
  container.append(row);
}

function renderMonitoringBulkPreview(entries, mode) {
  state.monitoringBulkPlans = entries;
  const ready = entries.filter((entry) => entry.plan);
  const blocked = entries.filter((entry) => entry.error);
  const changes = ready.reduce(
    (count, entry) => count + (entry.plan.planned_changes?.length || 0),
    0,
  );
  elements.monitoringBulkPreviewMode.textContent = titleCase(mode);
  elements.monitoringBulkPreviewSummary.textContent = blocked.length
    ? `${ready.length} of ${entries.length} plans are ready. Resolve ${blocked.length} planning ${blocked.length === 1 ? "error" : "errors"} before applying the batch.`
    : `${ready.length} plans are ready with ${changes} proposed ${changes === 1 ? "change" : "changes"}. No writes have been made.`;

  const rows = entries.map((entry) => {
    const row = document.createElement("tr");
    const deviceCell = document.createElement("td");
    const deviceName = document.createElement("strong");
    deviceName.textContent = entry.device.name || `Device ${entry.device.id}`;
    const deviceMeta = document.createElement("p");
    deviceMeta.className = "monitoring-plan-detail";
    deviceMeta.textContent = `${entry.device.address || "No address"} · ${entry.device.platform || "Unknown platform"}`;
    deviceCell.append(deviceName, deviceMeta);

    const targetCell = document.createElement("td");
    targetCell.className = "monitoring-plan-target";
    const resolved = entry.plan?.resolved || {};
    appendMonitoringPlanDetail(
      targetCell,
      "Endpoint",
      resolved.api_endpoint || resolved.ssh_endpoint || entry.device.address,
    );
    appendMonitoringPlanDetail(targetCell, "SNMP source", resolved.monitoring_source_ip);
    appendMonitoringPlanDetail(targetCell, "Zabbix template", resolved.zabbix_template);
    appendMonitoringPlanDetail(targetCell, "Credentials", resolved.credential_profile);
    appendMonitoringPlanDetail(targetCell, "Proxy", resolved.proxy_name);
    if (entry.error) {
      appendMonitoringPlanDetail(targetCell, "Error", entry.error.safeMessage);
    }

    const changesCell = document.createElement("td");
    const plannedChanges = entry.plan?.planned_changes || [];
    if (plannedChanges.length) {
      const list = document.createElement("ul");
      list.className = "monitoring-plan-changes";
      for (const change of plannedChanges) {
        const item = document.createElement("li");
        item.textContent = change;
        list.append(item);
      }
      changesCell.append(list);
    } else {
      const empty = document.createElement("span");
      empty.className = "monitoring-plan-no-change";
      empty.textContent = entry.error ? "Plan unavailable" : "No changes required";
      changesCell.append(empty);
    }

    const statusCell = document.createElement("td");
    const status = document.createElement("span");
    status.className = `status-pill status-pill-${entry.error ? "unhealthy" : "healthy"}`;
    status.textContent = entry.error ? titleCase(entry.error.code) : "Ready";
    statusCell.append(status);
    row.append(deviceCell, targetCell, changesCell, statusCell);
    return row;
  });

  elements.monitoringBulkPreviewBody.replaceChildren(...rows);
  elements.monitoringBulkApply.textContent = `Apply all ${ready.length} ${ready.length === 1 ? "plan" : "plans"}`;
  elements.monitoringBulkApply.disabled = !ready.length || Boolean(blocked.length);
  elements.monitoringBulkPreview.hidden = false;
  elements.monitoringBulkPreview.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

async function loadMonitoringDevices() {
  state.monitoringToken = state.authenticated ? "" : elements.monitoringToken.value.trim();
  if (!state.authenticated && !state.monitoringToken) {
    toast("Enter the monitoring operator token.", "warning");
    return;
  }
  elements.monitoringLoad.disabled = true;
  clearMonitoringBulkPreview();
  try {
    state.monitoringDevices = await monitoringRequest("/api/monitoring/devices");
    renderMonitoringDevices();
  } catch (error) {
    monitoringMessage(error.safeMessage || "Monitoring devices are unavailable.");
    toast(error.safeMessage || "Monitoring authorization failed.", "error");
  } finally {
    elements.monitoringLoad.disabled = false;
  }
}

async function inspectMonitoringDevice(device) {
  clearMonitoringBulkPreview();
  setMonitoringBusy(device.id, "INSPECTING");
  toast(`${device.name}: inspection started.`, "info");
  try {
    const result = await monitoringRequest(`/api/monitoring/devices/${device.id}/inspect`, {
      method: "POST",
      body: { mode: elements.monitoringMode.value },
    });
    showMonitoringPlan(result);
    toast(`${device.name}: inspection completed.`, "success");
  } catch (error) {
    toast(error.safeMessage || "Inspection failed.", "error");
  } finally {
    setMonitoringBusy(device.id);
  }
}

async function planMonitoringDevice(device) {
  clearMonitoringBulkPreview();
  setMonitoringBusy(device.id, "PLANNING");
  try {
    const mode = elements.monitoringMode.value;
    const plan = await monitoringRequest(`/api/monitoring/devices/${device.id}/plan`, {
      method: "POST", body: { mode },
    });
    showMonitoringPlan(plan);
    const changes = plan.planned_changes?.length ? plan.planned_changes.join("\n• ") : "No changes required";
    if (!window.confirm(`Apply this current plan for ${device.name}?\n\n• ${changes}`)) {
      setMonitoringBusy(device.id);
      return;
    }
    const result = await monitoringRequest(`/api/monitoring/devices/${device.id}/reconcile`, {
      method: "POST", body: { mode, plan_id: plan.plan_id, confirmed: true },
    });
    state.monitoringBusy.delete(device.id);
    state.monitoringJobs.set(device.id, result);
    state.monitoringPolling.add(device.id);
    renderMonitoringDevices();
    renderMonitoringActivity();
    toast(`${device.name}: reconciliation started.`, "info");
    pollMonitoringJob(device, result.job_id, Date.now() + MONITORING_VERIFICATION_TIMEOUT_MS);
  } catch (error) {
    toast(error.safeMessage || "Monitoring plan failed.", "error");
    setMonitoringBusy(device.id);
  }
}

async function pollMonitoringJob(device, jobId, verificationDeadline) {
  try {
    const job = await monitoringRequest(`/api/monitoring/jobs/${jobId}`);
    state.monitoringJobs.set(device.id, job);
    renderMonitoringDevices();
    renderMonitoringActivity();
    showMonitoringPlan(job);
    const waitingForVerification = job.status === "COMPLETED" && job.verification === "PENDING";
    if (!MONITORING_TERMINAL.has(job.status) || (waitingForVerification && Date.now() < verificationDeadline)) {
      window.setTimeout(() => pollMonitoringJob(device, jobId, verificationDeadline), waitingForVerification ? 3000 : 1500);
    } else {
      state.monitoringPolling.delete(device.id);
      renderMonitoringDevices();
      renderMonitoringActivity();
      if (job.status === "COMPLETED" && job.verification === "VERIFIED") {
        toast(`${device.name}: monitoring verified by a fresh SNMP sample.`, "success");
      } else if (waitingForVerification) {
        toast(`${device.name}: Zabbix is configured, but the first SNMP sample is still pending.`, "warning");
      } else {
        toast(`${device.name}: ${titleCase(job.status)} (${titleCase(job.error_code)}).`, "error");
      }
    }
  } catch (error) {
    state.monitoringPolling.delete(device.id);
    renderMonitoringDevices();
    renderMonitoringActivity();
    toast(error.safeMessage || "Could not read monitoring job.", "error");
  }
}

async function planAllMonitoringDevices() {
  const devices = state.monitoringDevices.filter((device) => !device.error_code);
  if (!devices.length) return;
  state.monitoringBulkActive = true;
  renderMonitoringDevices();
  clearMonitoringBulkPreview();
  elements.monitoringPlan.hidden = true;
  toast(`Preparing monitoring plans for ${devices.length} devices.`, "info");
  try {
    const mode = elements.monitoringMode.value;
    const entries = [];
    for (const device of devices) {
      setMonitoringBusy(device.id, "PLANNING");
      try {
        const plan = await monitoringRequest(`/api/monitoring/devices/${device.id}/plan`, {
          method: "POST",
          body: { mode },
        });
        entries.push({ device, plan, mode });
      } catch (error) {
        entries.push({ device, error, mode });
      } finally {
        setMonitoringBusy(device.id);
      }
    }
    renderMonitoringBulkPreview(entries, mode);
    const blocked = entries.filter((entry) => entry.error).length;
    toast(
      blocked
        ? `Bulk preview is ready with ${blocked} blocked ${blocked === 1 ? "device" : "devices"}.`
        : `Review ${entries.length} monitoring plans before applying them.`,
      blocked ? "warning" : "success",
    );
  } catch (error) {
    toast(error.safeMessage || "Bulk monitoring plan failed.", "error");
  } finally {
    state.monitoringBulkActive = false;
    renderMonitoringDevices();
  }
}

async function applyAllMonitoringPlans() {
  const entries = state.monitoringBulkPlans;
  const ready = entries.filter((entry) => entry.plan);
  if (!ready.length || entries.some((entry) => entry.error)) return;
  state.monitoringBulkActive = true;
  renderMonitoringDevices();
  elements.monitoringBulkApply.disabled = true;
  try {
    const result = await monitoringRequest("/api/monitoring/provision/bulk", {
      method: "POST",
      body: {
        plans: ready.map(({ mode, plan }) => ({
          mode,
          plan_id: plan.plan_id,
          confirmed: true,
        })),
      },
    });
    for (const item of result.jobs) {
      const device = state.monitoringDevices.find(
        (candidate) => candidate.id === item.device_id,
      );
      state.monitoringJobs.set(item.device_id, item);
      state.monitoringPolling.add(item.device_id);
      pollMonitoringJob(
        device,
        item.job_id,
        Date.now() + MONITORING_VERIFICATION_TIMEOUT_MS,
      );
    }
    clearMonitoringBulkPreview();
    renderMonitoringDevices();
    renderMonitoringActivity();
    toast(`${result.jobs.length} monitoring jobs started.`, "info");
  } catch (error) {
    elements.monitoringBulkApply.disabled = false;
    toast(error.safeMessage || "Bulk monitoring apply failed.", "error");
  } finally {
    state.monitoringBulkActive = false;
    renderMonitoringDevices();
  }
}

function titleCase(value) {
  const labels = {
    ambiguous_service_port: "Ambiguous service port",
    api_token_missing_or_invalid: "API token missing or invalid",
    invalid_service_port: "Invalid service port",
  };
  if (labels[value]) return labels[value];
  return String(value || "unknown")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function statusClass(status) {
  return ["healthy", "degraded", "unhealthy"].includes(status)
    ? status
    : "unknown";
}

function setConnection(status, text) {
  const dot = document.createElement("span");
  dot.className = `status-dot status-${statusClass(status)}`;
  dot.setAttribute("aria-hidden", "true");
  elements.connection.replaceChildren(dot, document.createTextNode(text));
}

function setPageMessage(message = "") {
  elements.pageMessage.textContent = message;
  elements.pageMessage.hidden = !message;
}

function setPill(element, status, text = titleCase(status)) {
  element.className = `status-pill status-pill-${statusClass(status)}`;
  element.textContent = text;
}

function renderPlatformStatus(payload) {
  for (const name of ["atlas", "openbao", "netbox", "oxidized", "zabbix"]) {
    const card = document.querySelector(`[data-component="${name}"]`);
    const disabled = payload.components?.[name]?.status === "disabled";
    card.hidden = disabled;
    document.querySelectorAll(`[data-requires-component="${name}"]`).forEach(
      (section) => { section.hidden = disabled; },
    );
    if (disabled) continue;
    const target = card.querySelector(".component-status");
    const componentStatus = payload.components?.[name]?.status || "unknown";
    const componentUrl = payload.components?.[name]?.url;
    const dot = document.createElement("span");
    dot.className = `status-dot status-${statusClass(componentStatus)}`;
    dot.setAttribute("aria-hidden", "true");
    target.replaceChildren(dot, document.createTextNode(titleCase(componentStatus)));
    const link = card.querySelector(".component-link");
    if (link) {
      if (componentUrl) {
        link.href = componentUrl;
        link.hidden = false;
        link.setAttribute("aria-label", `Open ${card.querySelector("h3").textContent} in a new tab`);
      } else {
        link.removeAttribute("href");
        link.hidden = true;
      }
    }
  }
  setConnection(payload.status, titleCase(payload.status));
}

function renderPlatformUnavailable() {
  for (const name of ["atlas", "openbao", "netbox", "oxidized", "zabbix"]) {
    const target = document.querySelector(
      `[data-component="${name}"] .component-status`,
    );
    const dot = document.createElement("span");
    dot.className = "status-dot status-unknown";
    dot.setAttribute("aria-hidden", "true");
    target.replaceChildren(dot, document.createTextNode("Unavailable"));
  }
  setConnection("unhealthy", "API unavailable");
}

function renderOxidizedStatus(payload) {
  setPill(elements.inventoryHealth, payload.status);
  elements.netboxCount.textContent = String(payload.netbox_enabled_devices);
  elements.runtimeCount.textContent = String(payload.runtime_inventory_devices);
  elements.issueCount.textContent = String(payload.inventory_issues);
}

function renderOxidizedStatusUnavailable() {
  setPill(elements.inventoryHealth, "unhealthy", "Unavailable");
  elements.netboxCount.textContent = "—";
  elements.runtimeCount.textContent = "—";
  elements.issueCount.textContent = "—";
}

function visibleDevices() {
  const query = elements.deviceFilter.value.trim().toLocaleLowerCase();
  const field = elements.deviceSort.value;
  return state.devices
    .filter((device) => {
      if (!query) return true;
      return [device.name, device.ip, device.model].some((value) =>
        value.toLocaleLowerCase().includes(query),
      );
    })
    .sort((left, right) =>
      left[field].localeCompare(right[field], undefined, {
        numeric: true,
        sensitivity: "base",
      }),
    );
}

function tableMessage(message) {
  const row = document.createElement("tr");
  const cell = document.createElement("td");
  cell.colSpan = 4;
  cell.className = "table-message";
  cell.textContent = message;
  row.append(cell);
  elements.deviceTableBody.replaceChildren(row);
}

function renderDevices() {
  const devices = visibleDevices();
  const filterActive = Boolean(elements.deviceFilter.value.trim());
  elements.deviceTotal.textContent = filterActive
    ? `${devices.length} of ${state.devices.length} devices`
    : `${state.devices.length} ${state.devices.length === 1 ? "device" : "devices"}`;

  if (!devices.length) {
    tableMessage(filterActive ? "No devices match the filter." : "No runtime devices are available.");
    return;
  }

  const rows = devices.map((device) => {
    const row = document.createElement("tr");

    const name = document.createElement("td");
    name.className = "device-name";
    name.textContent = device.name;

    const address = document.createElement("td");
    address.textContent = device.ip;

    const modelCell = document.createElement("td");
    const model = document.createElement("span");
    model.className = "device-model";
    model.textContent = device.model;
    modelCell.append(model);

    const action = document.createElement("td");
    action.className = "action-cell";
    const button = document.createElement("button");
    const busy = state.backupsInProgress.has(device.name);
    button.type = "button";
    button.className = "button button-compact";
    button.dataset.device = device.name;
    button.disabled = busy;
    button.textContent = busy ? "Queueing…" : "Queue backup";
    button.setAttribute("aria-label", `Queue backup for ${device.name}`);
    button.addEventListener("click", () => queueBackup(device.name));
    action.append(button);

    row.append(name, address, modelCell, action);
    return row;
  });
  elements.deviceTableBody.replaceChildren(...rows);
}

function renderDevicesUnavailable() {
  state.devices = [];
  elements.deviceTotal.textContent = "Unavailable";
  tableMessage("The runtime device list is unavailable.");
}

function formatSlovakUnit(value, one, few, many) {
  const label = value === 1 ? one : value >= 2 && value <= 4 ? few : many;
  return `${value} ${label}`;
}

function formatUptimeSeconds(totalSeconds) {
  if (!Number.isInteger(totalSeconds) || totalSeconds < 0) {
    return String(totalSeconds);
  }
  let remaining = totalSeconds;
  const years = Math.floor(remaining / 31536000);
  remaining %= 31536000;
  const days = Math.floor(remaining / 86400);
  remaining %= 86400;
  const hours = Math.floor(remaining / 3600);
  remaining %= 3600;
  const minutes = Math.floor(remaining / 60);
  const seconds = remaining % 60;
  const parts = [
    [years, "rok", "roky", "rokov"],
    [days, "deň", "dni", "dní"],
    [hours, "hodina", "hodiny", "hodín"],
    [minutes, "minúta", "minúty", "minút"],
    [seconds, "sekunda", "sekundy", "sekúnd"],
  ].filter(([value]) => value > 0)
    .map(([value, one, few, many]) => formatSlovakUnit(value, one, few, many));
  return parts.join(" ") || "0 sekúnd";
}

function runScope(run) {
  return run.tenant_id ? `${run.tenant_name || "Tenant"} (#${run.tenant_id})` : "All tenants";
}

function afiSection(afi, id) {
  const section = document.createElement("details");
  section.className = "afi-section";
  const heading = document.createElement("summary");
  heading.textContent = "Aricoma Firmware Intelligence (AFI)";
  const row = afi.devices?.[id] || {};
  if (row.deployment === "Tenant") heading.textContent += " · BIG-IP Tenant · Read only";
  const selected = [row.followup, row.lookup].find(entry =>
    entry?.data && (!entry.status || entry.status === "OK"));
  const data = selected?.data;
  const ev = data?.evaluation;
  const status = ev?.status || (selected && "LOOKUP OK") || row.reason || row.followup?.status ||
    row.lookup?.status || afi.reason || afi.status;
  if (status) {
    const badge = document.createElement("span");
    const tone = {RECOMMENDED: "healthy", UP_TO_DATE: "healthy", UPDATE_AVAILABLE: "degraded"};
    badge.className = "status-pill status-pill-" + (tone[status] || "neutral");
    badge.textContent = status.replaceAll("_", " ");
    heading.append(" ", badge);
  }
  section.append(heading);

  function grid(values) {
    const fields = document.createElement("dl");
    fields.className = "result-summary report-device-overview";
    for (const [label, value] of Object.entries(values)) {
      const field = document.createElement("div");
      const title = document.createElement("dt");
      const detail = document.createElement("dd");
      title.textContent = label;
      detail.textContent = value || "—";
      if (label.endsWith("Inventory warning") || label === "Identity warning") field.className = "afi-warning";
      field.append(title, detail);
      fields.append(field);
    }
    return fields;
  }

  const identity = {"Hardware model": row.model, "Operating system": row.platform, "Installed version": row.installed};
  const source = {"NX-OS": "cisco-software", "IOS-XE": "cisco-software",
    "BIG-IP": "f5-bigip", "F5OS-A": "f5os-a"}[row.platform];
  const observations = (data?.observations || []).filter(item => source && item.source === source);
  const compatibility = ev?.compatibility ?? data?.installed_compatibility;
  const latest = ev ? ev.latest_known : data?.release_inventory?.latest_known;
  const rec = data?.recommendations || {};
  if (compatibility || latest || ev?.latest_in_train || ev?.vendor_suggested?.length ||
      ev?.recommended || rec.vendor?.version || rec.aricoma?.version) {
    const prefix = {"NX-OS": /^NX-?OS-(?=\d)/i, "IOS-XE": /^IOS-?XE-(?=\d)/i}[row.platform];
    const normalize = version => prefix && version ? version.replace(prefix, "") : version;
    function recommended(kind, suggestions = []) {
      const record = rec[kind];
      const historical = record?.historical_only ? normalize(record.version) : null;
      const versions = [...suggestions, record?.version,
        ev?.recommendation_source === kind ? ev.recommended : null].map(normalize);
      return [...new Set(versions.filter(version => version && version !== historical))].join(", ");
    }
    const times = observations.map(item => Date.parse(item.finished_at)).filter(Number.isFinite);
    const iso = times.length ? new Date(Math.max(...times)).toISOString() : "";
    section.append(grid({
      ...identity,
      "Latest in current train": ev?.latest_in_train,
      "Latest known": latest,
      "Vendor recommended": recommended("vendor", ev?.vendor_suggested || []),
      "Aricoma recommended": recommended("aricoma"),
      "Compatibility": compatibility === "UNKNOWN" ? "Unverified" :
        compatibility === "CONFIRMED" ? "Confirmed" : compatibility,
      "Last synchronized": iso && iso.slice(8, 10) + "." + iso.slice(5, 7) + "." + iso.slice(0, 4)
        + " " + iso.slice(11, 16) + " UTC",
    }));
  } else {
    const known = Object.entries(identity).filter(([, value]) => value);
    if (known.length) section.append(grid(Object.fromEntries(known)));
  }

  const notes = [];
  if (row.followup && selected && selected !== row.followup) notes.push("Recheck unsuccessful. Showing earlier results.");
  if (ev?.reason === "stale_inventory" || observations.some(item => item.stale)) notes.push("Catalog data is stale.");
  if (row.deployment === "Tenant" || row.display?.["Identity warning"] ||
      /IDENTITY|PAIRING_UNVERIFIED/.test(row.reason)) notes.push("Chassis identity unverified.");
  const coverage = data?.release_inventory?.coverage;
  if (["BIG-IP", "F5OS-A"].includes(row.platform) && ["partial", "documented_subset"].includes(coverage)) {
    notes.push("Partial hardware coverage.");
  }
  if ((data && row.platform === "BIG-IP") || coverage === "unverified_pairing" || ev?.reason === "unverified_pairing") {
    notes.push("Published releases do not confirm host and tenant compatibility.");
  }
  if (status === "UPDATE_AVAILABLE") notes.push("Verify the upgrade path before updating.");
  if (notes.length) {
    const note = document.createElement("p");
    note.className = "afi-notice";
    note.textContent = notes.join(" ");
    section.append(note);
  }

  const technical = document.createElement("details");
  const title = document.createElement("summary");
  title.textContent = "Technical details";
  const stateLabel = ev ? "AFI processing" : "Status";
  technical.append(title, grid({[stateLabel]: afi.reason || afi.status, ...row.display}));
  section.append(technical);
  return section;
}

function renderProphylaxisRun(run = state.prophylaxisRun) {
  const status = run?.status || "IDLE";
  const visualStatus = status === "COMPLETED"
    ? "healthy"
    : status === "PARTIAL"
      ? "degraded"
      : status === "FAILED"
        ? "unhealthy"
        : "unknown";
  setPill(elements.prophylaxisStatus, visualStatus, status);
  elements.prophylaxisSuccess.textContent = String(run?.summary?.success ?? 0);
  elements.prophylaxisWarning.textContent = String(run?.summary?.warning ?? 0);
  elements.prophylaxisUnknown.textContent = String(run?.summary?.unknown ?? 0);
  elements.prophylaxisFailure.textContent = String(run?.summary?.failure ?? 0);
  elements.prophylaxisSkipped.textContent = String(run?.summary?.skipped ?? 0);
  const rawArtifacts = run?.raw_reports?.map((report) => report.artifact) || [];
  elements.prophylaxisReport.textContent = run
    ? `${runScope(run)} · Run ${run.run_id} · Report: ${run.report_path}${rawArtifacts.length ? ` · Raw: ${rawArtifacts.join(", ")}` : ""}`
    : "No run has been launched.";
  if (run?.afi) elements.prophylaxisReport.textContent += ` · AFI ${run.afi.reason || run.afi.status}`;
  setProphylaxisBusy(["PENDING", "RUNNING"].includes(status));
  renderProphylaxisCharts(run);
  const results = run?.results || [];
  if (!results.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 4;
    cell.className = "table-message";
    cell.textContent = run?.error === "tenant_no_eligible_devices"
      ? "No eligible devices remain for this tenant. Refresh tenants and select again."
      : ["PENDING", "RUNNING"].includes(status) ? "Checks are running…" : "No results yet.";
    row.append(cell);
    elements.prophylaxisResults.replaceChildren(row);
    return;
  }
  const afiShown = new Set();
  const rows = results.map((result) => {
    const row = document.createElement("tr");
    const payload = result.values || result.facts || {};
    const details = [];
    for (const [key, value] of Object.entries(payload)) {
      if (value === null || value === undefined || key === "outcome" || key === "sensors") continue;
      if (key === "uptime_seconds") {
        details.push(`Uptime: ${formatUptimeSeconds(value)}`);
        continue;
      }
      if (key === "records" && Array.isArray(value)) {
        for (const record of value) {
          if (!record || typeof record !== "object") continue;
          const identity = record.hostname || record.name
            || record.serial_number || record.record_type || "Record";
          const fields = Object.entries(record)
            .filter(([field, item]) => field !== "record_type"
              && item !== null && item !== undefined && item !== identity)
            .map(([field, item]) => `${titleCase(field)}=${item}`);
          details.push(`${identity}: ${fields.join(", ")}`);
        }
        continue;
      }
      if (Array.isArray(value)) {
        if (value.length) details.push(`${titleCase(key)}: ${value.join(", ")}`);
        continue;
      }
      if (typeof value === "object") {
        const fields = Object.entries(value)
          .filter(([, item]) => item !== null && item !== undefined)
          .map(([field, item]) => `${titleCase(field)}=${item}`);
        if (fields.length) details.push(`${titleCase(key)}: ${fields.join(", ")}`);
        continue;
      }
      details.push(`${titleCase(key)}: ${value}`);
    }
    if (Array.isArray(payload.sensors)) {
      details.push(payload.sensors.map((sensor) =>
        `Fan ${sensor.index}: ${sensor.status_text} (${sensor.outcome})`).join(", "));
    }
    for (const value of [
      result.device_name,
      titleCase(result.check),
      result.evaluation,
      result.error ? titleCase(result.error) : details.join(" · ") || "Collected",
    ]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.append(cell);
    }
    if (run.afi?.devices?.[result.device_id] && !afiShown.has(result.device_id)) {
      row.lastElementChild.append(afiSection(run.afi, result.device_id));
      afiShown.add(result.device_id);
    }
    return row;
  });
  elements.prophylaxisResults.replaceChildren(...rows);
}

async function renderProphylaxisCharts(run) {
  elements.prophylaxisCharts.replaceChildren();
  const charts = (run?.charts || []).filter((chart) =>
    chart.status === "generated" && chart.artifact);
  for (const chart of charts) {
    const figure = document.createElement("figure");
    figure.className = "prophylaxis-chart";
    const caption = document.createElement("figcaption");
    caption.textContent = [
      chart.device_name,
      titleCase(chart.check),
      chart.window,
    ].join(" · ");
    try {
      const response = await fetch(
        `/api/prophylaxis/runs/${run.run_id}/charts/${encodeURIComponent(chart.artifact)}`,
        { headers: prophylaxisHeaders() },
      );
      if (!response.ok) throw new Error("chart_unavailable");
      const image = document.createElement("img");
      image.alt = caption.textContent;
      image.src = URL.createObjectURL(await response.blob());
      image.addEventListener(
        "load",
        () => URL.revokeObjectURL(image.src),
        { once: true },
      );
      figure.append(image, caption);
    } catch (_) {
      caption.textContent += " · unavailable";
      figure.append(caption);
    }
    elements.prophylaxisCharts.append(figure);
  }
}

function addResultEvent(symbol, kind, device, detail = "") {
  const item = document.createElement("li");
  const marker = document.createElement("span");
  marker.className = "event-kind";
  marker.textContent = symbol;
  marker.setAttribute("aria-label", kind);
  const text = document.createElement("span");
  text.textContent = `${device}${detail ? ` — ${detail}` : ""}`;
  item.append(marker, text);
  elements.resultEvents.append(item);
}

function renderSyncResult(result) {
  elements.resultEmpty.hidden = true;
  elements.resultContent.hidden = false;
  setPill(
    elements.resultStatus,
    result.status === "success"
      ? "healthy"
      : result.status === "partial_success"
        ? "degraded"
        : "unhealthy",
    titleCase(result.status),
  );

  const summary = result.summary || {};
  elements.resultAdded.textContent = String(summary.added ?? 0);
  elements.resultUpdated.textContent = String(summary.updated ?? 0);
  elements.resultRemoved.textContent = String(summary.removed ?? 0);
  elements.resultUnchanged.textContent = String(summary.unchanged ?? 0);
  elements.resultSkipped.textContent = String(summary.skipped ?? 0);
  elements.resultErrors.textContent = String(summary.errors ?? 0);
  elements.resultEvents.replaceChildren();

  for (const device of result.added || []) addResultEvent("+", "Added", device, "Added");
  for (const device of result.updated || []) addResultEvent("~", "Updated", device, "Updated");
  for (const device of result.removed || []) addResultEvent("−", "Removed", device, "Removed");
  for (const issue of result.issues || []) {
    addResultEvent("!", "Issue", issue.device || "Oxidized", titleCase(issue.code));
  }

  if (!elements.resultEvents.childElementCount) {
    addResultEvent("=", "No changes", "Inventory", "No changes required");
  }
}

function toast(message, type = "success") {
  const item = document.createElement("div");
  item.className = `toast toast-${type}`;
  item.textContent = message;
  const openDialogs = [...document.querySelectorAll("dialog[open]")];
  const activeDialog = openDialogs.at(-1);
  let region = elements.toastRegion;
  if (activeDialog) {
    region = activeDialog.querySelector("[data-dialog-toast-region]");
    if (!region) {
      region = document.createElement("div");
      region.className = "toast-region";
      region.dataset.dialogToastRegion = "true";
      region.setAttribute("aria-live", "polite");
      region.setAttribute("aria-atomic", "true");
      activeDialog.append(region);
    }
  }
  const duplicate = [...region.children].find(
    (candidate) => candidate.classList.contains(`toast-${type}`)
      && candidate.textContent === String(message),
  );
  if (duplicate) return;
  region.append(item);
  window.setTimeout(() => {
    item.remove();
    if (region !== elements.toastRegion && !region.childElementCount) region.remove();
  }, 5000);
}

function setSyncBusy(busy) {
  state.syncing = busy;
  elements.syncButton.disabled = busy;
  elements.syncButton.classList.toggle("is-busy", busy);
  elements.syncButton.querySelector(".button-label").textContent = busy
    ? "Syncing inventory"
    : "Sync inventory";
}

async function loadDashboard() {
  elements.refreshButton.disabled = true;
  setPageMessage();
  const platform = await Promise.resolve(apiRequest("/api/status"))
    .then((value) => ({ status: "fulfilled", value }))
    .catch((reason) => ({ status: "rejected", reason }));

  if (platform.status === "fulfilled") {
    renderPlatformStatus(platform.value);
  } else {
    renderPlatformUnavailable();
  }

  const oxidizedEnabled = platform.status === "fulfilled"
    && platform.value.components?.oxidized?.status !== "disabled";
  const oxidizedResults = oxidizedEnabled
    ? await Promise.allSettled([
        apiRequest("/api/oxidized/status"),
        apiRequest("/api/oxidized/devices"),
      ])
    : [];
  const [overview, devices] = oxidizedResults;
  if (oxidizedEnabled) {
    if (overview.status === "fulfilled") renderOxidizedStatus(overview.value);
    else renderOxidizedStatusUnavailable();
    if (devices.status === "fulfilled") {
      state.devices = devices.value;
      renderDevices();
    } else renderDevicesUnavailable();
  }

  if ([platform, ...oxidizedResults].some(
    (result) => result.status === "rejected",
  )) {
    setPageMessage("Some operational data is currently unavailable. Refresh after the dependency recovers.");
  }
  elements.lastRefreshed.textContent = `Refreshed ${new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date())}`;
  elements.refreshButton.disabled = false;
}

function prophylaxisHeaders() {
  if (state.authenticated) return {};
  return { Authorization: `Bearer ${state.prophylaxisToken}` };
}

function useProphylaxisAuth() {
  if (state.authenticated) return true;
  state.prophylaxisToken = elements.prophylaxisToken.value.trim();
  if (state.prophylaxisToken) return true;
  toast("Enter the operator token.", "warning");
  return false;
}

function setProphylaxisBusy(busy) {
  state.prophylaxisBusy = busy;
  const select = elements.prophylaxisTenant;
  select.disabled = busy || select.options.length < 2;
  elements.prophylaxisLoadTenants.disabled = busy;
  elements.prophylaxisRun.disabled = busy || !select.value;
}

function resetProphylaxisTenants() {
  state.tenantRequest += 1;
  elements.prophylaxisTenant.replaceChildren(new Option("Load tenants", ""));
  setProphylaxisBusy(state.prophylaxisBusy);
}

async function loadProphylaxisTenants() {
  if (state.prophylaxisBusy || !useProphylaxisAuth()) return;
  const request = ++state.tenantRequest;
  const select = elements.prophylaxisTenant;
  select.replaceChildren(new Option("Loading tenants…", ""));
  setProphylaxisBusy(false);
  elements.prophylaxisLoadTenants.disabled = true;
  try {
    const tenants = await apiRequest("/api/prophylaxis/tenants", { headers: prophylaxisHeaders() });
    if (request !== state.tenantRequest) return;
    select.replaceChildren(
      new Option("Select a tenant", ""),
      ...tenants.map(({ id, name, device_count: count }) =>
        new Option(`${name} (#${id}) · ${count} ${count === 1 ? "device" : "devices"}`, String(id))),
      new Option("All tenants", "all"),
    );
  } catch (error) {
    if (request !== state.tenantRequest) return;
    select.replaceChildren(new Option("Refresh to retry", ""));
    toast(error.safeMessage || "Could not load tenants.", "error");
  } finally {
    if (request === state.tenantRequest) setProphylaxisBusy(false);
  }
}

async function refreshAfi(runId, remaining = 40) {
  if (state.prophylaxisRun?.run_id !== runId || !remaining) return;
  try {
    const run = await apiRequest(`/api/prophylaxis/runs/${runId}`, {headers: prophylaxisHeaders()});
    if (state.prophylaxisRun?.run_id !== runId) return;
    if (run.afi?.status === "PENDING") {
      window.setTimeout(() => refreshAfi(runId, remaining - 1), 3000);
    } else {
      state.prophylaxisRun = run;
      renderProphylaxisRun();
    }
  } catch (_) { /* A saved run can be reopened later. */ }
}

async function pollProphylaxisRun() {
  const run = state.prophylaxisRun;
  if (!run || !["PENDING", "RUNNING"].includes(run.status)) return;
  try {
    state.prophylaxisRun = await apiRequest(
      `/api/prophylaxis/runs/${run.run_id}`,
      { headers: prophylaxisHeaders() },
    );
    renderProphylaxisRun();
    if (["PENDING", "RUNNING"].includes(state.prophylaxisRun.status)) {
      window.setTimeout(pollProphylaxisRun, 1500);
    } else {
      if (state.prophylaxisRun.afi?.status === "PENDING") refreshAfi(run.run_id);
      toast(`Profylaxia finished with status ${state.prophylaxisRun.status}.`,
        state.prophylaxisRun.status === "COMPLETED" ? "success" : "warning");
    }
  } catch (error) {
    setProphylaxisBusy(false);
    toast(error.safeMessage || "Could not read the Profylaxia run.", "error");
  }
}

async function launchProphylaxisRun() {
  const scope = elements.prophylaxisTenant.value;
  if (!scope || elements.prophylaxisRun.disabled || !useProphylaxisAuth()) return;
  const path = scope === "all" ? "/api/prophylaxis/runs"
    : `/api/prophylaxis/tenants/${encodeURIComponent(scope)}/runs`;
  setProphylaxisBusy(true);
  try {
    state.prophylaxisRun = await apiRequest(path, {
      method: "POST",
      headers: prophylaxisHeaders(),
    });
    renderProphylaxisRun();
    if (state.authenticated && location.protocol === "https:") {
      watchAuthentication(state.prophylaxisRun.run_id);
    }
    window.setTimeout(pollProphylaxisRun, 500);
  } catch (error) {
    setProphylaxisBusy(false);
    toast(error.safeMessage || "Could not launch Profylaxia.", "error");
  }
}

function setReportExplorerBusy(busy) {
  elements.prophylaxisExplorerStatus.hidden = !busy;
  for (const element of [
    elements.prophylaxisExplorerRun,
    elements.prophylaxisExplorerReport,
    elements.prophylaxisExplorerDevice,
  ]) element.disabled = busy;
}

function reportExplorerRun() {
  return state.prophylaxisExplorerRuns.find(
    (run) => run.run_id === elements.prophylaxisExplorerRun.value,
  );
}

function renderReportSummary(summary) {
  const fields = [
    ["Run", summary.run_id], ["Collected", summary.started_at],
    ["Tenant", summary.tenant?.name], ["Site", summary.site?.name],
    ["Devices", summary.devices_total], ["Devices successful", summary.devices_successful],
    ["Devices partial", summary.devices_partial], ["Devices failed", summary.devices_failed],
    ["Commands attempted", summary.commands_attempted],
    ["Commands successful", summary.commands_successful],
    ["Unsupported", summary.commands_unsupported], ["Failed", summary.commands_failed],
    ...(summary.commands_skipped ? [["Skipped", summary.commands_skipped]] : []),
    ["Parsed", summary.parsing_successful], ["No parser", summary.parsing_unavailable],
    ["Parse failures", summary.parsing_failed],
  ];
  const list = document.createElement("dl");
  list.className = "result-summary report-explorer-metrics";
  for (const [label, value] of fields) {
    const item = document.createElement("div");
    const term = document.createElement("dt");
    const description = document.createElement("dd");
    term.textContent = label;
    description.textContent = value ?? "Not collected";
    item.append(term, description);
    list.append(item);
  }
  elements.prophylaxisExplorerSummary.replaceChildren(list);
}

function structuredTable(rows) {
  if (!Array.isArray(rows) || !rows.length) {
    const empty = document.createElement("p");
    empty.className = "field-help";
    empty.textContent = "No structured rows were produced.";
    return empty;
  }
  const fields = [...new Set(rows.slice(0, 200).flatMap((row) => Object.keys(row)))].slice(0, 12);
  const wrap = document.createElement("div");
  wrap.className = "table-wrap report-structured-table";
  const table = document.createElement("table");
  const head = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const field of fields) {
    const cell = document.createElement("th");
    cell.textContent = titleCase(field);
    headRow.append(cell);
  }
  head.append(headRow);
  const body = document.createElement("tbody");
  for (const row of rows.slice(0, 200)) {
    const line = document.createElement("tr");
    for (const field of fields) {
      const cell = document.createElement("td");
      const value = row[field];
      cell.textContent = Array.isArray(value) ? value.join(", ")
        : value && typeof value === "object" ? JSON.stringify(value)
          : value ?? "—";
      line.append(cell);
    }
    body.append(line);
  }
  table.append(head, body);
  wrap.append(table);
  return wrap;
}

function renderLogEvents(command, container) {
  const normalized = command.normalized_data || {};
  const coverage = document.createElement("p");
  coverage.className = `report-log-coverage coverage-${normalized.coverage_status || "unknown"}`;
  coverage.textContent = `Coverage: ${normalized.coverage_status || "unknown"} · ${normalized.filtered_events ?? 0} dated events in ${normalized.requested_window_days ?? 7} days · ${normalized.undated_events ?? 0} undated`;
  const controls = document.createElement("div");
  controls.className = "report-log-filters";
  const search = document.createElement("input");
  search.type = "search";
  search.placeholder = "Search log messages";
  const severity = document.createElement("select");
  severity.append(new Option("All severities", ""));
  const events = [...(normalized.events || []), ...(normalized.ambiguous_or_undated || [])];
  for (const value of [...new Set(events.map((event) => event.severity).filter(Boolean))].sort()) {
    severity.append(new Option(value, value));
  }
  const from = document.createElement("input");
  from.type = "datetime-local";
  from.setAttribute("aria-label", "Log events from");
  const to = document.createElement("input");
  to.type = "datetime-local";
  to.setAttribute("aria-label", "Log events to");
  const tableHost = document.createElement("div");
  const draw = () => {
    const needle = search.value.trim().toLowerCase();
    const lower = from.value ? new Date(from.value) : null;
    const upper = to.value ? new Date(to.value) : null;
    const filtered = events.filter((event) => {
      const stamp = event.timestamp ? new Date(event.timestamp) : null;
      return (!severity.value || event.severity === severity.value)
        && (!needle || JSON.stringify(event).toLowerCase().includes(needle))
        && (!lower || (stamp && stamp >= lower)) && (!upper || (stamp && stamp <= upper));
    });
    tableHost.replaceChildren(structuredTable(filtered));
  };
  for (const control of [search, severity, from, to]) control.addEventListener("input", draw);
  controls.append(search, severity, from, to);
  container.append(coverage, controls, tableHost);
  draw();
}

async function loadRawCommand(button, pre, command) {
  button.disabled = true;
  button.textContent = "Loading raw output…";
  try {
    const runId = elements.prophylaxisExplorerRun.value;
    const artifact = elements.prophylaxisExplorerReport.value;
    const deviceId = elements.prophylaxisExplorerDevice.value;
    const full = state.prophylaxisExplorerDevice?.nxos_window ? "&full=true" : "";
    const payload = await apiRequest(
      `/api/prophylaxis/runs/${runId}/reports/${encodeURIComponent(artifact)}/devices/${deviceId}/commands/${encodeURIComponent(command.command_id)}?limit=65536${full}`,
      { headers: prophylaxisHeaders() },
    );
    pre.textContent = payload.raw_output || "No raw output was stored.";
    pre.hidden = false;
    button.textContent = payload.truncated ? "Raw output truncated during collection"
      : payload.raw_response_truncated ? "Raw output loaded (bounded)" : "Raw output loaded";
  } catch (error) {
    button.disabled = false;
    button.textContent = "Retry raw output";
    toast(error.safeMessage || "Raw command output is unavailable.", "error");
  }
}

function renderWeeklyLogs(manifest, needle) {
  const panel = document.createElement("section");
  panel.className = "report-command";
  const {start, end, device_timezone: zone, error} = manifest.collection_window;
  const heading = document.createElement("strong");
  heading.textContent = `${manifest.hostname} · 168 hours · ${zone || "Time zone unavailable"}`;
  const period = document.createElement("p");
  period.textContent = `${start} – ${end}${error ? " · " + error : ""}`;
  const note = document.createElement("p");
  note.className = "field-help";
  note.textContent = manifest.command_pack === "cisco-nxos-base"
    ? "The interval is the requested window. Coverage, retention and completeness are unverified."
    : "The interval is the requested window. Timestamps appear in file order, without a year. Coverage, retention and completeness are unverified.";
  panel.append(heading, period, note);
  const filtered = manifest.files.filter(file => file.severity_counts);
  if (filtered.length) {
    const total = key => filtered.reduce((sum, file) => sum + (file.severity_counts[key] || 0), 0);
    const summary = document.createElement("p");
    summary.textContent = ["0 Emergency", "1 Alert", "2 Critical", "3 Error", "4 Warning"]
      .map((label, index) => label + " · " + total(index).toLocaleString()).join("   |   ");
    const policy = document.createElement("p");
    policy.className = "field-help";
    const source = manifest.command_pack === "cisco-nxos-base" ? "NX-OS" : "F5 TMSH";
    const retried = manifest.files.some(file => file.filter_fallback);
    const selected = total("selected_notice");
    const ltmEvents = manifest.collection_window.severity_filter === "0-4+ltm-events";
    const selectedSource = ltmEvents ? "LTM" : manifest.collection_window.severity_filter === "0-4+nxos-events" ? "NX-OS" : "";
    if (selectedSource) summary.textContent += "   |   5 Selected " + selectedSource + " notices · " + selected.toLocaleString();
    policy.textContent = (selectedSource ? "Levels 0–4 and selected " + selectedSource + " notices. Dropped "
      : manifest.collection_window.severity_filter && !retried
      ? source + " filters levels 0–4 before transfer. Atlas then dropped "
      : "Only levels 0–4 are stored. Dropped ") +
      (total(5) + total(6) + total(7) - selected).toLocaleString() + " lower-priority events and " +
      total("unclassified").toLocaleString() + " unclassified lines. Counts precede report size limits.";
    panel.append(summary, policy);
  }
  const artifact = encodeURIComponent(elements.prophylaxisExplorerReport.value);
  const base = `/api/prophylaxis/runs/${manifest.run_id}/reports/${artifact}/devices/${manifest.device_id}/logs/`;
  function download(name, label) {
    const link = document.createElement("a");
    link.className = "button button-secondary";
    link.href = base + encodeURIComponent(name);
    link.download = `${manifest.device_id}-${name}`;
    link.textContent = label;
    link.addEventListener("click", downloadProtectedReport);
    return link;
  }
  const table = document.createElement("table");
  const header = table.createTHead().insertRow();
  for (const label of ["Log", "Execution", "Result", "First / last timestamp", "Size", "File"]) {
    const cell = document.createElement("th");
    cell.textContent = label;
    header.append(cell);
  }
  const body = table.createTBody();
  for (const file of manifest.files) {
    if (needle && !file.log_type.includes(needle)) continue;
    const row = body.insertRow();
    row.insertCell().textContent = file.log_type;
    const status = error || file.error === "not_executed" ? "Skipped" :
      file.truncated ? "Incomplete" : file.status === "success" ? "Success" : "Failed";
    const execution = file.error ? `${status} · ${file.error}` : status;
    row.insertCell().textContent = file.filter_fallback
      ? execution + " · F5 rejected grep · Atlas filter" : execution;
    const results = {no_matches: "No matching records", empty_output: "Empty output",
      records_observed: "Records observed", output_received: "Output received",
      filtered_out: "No events at levels 0–4", unclassified: "Unrecognized severity"};
    const counts = file.severity_counts;
    const matched = counts && [0, 1, 2, 3, 4].reduce((sum, key) => sum + counts[key], 0);
    const result = counts?.selected_notice
      ? matched.toLocaleString() + " at levels 0–4 · " + counts.selected_notice.toLocaleString() + " selected notices"
      : matched ? matched.toLocaleString() + " at levels 0–4" : results[file.query_result] || "Unknown";
    row.insertCell().textContent = counts?.unclassified
      ? result + " · " + counts.unclassified.toLocaleString() + " unclassified" : result;
    row.insertCell().textContent = file.first_timestamp_in_output
      ? `${file.first_timestamp_in_output} / ${file.last_timestamp_in_output}` : "—";
    row.insertCell().textContent = file.filename ? `${file.size_bytes.toLocaleString()} B` : "—";
    const action = row.insertCell();
    if (file.filename) action.append(download(file.filename, "Download"));
    else action.textContent = "—";
  }
  const wrap = document.createElement("div");
  wrap.className = "table-wrap";
  wrap.append(table);
  panel.append(wrap, download("logs.zip", "Download all logs (.zip)"),
    download("manifest.json", "Download manifest"));
  elements.prophylaxisExplorerCommands.append(panel);
}

function renderDeviceHealth(data, category, needle) {
  const panel = document.createElement("section");
  panel.className = "report-command";
  const {system, ha, certificates: certs, pools} = data;
  function note(message) {
    const p = document.createElement("p");
    p.className = "field-help";
    p.textContent = message;
    panel.append(p);
  }
  function cards(values) {
    const grid = document.createElement("dl");
    grid.className = "result-summary report-device-overview";
    for (const [label, value] of Object.entries(values)) {
      const pair = document.createElement("div");
      const term = document.createElement("dt");
      const field = document.createElement("dd");
      term.textContent = label;
      field.textContent = value ?? "Unverified";
      if (value === "Review" || (["Expired", "Due in 90 days", "Possible flapping"].includes(label) && value > 0)) {
        pair.className = "afi-warning";
      }
      pair.append(term, field);
      grid.append(pair);
    }
    panel.append(grid);
  }
  function table(rows, total, empty) {
    const matches = rows.filter(row => !needle || JSON.stringify(row).toLowerCase().includes(needle));
    if (total > rows.length) note(`Search covers the first ${rows.length} of ${total} results.`);
    if (matches.length > 200) note(`Showing 200 of ${matches.length} matches. Filter to narrow results.`);
    if (matches.length) panel.append(structuredTable(matches));
    else note(rows.length ? "No matching rows." : empty);
  }
  if (data.ports && category === "system_health") {
    cards(system);
    note("Current values at collection time. Selected stratum and reach come from the peer marked * in show ntp peer-status.");
    table(data.sensors, data.sensors.length, "No hardware or license details available.");
  } else if (category === "vpc_health") {
    cards(data.vpc.summary);
    table(data.vpc.rows, data.vpc.total, "No vPC states available.");
  } else if (category === "port_stability") {
    const p = data.ports;
    cards({"Log collection": p.status, "Nonzero counters · ports": p.has_counters ? p.counters : null,
      "Up": p.enabled ? p.up : null, "Down": p.enabled ? p.down : null,
      "Possible flapping": p.enabled ? p.flapping : null});
    if (!p.enabled) note("Selected port notices unavailable for this run. Transition counts are unverified.");
    if (p.status !== "success" || p.limited) note("Partial data. Counts may be incomplete.");
    note("Counters are cumulative. Up and down count ETHPORT messages. Review indicates at least two of each. Port-channel membership changes are counted separately.");
    const rows = p.rows.map(r => ({port: r.port, status: r.status, bundle: r.bundle, counters: r.counters,
      up: r.up, down: r.down, repeated: r.repeated ? "Review" : null,
      membership: r.joined || r.left ? `Joined ${r.joined || 0} · Left ${r.left || 0}` : null,
      suspended: r.suspended, first_port_changed: r.first_port_changed, first: r.first, last: r.last}));
    table(rows, p.total, "No interface data available.");
  } else if (data.ports && category === "weekly_logs") {
    note("Stored log lines grouped by facility, level and event code. First and last follow file order.");
    if (data.ports.limited || data.ports.status !== "success") note("Group counts may be incomplete.");
    table(data.ports.groups, data.ports.group_count, "No event groups observed.");
  } else if (category === "system_health") {
    cards(system);
    note("Current CPU and memory values at collection time. Configured NTP servers do not confirm synchronization. Uptime and filesystem usage require direct measurements.");
  } else if (category === "ha_status") {
    const {groups, total, ...fields} = ha;
    cards({...fields, "Sync completion messages": pools.events_enabled && pools.ltm_status === "success" ? pools.syncs : null});
    note("Role and ConfigSync at collection time. Traffic groups with a reported device state are listed below.");
    table(groups, total, "No traffic group states available.");
  } else if (category === "certificates") {
    cards({"Certificate objects": certs.total || null, "Expired": certs.total ? certs.expired : null,
      "Due in 90 days": certs.total ? certs.due : null, "Unknown expiry": certs.total ? certs.unknown : null});
    if (data.ports) note("Expiry at collection time in UTC, from show crypto ca certificates. Live bindings are unverified.");
    else note("Expiry is evaluated at collection time in UTC. Bundles show the object expiry. Individual chains and live bindings are unverified.");
    table(certs.rows, certs.total, "No complete certificate inventory available.");
  } else if (category === "pool_stability") {
    const enabled = pools.events_enabled && ["success", "truncated"].includes(pools.ltm_status);
    cards({"LTM collection": pools.ltm_status, "Down": enabled ? pools.down : null,
      "Up": enabled ? pools.up : null, "No members": ["success", "truncated"].includes(pools.ltm_status) ? pools.empty : null,
      "Restored": enabled ? pools.restored : null, "Possible flapping": enabled ? pools.flapping : null});
    if (!pools.events_enabled) note("This run predates selected LTM notices. Transitions may be missing.");
    if (pools.ltm_status !== "success" || pools.limited) note("Incomplete data. Totals may be lower than actual counts.");
    note("Counts are log messages. Multiple TMM processes may report the same event. Repeated means at least two up and two down messages for the same target. Times use device log labels.");
    table(pools.rows.map(row => ({...row, member: row.member || "Pool",
      up: enabled ? row.up : null, down: enabled ? row.down : null, restored: enabled ? row.restored : null,
      repeated: enabled ? (row.repeated ? "Review" : "—") : "Unverified"})), pools.total, "No matching pool events observed.");
  } else if (category === "weekly_logs") {
    note(`Repeated messages · ${pools.duplicate_groups} groups across ${pools.observed} stored records. Grouped by log, severity and identical masked message. Times use device log labels.`);
    if (pools.limited) note("Aggregation limit reached. Counts are partial.");
    table(pools.duplicates, pools.duplicate_groups, "No repeated messages observed.");
  }
  elements.prophylaxisExplorerCommands.append(panel);
}

function renderReportCommands() {
  const report = state.prophylaxisExplorerDevice;
  elements.prophylaxisExplorerCommands.replaceChildren();
  if (!report) return;
  const category = state.prophylaxisExplorerCategory;
  const needle = elements.prophylaxisExplorerFilter.value.trim().toLowerCase();
  if (category === "weekly_logs") {
    renderWeeklyLogs(report.weekly_logs, needle);
    const data = report.f5_health || report.nxos_health;
    if (data) renderDeviceHealth(data, category, needle);
    return;
  }
  if (report.f5_health && ["system_health", "ha_status", "certificates", "pool_stability"].includes(category)) {
    return renderDeviceHealth(report.f5_health, category, needle);
  }
  if (report.nxos_health && ["system_health", "vpc_health", "certificates", "port_stability"].includes(category)) {
    return renderDeviceHealth(report.nxos_health, category, needle);
  }
  if (category === "overview") {
    const overview = document.createElement("dl");
    overview.className = "result-summary report-device-overview";
    const device = report.device || {};
    const facts = report.identity || {};
    const uptime = Number.isInteger(facts.uptime_seconds)
      ? formatUptimeSeconds(facts.uptime_seconds) : facts.uptime;
    const inventory = [];
    const checks = (reportExplorerRun()?.results || []).filter(
      (row) => device.netbox_id && row.device_id === device.netbox_id);
    for (const [field, label] of [["serial", "SN"], ["hostname", "hostname"], ["model", "model"]]) {
      const row = checks.find((item) => item.check === field + "_inventory");
      if (!row) continue;
      const data = row.values?.metrics || row.values || {};
      const values = [data["netbox_" + field], data["collected_" + field]];
      const detail = data.state === "mismatch" ? " · NetBox " + values[0] + " · Device " + values[1] : "";
      inventory.push(["NetBox " + label, titleCase(data.state || row.values?.reason_code || row.error || row.status) + detail]);
    }
    const collectedOutputs = report.outputs || [];
    const parserEligible = collectedOutputs.filter((item) =>
      item.parsing_status && item.parsing_status !== "skipped");
    const parsedOutputs = parserEligible.filter((item) => item.parsing_status === "success");
    const parserCoverage = parserEligible.length
      ? `${parsedOutputs.length}/${parserEligible.length} parsed`
      : "No verified parsers requested";
    for (const [label, value] of [
      ["Hostname", device.hostname], ["Management IP", device.management_ip],
      ["Platform", device.platform], ["Model", device.device_type || facts.model],
      ...(facts.hostname && facts.hostname !== device.hostname ? [["Reported hostname", facts.hostname]] : []),
      ...(device.collection_profile ? [["Collection profile", device.collection_profile]] : []),
      ["Collection mode", titleCase(report.mode || "device_facts")],
      ["Software version", facts.os_version],
      ...(device.platform === "cisco-nxos" && !facts.os_build && facts.boot_image
        ? [["Boot image", facts.boot_image]] : [["Build", facts.os_build]]),
      ["Serial number", facts.serial_number], ["Uptime", uptime],
      ...(report.outputs?.length ? [["Parser coverage", parserCoverage]] : []),
      ["Collection", report.collection?.status],
      ...inventory,
      ...(report.connection?.transport ? [["Transport", report.connection.transport]] : []),
    ]) {
      const item = document.createElement("div");
      const term = document.createElement("dt");
      const description = document.createElement("dd");
      term.textContent = label; description.textContent = value ?? "Not collected";
      item.append(term, description); overview.append(item);
    }
    elements.prophylaxisExplorerCommands.append(overview);
    const afi = reportExplorerRun()?.afi;
    if (afi && (afi.devices?.[device.netbox_id] || !afi.devices)) {
      const section = afiSection(afi, device.netbox_id);
      section.open = true;
      elements.prophylaxisExplorerCommands.append(section);
    }
    return;
  }
  if (category === "unsupported") {
    const ignored = (report.ignored_commands || []).filter((item) => !needle
      || JSON.stringify(item).toLowerCase().includes(needle));
    elements.prophylaxisExplorerCommands.append(structuredTable(ignored));
    return;
  }
  const commands = (report.outputs || []).filter((command) =>
    command.category === category
      && (!needle || `${command.command} ${JSON.stringify(command.normalized_data || {})}`.toLowerCase().includes(needle)));
  if (!commands.length) {
    const empty = document.createElement("p");
    empty.className = "table-message";
    empty.textContent = "No collected commands match this section and filter.";
    elements.prophylaxisExplorerCommands.append(empty);
    return;
  }
  for (const command of commands) {
    const details = document.createElement("details");
    details.className = "report-command";
    const summary = document.createElement("summary");
    summary.textContent = `${command.command} · execution ${command.status} · parsing ${command.parsing_status}`;
    const meta = document.createElement("p");
    meta.className = "field-help";
    meta.textContent = `Parser: ${command.parser_template || "No parser"} · ${command.parser_version || "—"}`;
    const content = document.createElement("div");
    if (category === "logs" && command.normalized_data) {
      renderLogEvents(command, content);
    } else {
      content.append(structuredTable(command.normalized_data?.items || command.structured_data));
    }
    const rawButton = document.createElement("button");
    rawButton.className = "button button-secondary report-raw-load";
    rawButton.type = "button";
    rawButton.textContent = "Load raw CLI output";
    const raw = document.createElement("pre");
    raw.className = "report-raw-output";
    raw.hidden = true;
    rawButton.addEventListener("click", () => loadRawCommand(rawButton, raw, command));
    const copy = document.createElement("button");
    copy.className = "button button-secondary";
    copy.type = "button"; copy.textContent = "Copy raw output";
    copy.addEventListener("click", () => navigator.clipboard.writeText(raw.textContent || ""));
    details.append(summary, meta, content, rawButton, copy, raw);
    elements.prophylaxisExplorerCommands.append(details);
  }
}

function renderReportCategories() {
  const device = state.prophylaxisExplorerDevice;
  const categories = ["overview", ...new Set((device?.outputs || []).map((item) => item.category).filter(Boolean))];
  if (device?.f5_health) categories.splice(1, 0, "system_health", "ha_status", "certificates", "pool_stability");
  if (device?.nxos_health) categories.splice(1, 0, "system_health", "vpc_health", "certificates", "port_stability");
  if (device?.weekly_logs) categories.push("weekly_logs");
  if (device?.ignored_commands?.length) categories.push("unsupported");
  const buttons = categories.map((category) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `button ${category === state.prophylaxisExplorerCategory ? "button-primary" : "button-secondary"}`;
    button.textContent = category === "vpc_health" ? "vPC Health" : category === "ha_status" ? "HA Status" : titleCase(category === "transceivers" ? "optics" : category);
    button.addEventListener("click", () => {
      state.prophylaxisExplorerCategory = category;
      renderReportCategories(); renderReportCommands();
    });
    return button;
  });
  elements.prophylaxisExplorerCategories.replaceChildren(...buttons);
}

function savedDeviceFacts(run) {
  return (run?.results || []).filter((item) =>
    item.check === "device_facts" && item.status === "success" && item.device_id && item.facts);
}

function showSavedFacts(result) {
  state.prophylaxisExplorerDevice = {
    identity: result.facts, mode: "device_facts", collection: {status: result.status},
    device: {netbox_id: result.device_id, hostname: result.device_name, management_ip: result.management_ip, platform: result.platform},
  };
  state.prophylaxisExplorerCategory = "overview";
  renderReportCategories();
  renderReportCommands();
}

async function loadReportDevice() {
  elements.prophylaxisExplorerCommands.replaceChildren();
  elements.prophylaxisExplorerCategories.replaceChildren();
  state.prophylaxisExplorerDevice = null;
  const deviceId = elements.prophylaxisExplorerDevice.value;
  if (!deviceId) return;
  if (elements.prophylaxisExplorerReport.value === "device-facts") {
    const saved = savedDeviceFacts(reportExplorerRun()).find((item) => String(item.device_id) === deviceId);
    if (saved) showSavedFacts(saved);
    return;
  }
  setReportExplorerBusy(true);
  try {
    state.prophylaxisExplorerDevice = await apiRequest(
      `/api/prophylaxis/runs/${elements.prophylaxisExplorerRun.value}/reports/${encodeURIComponent(elements.prophylaxisExplorerReport.value)}/devices/${deviceId}`,
      { headers: prophylaxisHeaders() },
    );
    state.prophylaxisExplorerCategory = "overview";
    renderReportCategories(); renderReportCommands();
  } catch (error) {
    toast(error.safeMessage || "The device report is unavailable.", "error");
  } finally { setReportExplorerBusy(false); }
}

async function loadReportSummary() {
  elements.prophylaxisExplorerCommands.replaceChildren();
  elements.prophylaxisExplorerCategories.replaceChildren();
  state.prophylaxisExplorerDevice = null;
  elements.prophylaxisExplorerJson.download = "";
  elements.prophylaxisExplorerText.download = "";
  const artifact = elements.prophylaxisExplorerReport.value;
  elements.prophylaxisExplorerJson.hidden = true;
  elements.prophylaxisExplorerText.hidden = true;
  elements.prophylaxisExplorerDevice.replaceChildren();
  elements.prophylaxisExplorerSummary.replaceChildren();
  if (!artifact) return;
  if (artifact === "device-facts") {
    const run = reportExplorerRun();
    const saved = savedDeviceFacts(run);
    elements.prophylaxisExplorerDevice.replaceChildren(...saved.map((item) =>
      new Option(`${item.device_name} · ${item.platform || "unknown platform"}`, item.device_id)));
    elements.prophylaxisExplorerText.download = `${run.run_id}.txt`;
    elements.prophylaxisExplorerText.href = `/api/prophylaxis/runs/${run.run_id}/report.txt`;
    elements.prophylaxisExplorerText.hidden = false;
    await loadReportDevice();
    return;
  }
  setReportExplorerBusy(true);
  try {
    const runId = elements.prophylaxisExplorerRun.value;
    const summary = await apiRequest(
      `/api/prophylaxis/runs/${runId}/reports/${encodeURIComponent(artifact)}`,
      { headers: prophylaxisHeaders() },
    );
    state.prophylaxisExplorerSummary = summary;
    renderReportSummary(summary);
    elements.prophylaxisExplorerDevice.replaceChildren(...summary.devices.map((device) => new Option(
      `${device.hostname} · ${device.platform || "unknown platform"}`, device.netbox_id,
    )));
    elements.prophylaxisExplorerJson.hidden = false;
    elements.prophylaxisExplorerText.hidden = false;
    elements.prophylaxisExplorerJson.download = artifact;
    elements.prophylaxisExplorerText.download = `${runId}.txt`;
    elements.prophylaxisExplorerJson.href = `/api/prophylaxis/runs/${runId}/reports/${encodeURIComponent(artifact)}/download`;
    elements.prophylaxisExplorerText.href = `/api/prophylaxis/runs/${runId}/report.txt`;
  } catch (error) {
    toast(error.safeMessage || "The report summary is unavailable.", "error");
    return;
  } finally { setReportExplorerBusy(false); }
  await loadReportDevice();
}

async function selectExplorerRun() {
  const run = reportExplorerRun();
  const reports = run?.raw_reports || [];
  elements.prophylaxisExplorerReport.replaceChildren(...reports.map((report) => {
    const part = report.artifact.match(/-part-(\d+)Z\.json$/)?.[1];
    const label = `${report.tenant} / ${report.site} · ${report.device_count} devices`;
    return new Option(part ? `${label} · Part ${part}` : label, report.artifact);
  }));
  if (savedDeviceFacts(run).length) {
    elements.prophylaxisExplorerReport.add(new Option("Device facts · entire run", "device-facts"));
  }
  await loadReportSummary();
}

async function openReportExplorer() {
  if (!state.authenticated && !elements.prophylaxisToken.value.trim()) {
    toast("Enter the operator token before browsing reports.", "warning");
    return;
  }
  if (!state.authenticated) state.prophylaxisToken = elements.prophylaxisToken.value.trim();
  elements.prophylaxisExplorerDialog.showModal();
  setReportExplorerBusy(true);
  try {
    state.prophylaxisExplorerRuns = await apiRequest("/api/prophylaxis/runs?limit=50", { headers: prophylaxisHeaders() });
    const runs = state.prophylaxisExplorerRuns.filter((run) => run.raw_reports?.length || savedDeviceFacts(run).length);
    elements.prophylaxisExplorerRun.replaceChildren(...runs.map((run) => new Option(
      `${runScope(run)} · ${run.started_at || run.created_at} · ${run.status} · ${run.run_id}`, run.run_id,
    )));
    if (state.prophylaxisRun && runs.some((run) => run.run_id === state.prophylaxisRun.run_id)) {
      elements.prophylaxisExplorerRun.value = state.prophylaxisRun.run_id;
    }
  } catch (error) {
    toast(error.safeMessage || "Report history is unavailable.", "error");
    return;
  } finally { setReportExplorerBusy(false); }
  await selectExplorerRun();
}

async function downloadProtectedReport(event) {
  event.preventDefault();
  try {
    const target = event.currentTarget;
    const filename = target.download;
    const mime = {json: "application/json", txt: "text/plain", log: "text/plain", zip: "application/zip"}[filename?.split(".").pop()];
    if (!mime) throw new Error("download_failed");
    const response = await fetch(target.href, { headers: prophylaxisHeaders() });
    const type = response.headers.get("Content-Type")?.split(";")[0].trim().toLowerCase();
    if (!response.ok || type !== mime) throw new Error("download_failed");
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click(); URL.revokeObjectURL(url);
  } catch (_) { toast("The protected report could not be downloaded.", "error"); }
}

async function synchronizeInventory() {
  if (state.syncing) return;
  setSyncBusy(true);
  setPageMessage();
  try {
    if (!requireOperatorToken()) return;
    const result = await apiRequest("/api/oxidized/sync", {
      method: "POST",
      headers: operatorHeaders(),
    });
    renderSyncResult(result);
    toast(
      result.status === "partial_success"
        ? "Inventory synchronized with reported issues."
        : "Inventory synchronization completed.",
      result.status === "partial_success" ? "warning" : "success",
    );
    await loadDashboard();
  } catch (error) {
    if (error instanceof ApiError && error.data?.status === "error") {
      renderSyncResult(error.data);
      toast("Inventory was updated, but Oxidized reload failed.", "error");
      await loadDashboard();
    } else if (error instanceof ApiError && error.code === "sync_already_running") {
      toast("Another inventory synchronization is already running.", "warning");
    } else {
      toast(error.safeMessage || "Inventory synchronization failed.", "error");
    }
  } finally {
    setSyncBusy(false);
  }
}

async function queueBackup(device) {
  if (!requireOperatorToken()) return;
  if (state.backupsInProgress.has(device)) return;
  state.backupsInProgress.add(device);
  renderDevices();
  try {
    const result = await apiRequest(
      `/api/oxidized/devices/${encodeURIComponent(device)}/backup`,
      { method: "POST", headers: operatorHeaders() },
    );
    toast(`${result.device} was queued for Oxidized processing.`, "success");
  } catch (error) {
    toast(error.safeMessage || `Could not queue ${device}.`, "error");
  } finally {
    state.backupsInProgress.delete(device);
    renderDevices();
  }
}

elements.refreshButton.addEventListener("click", loadDashboard);
elements.adminSessionButton.addEventListener("click", toggleAdminSession);
elements.adminLoginForm.addEventListener("submit", submitAdminLogin);
elements.syncButton.addEventListener("click", synchronizeInventory);
elements.deviceFilter.addEventListener("input", renderDevices);
elements.deviceSort.addEventListener("change", renderDevices);
elements.prophylaxisToken.addEventListener("input", () => {
  if (!state.authenticated) resetProphylaxisTenants();
});
elements.prophylaxisLoadTenants.addEventListener("click", loadProphylaxisTenants);
elements.prophylaxisTenant.addEventListener("change", () => setProphylaxisBusy(state.prophylaxisBusy));
elements.prophylaxisRun.addEventListener("click", launchProphylaxisRun);
elements.monitoringLoad.addEventListener("click", loadMonitoringDevices);
elements.monitoringBulk.addEventListener("click", planAllMonitoringDevices);
elements.monitoringBulkApply.addEventListener("click", applyAllMonitoringPlans);
elements.monitoringBulkCancel.addEventListener("click", clearMonitoringBulkPreview);
elements.monitoringMode.addEventListener("change", () => {
  clearMonitoringBulkPreview();
  elements.monitoringPlan.hidden = true;
});
elements.operatorToken.addEventListener("input", () => {
  state.operatorToken = "";
  setPill(elements.operatorStatus, "neutral", "Token required");
});
elements.afiTest.addEventListener("click", testAfiConnection);
elements.zabbixSync.addEventListener("click", synchronizeZabbix);
elements.inventoryStructureOpen.addEventListener("click", openInventoryStructure);
elements.inventoryStructureClose.addEventListener("click", () => {
  elements.inventoryStructureDialog.close();
});
elements.inventoryStructureKind.addEventListener("change", renderInventoryStructureFields);
elements.inventoryStructureName.addEventListener("input", resetInventoryStructurePlan);
elements.inventoryStructureSlug.addEventListener("input", resetInventoryStructurePlan);
elements.inventoryStructureGroup.addEventListener("input", resetInventoryStructurePlan);
elements.inventoryStructureTenant.addEventListener("change", resetInventoryStructurePlan);
elements.inventoryStructurePlan.addEventListener("click", () => runInventoryStructure(false));
elements.inventoryStructureApply.addEventListener("click", () => runInventoryStructure(true));
elements.inventoryStructureConfirm.addEventListener("change", () => {
  elements.inventoryStructureApply.disabled = !state.inventoryStructurePlan
    || !elements.inventoryStructureConfirm.checked;
});
elements.credentialOpen.addEventListener("click", openCredentialOnboarding);
elements.credentialClose.addEventListener("click", () => elements.credentialDialog.close());
elements.credentialDialog.addEventListener("close", clearCredentialSecrets);
elements.credentialTenant.addEventListener("change", () => {
  state.credentialSelectedDeviceIds.clear();
  elements.credentialDeviceFilter.value = "";
  elements.credentialProfile.value = "";
  elements.credentialProphylaxisUsername.value = "";
  elements.credentialOxidizedUsername.value = "";
  elements.credentialReplace.checked = false;
  clearCredentialSecrets();
  renderCredentialSiteOptions();
  renderCredentialManufacturerOptions();
  renderCredentialProfileOptions();
  renderCredentialDeviceOptions();
  renderCredentialPlatformOptions();
  resetCredentialPlan();
});
elements.credentialSite.addEventListener("change", () => {
  state.credentialSelectedDeviceIds.clear();
  elements.credentialDeviceFilter.value = "";
  renderCredentialManufacturerOptions();
  renderCredentialDeviceOptions();
  renderCredentialPlatformOptions();
  resetCredentialPlan();
});
elements.credentialManufacturer.addEventListener("change", () => {
  state.credentialSelectedDeviceIds.clear();
  elements.credentialDeviceFilter.value = "";
  renderCredentialDeviceOptions();
  renderCredentialPlatformOptions();
  resetCredentialPlan();
});
elements.credentialDeviceFilter.addEventListener("input", renderCredentialDeviceOptions);
elements.credentialDeviceList.addEventListener("change", (event) => {
  if (!(event.target instanceof HTMLInputElement) || event.target.type !== "checkbox") return;
  const id = Number(event.target.value);
  if (event.target.checked) state.credentialSelectedDeviceIds.add(id);
  else state.credentialSelectedDeviceIds.delete(id);
  credentialDeviceSelectionChanged();
});
elements.credentialPlatform.addEventListener("change", () => {
  renderCredentialAuthOptions();
  resetCredentialPlan();
});
elements.credentialPreservePlatforms.addEventListener("change", () => {
  renderCredentialPlatformOptions();
  resetCredentialPlan();
});
elements.credentialAuth.addEventListener("change", () => {
  renderCredentialAuthFields();
  resetCredentialPlan();
});
elements.credentialMode.addEventListener("change", () => {
  renderCredentialAuthFields();
  resetCredentialPlan();
});
elements.credentialProphylaxisEnabled.addEventListener("change", () => {
  renderCredentialAuthFields();
  resetCredentialPlan();
});
elements.credentialClear.addEventListener("click", clearCredentialSecrets);
elements.credentialPlanButton.addEventListener("click", planCredentials);
elements.credentialApply.addEventListener("click", applyCredentials);
elements.credentialApplyConfirm.addEventListener("change", () => {
  elements.credentialApply.disabled = state.credentialBusy
    || !state.credentialPlan?.apply_allowed
    || !elements.credentialApplyConfirm.checked;
});
// VPN profile import never renders or stores decrypted credentials in the UI.
const vpnImport = {
  open: document.querySelector('#vpn-import-open'),
  dialog: document.querySelector('#vpn-import-dialog'),
  close: document.querySelector('#vpn-import-close'),
  message: document.querySelector('#vpn-import-message'),
  fields: document.querySelector('#vpn-import-fields'),
  advanced: document.querySelector('#vpn-import-advanced'),
  activity: document.querySelector('#vpn-import-activity'),
  activityTitle: document.querySelector('#vpn-import-activity-title'),
  activityDetail: document.querySelector('#vpn-import-activity-detail'),
  file: document.querySelector('#vpn-import-file'),
  format: document.querySelector('#vpn-import-format'),
  fileGroup: document.querySelector('#vpn-import-file-group'),
  profileGroup: document.querySelector('#vpn-import-profile-group'),
  ipv4Group: document.querySelector('#vpn-import-ipv4-group'),
  ipv4: document.querySelector('#vpn-import-ipv4'),
  gatewayGroup: document.querySelector('#vpn-import-gateway-group'),
  portGroup: document.querySelector('#vpn-import-port-group'),
  gateway: document.querySelector('#vpn-import-gateway'),
  port: document.querySelector('#vpn-import-port'),
  login: document.querySelector('#vpn-import-login'),
  saml: document.querySelector('#vpn-import-saml'),
  tunnel: document.querySelector('#vpn-import-tunnel'),
  transport: document.querySelector('#vpn-import-transport'),
  ike: document.querySelector('#vpn-import-ike'),
  ipsec: document.querySelector('#vpn-import-ipsec'),
  browser: document.querySelector('#vpn-import-browser'),
  provider: document.querySelector('#vpn-import-provider'),
  authHosts: document.querySelector('#vpn-import-auth-hosts'),
  method: document.querySelector('#vpn-import-method'),
  discover: document.querySelector('#vpn-import-discover'),
  detailsHint: document.querySelector('#vpn-import-details-hint'),
  nameLabel: document.querySelector('#vpn-import-name-label'),
  replaceRow: document.querySelector('#vpn-import-replace-row'),
  discoveredMethods: [],
  profile: document.querySelector('#vpn-import-profile'),
  exportPassword: document.querySelector('#vpn-import-export-password'),
  exportPasswordGroup: document.querySelector('#vpn-import-export-password-group'),
  fctFile: document.querySelector('#vpn-import-fct-file'),
  fctGroup: document.querySelector('#vpn-import-fct-group'),
  tenant: document.querySelector('#vpn-import-tenant'),
  vrf: document.querySelector('#vpn-import-vrf'),
  id: document.querySelector('#vpn-import-id'),
  name: document.querySelector('#vpn-import-name'),
  username: document.querySelector('#vpn-import-username'),
  password: document.querySelector('#vpn-import-password'),
  mfa: document.querySelector('#vpn-import-mfa'),
  replace: document.querySelector('#vpn-import-replace'),
  assign: document.querySelector('#vpn-import-assign'),
  planButton: document.querySelector('#vpn-import-plan'),
  apply: document.querySelector('#vpn-import-apply'),
  review: document.querySelector('#vpn-import-review'),
  data: null, fctData: null, options: null, plan: null, busy: false, revision: 0, lastSaved: null,
};

function resetVPNImportPlan() {
  vpnImport.revision += 1;
  vpnImport.plan = null;
  vpnImport.apply.disabled = true;
  vpnImport.review.hidden = true;
  vpnImport.review.textContent = '';
}

function vpnImportMessage(message, isError = false) {
  vpnImport.message.textContent = message;
  vpnImport.message.classList.toggle('is-error', isError);
}

function setVPNImportBusy(title = '', detail = '') {
  vpnImport.busy = Boolean(title);
  vpnImport.fields.disabled = vpnImport.busy;
  vpnImport.close.disabled = vpnImport.busy;
  vpnImport.planButton.disabled = vpnImport.busy || (isCheckpointImport() && !vpnImport.method.value);
  vpnImport.apply.disabled = vpnImport.busy || !vpnImport.plan?.apply_allowed;
  vpnImport.activity.hidden = !vpnImport.busy;
  vpnImport.dialog.setAttribute('aria-busy', String(vpnImport.busy));
  if (vpnImport.busy) {
    vpnImport.activityTitle.textContent = title;
    vpnImport.activityDetail.textContent = detail;
  }
}

function suggestVPNConnectionDetails() {
  const name = isCheckpointImport() ? vpnImport.name.value.trim() : vpnImport.profile.value;
  if (!name) return;
  const id = name.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 100).replace(/-+$/g, '');
  const suggestions = [[vpnImport.id, id]];
  if (!isCheckpointImport()) suggestions.push([vpnImport.name, name]);
  for (const [field, suggestion] of suggestions) {
    if (!field.value || field.value === field.dataset.generated) {
      field.value = suggestion;
      field.dataset.generated = suggestion;
    }
  }
}

function vpnImportFieldError(field, message) {
  if (vpnImport.busy) setVPNImportBusy();
  if (field === vpnImport.id || field === vpnImport.name) vpnImport.advanced.open = true;
  field.setAttribute('aria-invalid', 'true');
  vpnImportMessage(message, true);
  field.focus();
  return false;
}

function isCheckpointImport() {
  return vpnImport.format.value === 'checkpoint-snx';
}

function resetCheckpointMethod() {
  vpnImport.discoveredMethods = [];
  vpnImport.method.replaceChildren(new Option('Discover methods first', ''));
  vpnImport.method.disabled = true;
  if (isCheckpointImport()) vpnImport.planButton.disabled = true;
}

function checkpointImportError() {
  if (location.protocol !== 'https:') return 'Open Atlas at its HTTPS address and sign in again. The HTTP tunnel on port 8081 cannot run Check Point.';
  if (!state.authenticated) return 'Sign in as an Atlas administrator to configure Check Point.';
  return '';
}

function validateVPNImport(discovery = false) {
  const payload = vpnImportPayload();
  if (isCheckpointImport()) {
    const error = checkpointImportError();
    if (error) return vpnImportFieldError(vpnImport.format, error);
    const host = payload.gateway_host;
    if (host.length > 253 || !/^[a-z]{2,63}$/.test(host.split('.').pop()) || !host.includes('.') ||
        !host.split('.').every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label)))
      return vpnImportFieldError(vpnImport.gateway, 'Enter a gateway DNS name without a protocol, port or path.');
    if (payload.checkpoint_gateway_ipv4) {
      const parts = payload.checkpoint_gateway_ipv4.split('.');
      if (parts.length !== 4 || parts.some(part => !/^(0|[1-9]\d{0,2})$/.test(part) || Number(part) > 255))
        return vpnImportFieldError(vpnImport.ipv4, 'Enter a public IPv4 address or leave blank for DNS.');
    }
    if (!Number.isInteger(payload.gateway_port) || payload.gateway_port < 1 || payload.gateway_port > 65535)
      return vpnImportFieldError(vpnImport.port, 'Enter a port between 1 and 65535.');
    if (payload.checkpoint_auth_hosts.length > 64 || payload.checkpoint_auth_hosts.some(domain =>
        domain.length > 253 || !/^[a-z]{2,63}$/.test(domain.split('.').pop()) || !domain.includes('.') ||
        !domain.split('.').every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))))
      return vpnImportFieldError(vpnImport.authHosts, 'Use up to 64 exact DNS names without wildcards, URLs or IP addresses.');
    if (!discovery && !vpnImport.discoveredMethods.includes(vpnImport.method.value))
      return vpnImportFieldError(vpnImport.method, 'Select the approved authentication method.');
  } else {
    if (!vpnImport.data) return vpnImportFieldError(vpnImport.file, 'Choose a VPN profile file.');
    if (!payload.profile_name) return vpnImportFieldError(vpnImport.profile, 'Select a VPN profile from the file.');
  }
  if (!payload.tenant_id) return vpnImportFieldError(vpnImport.tenant, 'Select a customer.');
  if (!payload.management_vrf_id) return vpnImportFieldError(vpnImport.vrf, 'Select the customer’s management VRF.');
  if (!isCheckpointImport()) {
    if (!payload.username) return vpnImportFieldError(vpnImport.username, 'Enter the VPN username.');
    if (!payload.password) return vpnImportFieldError(vpnImport.password, 'Enter the VPN password.');
  }
  if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(payload.connection_id) || payload.connection_id.length > 100)
    return vpnImportFieldError(vpnImport.id, 'Connection ID may contain only lowercase letters, numbers and single hyphens.');
  if (!payload.name || payload.name.length > 200) return vpnImportFieldError(vpnImport.name, 'Enter a connection name of up to 200 characters.');
  return true;
}

function vpnImportServerError(error) {
  const fields = {connection_id: [vpnImport.id, 'Use lowercase letters, numbers and single hyphens for the connection ID.'],
    name: [vpnImport.name, 'Enter a connection name.'],
    tenant_id: [vpnImport.tenant, 'Select a customer.'], management_vrf_id: [vpnImport.vrf, 'Select a management VRF.'],
    profile_name: [vpnImport.profile, 'Select a VPN profile.'], username: [vpnImport.username, 'Check the VPN username.'],
    password: [vpnImport.password, 'Check the VPN password.'], export_password: [vpnImport.exportPassword, 'Check the export password.'],
    fct_payload_base64: [vpnImport.fctFile, 'Choose a valid FCT payload of up to 64 KiB.']};
  for (const detail of error.data?.error?.details || []) {
    const key = detail.location?.find((part) => Object.hasOwn(fields, part));
    if (key) return vpnImportFieldError(...fields[key]);
  }
  return null;
}

function renderVPNImportVrfs() {
  const owner = Number(vpnImport.tenant.value);
  vpnImport.vrf.replaceChildren(new Option('Select a management VRF', ''),
    ...(vpnImport.options?.vrfs || []).filter((vrf) => vrf.tenant_id === owner)
      .map((vrf) => new Option(vrf.name, String(vrf.id))));
}

async function openVPNImport() {
  if (!requireOperatorToken()) return;
  vpnImport.dialog.showModal();
  vpnImport.assign.hidden = true;
  vpnImport.lastSaved = null;
  vpnImport.options = null;
  vpnImport.tenant.replaceChildren(new Option('Select a customer', ''));
  renderVPNImportVrfs();
  setVPNImportBusy('Loading customers', 'Atlas is loading customers and management VRFs from NetBox.');
  vpnImportMessage('Import saves the profile; it does not connect the VPN.');
  try {
    vpnImport.options = await apiRequest('/api/v1/vpn/forticlient/options', { headers: operatorHeaders() });
    vpnImport.tenant.replaceChildren(new Option('Select a customer', ''),
      ...vpnImport.options.tenants.map((tenant) => new Option(tenant.name, String(tenant.id))));
    renderVPNImportVrfs();
    vpnImportMessage('Select a profile file. Import saves settings but does not connect the VPN.');
  } catch (error) {
    vpnImportMessage(error.safeMessage || 'Could not load customers.', true);
  } finally { setVPNImportBusy(); }
}

async function discoverCheckpointMethods() {
  if (!isCheckpointImport() || vpnImport.busy || vpnImport.discover.disabled) return;
  resetVPNImportPlan();
  resetCheckpointMethod();
  if (!validateVPNImport(true)) return;
  const body = vpnImportPayload();
  const params = new URLSearchParams({
    profile: body.connection_id, tenant: body.tenant_id, gateway: body.gateway_host, port: body.gateway_port,
  });
  if (body.checkpoint_gateway_ipv4) params.set('gateway_ipv4', body.checkpoint_gateway_ipv4);
  const revision = vpnImport.revision;
  setVPNImportBusy('Discovering authentication methods', 'Checking the approved Check Point gateway.');
  try {
    const result = await apiRequest('/api/prophylaxis/runs/checkpoint/discover?' + params, {method: 'POST'});
    if (!vpnImport.dialog.open || revision !== vpnImport.revision) return;
    const methods = result.methods;
    if (!methods.length || !methods.every(method => typeof method === 'string' && /^vpn_[a-zA-Z0-9_-]{1,120}$/.test(method))) throw new Error();
    vpnImport.discoveredMethods = methods;
    vpnImport.method.replaceChildren(new Option('Select a method', ''), ...methods.map(value => new Option(value, value)));
    vpnImport.method.disabled = false;
    vpnImportMessage('Select the approved SAML method, then review the profile.');
  } catch (error) {
    if (!vpnImport.dialog.open || revision !== vpnImport.revision) return;
    const message = error.code === 'authentication_denied'
      ? 'Check the Atlas administrator session and HTTPS origin.'
      : error.safeMessage || 'Discovery failed. Check the Check Point service on the Atlas host.';
    vpnImportMessage(error.requestId ? message + ' Request ID: ' + error.requestId : message, true);
  } finally { setVPNImportBusy(); }
}

async function inspectVPNImportFile() {
  resetVPNImportPlan();
  vpnImport.data = null;
  vpnImport.profile.replaceChildren(new Option('Choose a file first', ''));
  const file = vpnImport.file.files?.[0];
  const revision = vpnImport.revision;
  if (!file) return;
  if (file.size === 0 || file.size > 2 * 1024 * 1024) {
    vpnImportMessage('The file must be between 1 byte and 2 MiB.', true);
    return;
  }
  setVPNImportBusy('Reading VPN profile', 'Atlas is inspecting the selected file.');
  try {
    const encoded = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(',')[1]);
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
    const result = await apiRequest('/api/v1/vpn/forticlient/inspect', {
      method: 'POST', headers: operatorHeaders(),
      body: { format: vpnImport.format.value, profile_base64: encoded,
              source_name: file.name || null },
    });
    if (!vpnImport.dialog.open || vpnImport.revision !== revision || vpnImport.file.files?.[0] !== file) return;
    vpnImport.data = encoded;
    vpnImport.profile.replaceChildren(new Option('Select a VPN profile', ''),
      ...result.profiles.map((name) => new Option(name, name)));
    if (result.profiles.length === 1) vpnImport.profile.value = result.profiles[0];
    suggestVPNConnectionDetails();
    vpnImportMessage('Choose the customer and VPN credentials.');
  } catch (error) {
    vpnImportMessage(error.safeMessage || 'Could not read this profile.', true);
  } finally { setVPNImportBusy(); }
}

function vpnImportPayload() {
  const connection = {
    connection_id: vpnImport.id.value.trim(), name: vpnImport.name.value.trim(),
    tenant_id: Number(vpnImport.tenant.value), management_vrf_id: Number(vpnImport.vrf.value),
    allowed_prefixes: [],
  };
  if (isCheckpointImport()) {
    // Persist the selected method and domain policy with the customer profile.
    return {
      checkpoint_gateway_ipv4: vpnImport.ipv4.value.trim() || null,
      checkpoint_browser: vpnImport.browser.value,
      checkpoint_login: vpnImport.method.value || null,
      checkpoint_auth_hosts: [...new Set([...(vpnImport.provider.value === 'entra' ? ['login.microsoftonline.com', 'aadcdn.msauth.net', 'aadcdn.msftauth.net'] : []), ...vpnImport.authHosts.value.toLowerCase().split(/[\s,]+/).filter(Boolean)])],
      ...connection, driver: 'checkpoint-snx', vendor: 'checkpoint',
      tunnel_type: vpnImport.tunnel.value,
      protocol: vpnImport.tunnel.value === 'ssl' ? 'ssl-vpn' : 'ipsec',
      ...(vpnImport.tunnel.value === 'ssl' ? {} : {transport_type: vpnImport.transport.value, ike_version: vpnImport.ike.value}),
      auth_method: 'interactive_saml', administrative_status: 'enabled',
      gateway_host: vpnImport.gateway.value.trim().toLowerCase(), gateway_port: Number(vpnImport.port.value),
      secret_ref: 'vpn/connections/' + connection.connection_id,
    };
  }
  return {
    ...connection,
    format: vpnImport.format.value, profile_base64: vpnImport.data || '',
    source_name: vpnImport.file.files?.[0]?.name || null,
    profile_name: vpnImport.profile.value,
    export_password: vpnImport.exportPassword.value || null,
    fct_payload_base64: vpnImport.fctData || null,
    username: vpnImport.username.value, password: vpnImport.password.value,
    mfa_mode: vpnImport.mfa.value,
    external_mfa: false,
    replace_existing: vpnImport.replace.checked,
  };
}

function vpnImportErrorMessage(error) {
  const messages = {
    connection_id_conflict: 'This connection ID is already registered. Use a unique profile ID.',
    vpn_export_password_required: 'Enter the password used to export this profile.',
    encrypted_secret_integrity_failed: 'The export password does not verify the encrypted profile. Check the export password and try again.',
    invalid_phase1_dh: 'The profile contains an invalid Phase 1 DH group.',
    unsupported_phase1_dh: 'The profile does not offer the supported Phase 1 DH group 21.',
    invalid_phase2_dh: 'The profile contains an invalid Phase 2 DH group.',
    unsupported_phase2_dh: 'The profile does not offer the supported Phase 2 DH group 21.',
    tenant_not_found: 'This Connection ID belongs to a stale VPN record whose customer no longer exists. Open Connection details and explicitly allow replacement.',
    management_vrf_not_found: 'The selected management VRF no longer exists in NetBox.',
    management_vrf_tenant_mismatch: 'The selected management VRF does not belong to this customer.',
    netbox_unavailable: 'NetBox is unavailable. The VPN profile was not changed.',
    vpn_connection_stale_tenant: 'This Connection ID belongs to a stale customer. Open Connection details and explicitly allow replacement.',
    vpn_connection_conflict: 'This Connection ID already has different settings. Open Connection details and explicitly allow replacement if intentional.',
    vpn_secret_conflict: 'Different credentials already exist for this Connection ID. Open Connection details and explicitly allow replacement if intentional.',
    vpn_secret_unavailable: 'VPN credential storage is unavailable. Check the VPN writer identity.',
    vpn_import_partial: 'The registry was updated but OpenBao could not be saved. Review the same import again to retry.',
    vpn_import_plan_stale: 'The VPN state changed after review. Create a new import plan.',
    vpn_secret_format_unsupported: 'This encrypted secret format is not supported.',
    unsupported_encrypted_secret_format: 'This encrypted secret format is not supported.',
    unsupported_ipsec_profile: 'The IPsec profile does not match the IKEv2 parameters currently supported by Atlas.',
    unsupported_proposal: 'The encryption proposal in this profile is not supported.',
    unsupported_username: 'The username contains unsupported characters.',
    unsupported_local_id: 'The local ID contains unsupported characters.',
    unsupported_auth_method: 'This authentication method is not supported.',
    unsupported_ssl_sso: 'This SSL-VPN profile uses SSO/SAML, which the Atlas worker cannot automate.',
    vpn_profile_unsupported_directive: 'This OpenVPN profile contains a directive that Atlas does not execute.',
    vpn_profile_external_reference: 'The OpenVPN profile must contain certificates and keys inline and may not reference external files.',
    vpn_profile_unsupported_device: 'Atlas currently supports only OpenVPN tun profiles.',
    vpn_profile_unsupported_protocol: 'This OpenVPN transport is not supported by the Atlas worker.',
    invalid_encrypted_secret: 'The encrypted PSK is invalid or incomplete.',
    invalid_decrypted_secret: 'The decrypted PSK is invalid.',
    fct_payload_not_applicable: 'FortiClient metadata applies only to Fortinet IPsec profiles.',
  };
  const message = messages[error.code] || error.safeMessage || 'VPN profile import failed.';
  return error.requestId ? `${message} Request ID: ${error.requestId}.` : message;
}

async function planVPNImport() {
  if (vpnImport.busy || !requireOperatorToken()) return;
  resetVPNImportPlan();
  if (!validateVPNImport()) return;
  if (isCheckpointImport()) {
    const body = vpnImportPayload();
    vpnImport.plan = {apply_allowed: true, connection: body};
    vpnImport.review.textContent = [
      body.name + ' (' + body.connection_id + ')', body.tunnel_type === 'ssl' ? 'Check Point SSL' : 'Check Point IPsec · ' + body.transport_type.toUpperCase() + ' · IKE ' + body.ike_version,
      vpnImport.tenant.selectedOptions[0].label, vpnImport.vrf.selectedOptions[0].label,
      body.gateway_host + ':' + body.gateway_port,
      body.checkpoint_gateway_ipv4 ? 'Manual IPv4 ' + body.checkpoint_gateway_ipv4 : 'Automatic DNS',
      (vpnImport.provider.value === 'entra' ? 'Entra ID' : 'Custom SAML') + ' · ' + body.checkpoint_login,
      body.checkpoint_browser === 'ssh' ? 'This browser via SSH' : 'Isolated Atlas browser',
      'Allowed domains · ' + [...new Set([body.gateway_host, ...body.checkpoint_auth_hosts])].join(', '),
    ].join(' · ');
    vpnImport.review.hidden = false;
    vpnImport.apply.disabled = false;
    vpnImportMessage('Review the Check Point settings. Sign-in and MFA take place when the job runs.');
    return;
  }
  setVPNImportBusy('Reviewing import', 'Atlas is checking the profile, NetBox and OpenBao.');
  const revision = vpnImport.revision;
  try {
    const result = await apiRequest('/api/v1/vpn/forticlient/plan', {
      method: 'POST', headers: operatorHeaders(), body: vpnImportPayload(),
    });
    if (!vpnImport.dialog.open || vpnImport.revision !== revision) return;
    vpnImport.plan = result;
    const networkId = result.network_id === null ? '' : `; Network ID ${result.network_id}`;
    const mfa = result.mfa_mode && result.mfa_mode !== 'none'
      ? `; MFA: ${result.mfa_mode}` : '';
    const fct = result.profile_type !== 'ipsec-ikev2' ? ''
      : result.fct_payload_status === 'supplied'
        ? `; FCT payload: ${result.fct_payload_size} bytes; SHA-256 ${result.fct_payload_sha256}`
        : '; FCT payload: not supplied (optional compatibility metadata)';
    vpnImport.review.textContent = `Type ${result.profile_type}; customer ID ${result.tenant_id}; VRF ${result.management_vrf_id}; gateway ${result.gateway}:${result.port}${networkId}${mfa}${fct}. Device targets: NetBox Site. Registry: ${result.registry_action}; OpenBao: ${result.secret_action}.`;
    vpnImport.review.hidden = false;
    vpnImport.apply.disabled = !result.apply_allowed;
    vpnImportMessage('Review the settings, then save the profile.');
  } catch (error) {
    if (error.code === 'validation_error' && vpnImportServerError(error) === false) return;
    if (['vpn_export_password_required', 'encrypted_secret_integrity_failed'].includes(error.code)) {
      vpnImportFieldError(vpnImport.exportPassword, vpnImportErrorMessage(error));
      return;
    }
    if (['tenant_not_found', 'vpn_connection_stale_tenant', 'vpn_connection_conflict', 'vpn_secret_conflict'].includes(error.code)) {
      vpnImport.advanced.open = true;
    }
    vpnImportMessage(vpnImportErrorMessage(error), true);
  } finally { setVPNImportBusy(); }
}

async function applyVPNImport() {
  if (!vpnImport.plan || vpnImport.busy) return;
  const checkpoint = isCheckpointImport();
  if (checkpoint && (!vpnImport.plan.connection || !validateVPNImport())) return;
  setVPNImportBusy('Saving VPN profile', checkpoint ? 'Creating the Check Point connection.' : 'Atlas is saving the connection and its credentials.');
  try {
    const result = checkpoint
      ? await apiRequest('/api/v1/vpn/connections', {method: 'POST', body: vpnImport.plan.connection})
      : await apiRequest('/api/v1/vpn/forticlient/apply', {
          method: 'POST', headers: operatorHeaders(),
          body: { ...vpnImportPayload(), plan_hash: vpnImport.plan.plan_hash },
        });
    if (checkpoint) resetCheckpointMethod();
    vpnImport.lastSaved = { tenantId: result.tenant_id, connectionId: result.connection_id };
    vpnImport.assign.hidden = false;
    vpnImportMessage('VPN profile saved. Assign it to a Site next. The VPN has not been connected.');
    vpnImport.exportPassword.value = '';
    vpnImport.username.value = '';
    vpnImport.password.value = '';
    vpnImport.fctFile.value = '';
    vpnImport.fctData = null;
    vpnImport.mfa.value = 'none';
    vpnImport.replace.checked = false;
    vpnImport.data = null;
    vpnImport.file.value = '';
    resetVPNImportPlan();
  } catch (error) {
    resetVPNImportPlan();
    vpnImportMessage(vpnImportErrorMessage(error), true);
  } finally { setVPNImportBusy(); }
}

vpnImport.open.addEventListener('click', openVPNImport);
vpnImport.assign.addEventListener('click', () => {
  if (!vpnImport.lastSaved || vpnImport.busy) return;
  const saved = vpnImport.lastSaved;
  vpnImport.dialog.close();
  openVPNAssignment(saved);
});
vpnImport.close.addEventListener('click', () => { if (!vpnImport.busy) vpnImport.dialog.close(); });
vpnImport.dialog.addEventListener('cancel', (event) => { if (vpnImport.busy) event.preventDefault(); });
vpnImport.dialog.addEventListener('close', () => {
  vpnImport.format.value = 'openvpn-config';
  vpnImportFormatChanged();
});
vpnImport.file.addEventListener('change', () => { vpnImport.file.removeAttribute('aria-invalid'); inspectVPNImportFile(); });
vpnImport.fctFile.addEventListener('change', async () => {
  resetVPNImportPlan();
  vpnImport.fctData = null;
  vpnImport.fctFile.removeAttribute('aria-invalid');
  const file = vpnImport.fctFile.files?.[0];
  if (!file) return;
  if (file.size === 0 || file.size > 64 * 1024) {
    vpnImportFieldError(vpnImport.fctFile, 'The FCT payload must be between 1 byte and 64 KiB.');
    return;
  }
  try {
    const encoded = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(',')[1]);
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
    if (!vpnImport.dialog.open || vpnImport.fctFile.files?.[0] !== file) return;
    vpnImport.fctData = encoded;
    vpnImportMessage('FCT payload loaded for secure storage with this connection.');
  } catch (_error) {
    vpnImportFieldError(vpnImport.fctFile, 'Could not read the FCT payload.');
  }
});
async function vpnImportFormatChanged() {
  const checkpoint = isCheckpointImport();
  const fortinet = !checkpoint && vpnImport.format.value !== 'openvpn-config';
  vpnImport.assign.hidden = true;
  vpnImport.lastSaved = null;
  resetVPNImportPlan();
  resetCheckpointMethod();
  vpnImport.file.accept = fortinet ? '.conf,.xml,.plist' : '.ovpn';
  vpnImport.exportPasswordGroup.hidden = vpnImport.fctGroup.hidden = !fortinet;
  vpnImport.login.hidden = vpnImport.replaceRow.hidden = checkpoint;
  vpnImport.fileGroup.hidden = vpnImport.profileGroup.hidden = checkpoint;
  vpnImport.gatewayGroup.hidden = vpnImport.ipv4Group.hidden = vpnImport.portGroup.hidden = vpnImport.saml.hidden = !checkpoint;
  vpnImport.advanced.open = checkpoint;
  vpnImport.detailsHint.textContent = checkpoint ? 'saved with this customer profile' : 'generated from the profile';
  vpnImport.nameLabel.textContent = checkpoint ? 'VPN profile name' : 'Connection name';
  vpnImport.profile.replaceChildren(new Option('Choose a file first', ''));
  vpnImport.data = vpnImport.fctData = null;
  for (const field of [vpnImport.id, vpnImport.name, vpnImport.gateway, vpnImport.ipv4, vpnImport.file,
      vpnImport.username, vpnImport.password, vpnImport.exportPassword, vpnImport.fctFile]) {
    field.value = '';
    field.removeAttribute('aria-invalid');
  }
  vpnImport.port.removeAttribute('aria-invalid');
  vpnImport.port.value = '443';
  vpnImport.tunnel.value = 'ssl';
  vpnImport.transport.value = 'udp';
  vpnImport.ike.value = 'auto';
  vpnImport.ipsec.hidden = true;
  vpnImport.browser.value = 'isolated';
  vpnImport.provider.value = 'entra';
  vpnImport.authHosts.value = '';
  vpnImport.mfa.value = 'none';
  vpnImport.replace.checked = false;
  vpnImport.planButton.disabled = checkpoint;
  if (!checkpoint) {
    vpnImportMessage('Select a profile file. Import saves settings but does not connect the VPN.');
    return;
  }
  vpnImport.discover.disabled = true;
  const error = checkpointImportError();
  if (error) return vpnImportMessage(error, true);
  setVPNImportBusy('Checking Check Point availability', 'Checking the Atlas configuration.');
  try {
    const result = await apiRequest('/api/prophylaxis/runs/checkpoint/enabled');
    if (!result.enabled) return vpnImportMessage('Check Point runtime is unavailable. Deploy the current Atlas release and check Runtime Manager status.', true);
    vpnImport.discover.disabled = false;
    vpnImportMessage('Enter the gateway and profile details, then discover the SAML methods.');
  } catch {
    vpnImportMessage('Could not check Check Point availability.', true);
  } finally { setVPNImportBusy(); }
}
vpnImport.tunnel.addEventListener('change', () => { vpnImport.ipsec.hidden = vpnImport.tunnel.value === 'ssl'; });
for (const field of [vpnImport.tunnel, vpnImport.transport, vpnImport.ike, vpnImport.browser, vpnImport.provider, vpnImport.authHosts]) {
  const changed = () => {
    field.removeAttribute('aria-invalid');
    resetVPNImportPlan();
  };
  field.addEventListener('input', changed);
  field.addEventListener('change', changed);
}
vpnImport.discover.addEventListener('click', discoverCheckpointMethods);
vpnImport.name.addEventListener('input', () => { if (isCheckpointImport()) suggestVPNConnectionDetails(); });
vpnImport.format.addEventListener('change', vpnImportFormatChanged);
vpnImport.tenant.addEventListener('change', renderVPNImportVrfs);
vpnImport.profile.addEventListener('change', suggestVPNConnectionDetails);
for (const field of [vpnImport.profile, vpnImport.exportPassword, vpnImport.tenant, vpnImport.vrf,
                     vpnImport.id, vpnImport.name, vpnImport.username, vpnImport.password,
                     vpnImport.mfa, vpnImport.replace, vpnImport.fctFile, vpnImport.gateway,
                     vpnImport.ipv4, vpnImport.port, vpnImport.method]) {
  const changed = () => {
    field.removeAttribute('aria-invalid');
    vpnImport.lastSaved = null;
    vpnImport.assign.hidden = true;
    resetVPNImportPlan();
    if (isCheckpointImport()) {
      if (field !== vpnImport.method) resetCheckpointMethod();
      vpnImport.planButton.disabled = !vpnImport.method.value;
    }
  };
  field.addEventListener('input', changed);
  field.addEventListener('change', changed);
}
vpnImport.planButton.addEventListener('click', planVPNImport);
vpnImport.apply.addEventListener('click', applyVPNImport);

elements.vpnAssignmentOpen.addEventListener("click", openVPNAssignment);
elements.vpnAssignmentClose.addEventListener("click", () => {
  resetVPNAssignmentPlan();
  elements.vpnAssignmentDialog.close();
});
elements.vpnAssignmentTenant.addEventListener("change", loadVPNAssignmentOptions);
elements.vpnAssignmentConnection.addEventListener("change", () => {
  resetVPNAssignmentPlan();
  updateVPNAssignmentControls();
});
elements.vpnAssignmentTargetType.addEventListener("change", () => {
  state.vpnAssignmentSelectedIds.clear();
  elements.vpnAssignmentFilter.value = "";
  resetVPNAssignmentPlan();
  renderVPNAssignmentTargets();
});
elements.vpnAssignmentFilter.addEventListener("input", renderVPNAssignmentTargets);
elements.vpnAssignmentTargets.addEventListener("change", (event) => {
  if (!(event.target instanceof HTMLInputElement) || event.target.type !== "checkbox") return;
  const id = Number(event.target.value);
  if (event.target.checked) state.vpnAssignmentSelectedIds.add(id);
  else state.vpnAssignmentSelectedIds.delete(id);
  resetVPNAssignmentPlan();
  updateVPNAssignmentControls();
});
elements.vpnAssignmentSelectAll.addEventListener("click", () => {
  const visible = filteredVPNAssignmentTargets();
  const allSelected = visible.length > 0
    && visible.every((target) => state.vpnAssignmentSelectedIds.has(target.id));
  for (const target of visible) {
    if (allSelected) state.vpnAssignmentSelectedIds.delete(target.id);
    else state.vpnAssignmentSelectedIds.add(target.id);
  }
  resetVPNAssignmentPlan();
  renderVPNAssignmentTargets();
});
elements.vpnAssignmentPlanButton.addEventListener("click", planVPNAssignment);
elements.vpnAssignmentApply.addEventListener("click", applyVPNAssignment);
elements.vpnAssignmentConfirm.addEventListener("change", () => {
  elements.vpnAssignmentApply.disabled = state.vpnAssignmentBusy
    || !state.vpnAssignmentPlan
    || !elements.vpnAssignmentConfirm.checked;
});

function resetVPNTestResult() {
  elements.vpnTestDiagnostics.hidden = true;
  elements.vpnTestDiagnostics.open = false;
  state.vpnDomainReview = null;
  elements.vpnTestDomainReview.hidden = true;
  elements.vpnTestDomain.value = "";
  elements.vpnTestDomainStatus.textContent = "";
  elements.vpnTestResult.hidden = true;
  elements.vpnTestOTP.hidden = true;
  elements.vpnTestOTPCode.value = "";
  state.vpnTestOTPResolve = null;
  elements.vpnTestStatus.className = "status-pill status-pill-neutral";
  elements.vpnTestStatus.textContent = "Unknown";
}

async function addVerifiedVPNDomain() {
  const review = state.vpnDomainReview;
  if (!review || state.vpnTestBusy || elements.vpnTestDomainAdd.disabled) return;
  const name = elements.vpnTestDomain.value.trim().toLowerCase();
  const status = elements.vpnTestDomainStatus;
  if (!name.includes('.') || name.length > 253 || !/^[a-z]{2,63}$/.test(name.split('.').pop()) ||
      !name.split('.').every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))) {
    status.textContent = "Enter one exact DNS name without a URL, IP address or wildcard.";
    return;
  }
  const path = '/api/v1/vpn/connections/' + encodeURIComponent(review.id);
  elements.vpnTestDomainAdd.disabled = true;
  elements.vpnTestDomain.disabled = true;
  status.textContent = "Checking the saved profile…";
  try {
    const profile = await apiRequest(path, {headers: operatorHeaders()});
    if (state.vpnDomainReview !== review) return;
    if (profile.connection_id !== review.id || profile.tenant_id !== review.tenant ||
        profile.driver !== 'checkpoint-snx' || profile.auth_method !== 'interactive_saml') {
      status.textContent = "The selected profile changed. Run the test again.";
      return;
    }
    const hosts = profile.checkpoint_auth_hosts;
    if (hosts.includes(name) || name === profile.gateway_host) {
      status.textContent = "This domain is already approved for this profile.";
      return;
    }
    if (hosts.length >= 64) {
      status.textContent = "This profile already has 64 authentication domains.";
      return;
    }
    await apiRequest(path, {method: 'PATCH', headers: operatorHeaders(),
      body: {checkpoint_auth_hosts: [...hosts, name]}});
    if (state.vpnDomainReview === review) {
      elements.vpnTestDomain.value = "";
      status.textContent = "Added " + name + " to " + review.id + ". Run Test VPN again.";
    }
  } catch (error) {
    if (state.vpnDomainReview === review)
      status.textContent = error.safeMessage || "Could not update the VPN profile.";
  } finally {
    elements.vpnTestDomainAdd.disabled = false;
    elements.vpnTestDomain.disabled = false;
  }
}

elements.vpnTestDomainAdd.addEventListener("click", addVerifiedVPNDomain);

function renderCheckpointDiagnostics(result) {
  const d = result.diagnostics;
  const panel = elements.vpnTestDiagnostics;
  panel.hidden = !d || !checkpointTestSelected();
  if (panel.hidden) return;
  const route = d.route;
  const value = n => n ?? "—";
  const pair = (a, b) => value(a) + " / " + value(b);
  const bytes = (a, b) => value(a) + " → " + value(b);
  const rows = elements.vpnTestProbes;
  rows.replaceChildren();
  rows.closest("table").hidden = !d.measurements?.length;
  elements.vpnTestRoute.textContent = route
    ? [route.source + "/" + route.prefix, route.interface, route.gateway ? "via " + route.gateway : "direct",
       result.target_ip + ":" + result.target_port, "MTU " + route.mtu].join(" · ")
    : "Detailed route unavailable";
  const stats = ["Worker drops (out / in / forward) " + pair(d.output_drop, d.input_drop) + " / " + value(d.forward_drop),
                 "TCP packets (out / in) " + pair(d.tcp_out, d.tcp_in)];
  if (d.keepalive !== "not_applicable") {
    const rtt = d.last_rtt_us == null ? "—" : (d.last_rtt_us / 1000).toFixed(2) + " ms";
    stats.unshift("Keepalive replies " + value(d.keepalive_replies), "Last RTT " + rtt);
  }
  elements.vpnTestCounters.textContent = stats.join(" · ");
  for (const [index, m] of (d.measurements || []).entries()) {
    const row = rows.insertRow();
    for (const item of [index + 1, d.attempts[index] || "—", bytes(m.rx_before, m.rx_after),
                        bytes(m.tx_before, m.tx_after), pair(m.tcp_out, m.tcp_in), pair(m.output_drop, m.input_drop)]) {
      row.insertCell().textContent = String(item);
    }
  }
  panel.open = result.status === "failed";
}

function renderVPNConnectivityResult(result) {
  renderCheckpointDiagnostics(result);
  if (result.reason_code === "checkpoint_destination_denied" && result.disconnected &&
      checkpointTestSelected() && result.connection_id === elements.vpnTestConnection.value) {
    state.vpnDomainReview = {id: result.connection_id, tenant: Number(elements.vpnTestTenant.value)};
    elements.vpnTestDomainReview.hidden = false;
  }
  elements.vpnTestResult.hidden = false;
  elements.vpnTestStatus.textContent = result.status === "passed" ? "Passed" : "Failed";
  elements.vpnTestStatus.className = `status-pill ${result.status === "passed" ? "status-pill-healthy" : "status-pill-unhealthy"}`;
  elements.vpnTestResultTitle.textContent = result.status === "passed" ? "VPN is working" : "VPN test failed";
  elements.vpnTestTunnel.textContent = result.tunnel_established
    ? (checkpointTestSelected() ? [result.transport_type?.toUpperCase(), result.tunnel_interface, "Route verified"].filter(Boolean).join(" · ") : "IKE and CHILD SA established")
    : [result.transport_type?.toUpperCase(), result.tunnel_interface, "Not established"].filter(Boolean).join(" · ");
  elements.vpnTestTarget.textContent = result.target_reachable
    ? `${result.target_ip}:${result.target_port} reachable`
    : result.tunnel_established
      ? (result.failure_stage === "target" || !checkpointTestSelected()
        ? `${result.target_ip}:${result.target_port} did not answer`
        : "Target reachability not confirmed")
      : "Not tested — tunnel was not established";
  const diag = result.diagnostics;
  if (diag && checkpointTestSelected()) {
    if (diag.keepalive !== "not_applicable") {
      elements.vpnTestTunnel.textContent += " · Keepalive " + diag.keepalive;
    }
    if (diag.keepalive === "missing" && !diag.attempts.length) {
      elements.vpnTestTarget.textContent = "Not tested · No keepalive reply";
    }
    if (result.failure_stage === "target" && diag.attempts.length) {
      elements.vpnTestResultTitle.textContent = "Tunnel established · Device check failed";
      elements.vpnTestTarget.textContent = result.target_ip + ":" + result.target_port + " · " + diag.attempts.at(-1);
    }
  }
  elements.vpnTestAddress.textContent = result.assigned_address || "Not assigned";
  elements.vpnTestCleanup.textContent = result.disconnected ? "Disconnected and cleaned up" : "Cleanup not confirmed";
  const reason = result.reason_code ? ` Reason: ${result.reason_code}.` : '';
  elements.vpnTestDetail.textContent = `${result.message}${reason} Duration: ${(result.duration_ms / 1000).toFixed(1)} s.`;
  if (diag) {
    if (diag.attempts.length) elements.vpnTestDetail.textContent += " TCP attempts · " + diag.attempts.join(" → ") + ".";
    if (diag.rx_bytes != null && diag.tx_bytes != null) {
      elements.vpnTestDetail.textContent += " Tunnel traffic · RX " + diag.rx_bytes + " B · TX " + diag.tx_bytes + " B.";
    }
  }
  elements.vpnTestMessage.textContent = result.disconnected
    ? "Test finished. The temporary VPN connectivity is closed."
    : "Test finished, but cleanup was not confirmed.";
}

function requestVPNOTP() {
  elements.vpnTestOTP.hidden = false;
  elements.vpnTestOTPCode.value = "";
  elements.vpnTestOTPSubmit.disabled = false;
  elements.vpnTestActivityTitle.textContent = "Authentication code required";
  elements.vpnTestActivityDetail.textContent = "Check your e-mail, enter the one-time code below, then submit it.";
  elements.vpnTestMessage.textContent = "The VPN gateway is waiting for the one-time authentication code.";
  window.setTimeout(() => elements.vpnTestOTPCode.focus(), 0);
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => {
      state.vpnTestOTPResolve = null;
      reject(new Error("The authentication-code entry timed out."));
    }, 125000);
    state.vpnTestOTPResolve = (code) => {
      window.clearTimeout(timeout);
      resolve(code);
    };
  });
}

function submitVPNOTPInput() {
  if (!state.vpnTestOTPResolve) return;
  const code = elements.vpnTestOTPCode.value.trim();
  if (!/^[0-9]{4,16}$/.test(code)) {
    elements.vpnTestMessage.textContent = "Enter the 4 to 16 digit authentication code.";
    elements.vpnTestOTPCode.focus();
    return;
  }
  const resolve = state.vpnTestOTPResolve;
  state.vpnTestOTPResolve = null;
  elements.vpnTestOTPSubmit.disabled = true;
  elements.vpnTestOTPCode.value = "";
  resolve(code);
}

async function runInteractiveMFATest(connectionId, requestBody) {
  let stateResult = await apiRequest(
    `/api/v1/vpn/connections/${encodeURIComponent(connectionId)}/test/mfa`,
    { method: "POST", headers: operatorHeaders(), body: requestBody },
  );
  const query = `device_id=${encodeURIComponent(requestBody.device_id)}&target_port=${encodeURIComponent(requestBody.target_port)}`;
  const deadline = Date.now() + 180000;
  let submitted = false;
  while (stateResult.state !== "finished") {
    if (Date.now() >= deadline) throw new Error("The MFA operation timed out.");
    if (stateResult.state === "waiting_for_otp" && !submitted) {
      const code = await requestVPNOTP();
      stateResult = await apiRequest(
        `/api/v1/vpn/connections/${encodeURIComponent(connectionId)}/test/mfa/${encodeURIComponent(stateResult.operation_id)}/otp?${query}`,
        { method: "POST", headers: operatorHeaders(), body: { code } },
      );
      submitted = true;
      elements.vpnTestOTP.hidden = true;
      elements.vpnTestActivityTitle.textContent = "Verifying authentication code";
      elements.vpnTestActivityDetail.textContent = "The code was submitted. Atlas is waiting for the tunnel and will then test the selected device.";
    }
    if (stateResult.state === "waiting_for_push") {
      elements.vpnTestActivityTitle.textContent = "Waiting for push approval";
      elements.vpnTestActivityDetail.textContent = "Approve the VPN sign-in request. Atlas will continue automatically and will not request an OTP code.";
      elements.vpnTestMessage.textContent = "The VPN gateway is waiting for push approval.";
    }
    if (stateResult.state === "finished") break;
    await new Promise((resolve) => window.setTimeout(resolve, 500));
    stateResult = await apiRequest(
      `/api/v1/vpn/connections/${encodeURIComponent(connectionId)}/test/mfa/${encodeURIComponent(stateResult.operation_id)}?${query}`,
      { headers: operatorHeaders() },
    );
  }
  if (!stateResult.result) throw new Error("The VPN worker returned no test result.");
  return stateResult.result;
}

function checkpointTestSelected() {
  return state.vpnTestOptions?.connections?.some(item =>
    item.connection_id === elements.vpnTestConnection.value && item.auth_method === "interactive_saml");
}

function selectedVPNProfile() {
  return state.vpnTestOptions?.connections?.find(item => item.connection_id === elements.vpnTestConnection.value);
}

function vpnSettingsChanges(profile) {
  const changes = {};
  const tunnel = elements.vpnTestTunnelType.value;
  if ((profile.checkpoint_browser || "isolated") !== elements.vpnTestBrowser.value)
    changes.checkpoint_browser = elements.vpnTestBrowser.value;
  if ((profile.tunnel_type || "ipsec") !== tunnel) changes.tunnel_type = tunnel;
  if (tunnel === "ipsec") {
    if (changes.tunnel_type || (profile.transport_type || "kernel") !== elements.vpnTestTransport.value)
      changes.transport_type = elements.vpnTestTransport.value;
    if (changes.tunnel_type || (profile.ike_version || "auto") !== elements.vpnTestIKE.value)
      changes.ike_version = elements.vpnTestIKE.value;
  }
  return changes;
}
for (const input of [elements.vpnTestTunnelType, elements.vpnTestTransport, elements.vpnTestIKE, elements.vpnTestBrowser])
input.addEventListener("change", () => {
  elements.vpnTestIPsec.hidden = elements.vpnTestTunnelType.value === "ssl";
  resetVPNTestResult();
  updateVPNTestRun();
});
elements.vpnTestBrowserSave.addEventListener("click", async () => {
  const profile = selectedVPNProfile();
  if (!checkpointTestSelected() || state.vpnTestBusy || elements.vpnTestBrowserSave.disabled) return;
  const changes = vpnSettingsChanges(profile);
  state.vpnTestBusy = true;
  updateVPNTestRun();
  const inputs = [elements.vpnTestTunnelType, elements.vpnTestTransport, elements.vpnTestIKE, elements.vpnTestBrowser, elements.vpnTestConnection, elements.vpnTestTenant];
  for (const field of inputs) field.disabled = true;
  try {
    await apiRequest('/api/v1/vpn/connections/' + encodeURIComponent(profile.connection_id),
      {method:'PATCH', headers:operatorHeaders(), body:changes});
    Object.assign(profile, changes);
    if (changes.tunnel_type === "ssl") profile.transport_type = profile.ike_version = null;
    elements.vpnTestMessage.textContent = "VPN settings saved for tests and collection.";
  } catch (error) {
    elements.vpnTestMessage.textContent = error.safeMessage || "Could not save the VPN settings.";
  } finally {
    for (const field of inputs) field.disabled = false;
    state.vpnTestBusy = false;
    updateVPNTestRun();
  }
});

function updateVPNTestRun() {
  const changed = checkpointTestSelected() &&
    Object.keys(vpnSettingsChanges(selectedVPNProfile())).length > 0;
  elements.vpnTestBrowserSave.disabled = !changed || state.vpnTestBusy;
  const port = Number(elements.vpnTestPort.value);
  elements.vpnTestRun.disabled = state.vpnTestBusy || changed
    || (checkpointTestSelected() && (port !== 22 || !state.authenticated || location.protocol !== "https:"))
    || !elements.vpnTestConnection.value
    || !elements.vpnTestDevice.value
    || !Number.isInteger(port) || port < 1 || port > 65535;
}

function renderVPNTestConnections() {
  const options = state.vpnTestOptions;
  elements.vpnTestConnection.replaceChildren(
    new Option("Select a VPN connection", ""),
    ...(options?.connections || []).map((item) => new Option(item.name, item.connection_id)),
  );
  elements.vpnTestConnection.disabled = !(options?.connections || []).length;
  renderVPNTestSites();
}

function renderVPNTestSites() {
  const connectionId = elements.vpnTestConnection.value;
  const checkpoint = checkpointTestSelected();
  elements.vpnTestBrowserGroup.hidden = !checkpoint;
  elements.vpnTestStability.checked = false;
  const profile = selectedVPNProfile();
  elements.vpnTestTunnelType.value = profile?.tunnel_type || "ipsec";
  elements.vpnTestIPsec.hidden = elements.vpnTestTunnelType.value === "ssl";
  elements.vpnTestTransport.value = profile?.transport_type || (profile?.tunnel_type === "ssl" ? "udp" : "kernel");
  elements.vpnTestIKE.value = profile?.ike_version || "auto";
  elements.vpnTestBrowser.value = selectedVPNProfile()?.checkpoint_browser || "isolated";
  if (checkpoint) elements.vpnTestPort.value = "22";
  elements.vpnTestPort.disabled = Boolean(checkpoint);
  elements.vpnTestPortHelp.textContent = checkpoint
    ? "Check Point verifies TCP port 22 without signing in to the device."
    : "Use a management port known to answer, for example SSH 22 or HTTPS 443.";
  const sites = (state.vpnTestOptions?.sites || []).filter(
    (site) => site.connection_id === connectionId,
  );
  elements.vpnTestSite.replaceChildren(
    new Option(connectionId ? "Select an assigned Site" : "Select a VPN first", ""),
    ...sites.map((site) => new Option(site.name, String(site.id))),
  );
  elements.vpnTestSite.disabled = !connectionId || sites.length === 0;
  elements.vpnTestMessage.textContent = connectionId && sites.length === 0
    ? "This VPN is not assigned to a Site yet. Assign it before testing."
    : "Choose an assigned Site and one device whose management port should answer.";
  if (checkpoint && (!state.authenticated || location.protocol !== "https:")) {
    elements.vpnTestMessage.textContent = "Sign in as an Atlas administrator over HTTPS to test Check Point.";
  }
  renderVPNTestDevices();
}

function renderVPNTestDevices() {
  const siteId = Number(elements.vpnTestSite.value);
  const devices = (state.vpnTestOptions?.devices || []).filter(
    (device) => siteId > 0 && device.site_id === siteId,
  );
  elements.vpnTestDevice.replaceChildren(
    new Option(siteId ? "Select a proof device" : "Select a Site first", ""),
    ...devices.map((device) => new Option(device.name, String(device.id))),
  );
  elements.vpnTestDevice.disabled = !siteId || devices.length === 0;
  if (siteId && devices.length === 0) {
    elements.vpnTestMessage.textContent = "The selected Site has no active device available for a connectivity test.";
  }
  resetVPNTestResult();
  updateVPNTestRun();
}

async function openVPNTest() {
  if (!requireOperatorToken()) return;
  state.vpnTestOptions = null;
  state.vpnTestBusy = false;
  resetVPNTestResult();
  renderVPNTestConnections();
  elements.vpnTestDialog.showModal();
  elements.vpnTestMessage.textContent = "Loading customers from NetBox…";
  elements.vpnTestTenant.disabled = true;
  try {
    const options = await apiRequest("/api/v1/vpn/forticlient/options", { headers: operatorHeaders() });
    elements.vpnTestTenant.replaceChildren(
      new Option("Select a customer", ""),
      ...options.tenants.map((tenant) => new Option(tenant.name, String(tenant.id))),
    );
    elements.vpnTestTenant.disabled = false;
    elements.vpnTestMessage.textContent = "Choose a customer, VPN, assigned Site and proof device.";
  } catch (error) {
    elements.vpnTestMessage.textContent = error.safeMessage || "Could not load VPN test options.";
  }
}

async function loadVPNTestOptions() {
  const tenantId = Number(elements.vpnTestTenant.value);
  state.vpnTestOptions = null;
  elements.vpnTestConnection.replaceChildren(new Option("Loading VPN connections…", ""));
  elements.vpnTestConnection.disabled = true;
  renderVPNTestSites();
  if (!tenantId) return;
  elements.vpnTestMessage.textContent = "Loading assigned Sites and devices…";
  try {
    state.vpnTestOptions = await apiRequest(
      `/api/v1/vpn/assignments/options?tenant_id=${encodeURIComponent(tenantId)}`,
      { headers: operatorHeaders() },
    );
    renderVPNTestConnections();
  } catch (error) {
    elements.vpnTestMessage.textContent = error.safeMessage || "Could not load assigned VPN targets.";
  }
}

function checkpointTestProgress(phase, cancel) {
  const titles = {
    CONNECTING: "Preparing isolated Check Point VPN",
    SSH_REQUIRED: "Open the Atlas SSH profile in Terminal",
    SSH_PAIRED: "Waiting for your paired workstation",
    SSH_WAITING: "SSH connected. Preparing sign-in",
    SSH_LINK: "Opening the identity provider",
    SSH_AUTHENTICATING: "Finish sign-in and MFA in your browser",
    AUTH_REQUIRED: "Waiting for Microsoft Entra ID",
    AUTHENTICATING: "Complete sign-in and approve MFA",
    VALIDATING_TUNNEL: elements.vpnTestTunnelType.value === "ssl" ? "Checking SSL tunnel and device route" : "Checking IPsec, Office Mode and the device route",
    STABILITY_CHECK: "Monitoring the tunnel for 10 minutes. Keep this tab open.",
    WAITING_KEEPALIVE: "Waiting for an IPsec keepalive reply (up to 40 seconds)",
    CHECKING_TARGET: "Checking TCP port 22 (up to three attempts)",
    TESTED: "Device reached",
    FAILED: "Test failed",
    CANCELLED: "Test cancelled",
    AUTH_TIMEOUT: "Authentication timed out",
    DISCONNECTING: "Disconnecting and checking cleanup",
  };
  elements.vpnTestActivityTitle.textContent = titles[phase] || "Checking the VPN";
  elements.vpnTestActivityDetail.textContent = "Atlas will close this session automatically. No device credentials are used.";
  elements.vpnTestCancel.hidden = ["DISCONNECTING", "CANCELLED", "FAILED", "AUTH_TIMEOUT", "TESTED"].includes(phase);
  elements.vpnTestCancel.onclick = cancel;
}

async function runVPNTest() {
  if (state.vpnTestBusy || elements.vpnTestRun.disabled) return;
  state.vpnTestBusy = true;
  resetVPNTestResult();
  updateVPNTestRun();
  elements.vpnTestActivity.hidden = false;
  const selectedConnection = (state.vpnTestOptions?.connections || []).find(
    (item) => item.connection_id === elements.vpnTestConnection.value,
  );
  const mfaMode = {
    external_mfa: "auto",
    external_mfa_push: "push",
    external_mfa_otp: "otp",
  }[selectedConnection?.auth_method] || "none";
  const usesMfa = mfaMode !== "none";
  const checkpoint = checkpointTestSelected();
  const inputs = [elements.vpnTestTenant, elements.vpnTestConnection, elements.vpnTestSite,
                  elements.vpnTestDevice, elements.vpnTestPort, elements.vpnTestBrowser, elements.vpnTestStability,
                  elements.vpnTestTunnelType, elements.vpnTestTransport, elements.vpnTestIKE];
  const disabled = inputs.map(input => input.disabled);
  for (const input of inputs) input.disabled = true;
  elements.vpnTestActivityTitle.textContent = usesMfa
    ? "Starting interactive MFA"
    : "Waiting for the isolated VPN worker";
  elements.vpnTestActivityDetail.textContent = usesMfa
    ? (mfaMode === "push"
      ? "Atlas is starting IKE authentication and will wait for push approval."
      : "Atlas is authenticating with the stored username and password. It will display the OTP field only after the gateway requests a code.")
    : "Atlas sent the request · 0 s elapsed. Tunnel negotiation and cleanup can take up to one minute.";
  elements.vpnTestMessage.textContent = usesMfa
    ? (mfaMode === "push"
      ? "Approve the push notification when it arrives."
      : "Wait for the gateway to send the authentication code. Atlas will then display the code field.")
    : "The worker is connecting and will disconnect automatically after the check.";
  if (checkpoint) {
    elements.vpnTestMessage.textContent = elements.vpnTestBrowser.value === "ssh"
      ? "Start SSH in the sign-in window, then complete sign-in in this browser."
      : "Check Point uses the isolated browser for sign-in and manual MFA.";
    elements.vpnTestActivityTitle.textContent = "Checking the Site assignment";
    elements.vpnTestActivityDetail.textContent = "Validating the device and management VRF in NetBox.";
  }
  const startedAt = Date.now();
  const activityTimer = window.setInterval(() => {
    const elapsed = Math.max(0, Math.floor((Date.now() - startedAt) / 1000));
    if (!usesMfa && !checkpoint) {
      elements.vpnTestActivityDetail.textContent = `Atlas sent the request · ${elapsed} s elapsed. Waiting for the worker to return a result and confirm cleanup.`;
    }
  }, 1000);
  const connectionId = elements.vpnTestConnection.value;
  const signIn = checkpoint ? openAuthenticationWindow() : null;
  try {
    const requestBody = {
      device_id: Number(elements.vpnTestDevice.value),
      target_port: Number(elements.vpnTestPort.value),
      ...(checkpoint && elements.vpnTestStability.checked ? {stability_test: true} : {}),
    };
    let result = usesMfa
      ? await runInteractiveMFATest(connectionId, requestBody)
      : await apiRequest(
        `/api/v1/vpn/connections/${encodeURIComponent(connectionId)}/test`,
        { method: "POST", headers: operatorHeaders(), body: requestBody },
      );
    if (checkpoint) {
      if (!/^[a-f0-9]{32}$/.test(result.operation_id)) throw new Error("Missing test operation");
      result = await watchAuthentication(result.operation_id, checkpointTestProgress, signIn);
    }
    renderVPNConnectivityResult(result);
  } catch (error) {
    const safeMessage = error.safeMessage || "The VPN test could not be started.";
    signIn?.fail(safeMessage);
    const errorCode = error.code || "request_failed";
    const requestReference = error.requestId ? ` Request ID: ${error.requestId}.` : "";
    elements.vpnTestResult.hidden = false;
    elements.vpnTestStatus.textContent = "Failed";
    elements.vpnTestStatus.className = "status-pill status-pill-unhealthy";
    elements.vpnTestResultTitle.textContent = "VPN test could not run";
    elements.vpnTestTunnel.textContent = "Not evaluated";
    elements.vpnTestTarget.textContent = "Not evaluated";
    elements.vpnTestAddress.textContent = "Not available";
    elements.vpnTestCleanup.textContent = "No tunnel state returned";
    const help = checkpoint ? "Check atlasctl vpn checkpoint-status." : "Check VPN worker logs for the matching request.";
    elements.vpnTestDetail.textContent = `${safeMessage}. Code: ${errorCode}.${requestReference} ${help}`;
    elements.vpnTestMessage.textContent = "The request failed before Atlas received a test result. No successful tunnel is being reported.";
  } finally {
    window.clearInterval(activityTimer);
    inputs.forEach((input, index) => { input.disabled = disabled[index]; });
    elements.vpnTestCancel.hidden = true;
    elements.vpnTestCancel.onclick = null;
    state.vpnTestBusy = false;
    state.vpnTestOTPResolve = null;
    elements.vpnTestOTP.hidden = true;
    elements.vpnTestActivity.hidden = true;
    updateVPNTestRun();
  }
}

elements.vpnTestOpen.addEventListener("click", openVPNTest);
elements.vpnTestClose.addEventListener("click", () => { if (!state.vpnTestBusy) elements.vpnTestDialog.close(); });
elements.vpnTestDialog.addEventListener("cancel", (event) => { if (state.vpnTestBusy) event.preventDefault(); });
elements.vpnTestTenant.addEventListener("change", loadVPNTestOptions);
elements.vpnTestConnection.addEventListener("change", renderVPNTestSites);
elements.vpnTestSite.addEventListener("change", renderVPNTestDevices);
elements.vpnTestDevice.addEventListener("change", updateVPNTestRun);
elements.vpnTestPort.addEventListener("input", updateVPNTestRun);
elements.vpnTestRun.addEventListener("click", runVPNTest);
elements.vpnTestOTPSubmit.addEventListener("click", submitVPNOTPInput);
elements.vpnTestOTPCode.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    submitVPNOTPInput();
  }
});
elements.prophylaxisExplorerOpen.addEventListener("click", openReportExplorer);
elements.prophylaxisExplorerClose.addEventListener("click", () => elements.prophylaxisExplorerDialog.close());
elements.prophylaxisExplorerRun.addEventListener("change", selectExplorerRun);
elements.prophylaxisExplorerReport.addEventListener("change", loadReportSummary);
elements.prophylaxisExplorerDevice.addEventListener("change", loadReportDevice);
elements.prophylaxisExplorerFilter.addEventListener("input", renderReportCommands);
elements.prophylaxisExplorerJson.addEventListener("click", downloadProtectedReport);
elements.prophylaxisExplorerText.addEventListener("click", downloadProtectedReport);

for (const input of [
  elements.credentialMode,
  elements.credentialProfile,
  elements.credentialProphylaxisEnabled,
  elements.credentialCheckIdentity,
  elements.credentialCheckFull,
  elements.credentialProphylaxisUsername,
  elements.credentialProphylaxisPassword,
  elements.credentialProphylaxisEnable,
  elements.credentialProphylaxisApiToken,
  elements.credentialFortiosApiPort,
  elements.credentialOxidizedEnabled,
  elements.credentialOxidizedUsername,
  elements.credentialOxidizedPassword,
  elements.credentialMonitoringEnabled,
  elements.credentialSnmpCommunity,
  elements.credentialReplace,
]) input.addEventListener("input", resetCredentialPlan);
elements.inventoryImportOpen.addEventListener("click", openInventoryImport);
elements.inventoryImportClose.addEventListener("click", () => {
  elements.inventoryImportDialog.close();
});
elements.inventoryExample.addEventListener("click", () => {
  elements.inventoryTable.value = [
    "Hostname\tHardware model\tManagement IP\tTenant\tSite\tPlatform",
    "BR-SW01\tC9500-48Y4C\t10.0.0.10\tacme-slovakia\tBratislava DC\tcisco-ios-xe",
  ].join("\n");
  state.inventoryPlatformOverrides = {};
  resetInventoryPlan();
  elements.inventoryTable.focus();
});
elements.inventoryClear.addEventListener("click", () => {
  elements.inventoryTable.value = "";
  elements.inventoryTenant.value = "";
  resetInventorySiteOptions();
  elements.inventoryDeviceTypeYaml.value = "";
  setInventoryDeviceTypeError();
  elements.inventoryDeviceTypeReplace.checked = false;
  state.inventoryPlatformOverrides = {};
  resetInventoryPlan();
  elements.inventoryTable.focus();
});
elements.inventoryPlanButton.addEventListener("click", planInventory);
elements.inventoryRetry.addEventListener("click", planInventory);
elements.inventoryDeviceTypeUpload.addEventListener("click", uploadInventoryDeviceType);
elements.inventoryPlatformAssign.addEventListener("click", planInventory);
elements.inventoryDeviceTypeModel.addEventListener("change", updateInventoryDeviceTypeFilename);
elements.inventoryDeviceTypeYaml.addEventListener("input", () => setInventoryDeviceTypeError());
elements.inventoryApplyConfirm.addEventListener("change", () => {
  elements.inventoryApply.disabled = state.inventoryBusy
    || !state.inventoryPlan?.apply_allowed
    || !elements.inventoryApplyConfirm.checked;
});
elements.inventoryApply.addEventListener("click", applyInventory);
elements.inventoryTable.addEventListener("input", () => {
  state.inventoryPlatformOverrides = {};
  resetInventoryPlan();
});
elements.inventoryTenant.addEventListener("change", async () => {
  state.inventoryPlatformOverrides = {};
  resetInventoryPlan();
  try {
    await loadInventoryImportSites();
  } catch (error) {
    resetInventorySiteOptions("Site list unavailable");
    toast(error.safeMessage || "Site list is unavailable for this tenant.", "error");
  }
});
elements.inventorySite.addEventListener("change", () => {
  state.inventoryPlatformOverrides = {};
  resetInventoryPlan();
});

refreshAdminSession({ prompt: true }).then(signedIn => {
  if (signedIn || location.protocol !== "https:") return loadDashboard();
});
