# Check Point integration review • d4aa1c8 • feat/collectors

Initial tree clean. Runtime activation blocked. No live customer test.

* atlas/vpn/models.py already reserves checkpoint-snx. store.py persists SQLite profiles. service.py verifies NetBox tenant, VRF and Site/device assignments. Preserve that resolution and the existing OpenBao reference. Never put Microsoft credentials in it.
* atlas/api/routes/vpn.py uses api/operator_auth.py, which accepts a local session (auth.py, OpenBao auth/local/users) or shared automation token. Neither proves permission for a specific customer. prophylaxis/run_models.py lacks a browser owner. Require explicit human session, tenant/profile grant and run ownership before any challenge.
* prophylaxis/runs.py groups devices and closes sessions in finally. vpn/prophylaxis_client.py sends bearer-authenticated requests. vpn/worker_app.py open_session only accepts OpenVPN. Fortinet tests use a separate strongSwan MFA path via worker_client.py. Keep those paths intact. collector_app.py runs the existing collector.
* static/app.js has VPN assignment, test and OTP controls. An OTP text field is unsuitable for SAML.
* install.sh and update.sh manage /opt/aricoma-atlas. bin/atlasctl deploy uses scripts/deploy_backend.py which builds a long-lived vpn-worker and vpn-collector sharing its namespace. Joining it directly would expose loopback worker services and reuse networking after a crash. There is no per-run namespace allocator here. Do not mount Docker socket in Atlas.
* Plan in order: verify engine contract offline, authorize job ownership, provision disposable isolated network with default-deny egress and collector, attach sandboxed browser via authenticated WSS, validate XFRM and approved target before releasing collection, reconcile on teardown. Existing .github/workflows/validate.yml runs unittest discovery. Preserve tests/test_vpn_worker_app.py and tests/test_vpn_test_ui.cjs.

## Engine review

