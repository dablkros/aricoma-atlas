function authenticationPath(run) {
  return '/api/prophylaxis/runs/' + encodeURIComponent(run) + '/authentication';
}

// A test has its own operation ID. It never submits a collection run.
async function watchAuthentication(run, onProgress = null) {
  const testing = Boolean(onProgress);
  const path = authenticationPath(run);
  const dialog = document.querySelector('#authentication-browser');
  const viewport = dialog.querySelector('.viewport');
  const headers = testing ? {} : prophylaxisHeaders();
  let current = null;
  let cancelled = false;
  const close = () => {
    if (dialog.dataset.run !== run) return;
    delete dialog.dataset.run;
    current?.disconnect();
    current = null;
    viewport.replaceChildren();
    dialog.close();
  };
  const cancel = async () => {
    if (cancelled) return;
    cancelled = true;
    close();
    try {
      await apiRequest(path, {method:'DELETE', headers});
    } catch {
      toast('Cancellation could not be confirmed. Check the VPN worker.', 'warning');
    }
  };
  try {
    while (testing || (state.prophylaxisRun?.run_id === run &&
           ['PENDING','RUNNING'].includes(state.prophylaxisRun.status))) {
      const info = await apiRequest(path, {headers});
      if (testing) {
        if (info.state === 'FINISHED' && info.result) return info.result;
        if (info.state === 'IDLE') throw new Error('test_expired');
        onProgress(info.state, cancel);
      }
      if (!cancelled && ['AUTH_REQUIRED', 'AUTHENTICATING'].includes(info.state)) {
        if (!dialog.open) {
          dialog.dataset.run = run;
          dialog.oncancel = event => { event.preventDefault(); cancel(); };
          dialog.querySelector('.cancel').onclick = cancel;
          dialog.querySelector('.fullscreen').onclick = () => dialog.requestFullscreen();
          dialog.querySelector('h2').textContent = [info.customer, info.profile, info.provider].join(' · ');
          dialog.showModal();
          const {default:RFB} = await import('/static/novnc/core/rfb.js');
          if (cancelled) continue;
          current = new RFB(viewport, 'wss://' + location.host + path + '/view');
          current.scaleViewport = true;
          current.addEventListener('connect', async () => {
            if (cancelled || dialog.dataset.run !== run) return;
            try {
              await apiRequest(path + '/ready', {method: 'POST', headers});
            } catch {
              await cancel();
              toast('Could not confirm authentication viewer readiness.', 'warning');
            }
          }, {once: true});
          current.addEventListener('disconnect', close, {once:true});
        }
        if (dialog.dataset.run === run) {
          dialog.querySelector('output').textContent = info.state + ' · ' +
            (info.deadline ? Math.max(0, Math.ceil(info.deadline - Date.now()/1000)) + ' s' : 'Preparing sign-in');
        }
      } else {
        close();
        if (!testing && ['FAILED','AUTH_TIMEOUT','CANCELLED'].includes(info.state)) {
          toast('VPN authentication · ' + info.state, 'warning');
          break;
        }
      }
      await new Promise(resolve => setTimeout(resolve, 750));
    }
  } catch (error) {
    if (testing) {
      await cancel();
      throw error;
    }
    toast('Authentication browser unavailable.', 'warning');
  } finally { close(); }
}
