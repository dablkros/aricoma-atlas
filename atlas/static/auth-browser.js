let current;
async function watchAuthentication(run) {
  const path = '/api/prophylaxis/runs/' + encodeURIComponent(run) + '/authentication';
  const dialog = document.querySelector('#authentication-browser');
  const viewport = dialog.querySelector('.viewport');
  const close = () => {
    current?.disconnect();
    current = null;
    viewport.replaceChildren();
    dialog.close();
  };
  const cancel = async () => {
    await apiRequest(path, {method:'DELETE', headers:prophylaxisHeaders()});
    close();
  };
  dialog.oncancel = event => { event.preventDefault(); cancel(); };
  dialog.querySelector('.cancel').onclick = cancel;
  dialog.querySelector('.fullscreen').onclick = () => dialog.requestFullscreen();
  try {
    while (state.prophylaxisRun?.run_id === run &&
           ['PENDING','RUNNING'].includes(state.prophylaxisRun.status)) {
      const info = await apiRequest(path, {headers:prophylaxisHeaders()});
      if (['AUTH_REQUIRED', 'AUTHENTICATING'].includes(info.state)) {
        dialog.querySelector('h2').textContent = [info.customer, info.profile, info.provider].join(' · ');
        dialog.querySelector('output').textContent = info.state + ' · ' +
          Math.max(0, Math.ceil(info.deadline - Date.now()/1000)) + ' s';
        if (!dialog.open) {
          dialog.showModal();
          const {default:RFB} = await import('/static/novnc/core/rfb.js');
          current = new RFB(viewport, 'wss://' + location.host + path + '/view');
          current.scaleViewport = true;
          current.addEventListener('disconnect', close, {once:true});
        }
      } else {
        if (dialog.open) close();
        if (info.state === 'VALIDATING_TUNNEL') toast('Validating VPN tunnel');
        if (['FAILED','AUTH_TIMEOUT','CANCELLED'].includes(info.state)) {
          toast('VPN authentication · ' + info.state, 'warning');
          break;
        }
      }
      await new Promise(resolve => setTimeout(resolve, 750));
    }
  } catch {
    toast('Authentication browser unavailable.', 'warning');
  } finally { close(); }
}

const cpForm = document.querySelector('#checkpoint-profile');
document.querySelector('#checkpoint-open').onclick = () => cpForm.parentElement.showModal();
cpForm.oninput = () => { cpForm.querySelector('button[type=submit]').disabled = true; };
cpForm.querySelector('.discover').onclick = async () => {
  if (!cpForm.reportValidity()) return;
  const data = Object.fromEntries(new FormData(cpForm));
  const params = new URLSearchParams({profile:data.connection_id, tenant:data.tenant_id,
    gateway:data.gateway_host, port:data.gateway_port});
  try {
    const result = await apiRequest('/api/prophylaxis/runs/checkpoint/discover?' + params,
      {method:'POST'});
    cpForm.querySelector('output').textContent = 'Approved Entra ID method · ' + result.method;
    cpForm.querySelector('button[type=submit]').disabled = false;
  } catch { cpForm.querySelector('output').textContent = 'Discovery failed. Check administrator approval.'; }
};
cpForm.onsubmit = async event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(cpForm));
  try {
    await apiRequest('/api/v1/vpn/connections', {method:'POST', body:{...data,
      driver:'checkpoint-snx', vendor:'checkpoint', auth_method:'interactive_saml',
      protocol:'ipsec', secret_ref:'vpn/connections/' + data.connection_id,
      administrative_status:'enabled', allowed_prefixes:[]}});
    cpForm.parentElement.close();
    toast('Check Point profile created. Assign it to a Site.');
  } catch { toast('Profile creation failed.', 'warning'); }
};
cpForm.querySelector('.close').onclick = () => cpForm.parentElement.close();
if (location.protocol === 'https:') {
  fetch('/api/prophylaxis/runs/checkpoint/enabled')
    .then(r => r.ok ? r.json() : {})
    .then(data => { document.querySelector('#checkpoint-open').hidden = !data.enabled; })
    .catch(() => {});
}