[6.7.2 source](https://github.com/ancwrd1/snx-rs/tree/v6.7.2). apps/snx-rs/src/main.rs prints the challenge before binding. crates/snxcore/src/otp.rs waits 120 seconds on 127.0.0.1:7779. Never publish or proxy it. Treat stdout as secret. Do not equate printing with listener readiness. No automatic retries.

[Options](https://github.com/ancwrd1/snx-rs/blob/v6.7.2/docs/options.md) and crates/snxcore/src/tunnel/ipsec/auth.rs default to Windows even on Linux, including on metadata load failure. Require immutable readable Linux metadata and customer review of TRAC, secure_connect and machine-derived device ID before activation. Never bypass Conditional Access. Privileged VM admins can observe server-side authentication. Require customer approval of that trust boundary and unofficial client.

[Cargo.toml](https://github.com/ancwrd1/snx-rs/blob/v6.7.2/Cargo.toml) declares AGPL-3.0. Before redistribution include COPYING and notices, provide corresponding source for shipped builds and review combined distribution and modified network service obligations with counsel. [Advisories](https://github.com/ancwrd1/snx-rs/security/advisories) reviewed 2026-12-12 list service control and PKCS#11 issues through 6.6.0. This does not certify 6.7.2. For upgrades review advisories and metadata, refresh both [release](https://github.com/ancwrd1/snx-rs/releases/tag/v6.7.2) digests, rerun help, parser, isolation and VM checks.

## VM rollout and rollback • experimental only

**Do not enable on customer systems until validated on a disposable Linux VM.** No production acceptance. No customer authentication was run. Use the existing single backend process. The grant is in memory. Additional ASGI workers would need coordinated revocation. A shared operator token cannot initiate a browser. One simultaneous lease is enforced by systemd and flock. Do not raise the limit without replacing global orphan reconciliation with per-lease cleanup.

The driver uses existing SQLite columns and the reserved checkpoint-snx identifier, new ipsec and interactive_saml literals, and a conventional but unused secret_ref. No SQL migration. Registry validation verifies references only. The admin-owned /etc/atlas/checkpoint.json selects exactly one allowed login method per profile. No Microsoft secret is required. Discovery only returns that method if advertised. The registry name, ID, tenant, gateway, port, Site and VRF remain in Atlas/NetBox. SSH credentials still come from OpenBao.

### Prerequisites

* Install the reviewed revision at /opt/aricoma-atlas using the existing release process. The branch is not published by these changes. Require systemd, rootful Docker with BuildKit, iproute2, nftables, unshare, XFRM_USER, XFRM_INTERFACE and ESP support. Verify free UID/GID 12001 and 12002. Run the broker root-owned and never grant the operator a Docker socket. Docker administration is equivalent to host administration for this threat model.
* Use the [shared HTTPS ingress](site-configuration.md#enable-https-on-an-existing-lab-vm). Check DNS, CA trust and the management allowlist before login. The dedicated Atlas virtual host forwards WebSocket upgrades only for the authentication viewer. Keep backend 8081, VNC 5900 and callback 7779 private. Disable recording at intermediaries. The standalone host nginx example is only for sites without the integrated Atlas virtual host.
* Root owns /etc/atlas/checkpoint.json (0600). Copy the **example only for first install**. Replace all examples. hosts maps exact approved HTTPS authentication and asset FQDNs to current public IPv4 addresses. Documentation addresses fail validation intentionally. No wildcard, DNS override on the VM or general browser DNS. Revalidate CDN IPs and identity provider redirects before each rollout. Browser policy limits URLs and nftables limits IPs, not TLS SNI. Shared CDN addresses, browser internal pages, downloads, keyboard shortcuts, clipboard, sandbox enforcement and tenant boundaries require negative testing. Reject deployment on any escape. Never disable Chromium sandboxing. If the Docker seccomp/AppArmor policy prevents Chromium user namespaces, stop for a reviewed platform policy.
* Require approved Linux metadata, TRAC identifiers, unofficial client, remote entry of credentials, host access controls, no swap or encrypted swap, disabled core dumps and no recording. Verify deployment/backend.yaml SSH host verification configuration. The existing beta defaults do not enforce SSH host keys. The dynamic collector does not yet provision a customer known_hosts file. Do not use real device credentials until host trust has been reviewed.
* Pinning: both 6.7.2 tarballs and the [noVNC 1.6.0 source](https://github.com/novnc/noVNC/tree/v1.6.0) were hash-checked. noVNC is served locally, preserve LICENSE.txt and vendor notices, provide corresponding covered source under MPL 2.0. websockets 15.0.1. Debian packages (Chromium, Xvfb, x11vnc, socat, nftables, iproute2) use live Bookworm repositories. Lock a tested security snapshot and retain package licenses and source before distribution. Neither architecture was built here. Verify package availability, image architecture, actual help check, Chromium sandbox and kernel preflight on each.

### Commands on a test VM

Run from the installed checkout, with a configuration backup and no active jobs. The feature is off absent /etc/atlas/checkpoint-origin. Do not overwrite an existing policy.

```bash
cd /opt/aricoma-atlas
sudo atlasctl deploy
sudo install -d -m 0755 /etc/atlas
sudo test -e /etc/atlas/checkpoint.json || sudo install -m 0600 deployment/checkpoint/policy.example.json /etc/atlas/checkpoint.json
sudoedit /etc/atlas/checkpoint.json
sudoedit /etc/atlas/checkpoint-origin
sudo chmod 0644 /etc/atlas/checkpoint-origin
sudo bash deployment/checkpoint/install.sh
sudo atlasctl deploy
sudo atlasctl vpn checkpoint-status
curl -fsS http://127.0.0.1:8081/api/health
curl -fsS http://127.0.0.1:8081/api/ready
```

Set checkpoint-origin to the exact HTTPS Origin without a trailing slash. Use the Atlas URL printed by deploy, including the port when it differs from 443. The backend checks that this value matches the configured UI. Set enabled and the profile's approved flag only for an authorized lab. The install helper builds fixed role images and checks kernel support in a throwaway namespace. It does not configure nginx. On update, drain jobs, stop socket, deploy the reviewed backend, rerun the helper, then deploy again. Recheck backend image tag before upgrades. Existing update.sh does not automatically install the privileged helper.

### Test VPN before running collection

Update the backend, broker and worker together. The test uses a dedicated single-target request to the existing host service. A broker from before this change cannot validate the probe or confirm teardown. If the feature was already provisioned, drain existing jobs, update Atlas and run the following from the installed checkout.

```bash
cd /opt/aricoma-atlas
sudo bash deployment/checkpoint/install.sh
sudo atlasctl vpn checkpoint-status
```

With the Check Point profile saved and assigned to a Site, open **Test VPN** as the same approved administrator over HTTPS. Select the customer, VPN, assigned Site and one device with a management IPv4 address in the selected VRF. The host policy must list that exact address in `targets`. TCP port 22 is fixed. Click **Connect, test and disconnect**. Verify the customer, original IdP address and browser security indicators before entering credentials. Complete MFA manually. Keep the dialog open until the test finishes.

The test checks the Office Mode address, inbound and outbound XFRM state and policies, and the route. One TCP connection is bound to the tunnel and assigned address. A pass requires successful reachability and explicit cleanup confirmation from the broker. Expect the address, target, elapsed time and cleanup result in the dialog. No collector is started and no SSH credentials are used. This does not verify SSH authentication. Repeat with **Cancel test**, an expired login and an unavailable approved target. Each must fail without retries. Verify no remaining containers with `sudo atlasctl vpn checkpoint-status`.

The existing test POST returns HTTP 202 and an operation ID for this driver. The existing session-bound authentication status, cancel and WebSocket routes serve that ID. Polling stops at FINISHED. A test loses its lease after 15 seconds without an owner poll during sign-in or validation. Final results expire after 60 seconds. A missing cleanup acknowledgement is a failure even after a successful probe. Check the service on the VM before retrying. Other drivers retain their original test paths.

### Acceptance by authorized operator

1. Confirm service health, browser TLS trust and running socket. Record host routes, DNS and interface names without IPsec keys. Use an isolated test tenant with only the intended NetBox checks enabled. The existing Run Prophylaxis button processes all selected NetBox checks.
2. Sign in with the approved individual admin over HTTPS. Open **Import VPN profile** and select **Check Point Remote Access (SAML)**. Enter the gateway FQDN and port (default 443). Choose the NetBox customer and management VRF. Enter a profile name and check that the suggested connection ID matches the profile key in /etc/atlas/checkpoint.json. Choose **Discover authentication methods** and select the approved Entra ID method. Discovery verifies the single login type defined by host policy. The registry stores the connection settings without a Microsoft password. Use **Review import**, **Save profile**, then **Assign to Sites**. Verify the customer and connection are preselected, select the intended Site and review the assignment before applying it. Confirm another tenant, wrong admin and unapproved target are rejected.
3. Start Prophylaxia. Verify the customer, profile, countdown, original address bar and security indicators. Verify clipboard and prohibited navigation fail. A different browser session must not attach. Manually complete Entra login and Authenticator approval once. Never photograph the viewport.
4. Confirm the native callback and immediate viewer closure. Confirm the browser container disappears, validation completes and only then SSH begins. Check the worker namespace for snx-xfrm, Office Mode IPv4, inbound/outbound policy and state counts, and each intended route. Do not dump XFRM keys. Compare host routes and DNS to baseline. The collector accepts only SSH/22 to listed IPv4 targets. The first target receives a TCP probe. Verify actual SSH success for each device, original raw output and report processing. Confirm no second prompt within the group.
5. Check atlasctl vpn checkpoint-status after completion. No session containers or per-lease directories should remain. Check existing Fortinet tests and OpenVPN collection.
6. Repeat separately with cancellation, expiry beyond 120 s, declined MFA, Conditional Access denial, browser crash, worker death, collection failure, backend restart and update. Expect no automatic retry, no direct fallback, no subsequent collection on a failed tunnel and no residual viewer, routes or lease. Verify no sensitive data in logs. Denied policy may appear only on the provider page. Atlas cannot infer a specific rejection from an absent callback.
7. Test disallowed Origin, duplicate viewer, expired login, cross-tenant assignment, overlapping customer ranges in successive runs, denied browser access to internal services and stale cleanup on socket activation. Do not accept solely on unit test results.

Rollback while the new backend is still running: cancel active jobs, unassign Check Point profiles and export registry metadata securely. Older versions do not recognize the new enum values even for disabled records. Restore a compatible registry backup before downgrading, preserving any later inventory changes. To turn off only this integration:

```bash
sudo systemctl disable --now atlas-checkpoint.socket
sudo systemctl stop 'atlas-checkpoint@*.service'
sudo mv /etc/atlas/checkpoint-origin /etc/atlas/checkpoint-origin.disabled
sudo atlasctl deploy
sudo atlasctl vpn checkpoint-status
```

Leave shared HTTPS enabled. Remove a standalone nginx block only if it was installed separately. Keep policy backups restricted. Verify baseline routes and existing VPN operation.
