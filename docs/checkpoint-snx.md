# Check Point dynamic runtime

The Atlas administrator creates the customer VPN profile in **Import VPN profile**,
selects its discovered SAML method, reviews the authentication domains, saves it
and assigns it to a NetBox Site. Test VPN and Prophylaxia resolve authorized
management targets through the existing registry and NetBox integration.
No per-customer `/etc/atlas/checkpoint.json` is required.

## CLI import and testing without Atlas HTTPS

On an existing Ubuntu Atlas lab VM (including ARM64), use an ordinary SSH
operator login with sudo. The deployment still needs its configured NetBox,
OpenBao and other service dependencies. No Atlas UI hostname, Atlas CA
installation on the Mac or workstation enrollment is required for manual SSH.
The VPN gateway and identity provider still require valid HTTPS.

From the updated source checkout on the VM, enable the mode once.

    sudo ATLAS_CHECKPOINT_CLI=1 ATLAS_CHECKPOINT_SSH_USER="$USER" ./update.sh
    sudo atlasctl vpn checkpoint-status
    sudo atlasctl vpn import checkpoint

The root-owned cli-only flag and SSH login persist across updates.
Use sudo ATLAS_CHECKPOINT_CLI=0 ./update.sh to disable CLI-only mode.
With the flag set, atlasctl vpn debug uses direct Check Point sign-in even
when Atlas HTTPS is already configured. Web sessions retain their HTTPS
origin and browser protections. Without the flag, CLI debug on an HTTPS
deployment uses the paired workstation and a one-time Atlas link.
With CLI-only enabled, deployment builds the native worker image and connects
the backend to the broker. The backend must listen on 127.0.0.1:8081.
Collection and the browser UI still require Atlas HTTPS.

Choose the local NetBox tenant and its management VRF. Enter a unique profile
ID, gateway FQDN and optional verified IPv4 override. Select an exact discovered
SAML method. Explicitly approve any extra login domains after verifying them.
Press Enter for SSL or type ipsec for IPsec with UDP and automatic IKE by default.
Review the profile and type CREATE.
This creates a registry record without replacing any existing profile.
Review the Site's current connection before typing ASSIGN. This changes the
Site in NetBox. If needed, resume later with sudo atlasctl vpn assign CONNECTION_ID.

    sudo atlasctl vpn debug CONNECTION_ID

Select the proof device on this VM. When SSH_REQUIRED appears, open a second
terminal on the Mac. Replace operator@arm-vm.example.org with the authorized
login and verified VM hostname. Check the SSH host key independently first.
Use a free local port 7779 and no other SSH forwarding configuration.

    ssh -F /dev/null -T -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes \
      -L 127.0.0.1:7779:/run/atlas-checkpoint/ssh/callback operator@arm-vm.example.org \
      /usr/bin/python3 -I /usr/local/lib/atlas-checkpoint/ssh_session.py

The VM must allow local stream-local forwarding. If workstation bindings
already exist, only the registered agent can attach. In that case skip the
second terminal and leave the paired agent running.
Open the one-time Check Point URL printed by the first terminal on the same
Mac. Complete Entra sign-in and any MFA. Keep the link private and avoid
recording the terminal. Only the CLI session that started the job can retrieve
the validated URL once. After DEBUG_READY use the commands below.

## Manual comparison on the Atlas VM

Deploy the updated backend, host broker, CLI and rebuilt worker together.
Select the paired workstation in the Check Point profile and save it.
Leave the paired Mac online. Use an interactive terminal on the Ubuntu VM.

    sudo atlasctl vpn debug CONNECTION_ID

Use the saved connection ID and select the assigned NetBox device by numeric ID.
Alternatively append --device-id ID. The backend checks the Site, tenant, VRF
and device before starting a disposable worker. Only one session can run.
When direct CLI mode is disabled, open the one-time Atlas link on the paired Mac,
confirm the session as the same Atlas administrator and complete the usual
identity provider sign-in. Keep the link private.

After DEBUG_READY, enter these commands one at a time and wait for each result.

    status
    nc
    tcp
    status
    quit

