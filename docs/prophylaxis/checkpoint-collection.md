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
Physical members do not initiate SSH. Check Point R81.20 references for
[global commands](https://sc1.checkpoint.com/documents/R81.20/WebAdminGuides/EN/CP_R81.20_Maestro_AdminGuide/Content/Topics-Maestro-AG/Global-Commands.htm)
and [asg stat](https://sc1.checkpoint.com/documents/R81.20/WebAdminGuides/EN/CP_R81.20_Maestro_AdminGuide/Content/Topics-Maestro-AG/Showing-Hardware-State-asg_stat.htm).

## Registry and parsers

`catalog/prophylaxis/checkpoint_commands.yaml` records each command's profile,
shell, scope, mode, timeout, sensitivity, parser, and verification state.
Unverified Maestro candidates remain disabled.

The R81.20 `show version all` output uses the exact NTC Templates 9.3.0 template
`checkpoint_gaia_show_version_all.textfsm`. `show asset all` uses an Atlas
custom parser because the packaged NTC template does not expose all supplied
MHO-140 CPU, memory, and disk fields. Commands without a verified parser keep
their raw output and receive parsing state `no_parser`; successful execution is
not converted into a collection failure.

Fixtures are stored under `tests/fixtures/checkpoint_gaia/`. The serial value is
redacted while the original field relationship is retained.

## Reports and frontend

Check Point devices use the existing protected Tenant/Site JSON artifact and
Report Explorer. The per-device identity includes `collection_profile`.
Command output includes shell context, execution scope, command ID, execution
status, parsing status, parser metadata, structured and normalized data, raw
output, and timestamps. Site artifacts containing Check Point data use the
vendor-neutral document type `atlas_network_site_collection`.

The generic Report Explorer derives sections from command categories. Its
overview recognizes Check Point version, build, hardware, serial number, and
collection profile, and reports parser coverage. Raw CLI output remains bounded
and is loaded only through the authenticated protected-report endpoint.

## Supported foundation and limitations

- Identity fixtures are verified offline for Maestro Orchestrator 140 / MSN2410
  with Gaia R81.20 build 634.
- SMS, Orchestrator, Security Group, member, and gateway profiles are distinct.
- Identity/full command counts are: SMS 5/27, Orchestrator 5/19, Security Group
  5/21, Gateway 5/18, and Security Group Member 0/0.
- Command availability outside the supplied fixtures is not device-verified.
- Direct Expert and gClish prompt handling has only been simulated.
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
4. Prefer an exact installed NTC template. Otherwise add a small local parser
   only when the fixture supports it.
5. Test selection, raw preservation, missing fields, and parser failure.
6. Mark `device_tested` only after an explicitly authorized live validation.

## Validation gates

### Gate A — offline inventory and registry

Run the Check Point unit tests and baseline provisioning tests. Verify the new
choice set and field, explicit/automatic resolution, profile command selection,
and unchanged Cisco/FortiOS tests.

### Gate B — offline R81.20 parser

Run `tests.test_checkpoint_raw`. Confirm R81.20, build 634, MSN2410, Maestro
Orchestrator 140, 2 cores, 16384 MB memory, and 120 GB disk. Confirm raw output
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
