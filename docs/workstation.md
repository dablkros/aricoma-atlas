# Paired workstation for local VPN sign-in

Atlas uses the signed-in administrator's username to select one active workstation.
The workstation registration is independent of VPN profiles. On this host the first
successful registration switches local SSH sign-in to paired mode for all operators.
Enroll every authorized operator. Missing and revoked registrations fail closed.
Isolated browser sign-in is unchanged. Before first registration the existing manual
SSH configuration continues to work.

The agent maintains an idle SSH session to a configurable canonical DNS name.
Only an active job opens a temporary loopback listener on the paired Mac.
The existing Atlas HTTPS tab delivers the provider URL to the initiating admin
session. The provider may require MFA. The agent handles opaque callback traffic
and never receives a password or the provider URL from Atlas. It is independent of
the browser's cookies. Use one trusted local user session, since other processes
on that Mac could race the provider for the single localhost connection.

## Settings → Workstations

Deploy the current branch with sudo ./update.sh. On Ubuntu, if the workstation
policy is missing, keep VM console access and a second administrator connection.
Run the following once as a VM administrator after reviewing the account prefix.
The helper backs up sshd_config under /root, validates a candidate before
replacement and reloads SSH. Verify a fresh administrator login before disconnecting.

    sudo /usr/local/lib/atlas-workstations/enable.py

1. In the HTTPS console sign in as an Atlas administrator. Open **Settings ·
   Workstations** in the top bar and select **Pair new workstation**. Enter a
   name, the VM's canonical FQDN and SSH port. Generate a five-minute code.
2. Download the ZIP, extract it and open Terminal in that folder on the Mac.
   Use Python 3.9+ from a stable installation. Run **python3 -IB setup.py**.
   Compare the server fingerprint with **sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub**
   on the VM console before proceeding. Paste the code when prompted.
3. The default browser must use the same signed-in Atlas session. The installer
   opens Atlas with the workstation public key and a one-time proof in a URL
   fragment. The page clears the fragment before submitting it with CSRF protection.
   Compare the Mac key fingerprint shown in Terminal with the approval screen.
   Approve, then return to Terminal and press Return to activate the LaunchAgent.
4. Choose **Test connection**. A live response confirms an idle SSH agent round trip.
   Last verified is the last observed successful check, persisted at most once
   per 30 seconds. During a VPN sign-in the agent is busy and may not respond.
   Select **Paired workstation** with the name of the Mac for tests and collection.
5. **Change endpoint** repeats the process on the same Mac with its existing key.
   The server shows the approved endpoint. The Mac applies it only after the
   installer finishes. A changed server key requires the separate verified
   rotation procedure below. **Revoke workstation** removes access on the VM.
   On the Mac stop retries using python3 ~/.atlas-workstation/mac.py stop.

The one-time challenge is kept in the current backend process for five minutes.
Restarting Atlas invalidates incomplete challenges. Completed registrations live
on the host. One workstation per operator is supported. First enrollment switches
the entire host to paired mode for local browser sign-in. Offline or revoked
workstations never silently use the previous manual SSH account.

## Manual CLI enrollment

1. On the Mac use a stable installation of Python 3.9+ and OpenSSH. From the
   Atlas checkout, as the signed-in user, create the dedicated key once.

       python3 deployment/workstation/mac.py key

   Copy only the printed public key. Verify it with the operator over a trusted
   channel. The private key is unencrypted for unattended operation, stored
   with mode 0600 under ~/.atlas-workstation (0700). Protect the Mac with disk
   encryption and screen locking. Do not copy this directory to another Mac.
   Existing SSH profiles are untouched.

2. On Ubuntu deploy Atlas with sudo ./update.sh first. Keep an existing administrator
   connection open and ensure VM console access. As host administrator, review
   /usr/local/lib/atlas-workstations/sshd.match and reserve the atlasws-* account
   prefix exclusively for Atlas. Back up /etc/ssh/sshd_config. Append the contents
   of the reviewed file **once at the end** of /etc/ssh/sshd_config with sudoedit.
   Do not insert this Match block in a global drop-in ahead of server directives.
   Check for conflicting Match rules, AllowUsers and external authentication
   sources. Validate and reload on Ubuntu.

       sudo /usr/sbin/sshd -t && sudo systemctl reload ssh

   Verify a separate administrator login before closing the original. If validation
   fails restore the backup and revalidate. Atlas updates do not edit sshd_config.

3. Register the exact Atlas administrator username and verified workstation public
   key on the VM. Replace the example key including the ellipsis.

       sudo /usr/local/lib/atlas-workstations/register.py register admin 'ssh-ed25519 AAAA…'
       sudo /usr/local/lib/atlas-workstations/register.py status admin

   The host creates a dedicated unprivileged user with a restricted executable
   as its login shell, a forced command, a root-managed restricted key and no
   SSH forwarding. Check effective sshd policy for the real client address too
   if address-dependent rules exist. Status shows the registration, not agent
   liveness. Verify the printed server public key independently on the VM console.

       sudo cat /etc/ssh/ssh_host_ed25519_key.pub
       sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub

