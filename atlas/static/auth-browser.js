function authenticationPath(run) {
  return '/api/prophylaxis/runs/' + encodeURIComponent(run) + '/authentication';
}

// Load noVNC in the window that owns the canvas, keyboard and focus.
async function createAuthenticationViewer(viewport, url) {
  const {default:RFB} = await import('/static/novnc/core/rfb.js');
  const viewer = new RFB(viewport, url);
  viewer.scaleViewport = true;
  return viewer;
}

// Called directly from the Test VPN click, before the first API round trip.
// Only the Atlas shell is navigated to. No operation ID or SAML URL in history.
function openAuthenticationWindow() {
  let child;
  try {
    child = window.open('/static/auth-window.html', '_blank', 'popup,width=1320,height=940,resizable=yes');
    if (!child) return null;
    child.opener = null;
  } catch {
    child?.close();
    return null;
  }
  let doc;
  let failure;
  const close = () => { if (!child.closed) child.close(); };
  const ready = (async () => {
    for (let i = 0; i < 100 && !child.closed; i++) {
      try {
        if (child.location.pathname === '/static/auth-window.html' && child.createAuthenticationViewer) {
          doc = child.document;
          doc.querySelector('.cancel').onclick = close;
          return true;
        }
      } catch { return false; }
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    return false;
  })();
  return {
    ready, close,
    get closed() {
      try { return child.closed || Boolean(doc && doc !== child.document); }
      catch { return true; }
    },
    show(info, status) {
      if (!doc || this.closed) return;
      doc.querySelector('h1').textContent = [info.customer, info.profile, info.provider].join(' · ');
      doc.querySelector('output').textContent = status;
    },
    ssh(info, text) {
      this.show(info, text);
      doc.querySelector('.ssh-step').hidden = info.state !== 'SSH_REQUIRED';
      doc.querySelector('h1').textContent = [info.customer, info.profile, 'SSH'].join(' · ');
      doc.querySelector('footer').textContent = 'Only sign in on the verified identity provider page. Return to Atlas when finished.';
    },
    navigate(url) {
      if (this.closed || !url.startsWith('https://')) throw new Error('invalid_link');
      child.location.replace(url);
    },
    connect(url) {
      const viewport = doc.querySelector('.viewport');
      viewport.hidden = false;
      return child.createAuthenticationViewer(viewport, url);
    },
    async fail(message) {
      if (failure) return;
      failure = true;
      if (!await ready || this.closed) return close();
      doc.querySelector('.ssh-step').hidden = true;
      doc.querySelector('.viewport').replaceChildren();
      doc.querySelector('.viewport').hidden = true;
      doc.querySelector('h1').textContent = 'VPN sign-in stopped';
      const output = doc.querySelector('output');
      output.setAttribute('role', 'alert');
      output.textContent = message;
      doc.querySelector('.cancel').textContent = 'Close window';
      doc.querySelector('footer').textContent = 'Return to Atlas for the VPN test result.';
    },
  };
}

// A test has its own operation ID. It never submits a collection run.
async function watchAuthentication(run, onProgress = null, popup = null) {
  const testing = Boolean(onProgress);
  const path = authenticationPath(run);
  const dialog = document.querySelector('#authentication-browser');
  const viewport = dialog.querySelector('.viewport');
  const headers = testing ? {} : prophylaxisHeaders();
  let current = null;
  let cancelled = false;
  let viewerError = '';
  let disconnected = false;
  const detach = () => {
    const viewer = current;
    current = null;
    viewer?.disconnect();
    if (dialog.dataset.run !== run) return;
    delete dialog.dataset.run;
    viewport.replaceChildren();
    dialog.querySelector('.ssh-step').hidden = true;
    dialog.querySelector('.local-link').hidden = true;
    dialog.querySelector('.remote-tip').hidden = false;
    dialog.querySelector('.fullscreen').hidden = false;
    viewport.hidden = false;
    dialog.close();
  };
  const close = () => {
    detach();
    popup?.close();
    popup = null;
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
        if (info.state === 'FINISHED' && info.result) {
          if (popup && info.result.status === 'failed' && !cancelled) {
            detach();
            await popup.fail(info.result.message + (info.result.reason_code ? ' · ' + info.result.reason_code : ''));
            popup = null;
          }
          return info.result;
        }
        if (popup?.closed && ['CONNECTING','AUTH_REQUIRED','AUTHENTICATING','SSH_REQUIRED','SSH_PAIRED','SSH_WAITING','SSH_LINK'].includes(info.state)) await cancel();
        if (info.state === 'IDLE') throw new Error('test_expired');
        onProgress(info.state, cancel);
      }
      if (!cancelled && ['SSH_REQUIRED','SSH_PAIRED','SSH_WAITING','SSH_LINK'].includes(info.state)) {
        const text = info.state === 'SSH_REQUIRED' ? 'Connect to Atlas using SSH'
          : info.state === 'SSH_PAIRED' ? 'Waiting for your paired workstation…'
          : info.state === 'SSH_WAITING' ? 'Tunnel ready. Preparing your identity provider…'
          : 'Continue to your identity provider';
        if (popup && !await popup.ready) {
          if (popup.closed) { await cancel(); continue; }
          popup.close();
          popup = null;
        }
        if (popup) {
          popup.ssh(info, text);
          if (info.state === 'SSH_LINK') {
            const response = await apiRequest(path + '/local', {method:'POST', headers});
            if (cancelled) continue;
            popup.navigate(response.url);
            // The operator owns the cross-origin tab from this point.
            popup = null;
            detach();
          }
        } else {
          if (!dialog.open) {
            dialog.dataset.run = run;
            dialog.oncancel = event => { event.preventDefault(); cancel(); };
            dialog.querySelector('.cancel').onclick = cancel;
            dialog.querySelector('h2').textContent = [info.customer, info.profile].join(' · ');
            dialog.querySelector('.remote-tip').hidden = true;
            dialog.querySelector('.fullscreen').hidden = true;
            viewport.hidden = true;
            dialog.showModal();
          }
          dialog.querySelector('output').textContent = text;
          dialog.querySelector('.ssh-step').hidden = info.state !== 'SSH_REQUIRED';
          const open = dialog.querySelector('.local-link');
          open.hidden = info.state !== 'SSH_LINK';
          open.onclick = () => {
            if (!popup) popup = openAuthenticationWindow();
            if (!popup) toast('Allow pop-ups for Atlas to continue.', 'warning');
          };
        }
      } else if (!cancelled && ['AUTH_REQUIRED', 'AUTHENTICATING'].includes(info.state)) {
        const status = info.deadline
          ? 'Complete sign-in and MFA · ' + Math.max(0, Math.ceil(info.deadline - Date.now()/1000)) + ' s'
          : 'Preparing the identity provider page…';
        if (popup && !await popup.ready) {
          if (popup.closed) { await cancel(); continue; }
          popup.close();
          popup = null;
        }
        popup?.show(info, status);
        if (!current) {
          const url = 'wss://' + location.host + path + '/view';
          if (popup) {
            current = await popup.connect(url);
          } else {
            if (dialog.open && dialog.dataset.run !== run) throw new Error('viewer_busy');
            dialog.dataset.run = run;
            dialog.oncancel = event => { event.preventDefault(); cancel(); };
            dialog.querySelector('.cancel').onclick = cancel;
            dialog.querySelector('.fullscreen').onclick = () => dialog.requestFullscreen();
            dialog.querySelector('h2').textContent = [info.customer, info.profile, info.provider].join(' · ');
            if (!dialog.open) dialog.showModal();
            current = await createAuthenticationViewer(viewport, url);
          }
          if (cancelled) { close(); continue; }
          const viewer = current;
          viewer.addEventListener('connect', async () => {
            if (cancelled || current !== viewer) return;
            try {
              await apiRequest(path + '/ready', {method: 'POST', headers});
            } catch {
              if (current === viewer) viewerError = 'Atlas could not confirm sign-in viewer readiness.';
            }
          }, {once: true});
          viewer.addEventListener('disconnect', () => {
            if (current === viewer) disconnected = true;
          }, {once:true});
        } else if (disconnected || viewerError) {
          // Recheck the server state before treating transport loss as an error.
          throw {safeMessage: viewerError || 'The secure browser connection closed before sign-in completed.',
                 code: 'viewer_disconnected'};
        }
        if (dialog.dataset.run === run) dialog.querySelector('output').textContent = status;
      } else {
        detach();
        disconnected = false;
        viewerError = '';
        if (['VALIDATING_TUNNEL','WAITING_KEEPALIVE','CHECKING_TARGET','STABILITY_CHECK','TESTED','COLLECTING'].includes(info.state)) close();
        if (!testing && ['FAILED','AUTH_TIMEOUT','CANCELLED'].includes(info.state)) {
          toast('VPN authentication · ' + info.state, 'warning');
          break;
        }
      }
      await new Promise(resolve => setTimeout(resolve, 750));
    }
  } catch (error) {
    if (testing) {
      detach();
      if (popup) {
        await popup.fail(error.safeMessage || 'Atlas could not open the sign-in viewer.');
        popup = null;
      }
      await cancel();
      throw error;
    }
    await cancel();
    toast('Authentication browser unavailable.', 'warning');
  } finally { close(); }
}
