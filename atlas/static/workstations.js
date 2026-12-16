(() => {
  const el = key => document.getElementById('ws-' + key);
  const dialog = el('dialog');
  const path = '/api/workstations';
  const post = (action, body) => apiRequest(path + '/' + action, {method: 'POST', body});
  let current, timer, generation = 0;
  let incoming, signed = false;
  let debugTicket;
  if (/^#atlas-debug=[a-f0-9]{64}$/.test(location.hash)) {
    debugTicket = location.hash.slice("#atlas-debug=".length);
    history.replaceState(null, "", location.pathname);
  }
  function labelBrowser(ws) {
    for (const option of document.querySelectorAll('#vpn-import-browser option[value="ssh"], #vpn-test-browser option[value="ssh"]')) {
      option.textContent = ws?.account ? 'Paired workstation · ' + (ws.name || ws.account) : 'This browser via SSH';
    }
  }
  if (location.hash.startsWith('#atlas-pair=')) {
    const params = new URLSearchParams(location.hash.slice('#atlas-pair='.length));
    incoming = {key: params.get('key'), proof: params.get('proof')};
    history.replaceState(null, '', location.pathname);
  }
  function show(view) {
    for (const id of ['summary', 'form', 'install', 'review']) el(id).hidden = view !== id;
    if (view !== 'install') {
      clearTimeout(timer);
      el('code').textContent = '';
    }
  }
  function message(text, error = false) {
    el('message').hidden = !text;
    el('message').classList.toggle('error', error);
    el('message').textContent = text;
  }
  async function run(task) {
    const id = ++generation;
    const valid = () => generation === id && dialog.open;
    const buttons = dialog.querySelectorAll('button:not(.dialog-close)');
    buttons.forEach(b => b.disabled = true);
    message('Checking workstation…');
    try {
      await task(valid);
    } catch (error) {
      if (valid()) message(error.safeMessage || 'Could not complete the workstation request.', true);
    } finally {
      if (valid()) buttons.forEach(b => b.disabled = false);
    }
  }
  async function refresh(valid, notice = '') {
    const ws = await apiRequest(path);
    if (!valid()) return;
    current = ws;
    labelBrowser(ws);
    show('summary');
    el('name').textContent = ws.name || ws.account || 'No paired workstation';
    el('operator').textContent = 'Atlas operator · ' + ws.admin;
    el('endpoint').textContent = ws.host ? ws.host + ' · SSH port ' + ws.port : '';
    el('seen').textContent = ws.seen ? 'Last verified · ' + new Date(ws.seen * 1000).toLocaleString() : '';
    el('status').textContent = !ws.account ? 'Not paired' : ws.online ? 'Connected' : 'No response';
    el('status').className = 'status-pill status-pill-' + (ws.online ? 'healthy' : ws.account ? 'degraded' : 'neutral');
    el('test').hidden = el('revoke').hidden = !ws.account;
    el('new').hidden = !ws.ready;
    el('new').textContent = ws.account ? 'Change endpoint' : 'Pair new workstation';
    if (!ws.ready) message('The VM needs the restricted SSH policy. Ask the VM administrator to run sudo /usr/local/lib/atlas-workstations/enable.py and verify a new SSH login.', true);
    else message(notice || (ws.account && !ws.online ? 'Check the LaunchAgent and the server key. Retry after any active sign-in finishes.' : ''));
  }
  function open(claim) {
    show('');
    dialog.showModal();
    run(async valid => {
      if (!claim) return refresh(valid);
      const review = await post('claim', claim);
      if (!valid()) return;
      show('review');
      message('');
      el('review-name').textContent = review.name;
      el('review-host').textContent = review.host + ' · SSH port ' + review.port;
      el('fingerprint').textContent = review.fingerprint;
    });
  }
  window.syncWorkstations = signedIn => {
    el('settings').hidden = !signedIn || location.protocol !== 'https:';
    if (!signedIn && dialog.open) dialog.close();
    if (!signedIn) labelBrowser(null);
    if (!signed && signedIn && !incoming && location.protocol === 'https:') {
      const initial = generation;
      apiRequest(path + '/selection').then(ws => {
        if (signed && initial === generation) labelBrowser(ws);
      }).catch(() => {});
    }
    signed = signedIn;
    if (signedIn && debugTicket && location.protocol === 'https:') {
      const ticket = debugTicket;
      debugTicket = null;
      if (window.confirm("Continue the VPN diagnostic session you started in atlasctl on this paired Mac?")) {
        apiRequest("/api/v1/vpn/debug/claim", {method:"POST", body:{ticket}})
          .then(result => location.replace(result.url))
          .catch(() => toast("Sign-in unavailable. Check your Atlas account and the terminal session.", "warning"));
      }
    }
    if (signedIn && incoming) {
      const claim = incoming;
      incoming = null;
      open(claim);
    }
  };
  el('settings').onclick = () => open(null);
  el('close').onclick = () => dialog.close();
  dialog.onclose = () => { generation++; show(''); current = null; };
  el('new').onclick = () => {
    show('form');
    message('');
    el('label').value = current.name || '';
    el('host').value = current.host || location.hostname;
    el('port').value = current.port || 22;
    el('label').focus();
  };
  el('back').onclick = el('test').onclick = el('restart').onclick = () => run(valid => refresh(valid));
  el('form').onsubmit = event => {
    event.preventDefault();
    run(async valid => {
      const data = await post('begin', {name: el('label').value.trim(), host: el('host').value.trim().toLowerCase(), port: Number(el('port').value)});
      if (!valid()) return;
      show('install');
      message('');
      el('code').textContent = data.code;
      el('hostkey').textContent = data.fingerprint;
      el('expiry').textContent = 'Valid for five minutes in this browser session.';
      timer = setTimeout(() => {
        show('form');
        message('The pairing code expired. Generate a new code and download the new installer.', true);
      }, 300000);
    });
  };
  el('copy').onclick = async () => {
    try { await navigator.clipboard.writeText(el('code').textContent); message('Pairing code copied.'); }
    catch { message('Select the code and copy it manually.', true); }
  };
  el('approve').onclick = () => run(async valid => {
    await post('approve', {fingerprint: el('fingerprint').textContent});
    if (valid()) await refresh(valid, 'Approved. Return to Terminal and press Return to activate the agent. Then test the connection here.');
  });
  el('revoke').onclick = () => {
    if (!window.confirm('Revoke this workstation and disconnect its SSH session?')) return;
    run(async valid => {
      await post('revoke', {account: current.account});
      if (valid()) await refresh(valid, 'Registration revoked. Stop the LaunchAgent on the Mac to end retries.');
    });
  };
})();
