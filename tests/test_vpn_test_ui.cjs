// Run with Node. Exercises the VPN test picker, progress state and cleanup result.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

class Element {
  constructor() {
    this.value = ''; this.disabled = false; this.hidden = true; this.open = false;
    this.textContent = ''; this.className = ''; this.listeners = {};
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  replaceChildren(...children) { this.options = children; this.value = children[0]?.value || ''; }
  closest() { return this.table ||= {}; }
  insertRow() {
    const row = {cells:[], insertCell() { const cell = {}; this.cells.push(cell); return cell; }};
    this.options.push(row);
    return row;
  }
  showModal() { this.open = true; }
  close() { this.open = false; }
}

const ids = ['Diagnostics','Route','Counters','Probes','Stability','TunnelType','Transport','IKE','IPsec','BrowserGroup','Browser','BrowserSave','DomainReview','Domain','DomainStatus','DomainAdd','PortHelp','Cancel','OTP','OTPCode','OTPSubmit','Open','Dialog','Close','Tenant','Connection','Site','Device','Port','Run','Message',
  'Activity','ActivityTitle','ActivityDetail','Result','ResultTitle','Status','Tunnel','Target','Address','Cleanup','Detail'];
const elements = {};
for (const id of ids) elements['vpnTest' + id] = new Element();
elements.vpnTestPort.value = '22';
const state = {vpnTestOptions:null,vpnTestBusy:false};
let calls = [];
const options = {
  connections:[{connection_id:'customer-vpn',name:'Customer VPN',auth_method:'psk'}],
  sites:[{id:20,name:'DC',connection_id:'customer-vpn'}],
  devices:[{id:7,name:'SW01',site_id:20}],
};
const context = vm.createContext({
  elements, state, location: {protocol:'https:'}, Option:function(label,value){return {label,value};},
  window:{setInterval,clearInterval},
  requireOperatorToken:()=>true, operatorHeaders:()=>({}), encodeURIComponent,
  apiRequest:async (url, request) => {
    calls.push([url,request]);
    if (url.includes('/assignments/options')) return options;
    if (url.endsWith('/test') && options.connections[0].auth_method === 'interactive_saml')
      return {operation_id:'a'.repeat(32), state:'connecting'};
    if (url.endsWith('/test')) return {
      status:'passed',tunnel_established:true,target_reachable:true,
      target_ip:'10.0.0.10',target_port:22,assigned_address:'100.64.0.2',
      disconnected:true,duration_ms:1200,message:'Tunnel and target passed.',
    };
    return {tenants:[{id:1,name:'Customer'}]};
  },
});
const app = fs.readFileSync(path.join(__dirname, '../atlas/static/app.js'), 'utf8');
const start = app.indexOf('function resetVPNTestResult()');
const end = app.indexOf('elements.prophylaxisExplorerOpen.addEventListener', start);
assert.ok(start >= 0 && end > start);
vm.runInContext(app.slice(start, end), context);

(async () => {
  await vm.runInContext('openVPNTest()', context);
  assert.equal(elements.vpnTestDialog.open, true);
  elements.vpnTestTenant.value = '1';
  await vm.runInContext('loadVPNTestOptions()', context);
  elements.vpnTestConnection.value = 'customer-vpn';
  vm.runInContext('renderVPNTestSites()', context);
  assert.equal(elements.vpnTestSite.options.length, 2);
  elements.vpnTestSite.value = '20';
  vm.runInContext('renderVPNTestDevices()', context);
  assert.equal(elements.vpnTestDevice.options[1].label, 'SW01');
  elements.vpnTestDevice.value = '7';
  vm.runInContext('updateVPNTestRun()', context);
  assert.equal(elements.vpnTestRun.disabled, false);
  await vm.runInContext('runVPNTest()', context);
  assert.equal(elements.vpnTestActivity.hidden, true);
  assert.equal(elements.vpnTestStatus.textContent, 'Passed');
  assert.match(elements.vpnTestTunnel.textContent, /established/);
  assert.match(elements.vpnTestCleanup.textContent, /cleaned up/);
  assert.match(calls.at(-1)[0], /customer-vpn\/test$/);
  assert.equal(JSON.stringify(calls.at(-1)[1].body), JSON.stringify({device_id:7,target_port:22}));
  options.connections[0].auth_method = 'interactive_saml';
  elements.vpnTestPort.value = '443';
  vm.runInContext('renderVPNTestSites()', context);
  assert.equal(elements.vpnTestPort.value, '22');
  assert.equal(elements.vpnTestPort.disabled, true);
  elements.vpnTestSite.value = '20';
  vm.runInContext('renderVPNTestDevices()', context);
  elements.vpnTestDevice.value = '7';
  vm.runInContext('updateVPNTestRun()', context);
  assert.equal(elements.vpnTestRun.disabled, true);
  state.authenticated = true;
  vm.runInContext('updateVPNTestRun()', context);
  assert.equal(elements.vpnTestRun.disabled, false);
  let browser = false;
  const popup = {};
  elements.vpnTestStability.checked = true;
  const beforeTest = calls.length;
  context.openAuthenticationWindow = () => {
    assert.equal(calls.length, beforeTest);
    return popup;
  };
  context.watchAuthentication = async (id, progress, signIn) => {
    assert.equal(signIn, popup);
    assert.equal(id, 'a'.repeat(32));
    browser = true;
    progress('AUTH_REQUIRED', () => {});
    assert.equal(elements.vpnTestCancel.hidden, false);
    assert.equal(elements.vpnTestTenant.disabled, true);
    assert.match(elements.vpnTestActivityTitle.textContent, /Entra ID/);
    progress('VALIDATING_TUNNEL', () => {});
    assert.match(elements.vpnTestActivityTitle.textContent, /IPsec/);
    progress('DISCONNECTING', () => {});
    assert.equal(elements.vpnTestCancel.hidden, true);
    return {status:'passed',tunnel_established:true,target_reachable:true,
      transport_type:'udp',tunnel_interface:'snx-tun',
      target_ip:'192.0.2.1',target_port:22,assigned_address:'192.0.2.2',
      disconnected:true,duration_ms:5000,message:'TCP checked.'};
  };
  await vm.runInContext('runVPNTest()', context);
  assert.equal(browser, true);
  assert.equal(calls.at(-1)[1].body.stability_test, true);
  assert.match(elements.vpnTestTunnel.textContent, /UDP · snx-tun/);
  assert.equal(elements.vpnTestStatus.textContent, 'Passed');
  assert.equal(elements.vpnTestAddress.textContent, '192.0.2.2');
  assert.match(elements.vpnTestTarget.textContent, /192.0.2.1:22 reachable/);
  assert.equal(elements.vpnTestTenant.disabled, false);
  assert.equal(elements.vpnTestCancel.hidden, true);
  assert.equal(elements.vpnTestPort.disabled, true);
  assert.equal(calls.filter(([url]) => url.endsWith('/test')).length, 2);
  const usualAPI = context.apiRequest;
  elements.vpnTestBrowser.value = 'ssh';
  elements.vpnTestBrowser.listeners.change[0]();
  assert.equal(elements.vpnTestRun.disabled, true);
  assert.equal(elements.vpnTestBrowserSave.disabled, false);
  context.apiRequest = async (url, opts) => {
    assert.equal(url, '/api/v1/vpn/connections/customer-vpn');
    assert.equal(opts.method, 'PATCH');
    assert.equal(JSON.stringify(opts.body), '{"checkpoint_browser":"ssh"}');
  };
  await elements.vpnTestBrowserSave.listeners.click[0]();
  assert.equal(options.connections[0].checkpoint_browser, 'ssh');
  assert.equal(elements.vpnTestRun.disabled, false);
  elements.vpnTestTransport.value = 'udp';
  elements.vpnTestTransport.listeners.change[0]();
  assert.equal(elements.vpnTestRun.disabled, true);
  context.apiRequest = async (url, opts) => assert.equal(JSON.stringify(opts.body), '{"transport_type":"udp"}');
  await elements.vpnTestBrowserSave.listeners.click[0]();
  assert.equal(options.connections[0].transport_type, 'udp');
  context.apiRequest = usualAPI;
  context.probe = {status:"failed", failure_stage:"target", tunnel_established:true,
    target_ip:"192.0.2.1", target_port:22, message:"TCP refused", duration_ms:27000,
    diagnostics:{keepalive:"confirmed", attempts:["timeout","refused","refused"], rx_bytes:12, tx_bytes:34}};
  vm.runInContext("renderVPNConnectivityResult(probe)", context);
  assert.match(elements.vpnTestResultTitle.textContent, /Tunnel established/);
  assert.match(elements.vpnTestTarget.textContent, /refused/);
  assert.match(elements.vpnTestDetail.textContent, /RX 12 B · TX 34 B/);
  Object.assign(context.probe.diagnostics, {
    route:{source:"192.0.2.5", prefix:23, mtu:1400, interface:"snx-tun"},
    keepalive_replies:2, last_rtt_us:14567, input_drop:0, output_drop:1,
    measurements:[{rx_before:0,rx_after:12,tx_before:44,tx_after:78,tcp_out:2,tcp_in:0}],
  });
  vm.runInContext("renderVPNConnectivityResult(probe)", context);
  assert.match(elements.vpnTestRoute.textContent, /192.0.2.5\/23 · snx-tun · direct/);
  assert.match(elements.vpnTestCounters.textContent, /Last RTT 14.57 ms/);
  assert.deepEqual(elements.vpnTestProbes.options[0].cells.map(c => c.textContent),
                   ["1","timeout","0 → 12","44 → 78","2 \/ 0","— \/ —"]);
  context.probe.failure_stage = "tunnel";
  context.probe.diagnostics = {keepalive:"missing", attempts:[]};
  vm.runInContext("renderVPNConnectivityResult(probe)", context);
  assert.match(elements.vpnTestTarget.textContent, /Not tested/);
  context.denial = {connection_id:'customer-vpn', reason_code:'checkpoint_destination_denied',
    message:'Unapproved sign-in domain: login.example.org', disconnected:true, duration_ms:4300};
  vm.runInContext('renderVPNConnectivityResult(denial)', context);
  assert.equal(elements.vpnTestDomainReview.hidden, false);
  assert.equal(elements.vpnTestDomain.value, '');
  const updates = [];
  context.apiRequest = async (url, opts) => {
    assert.equal(url, '/api/v1/vpn/connections/customer-vpn');
    updates.push(opts);
    return {tenant_id:1,connection_id:'customer-vpn',driver:'checkpoint-snx',
      auth_method:'interactive_saml',checkpoint_auth_hosts:['id.example.org']};
  };
  elements.vpnTestDomain.value = '*.example.org';
  await vm.runInContext('addVerifiedVPNDomain()', context);
  assert.equal(updates.length, 0);
  elements.vpnTestDomain.value = 'LOGIN.example.org';
  await vm.runInContext('addVerifiedVPNDomain()', context);
  assert.equal(updates.length, 2);
  assert.equal(updates[1].method, 'PATCH');
  assert.deepEqual(JSON.parse(JSON.stringify(updates[1].body)),
    {checkpoint_auth_hosts:['id.example.org','login.example.org']});
  vm.runInContext('resetVPNTestResult()', context);
  assert.equal(elements.vpnTestDomainReview.hidden, true);
  console.log('VPN test picker, progress, result and cleanup UI passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