The nc command runs OpenBSD netcat with numeric addresses, zero I/O mode
and a six-second timeout. It uses the worker's routing table. The tcp command
runs the Atlas Python probe bound to the tunnel interface and Office Mode IP.
Both use the same authorized device on TCP port 22 without an SSH login.
The worker firewall remains active. A connected result confirms a TCP
connection only. nc_failed means netcat exited unsuccessfully. It does
not identify a particular cause. Compare measurements by method and attempt.
For an optional device login check, enter only the word ssh at the debug
prompt on the Ubuntu VM. This is separate from the Mac callback. Obtain the
device SSH host key SHA256 fingerprint independently from the administrator
beforehand. Verify the displayed key against that trusted value and enter the
trusted fingerprint including SHA256:. Press Enter to cancel on any mismatch.
Enter the device username and password at the prompts within 90 seconds.
The password prompt disables echo. Never put credentials on the command line.
The CLI passes them to the disposable worker over a one-use local Unix socket.
Atlas does not save them to OpenBao, the profile or diagnostic logs.

A TCP timeout, refusal or unreachable result precedes SSH authentication.
ssh_handshake_failed indicates TCP connected but SSH negotiation failed.
ssh_authenticated confirms password authentication only. ssh_auth_failed
includes incomplete authentication. ssh_password_unsupported indicates the
server rejected this method. ssh_cancelled means the credential exchange
was cancelled. The check opens no SSH channel and runs no device commands.
Only one ssh check is allowed per debug session, including failures.
This console has no shell, arbitrary destinations or collector access.

The worker accepts six probes total over a ten-minute diagnostic window.
Exit with quit or Ctrl+C and check for cleanup confirmation. If the CLI
stops polling for more than 15 seconds, the backend requests cancellation.
If cleanup is uncertain, check sudo atlasctl vpn checkpoint-status.
The backend logs the sanitized results under checkpoint debug finished.

### Diagnosing a 56-byte RX increase

After rebuilding the worker, the following optional Linux self-test runs in
an offline Docker namespace. It injects two synthetic ICMP errors into a
temporary TUN and checks that only one quotes the selected TCP port.

    sudo bash /opt/aricoma-atlas/deployment/checkpoint/verify_debug.sh

Each nc or tcp result contains packet deltas for that probe. Status includes
totals since route validation. Missing counters mean unavailable measurements.
The categories overlap. Do not add them together.

- rx56 counts individual IPv4 packets with total length 56 on tunnel input.
  A 56-byte RX delta alone can also represent multiple packets.
- rx56_tcp, rx56_udp and rx56_icmp classify those packets before input filtering.
  rx56_drop and rx56_icmp_drop count those reaching the final drop.