4. On the Mac install the user LaunchAgent with the verified **server** key.
   Replace the example DNS name, port and key. Use a DNS record maintained for
   this Atlas instance. Remove obsolete local hosts overrides after DNS migration.

       python3 deployment/workstation/mac.py enroll --host atlas.atlas.test --port 22 --host-key 'ssh-ed25519 AAAA…'
       launchctl print gui/$(id -u)/com.aricoma.atlas.workstation
       ssh -G -F ~/.atlas-workstation/config atlas-paired

   Select **This browser via SSH** for a test or collection. Already selected
   profiles require no change. A pending job shows **Waiting for your paired
   workstation**. The browser continues to the provider when SSH is ready.
   No Terminal window or password prompt should appear. Allow browser pop-ups
   for Atlas if required. The agent uses a private alias file and a single
   pinned Ed25519 host key. SSH failures retry with jitter from 1 to 36 seconds.
   After an interrupted authentication start a fresh job. No old callback is replayed.

## Operations and migration

* An IP-only change requires updating DNS. The next SSH connection resolves
  the same name. To immediately reconnect or change FQDN or port use this
  command as the owner of the enrolled macOS account.

      python3 deployment/workstation/mac.py endpoint --host atlas-new.example.org --port 2222

  This retains the workstation key and pinned server identity. Only the local
  user can modify the private alias through the enrollment tool. No VPN profile,
  job request or remote web response can set this endpoint.
* To stop the agent use python3 deployment/workstation/mac.py stop. To refresh
  agent code after an upgrade run endpoint with the current name and port.
  Application deployment preserves /etc/atlas-workstations, Linux users, the
  sshd policy, macOS keys and the installed agent. A running SSH session may
  require reconnection to load new bridge code.
* To revoke a lost workstation run the following on the VM. It removes the
  binding and authorized key and terminates the dedicated account's processes.
  The account remains reserved. Register the replacement after revocation.

      sudo /usr/local/lib/atlas-workstations/register.py revoke admin

* For a VM move, drain active jobs and stop agents. Inventory authorized operators
  and their verified public keys from the enrollment records. Back up the root-owned
  registration tree and SSH configuration to encrypted, access-controlled storage.
  Preserve operator identities. On the new VM deploy Atlas and the SSH policy,
  then re-register each approved public key with its exact operator. Retrieve the
  public part after the forced-command prefix from the old authorized_keys file.
  Exclude revoked entries. Re-registration recreates accounts with local UIDs.
  Never restore numeric UIDs, copy password databases, runtime sockets or active
  leases. Keep the new host inaccessible to users until registration is complete.
* Prefer a fresh host key when moving across trust boundaries or after compromise.
  Verify the replacement Ed25519 public key and fingerprint via an independent
  console. A changed key always blocks unattended login. Explicitly rotate on
  each authorized Mac after verifying the new VM and retiring the old endpoint.

      python3 deployment/workstation/mac.py rotate-host --host atlas.atlas.test --port 22 --host-key 'ssh-ed25519 AAAA…'

  For a planned same-trust migration retaining the host identity, isolate the old
  server before activating the replacement. Transfer only the required SSH host
  key pair via an authenticated encrypted administrative channel. Restore root
  ownership and modes 0600 for the private key and 0644 for the public key.
  Compare fingerprints on both consoles, validate sshd and reload. Never operate
  both VMs with the same identity. Remove retired secret copies securely.
  Update DNS, restart agents using endpoint and verify a single authorized test.
  For rollback isolate the replacement before reactivating the original.
  Never auto-trust a newly observed network key.

## Driver contract

The host adapter calls bridge.pairing with the operator from an authenticated
job context. It publishes only a random, single-use 32-hex lease directory
under an explicitly registered driver root, with an ssh symlink pointing to
that lease's ssh directory. Write the workstation account to ssh/workstation.
Provide control and callback Unix sockets and enforce the paired UID with
SO_PEERCRED on both. Accept once, acknowledge control with byte 1 (ASCII),
keep control open through negotiation, and close on cancellation or completion.
The bridge resolves the lease before binding and verifies it again before
attachment. No client-supplied path, port or host is accepted. Additional drivers
must implement this contract and be added to DRIVERS by the host maintainer.
Check Point is currently the integrated driver.

References: [OpenSSH ssh_config](https://man.openbsd.org/ssh_config),
[OpenSSH sshd_config](https://man.openbsd.org/sshd_config),
[Apple LaunchAgents](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html).
