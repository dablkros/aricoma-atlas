# Check Point collection

Atlas collects Check Point Gaia data through the existing Profylaxia engine and
Ansible Runner boundary. It does not introduce a second scheduler or accept
arbitrary commands.

## Inventory contract

The NetBox Device platform remains the operating system (`checkpoint-gaia`).
Hardware remains a Device Type and the general function remains a Device Role.
The `atlas_collection_profile` Device custom field selects the command workflow:

- `auto`
- `checkpoint-sms`
- `checkpoint-orchestrator`
- `checkpoint-security-group`
- `checkpoint-security-group-member`
- `checkpoint-gateway`

An explicit profile is accepted only with platform `checkpoint-gaia`. `auto`
uses only the reviewed platform plus Device Role mapping. Atlas does not infer a
profile from a model name. An ambiguous device returns `unsupported_profile`.

## Credentials and SSH

Credentials use the existing OpenBao prophylaxis path:

`devices/credentials/<manufacturer>/<credential_profile>/prophylaxis`

Clish requires `username` and `password`. Expert-only commands additionally
require `expert_password`. The Expert password is passed in process memory and
is not embedded in commands, reports, or logs. If it is absent, Clish commands
continue and Expert commands are marked permission denied.

The `atlas_gaia_clish` Ansible module opens one Paramiko SSH session per device,
keeps host-key validation and existing legacy algorithm compatibility, handles
bounded command timeouts and common pagination prompts, and executes only its
fixed allow-list. Check Point never falls back to Telnet.

SMS accepts a Clish login with an optional transition to Expert, or a direct
Expert login with a recognized `[Expert@...]#` style prompt. In Expert, Atlas
wraps allow-listed Clish commands in `clish -c "..."` and keeps the original
command name in reports. This includes `netstat -ni` and `cpinfo -y all`.

Use the Security Group management IP for `checkpoint-security-group`.
Atlas accepts a direct `[Global] hostname>` prompt or invokes `gclish` from
a recognized Expert prompt. No group command is sent to ordinary Clish.
Group asset output stays raw and group collection skips inventory reconciliation.
Use `checkpoint-security-group-member` for a target that opens directly at
`[Local SGM] host-ch01-01:0>`. Only this profile accepts that shell. It runs
local Clish commands on the connected member, never enumerates peers and
does not reconcile the target's NetBox hardware. A local transcript does not
prove that the management address always reaches the same physical member.
A global target and a local target are separate collection contexts.
 Check Point R81.20 references for