- icmp_TYPE_CODE and icmp56_TYPE_CODE identify observed IPv4 ICMP types
  0, 3, 5, 8, 11 and 12 with common codes. Zero buckets are omitted.
  Type 3 code 13 indicates administrative prohibition. Code 4 indicates
  fragmentation needed. See the [IANA registry](https://www.iana.org/assignments/icmp-parameters/icmp-parameters.xhtml).
- rx56_icmp_quotes_target checks an ICMP error for a quoted IPv4 TCP packet
  addressed to the approved device on port 22, with standard 20-byte IPv4
  header and zero fragment offset. A match does not identify the firewall
  or prove which connection generated the error.
- tcp_syn_out, tcp_synack_in, tcp_rst_in and tcp_drop cover the selected target.
  nat_t_in/out count UDP/4500 traffic with the gateway, including non-ESP traffic.
  keepalive_in/out count UDP/18234 with the negotiated peer. keepalive_drop
  counts worker output drops to UDP/18234. Only keepalive_replies confirms
  client processing. When traffic_last_known is true the interface went away
  or stats became unreadable and byte totals use the last valid sample.

Only numeric counts are recorded by these rules. No payload, packet log
or change to the worker accept policy is required.

## Tunnel and transport

The web and CLI import forms default new Check Point SAML profiles to SSL
(protocol ssl-vpn, tunnel_type ssl). Existing profiles keep their saved settings.
Selecting IPsec during import defaults to UDP and automatic IKE.
Registry migration v5 records the prior
kernel setting on legacy IPsec rows. To try UDP on an existing connection, open
**Test VPN**, select **IPsec**, choose **UDP – Userspace TUN**, leave IKE on **Auto** and select
**Save VPN settings**. This affects tests and collection. Re-import is unnecessary.
Explicit transport choices persist through unrelated profile edits. The PATCH
endpoint also accepts transport_type alone. SSL uses protocol ssl-vpn and
tunnel_type ssl. Switching to SSL clears IPsec options and omits both arguments.

The accepted IPsec modes are udp, tcpt, kernel and auto. Auto delegates selection
to snx-rs 6.7.2, including its native negotiation behavior. Atlas never retries
with another transport. IKE accepts auto, 1 or 2. The worker reports the actual
client choice and observed interface through transport_type and tunnel_interface.
UDP and TCPT use snx-tun, kernel uses snx-xfrm and SSL uses snx-tun.
The reported 69-second standalone UDP run is preliminary. The original kernel
failure is unconfirmed.

Only the worker gets /dev/net/tun with read/write access for UDP, TCPT, Auto or
SSL. The Runtime Manager checks the host device before creating the network.
The worker checks TUNGETFEATURES before discovery for a connection job.
The browser and collector receive no TUN device. The client reports the selected
IPsec peer before keepalives begin. Only worker UID 0 may send UDP/18234 to that
peer on the selected tunnel. See [snx-rs 6.7.2 keepalive](https://github.com/ancwrd1/snx-rs/blob/v6.7.2/crates/snxcore/src/tunnel/ipsec/keepalive.rs)
and [transport options](https://github.com/ancwrd1/snx-rs/blob/v6.7.2/apps/snx-rs/src/cmdline.rs).

### Switch one saved profile to SSL

Use an idle profile. Check the tenant, Site, VRF, approved gateway FQDN, port,
IPv4 override, SAML method, browser and permitted sign-in domains first. An
identity provider redirect may use a different name from the VPN gateway.
Record the current tunnel, transport and IKE settings for rollback. The command
changes only those settings and the corresponding registry protocol. It does
not change the gateway or create another profile.

    sudo atlasctl login
    sudo atlasctl vpn show CONNECTION_ID
    sudo atlasctl vpn resolve --device-id DEVICE_ID
    sudo atlasctl vpn set-tunnel CONNECTION_ID ssl
    sudo atlasctl vpn show CONNECTION_ID
    sudo atlasctl vpn debug CONNECTION_ID --device-id DEVICE_ID

Type APPLY only after checking the preview. The authenticated registry PATCH
sets ssl-vpn and ssl and clears both IPsec fields. Debug requires SSH sign-in.
Follow the Mac callback steps above when SSH_REQUIRED appears. At DEBUG_READY
run status, nc, tcp and status. Expect transport ssl, snx-tun, a valid source
IPv4 address and a route to the selected device. The IPsec keepalive field is
not_applicable. SSL still uses the client's own connection monitoring.
Require connected on TCP/22. Run ssh once with a verified host fingerprint and
authorized device credentials. Require ssh_authenticated. Finish with quit.

On the HTTPS deployment, repeat the profile checks against its own registry
and NetBox IDs. Run Test VPN with the ten-minute stability option. Both TCP
checks must pass. Run Prophylaxis separately with only the approved scope
enabled and verify the F5 report. CLI-only deployment builds only the worker.
A debug session never starts a collector. Confirm cleanup after each run.

    sudo atlasctl vpn checkpoint-status
    sudo docker ps -a --filter label=org.aricoma.atlas.checkpoint
    sudo docker network ls --filter label=org.aricoma.atlas.checkpoint
    ip -4 rule show
    ip -4 route show table all

Compare host routes and rules with the baseline taken before testing. The
disposable tunnel lives only in the worker namespace. Verify removal of the
job's containers and network. Review sanitized backend and prophylaxis logs.

To roll back a previous UDP profile with automatic IKE, run the following and
confirm APPLY. Substitute the actual previous transport and IKE settings.

    sudo atlasctl vpn set-tunnel CONNECTION_ID ipsec --transport udp --ike-version auto

### F5 collector host keys

The Check Point collector requires verified OpenSSH public host keys per
NetBox tenant. On the HTTPS Ubuntu host set TENANT to the numeric tenant ID
from vpn show and F5_IP to the approved management IPv4 from vpn resolve.
Create the directory once. Edit only that tenant's file and preserve existing
entries. Verify the key against an independent trusted source before use.

    sudo install -d -o root -g root -m 0700 /etc/atlas-checkpoint-known-hosts
    sudoedit "/etc/atlas-checkpoint-known-hosts/$TENANT"
    sudo chown root:root "/etc/atlas-checkpoint-known-hosts/$TENANT"
    sudo chmod 0644 "/etc/atlas-checkpoint-known-hosts/$TENANT"
    sudo ssh-keygen -F "$F5_IP" -f "/etc/atlas-checkpoint-known-hosts/$TENANT" -l

Use exact IP entries. Never put passwords or private keys in this file. The
broker passes the registry-checked tenant ID to the runtime. Only the collector
receives its file read-only at /run/atlas/ssh/known_hosts. Missing keys block
F5 authentication. No global trust file is used. See [F5 acceptance](prophylaxis/f5-poc.md).

## Deployment on the existing VM

Use a maintenance window with no active VPN jobs. Commit and publish the reviewed
release before running the existing updater from the VM source checkout.

```bash
cd ~/aricoma-atlas
sudo ./update.sh
sudo atlasctl vpn checkpoint-status
sudo systemctl status atlas-checkpoint.socket atlas-runtime-reconcile.timer --no-pager
```

When HTTPS has not yet been enabled on an Atlas LAB installation, use
`sudo ./update.sh --enable-lab-ui` for the one-time CA migration described in
[site configuration](site-configuration.md#enable-https-on-an-existing-lab-vm).
DNS and client CA trust must already permit the printed Atlas HTTPS origin.

`install.sh` installs root-owned Python code and Docker SDK 7.2.0 into
`/usr/local/lib/atlas-checkpoint/`. It enables a permission-controlled systemd
Unix socket and a reconciliation timer. `atlasctl deploy` builds the existing
backend first, then the three fixed Check Point images when Atlas HTTPS is
configured. Failed builds stop deployment. Jobs do not download images.

The backend derives its origin from the configured Atlas HTTPS URL and mounts
`/run/atlas-checkpoint` read-only. An existing `/etc/atlas/checkpoint-origin`
override must match that URL. Remove an obsolete override when migrating.
The old policy file is no longer consulted and may be archived by the administrator.

## Import and authentication

1. Sign in as an Atlas administrator over HTTPS.
2. Select Check Point Remote Access (SAML), the gateway and port, the customer
   and management VRF. Give the profile a unique connection ID and name.
3. Discover the SAML methods advertised by the gateway and choose one.
4. Choose Entra ID or Custom SAML. The Entra preset supplies
   `login.microsoftonline.com`, `aadcdn.msauth.net` and `aadcdn.msftauth.net`.
   Add exact redirect and asset domains required by the customer's login flow.
   The preset is a starting list and does not guarantee coverage of every tenant.
5. Choose **Isolated browser on Atlas** or **This browser via SSH**. Review
   and save the profile, then assign it to the intended Site.
6. Use Test VPN with a device in the customer's management VRF. The test probes
   only that device's TCP port 22. Complete login and MFA yourself in the original
   provider page in the selected browser.

The method and domain list are stored as secret-free VPN metadata in SQLite
schema version 5. Existing profiles are migrated without changing Fortinet
credentials. Previously saved Check Point profiles without a method must be
updated before testing. The PATCH connection API accepts `checkpoint_login`
and `checkpoint_auth_hosts`. Microsoft passwords and tokens are never stored
in the profile or sent to OpenBao.

## Local sign-in via OpenSSH

For automatic local sign-in see [Paired workstations](workstation.md).
The following manual setup applies only before workstation pairing is enabled.

Existing profiles default to the isolated browser. For local sign-in, authorize
one non-root VM login during the update. Run the following in the VM checkout
as that operator. Later updates retain the setting. To revoke it, remove the
root-owned /usr/local/lib/atlas-checkpoint/ssh-user file between jobs.

    sudo ATLAS_CHECKPOINT_SSH_USER="$USER" ./update.sh

The operator account must be separate from the Atlas backend user. OpenSSH
must allow local stream-local forwarding for this account. No SSH password,
private key or destination port is part of a customer profile. On the Mac,
configure an OpenSSH alias before any wildcard defaults, using the VM's
verified name and your own login. Verify the host key independently first.

    Host atlas-vpn
        HostName atlas.example.org
        User operator
        Port 22
        StrictHostKeyChecking yes
        ForwardAgent no
        ForwardX11 no
        ControlMaster no
        ControlPath none
        ExitOnForwardFailure yes
        ServerAliveInterval 10
        ServerAliveCountMax 2
        LocalForward 127.0.0.1:7779 /run/atlas-checkpoint/ssh/callback
        RemoteCommand /usr/bin/python3 -I /usr/local/lib/atlas-checkpoint/ssh_session.py

For an existing profile choose **Test VPN → Sign-in browser → This browser via
SSH → Save browser for this profile**. During a test or collection choose
**Open Terminal**. Authorize the system SSH handler and authenticate to the VM
in Terminal. If the handler is unavailable run **ssh atlas-vpn** while Atlas
is waiting. Return to the Atlas sign-in window. For collection or blocked
pop-ups use **Open sign-in window** when prompted. Keep the main Atlas tab
and SSH session open. Cancel from Atlas if you close the provider tab.

The SSH command holds a temporary control socket. Only the approved VM UID
can attach and forward the native loopback callback. The backend retrieves
the validated HTTPS URL once through a separate socket and releases it only
to the owning administrator session with Origin and CSRF checks. The browser
opens the provider page directly. The worker does not launch Chromium in this
mode. SSH ends after authentication, timeout, cancellation or worker exit.

Local sign-in is opt-in. The local browser controls DNS, redirects, cookies,
history and local network permissions. Atlas validates the initial destination
but cannot enforce the isolated browser's subsequent navigation policy or
clear local history. Use the isolated mode when this isolation is required.
The local computer must resolve the sign-in domain and trust its certificate.
Existing SSO and MFA prompts depend on identity provider policy. If the port
is in use, never start authentication until the conflicting service is closed.
Do not test the callback with an HTTP probe or share sign-in URLs.

## Troubleshoot discovery

Check the installed release and status of the socket and the most recent lease.

```bash
sudo -u atlas git -C /opt/aricoma-atlas rev-parse --short HEAD
sudo atlasctl vpn checkpoint-status
sudo journalctl -u 'atlas-checkpoint@*.service' --since '10 minutes ago' --no-pager -n 40
```

The UI distinguishes gateway DNS failures, rejected addresses, worker setup,
network isolation errors, engine failures, timeouts and empty SAML results.
The manager logs fixed failure codes or exception types. Keep raw engine output
and authentication URLs out of support reports. A running socket only confirms
that systemd accepts requests. Each individual session can still fail.

## Gateway without an IPv4 DNS record

Keep the approved gateway FQDN and port in the import form. Leave **Gateway IPv4
override** blank for automatic DNS, or enter the approved public unicast IPv4
and repeat discovery. Confirm the address in the review before saving.
The registry migration to version 3 leaves existing profiles on automatic DNS.
The override stays with the profile through site assignment, tests and collection.
Only the job containers use the mapping. TLS keeps the original hostname and
other authentication domains still require working DNS. A manual address stays
fixed until updated. Set `checkpoint_gateway_ipv4` to `null` via the connection
PATCH endpoint to restore DNS.

## When the SAML destination is denied

Test VPN reports only the unapproved DNS name for an otherwise valid HTTPS
destination on port 443. Verify the name independently with the identity
administrator. In the main Test VPN result enter the exact verified name,
choose **Add verified domain**, and repeat the test. The update preserves
the existing profile and site assignment. Never paste the SAML link.
Malformed links, IP literals, other ports and non-HTTPS destinations require
checking the gateway configuration. Adding a domain cannot fix those cases.

## Host API and ownership

The Runtime Manager retains the existing lease protocol over
`/run/atlas-checkpoint/control`. The socket is owned by the Atlas service account
with mode 0600. It has no TCP listener. One socket-activated process owns one
lease and a global flock permits one active Check Point session initially.
Disconnecting the caller cancels its lease. Existing session ownership and
Origin validation protect the HTTP status, cancellation and WSS endpoints.

The host parser rejects unknown request fields, Docker parameters, invalid
identities, ambiguous operations and invalid targets. For a connection it reads
an enabled Check Point profile from the installed registry and compares its
customer, gateway and port. The backend performs NetBox Site/device/VRF target
authorization before sending the lease. The socket caller is a trusted Atlas
backend, not an arbitrary untrusted user API.

Only the host runtime module uses the Docker SDK. It connects to the fixed
local Engine socket, uses fixed image templates, and never accepts commands,
images, capabilities, network modes, mounts or published ports from an RPC
caller. No dynamic Compose file or additional Docker daemon is used. Existing
Atlas deployment administration retains its existing Docker permissions.

## Isolation and lifecycle

Each job creates its own bridge network and worker namespace. Browser and
collector join `container:<worker-id>`. Session containers have no published
ports and are not attached to Atlas management networks. Labels identify the
managed role, session, job and tenant. Cleanup checks labels before removing
resources and never prunes unrelated resources.

The worker currently runs as namespace root with only NET_ADMIN added after
all capabilities are dropped. This keeps nftables and XFRM setup in one
supervised process. A non-root VPN subprocess is not implemented. Browser
and collector run as UIDs 12001 and 12002 without NET_ADMIN. Every role has a
read-only root filesystem, no-new-privileges, disabled core dumps and disabled
Docker logging. Browser profiles and policy files live in tmpfs. Challenge URLs
travel over a private Unix socket and stdin, without being written into policy
files or passed in Chromium arguments. VNC, callback and relay ports are not
published on the host.

In isolated mode for Check Point **Test VPN**, Atlas opens a separate sign-in window on the
operator's click. If pop-ups are blocked, it uses the embedded dialog. Keep
the main tab open. Closing the sign-in window during authentication cancels
the test. The browser window closes after authentication or shows the failure
reason if startup failed. The SAML navigation and callback stay inside the
isolated session. Collection runs continue to use the embedded dialog.

The isolated authentication viewport uses noVNC over the authenticated Atlas WSS
connection. Operators do not need an SSH tunnel. The connectivity test checks
TCP/22 only. Application-level SSH verification belongs to the existing
collector after tunnel validation.

After deployment, check the browser independently of any customer gateway.

    sudo bash /opt/aricoma-atlas/deployment/checkpoint/verify_browser.sh

The offline check starts a blank Chromium window and checks the RFB greeting
via the private socket. It uses no host mounts, network access or credentials.
Expect `Chromium window and private VNC relay ready`. If Chromium still reports
`No usable sandbox`, inspect kernel audit events for user namespace denials.
Keep the browser sandbox and host security controls enabled.

The browser-only profile in `deployment/checkpoint/browser-seccomp.json` is
derived from [Moby default.json](https://github.com/moby/profiles/blob/a0fa70805f742f7da15b367770d802ea2a86c68b/seccomp/default.json)
(Apache 2.0, see LICENSE.moby). Atlas adds masked clone rules for the Chromium
user, PID and network namespace combinations on amd64 and arm64, unshare for
CLONE_NEWUSER only and chroot for the inner sandbox. The kernel still checks
capabilities. The container starts with all capabilities dropped. Review the
pinned baseline when upgrading Docker or Chromium.

The browser starts with a blank window and sandboxing enabled before declaring
readiness. The SPA confirms readiness over the authenticated API after noVNC finishes its handshake. The worker then starts snx-rs. The native callback remains
127.0.0.1:7779. No health request is sent to it. Browser access is revoked and
the container is removed when authentication succeeds, before collection.

Gateway and authentication names are resolved to public IPv4 addresses for each
session. Private, loopback and link-local gateway/authentication destinations
are rejected in this implementation. The gateway is pinned in the worker's
hosts file. Chromium receives an independent resolver mapping. Collectors use
literal management IPv4 addresses and do not depend on namespace-shared DNS
files. snx-rs cannot change host DNS. IPv6 egress is denied by the inet nftables
policy and the bridge is IPv4-only.

Worker egress is limited to the pinned gateway, VPN transport, loopback and
authorized tunnel probes. Browser traffic is limited by exact-domain Chromium
policy and public destination IPv4/443 nftables rules. Collector traffic is
limited to authorized IPv4 destinations on the VPN interface and TCP/22. Loss of the tunnel
cannot move collector traffic to eth0. Shared CDN IPs remain a limitation of
IP-level filtering. Chromium policy and redirect behavior require VM acceptance.

Tunnel validation checks a live client, an UP interface of the expected kind,
its assigned IPv4 address, every target route and a bound TCP probe.
Kernel mode additionally requires paired ESP states and inbound/outbound
policies for the same XFRM interface ID. No IPsec keys are requested. Collection reuses `atlas.vpn.collector_app` and the existing
Prophylaxia command execution and result handling. Worker failure ends the lease.

Cleanup removes browser, collector, worker and the session network, then the
runtime directory. The worker gets a bounded graceful stop window. Failed
cleanup is reported rather than acknowledged. The 30-second systemd reconciliation
timer skips live leases using the same flock and retries abandoned resources
after process or Docker failures. Socket activation also reconciles before a
new lease. Reboot discards the tmpfs runtime directories.

Default limits are 2 CPUs, 1 GiB memory, 256 processes, one concurrent session,
120 seconds for operator readiness, the engine's 120-second OTP window and
one hour for collection. CPU, memory and process limits can be set with
`ATLAS_RUNTIME_CPUS`, `ATLAS_RUNTIME_MEMORY` and `ATLAS_RUNTIME_PIDS` in the
root-managed `/etc/atlas/runtime.env`. Do not increase concurrency without
replacing the global lease lock and validating parallel isolation.

## Dependencies and compatibility

Docker Engine, Compose, systemd, tmpfs `/run`, IPv4 bridge networking and a Linux
kernel with nftables are required. Userspace modes need Linux TUN.
Kernel mode requires XFRM_USER, XFRM_INTERFACE and ESP support.
Keep the existing Atlas requirement for Docker Engine 28 or newer for loopback
port isolation. snx-rs is installed only in the worker image.

The worker builds [snx-rs 6.7.2](https://github.com/ancwrd1/snx-rs/tree/v6.7.2)
from a SHA-256 pinned archive with Cargo.lock and deployment/checkpoint/snx-6.7.2.patch.
The first build needs access to GitHub and crates.io and takes longer than an
image refresh. The source archive, patch and license are in /usr/share/doc/snx-rs/.
The images use Python 3.13.16 slim Bookworm, Chromium, Xvfb, x11vnc, socat and xdotool.

Docker sets IPv4 defaults in its network namespace.
The client verifies rp_filter=2, promote_secondaries=1, forwarding=0 and
disable_policy=0 on the new tunnel interface. A mismatch stops setup while
/proc/sys stays read-only. Rebuild the worker and update the Runtime Manager
together. No host sysctl changes are required.

An SSH callback connection alone does not confirm OTP receipt. Empty files in
/lease mark OTP receipt, IKEv1 status, session creation and XFRM setup without
storing the code or login URL. Authentication alone never completes a connectivity test.
The collector derives from the existing Atlas backend image. noVNC 1.6.0 is
served locally by the existing SPA. Debian package versions follow the configured
Bookworm repositories and are not fully reproducible snapshots.

References reviewed on 2026-12-12 include the
[Docker SDK container API](https://docker-py.readthedocs.io/en/stable/containers.html),
[Docker SDK networks](https://docker-py.readthedocs.io/en/stable/networks.html),
[snx-rs 6.7.2](https://github.com/ancwrd1/snx-rs/tree/v6.7.2),
[noVNC API](https://novnc.com/noVNC/docs/API.html), and the
[xdotool stdin implementation](https://github.com/jordansissel/xdotool/blob/main/cmd_type.c).
The Entra starting domains also appear in Microsoft's
[Entra connectivity prerequisites](https://learn.microsoft.com/en-us/entra/identity/hybrid/cloud-sync/how-to-prerequisites).
That list does not certify the customer's interactive SAML redirect chain.

## Acceptance on Linux

Local Python and JavaScript tests use synthetic fixtures and mocked Docker.
They do not certify XFRM or Chromium sandbox behavior. Docker Desktop startup
was declined during this implementation. Neither architecture's images were
built in that local environment. No real customer authentication was initiated.

On an isolated Linux VM with iproute2, nftables and util-linux installed, run
the synthetic namespace check. It uses only local fixture listeners, verifies
XFRM link creation and a synthetic TCP SYN from the collector UID on a real
TUN interface. It checks IPv4 and IPv6 fallback after the link disappears.
It compares host routes and resolver contents before and after the test.

```bash
sudo bash /opt/aricoma-atlas/deployment/checkpoint/verify_isolation.sh
```

### Connectivity test diagnostics

For IPsec tests the worker waits up to 40 seconds for a keepalive reply after
route verification. A missing reply stops the test before TCP. SSL skips this
step. Each device check uses the assigned tunnel address and interface for
up to three TCP/22 attempts, each limited to six seconds with two seconds
between attempts. Losing the verified route, address or client stops retries.
A refused connection and a timeout are separate results. An established tunnel
with a failed device check still fails the overall test.

The result and backend log retain the ordered outcomes and tunnel RX/TX byte
deltas from route verification through the test, including keepalive traffic.
These are interface totals and do not prove a specific target responded.
Only validated fields are logged, never raw client output. To see the latest
summaries on the Atlas VM, subject to backend log retention, run

```bash
sudo docker compose -p atlas-backend -f /opt/aricoma-atlas/.runtime/backend/docker-compose.yml logs --since 30m backend | grep 'checkpoint test finished'
```

#### Compare the standalone Linux client

In **Test VPN → Network diagnostics**, use the same authorized target for both
clients. The route snapshot uses the source and device bound by the worker.
While the standalone Linux VPN is connected, run this dependency-free Python
helper on that client. Use the actual target and Atlas values from the result.
The addresses and MTU below are examples. For a route via a gateway also supply
`--atlas-gateway` with that IPv4 address. The script can be copied by itself.

```bash
python3 deployment/checkpoint/compare_route.py 198.51.100.10 \
  --atlas-source 192.0.2.5/23 --atlas-interface snx-tun --atlas-mtu 1400
```

The helper reads iproute2 JSON for the local TCP/22 route and interface.
It sends no probe and makes no configuration changes. A shared prefix does
not establish equal permissions. Compare the selected interface and source,
prefix length, next hop and MTU. The worker keeps DNS changes disabled and
tests an IPv4 literal.

The worker reports the number of IPsec keepalive replies and the last RTT
in microseconds (milliseconds in the UI). Each TCP attempt records byte
counters before and after the connect. TCP out counts packets accepted by
the worker for the selected target. TCP in counts packets from that target
on source port 22 before input filtering, including possible resets. These
counts can include retransmissions. Drops are totals across each worker
chain, so they cannot identify a specific dropped flow. Missing observations
are shown as a dash. Logs include the selected source and next hop. Redact
internal addresses before sharing them outside the operations team.

### Linux acceptance

For an approved device use the optional **Check stability for 10 minutes** in
Test VPN. Keep the Atlas tab active. Complete SAML and any MFA required by the
provider. The timer starts after the first successful TCP/22 probe. Atlas checks
process, interface, address and routing throughout, requires a recent keepalive
reply for IPsec only and repeats the TCP probe at the end. Cancellation, UI session
loss and worker failure trigger normal lease cleanup. A short test does not
establish stability or authenticate to a device.

For UDP IPsec confirm UDP and snx-tun in the result. Independently confirm both directions of
UDP-encapsulated ESP using authorized gateway counters during the run. A port
response alone cannot identify ESP. Run an authorized collection separately to
verify SSH login and collector execution. Confirm that the lease containers,
network, tunnel and routes disappear after both jobs. Repeat the existing
Fortinet workflow. Keep customer IPs, cookies, OTPs and keys out of test reports.

Verify all of the following before customer use.

- Build all three images on AMD64 and ARM64. Confirm pinned engine version and
  CLI arguments, Chromium sandbox startup, effective NET_ADMIN and absence of
  capabilities in browser and collector. Never fix a failure using privileged
  mode, host networking or disabled browser sandboxing.
- Record host routes, DNS and XFRM state without keys. Use synthetic authentication
  and an explicitly authorized test endpoint. Compare the host after cleanup.
- Confirm TLS, login, wrong Origin rejection, expired-session rejection and
  cross-tenant profile/target rejection. Confirm the browser is ready before
  the OTP countdown starts and disappears immediately after authentication.
- Verify only the selected VPN interface carries collector traffic. Remove the tunnel route and
  kill the VPN process during collection. Test IPv6, direct management access,
  unapproved navigation, clipboard, downloads and denied authentication domains.
- Cancel at each lifecycle stage. Kill browser, worker and collector separately.
  Restart backend, Runtime Manager and Docker. Confirm reconciliation removes
  only owned resources and that the next job gets a fresh namespace and profile.
- Verify log output contains no credentials, challenge URLs, tokens or browser
  input. Exercise an existing Fortinet profile after the update.

## Upgrade and rollback

Update backend, host service and role images together with no active jobs.
Schema 2 adds method/domain metadata. Older releases that only support schema 1
will reject that registry. Take a consistent SQLite backup using SQLite's backup
API before upgrading. Restore it only during an intentional rollback, accounting
for any profiles created since the backup.

To stop Check Point sessions without changing existing Fortinet configuration,
stop active Check Point instances and disable its socket and reconciliation timer.
Restore the reviewed older code, matching images and matching registry backup
before redeploying an older release.

```bash
sudo systemctl disable --now atlas-checkpoint.socket atlas-runtime-reconcile.timer
sudo systemctl stop 'atlas-checkpoint@*.service'
sudo atlasctl vpn checkpoint-status
```

Keep the shared HTTPS ingress available for Atlas and NetBox.
