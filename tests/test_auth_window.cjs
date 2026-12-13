// Offline Atlas sign-in window lifecycle. No customer data or network calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../atlas/static/auth-browser.js'), 'utf8');

function fixture(blocked = false) {
  const elements = {};
  const doc = {querySelector(key) {
    return elements[key] ||= {replaceChildren() {}, setAttribute() {}};
  }};
  const dialog = {dataset: {}, querySelector: doc.querySelector,
    showModal() { this.open = true; this.shown = true; }, close() { this.open = false; }};
  const calls = [];
  const child = {document: doc, location: {pathname: '/static/auth-window.html', replace(url) { this.destination = url; }},
    closed: false, close() { this.closed = true; }};
  const statuses = [];
  const viewer = {
    addEventListener(event, callback) { this["on" + event] = callback; },
    disconnect() { this.stopped = true; },
  };
  child.createAuthenticationViewer = async (_, url) => {
    assert.equal(url, 'wss://atlas.example.org/api/prophylaxis/runs/abc/authentication/view');
    return viewer;
  };
  const ctx = vm.createContext({
    document: {querySelector: () => dialog}, location: {host:'atlas.example.org'},
    window: {open(url) {
      assert.equal(url, '/static/auth-window.html');
      return blocked ? null : child;
    }},
    setTimeout: fn => fn(),
    apiRequest: async (url, opts) => {
      if (opts.method) {
        calls.push(opts.method);
        return url.endsWith('/local') ? {url:'https://login.example.org/start'} : {};
      }
      const state = statuses.shift();
      assert.ok(state, 'unexpected poll');
      if (state === 'AUTHENTICATING') await viewer.onconnect();
      if (state === 'FINISHED') return {state, result: {status:'failed',
        message:'Sign-in unavailable', reason_code:'checkpoint_challenge_missing'}};
      return {state, customer:'Example', profile:'VPN', provider:'SAML'};
    },
  });
  vm.runInContext(source, ctx);
  ctx.createAuthenticationViewer = child.createAuthenticationViewer;
  const popup = ctx.openAuthenticationWindow();
  return {child, dialog, calls, elements, viewer, popup,
    async run(...states) {
      statuses.push(...states);
      return ctx.watchAuthentication('abc', () => {}, popup);
    }};
}

(async () => {
  const local = fixture();
  await local.run('CONNECTING', 'SSH_REQUIRED', 'SSH_WAITING', 'SSH_LINK', 'SSH_AUTHENTICATING',
    'VALIDATING_TUNNEL', 'FINISHED');
  assert.equal(local.child.location.destination, 'https://login.example.org/start');
  assert.deepEqual(local.calls, ['POST']);
  assert.equal(local.child.closed, false);
  assert.equal(local.viewer.onconnect, undefined);
  const paired = fixture();
  await paired.run('CONNECTING', 'SSH_PAIRED', 'SSH_WAITING', 'SSH_LINK', 'FINISHED');
  assert.equal(paired.elements['.ssh-step'].hidden, true);
  assert.equal(paired.child.location.destination, 'https://login.example.org/start');
  assert.deepEqual(paired.calls, ['POST']);
  const failed = fixture();
  await failed.run('CONNECTING', 'AUTH_REQUIRED', 'AUTHENTICATING', 'FAILED', 'FINISHED');
  assert.equal(failed.child.closed, false);
  assert.match(failed.elements.output.textContent, /checkpoint_challenge_missing/);
  assert.equal(failed.viewer.stopped, true);
  assert.deepEqual(failed.calls, ['POST']);
  failed.elements['.cancel'].onclick();
  assert.equal(failed.child.closed, true);

  const validated = fixture();
  await validated.run('AUTH_REQUIRED', 'AUTHENTICATING', 'VALIDATING_TUNNEL', 'FINISHED');
  assert.equal(validated.child.closed, true);
  assert.equal(validated.viewer.stopped, true);

  const cancelled = fixture();
  cancelled.child.close();
  await cancelled.run('CONNECTING', 'DISCONNECTING', 'FINISHED');
  assert.deepEqual(cancelled.calls, ['DELETE']);

  const blocked = fixture(true);
  assert.equal(blocked.popup, null);
  await blocked.run('AUTH_REQUIRED', 'AUTHENTICATING', 'VALIDATING_TUNNEL', 'FINISHED');
  assert.equal(blocked.dialog.shown, true);
  assert.equal(blocked.dialog.open, false);
  console.log('Atlas sign-in window lifecycle and blocked pop-up fallback passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