[global commands](https://sc1.checkpoint.com/documents/R81.20/WebAdminGuides/EN/CP_R81.20_Maestro_AdminGuide/Content/Topics-Maestro-AG/Global-Commands.htm)
and [asg stat](https://sc1.checkpoint.com/documents/R81.20/WebAdminGuides/EN/CP_R81.20_Maestro_AdminGuide/Content/Topics-Maestro-AG/Showing-Hardware-State-asg_stat.htm).

## Registry and parsers

`catalog/prophylaxis/checkpoint_commands.yaml` records each command's profile,
shell, scope, mode, timeout, sensitivity, parser, and verification state.
Unverified Maestro candidates remain disabled.

Only identity fields used by Report Explorer are extracted. The R81.20
version template supplies version and build. Asset output supplies model,
hardware platform as a fallback and serial number. Uptime is stored in
seconds. Overview reads the hostname directly from the raw response.
All diagnostics retain their masked CLI output without structured parsing.
The no_parser state does not indicate a collection failure.

Fixtures are stored under `tests/fixtures/checkpoint_gaia/`. The serial value is
redacted while the original field relationship is retained.

## Reports and frontend

Check Point devices use the existing protected Tenant/Site JSON artifact and
Report Explorer. The per-device identity includes `collection_profile`.
Command output includes shell context, execution scope, command ID, execution
status, parsing status, parser metadata, structured and normalized data, raw
output, and timestamps. Site artifacts containing Check Point data use the
vendor-neutral document type `atlas_network_site_collection`.

Site JSON 1.0 uses the existing `device_type` field for security-management,
maestro-orchestrator, security-group, security-group-member or firewall.
Consumers filtering only on firewall should use platform `checkpoint-gaia`
to include all Check Point targets.

The generic Report Explorer derives sections from command categories. Its
overview recognizes Check Point version, build, hardware, serial number, and
collection profile, and reports parser coverage. Raw CLI output remains bounded
and is loaded only through the authenticated protected-report endpoint.

## Supported foundation and limitations

- Identity fixtures are verified offline for Maestro Orchestrator 140 / MSN2410
  with Gaia R81.20 build 634.
- SMS, Orchestrator, Security Group, member, and gateway profiles are distinct.
- Identity/full command counts are: SMS 5/27, Orchestrator 5/20, Security Group
  5/21, Gateway 5/18, and Security Group Member 5/20.
- Command availability outside the supplied fixtures is not device-verified.
- R81.20 pilot captures (2026-10-04) cover direct Expert on Smart-1 600-M
  build 634, Clish on MHO-140 build 634 and Local SGM build 786.
  All three were replayed offline. Global gClish remains simulation-only.
  The three additional commands per profile (hostname, NTP, sysenv) were
  absent from the captures. The MHO power supply response was empty.
- Permission errors in memory, license, disk and syslog commands are reported
  independently. Embedded permission errors in configuration retain the
  redacted, incomplete output with the truncated flag. Local SGM shell
  syntax errors on clock and assets are reported as gaia_shell_error.
- The collector masks
  Gaia password hashes and scheduled backup passwords before Ansible output.
  Treat all captures and reports as sensitive.
- SMS full collection includes the last HCP report listing and
  `hcp --show-last-full`. Both are sensitive raw outputs subject to report limits.
- Full collections retain hostname, NTP and system environment checks.
  Security Group also retains `asg stat` in gClish.
- Log lines are preserved as raw data; seven-day completeness is not claimed.
- No automatic NetBox relationship or topology reconciliation is performed.

## Adding a command

1. Obtain official documentation and a sanitized real CLI fixture.
2. Add one registry entry with exact profile, shell, scope, modes, timeout, and
   sensitivity.
3. Add the exact command to the module allow-list.
4. Keep diagnostics raw. Add a parser only for required overview fields.
5. Test selection, raw preservation, missing fields, and parser failure.
6. Mark `device_tested` only after an explicitly authorized live validation.

## Validation gates

### Gate A — offline inventory and registry

Run the Check Point unit tests and baseline provisioning tests. Verify the new
choice set and field, explicit/automatic resolution, profile command selection,
and unchanged Cisco/FortiOS tests.

### Gate B — offline R81.20 parser

Run `tests.test_checkpoint_raw`. Confirm R81.20, build 634, MSN2410, Maestro
Orchestrator 140 and the redacted serial. Confirm raw output
is retained and the exact NTC template is reported.

### Gate C — controlled live Orchestrator (not executed automatically)

After written authorization, select the explicit `checkpoint-orchestrator`
profile and identity mode for the test device. Start with `show version all`,
`show asset all`, `show uptime`, and `show clock`. Confirm host key and account,
prompt handling, absence of shell switching, stdout, parsing metadata, protected
JSON, and Report Explorer rendering. Stop on any unexpected prompt or command.

## Primary references

- Check Point Gaia R81.20 Administration Guide:
  https://sc1.checkpoint.com/documents/R81.20/WebAdminGuides/EN/CP_R81.20_Gaia_AdminGuide/
- Check Point Maestro R81.20 Administration Guide:
  https://sc1.checkpoint.com/documents/R81.20/WebAdminGuides/EN/CP_R81.20_Maestro_AdminGuide/
- NTC Templates: https://github.com/networktocode/ntc-templates
- Ansible `network_cli` documentation:
  https://docs.ansible.com/ansible/latest/collections/ansible/netcommon/network_cli_connection.html
- NetBox custom fields:
  https://netboxlabs.com/docs/netbox/customization/custom-fields/
