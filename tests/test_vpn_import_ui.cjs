// Run with Node. Exercises import state without a browser or network.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

class Element {
  constructor() {
    this.value = ''; this.dataset = {}; this.files = []; this.disabled = false;
    this.hidden = true; this.open = false; this.checked = false;
    this.attributes = {}; this.listeners = {};
    this.classList = { toggle: () => {} };
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  replaceChildren(...children) { this.options = children; this.value = children[0]?.value || ''; }
  get selectedOptions() { return this.options.filter(option => option.value === this.value); }
  async emit(event) { for (const fn of this.listeners[event] || []) await fn(); }
  setAttribute(k, v) { this.attributes[k] = v; }
  removeAttribute(k) { delete this.attributes[k]; }
  focus() { this.focused = true; }
  showModal() { this.open = true; }
  close() { this.open = false; for (const fn of this.listeners.close || []) fn(); }
}
const nodes = new Map();
const document = { querySelector(selector) { if (!nodes.has(selector)) nodes.set(selector, new Element()); return nodes.get(selector); } };
const select = id => document.querySelector('#vpn-import-' + id);
let settlePlan;
let requestCount = 0;
let payload;
let assigned;
let enabled = true;
let method = 'vpn_example';
const calls = [];
const state = {authenticated: true};
const location = {protocol: 'https:'};
const context = vm.createContext({
  state, location, URLSearchParams, document, Option: function(label, value) { return { label, value }; },
  requireOperatorToken: () => true, operatorHeaders: () => ({}),
  openVPNAssignment: values => { assigned = values; },
  apiRequest: async (url, options) => {
    calls.push({url, options});
    if (url.endsWith('/checkpoint/enabled')) return {enabled};
    if (url.includes('/checkpoint/discover?') && method === 'fail')
      throw {code:'checkpoint_dns_failed', safeMessage:'DNS failed.', requestId:'sample-id'};
    if (url.includes('/checkpoint/discover?')) return {methods: method ? ['vpn_first', method] : []};
    if (url.endsWith('/connections')) return options.body;
    if (url.endsWith('/plan')) {
      requestCount++; payload = options.body;
      return await new Promise(resolve => { settlePlan = resolve; });
    }
    if (url.endsWith('/apply')) return {connection_id:'vpn-viena',tenant_id:1};
    return {tenants:[{id:1,name:'Example'}],vrfs:[
      {id:30,tenant_id:1,name:'Management'}, {id:31,tenant_id:2,name:'Other'}]};
  },
});
const app = fs.readFileSync(path.join(__dirname, '../atlas/static/app.js'), 'utf8');
const start = app.indexOf('// VPN profile import never');
const end = app.indexOf('elements.vpnAssignmentOpen.addEventListener', start);
assert.ok(start >= 0 && end > start);
vm.runInContext(app.slice(start, end), context);

(async () => {
  select('dialog').open = true;
  select('profile').value = 'VPN_Viena';
  vm.runInContext('suggestVPNConnectionDetails()', context);
  assert.equal(select('id').value, 'vpn-viena');
  assert.equal(select('name').value, 'VPN_Viena');
  select('tenant').value = '1'; select('vrf').value = '30';
  select('username').value = 'person'; select('password').value = 'secret';
  select('mfa').value = 'otp';
  select('replace').checked = true;
  vm.runInContext("vpnImport.data = 'ZW5jb2RlZA=='", context);
  select('id').value = 'minedu-VPN';
  await vm.runInContext('planVPNImport()', context);
  assert.equal(requestCount, 0);
  assert.equal(select('advanced').open, true);
  assert.equal(select('id').attributes['aria-invalid'], 'true');
  assert.match(select('message').textContent, /lowercase/);
  select('id').value = 'minedu-vpn';
  const promise = vm.runInContext('planVPNImport()', context);
  assert.equal(select('activity').hidden, false);
  assert.equal(select('plan').disabled, true);
  assert.deepEqual(Array.from(payload.allowed_prefixes), []);
  assert.equal(payload.mfa_mode, 'otp');
  assert.equal(payload.external_mfa, false);
  assert.equal(payload.replace_existing, true);
  assert.equal(payload.fct_payload_base64, null);
  settlePlan({tenant_id:1,management_vrf_id:30,gateway:'vpn.example',port:500,network_id:11,
    profile_type:'ipsec-ikev2',fct_payload_status:'not_supplied',fct_payload_size:null,
    fct_payload_sha256:null,allowed_prefixes:[],external_mfa:true,
    mfa_mode:'otp',replace_existing:true,registry_action:'create',secret_action:'create',
    apply_allowed:true,plan_hash:'a'.repeat(64)});
  await promise;
  assert.equal(select('activity').hidden, true);
  assert.equal(select('apply').disabled, false);
  await vm.runInContext('applyVPNImport()', context);
  assert.equal(select('assign').hidden, false);
  assert.equal(select('password').value, '');
  assert.equal(select('mfa').value, 'none');
  assert.equal(select('replace').checked, false);
  assert.match(select('message').textContent, /not been connected/);
  select('dialog').close();
  await select('open').emit('click');
  select('format').value = 'windows-xml';
  await select('format').emit('change');
  assert.equal(select('export-password-group').hidden, false);
  select('password').value = 'previous-password';
  select('export-password').value = 'previous-export';
  select('replace').checked = true;
  select('format').value = 'checkpoint-snx';
  const before = calls.length;
  location.protocol = 'http:';
  await select('format').emit('change');
  assert.match(select('message').textContent, /HTTPS/);
  assert.equal(select('discover').disabled, true);
  location.protocol = 'https:';
  state.authenticated = false;
  await select('format').emit('change');
  assert.match(select('message').textContent, /administrator/);
  assert.equal(calls.length, before);
  state.authenticated = true;
  enabled = false;
  await select('format').emit('change');
  assert.equal(select('discover').disabled, true);
  assert.match(select('message').textContent, /unavailable/);
  enabled = true;
  await select('format').emit('change');
  for (const id of ['file-group','profile-group','login','replace-row','export-password-group','fct-group'])
    assert.equal(select(id).hidden, true, id);
  assert.equal(select('password').value, '');
  assert.equal(select('export-password').value, '');
  assert.equal(select('saml').hidden, false);
  assert.equal(select('discover').disabled, false);
  assert.equal(select('plan').disabled, true);
  assert.equal(select('port').value, '443');
  select('tenant').value = '1';
  await select('tenant').emit('change');
  assert.deepEqual(Array.from(select('vrf').options, x => x.value), ['', '30']);
  select('vrf').value = '30';
  select('name').value = 'Example VPN';
  await select('name').emit('input');
  assert.equal(select('id').value, 'example-vpn');
  const startDiscovery = calls.length;
  select('gateway').value = 'https://vpn.example.org';
  await select('discover').emit('click');
  assert.equal(select('gateway').attributes['aria-invalid'], 'true');
  select('gateway').value = 'VPN.Example.org';
  select('port').value = '65536';
  await select('discover').emit('click');
  assert.equal(select('port').attributes['aria-invalid'], 'true');
  assert.equal(calls.length, startDiscovery);
  select('port').value = '443';
  select('ipv4').value = '256.0.1.1';
  await select('discover').emit('click');
  assert.equal(select('ipv4').attributes['aria-invalid'], 'true');
  assert.equal(calls.length, startDiscovery);
  select('ipv4').value = '';
  method = 'fail';
  await select('discover').emit('click');
  assert.match(select('message').textContent, /DNS failed.*sample-id/);
  method = '';
  await select('discover').emit('click');
  assert.equal(select('method').disabled, true);
  assert.equal(select('apply').disabled, true);
  method = 'vpn_example';
  const review = async () => {
    await select('discover').emit('click');
    assert.equal(calls.at(-1).options.method, 'POST');
    assert.equal(calls.at(-1).url, '/api/prophylaxis/runs/checkpoint/discover?profile=example-vpn&tenant=1&gateway=vpn.example.org&port=443' +
      (select('ipv4').value ? '&gateway_ipv4=8.8.8.8' : ''));
    assert.equal(select('method').options[2].value, method);
    assert.equal(select('plan').disabled, true);
    select('method').value = method;
    await select('method').emit('change');
    assert.equal(select('plan').disabled, false);
    await select('plan').emit('click');
    assert.match(select('review').textContent, /Management.*vpn.example.org:443.*vpn_example/);
    assert.equal(select('apply').disabled, false);
  };
  await review();
  assert.match(select('review').textContent, /Automatic DNS/);
  assert.equal(select('browser').value, 'isolated');
  assert.equal(select('transport').value, 'udp');
  assert.equal(select('tunnel').value, 'ssl');
  assert.equal(select('ipsec').hidden, true);
  assert.match(select('review').textContent, /Check Point SSL/);
  const ssl = vm.runInContext('vpnImportPayload()', context);
  assert.equal(ssl.tunnel_type, 'ssl');
  assert.equal(ssl.protocol, 'ssl-vpn');
  assert.equal(ssl.transport_type, undefined);
  assert.equal(ssl.ike_version, undefined);
  select('tunnel').value = 'ipsec';
  await select('tunnel').emit('change');
  assert.equal(select('ipsec').hidden, false);
  assert.equal(select('apply').disabled, true);
  select('browser').value = 'ssh';
  await select('browser').emit('change');
  assert.equal(select('apply').disabled, true);
  select('ipv4').value = '8.8.8.8';
  for (const id of ['ipv4','gateway','port','tenant','vrf','id']) {
    await select(id).emit('input');
    assert.equal(select('apply').disabled, true, id);
    assert.equal(select('method').value, '', id);
    await review();
  }
  assert.match(select('review').textContent, /Manual IPv4 8.8.8.8/);
  select('auth-hosts').value = '*.example.org';
  await select('auth-hosts').emit('input');
  assert.equal(select('apply').disabled, true);
  await select('plan').emit('click');
  assert.equal(select('auth-hosts').attributes['aria-invalid'], 'true');
  select('auth-hosts').value = 'Login.Example.org, login.example.org';
  await select('auth-hosts').emit('input');
  await select('plan').emit('click');
  assert.match(select('review').textContent, /login.example.org/);
  await select('apply').emit('click');
  assert.equal(calls.at(-1).url, '/api/v1/vpn/connections');
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1).options.body)), {
    connection_id:'example-vpn', name:'Example VPN', tenant_id:1, management_vrf_id:30,
    allowed_prefixes:[], driver:'checkpoint-snx', vendor:'checkpoint', protocol:'ipsec', tunnel_type:'ipsec', transport_type:'udp', ike_version:'auto',
    gateway_host:'vpn.example.org', gateway_port:443, auth_method:'interactive_saml',
    administrative_status:'enabled', secret_ref:'vpn/connections/example-vpn',
    checkpoint_browser:'ssh', checkpoint_gateway_ipv4:'8.8.8.8', checkpoint_login:'vpn_example', checkpoint_auth_hosts:['login.microsoftonline.com','aadcdn.msauth.net','aadcdn.msftauth.net','login.example.org'],
  });
  assert.equal(calls.slice(startDiscovery).some(({url}) => url.includes('/forticlient/')), false);
  await select('assign').emit('click');
  assert.equal(assigned.connectionId, 'example-vpn');
  assert.equal(assigned.tenantId, 1);
  assert.equal(select('format').value, 'openvpn-config');
  assert.equal(select('login').hidden, false);
  assert.equal(select('file').accept, '.ovpn');
  assert.equal(select('gateway').value, '');
  assert.equal(select('saml').hidden, true);
  console.log('VPN import, Check Point discovery, credential isolation and Site handoff passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
