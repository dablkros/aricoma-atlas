#!/usr/bin/env python3

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(
        0,
        str(ROOT),
    )

from atlas.openbao_client import (  # noqa: E402
    OpenBaoClient,
    OpenBaoError,
)
from atlas.components import load_components  # noqa: E402
from atlas.proxy import load_config as load_proxy_config, public_service_urls  # noqa: E402


SCRIPTS_DIR = ROOT / "scripts"

OPENBAO_DEPLOY_SCRIPT = (
    SCRIPTS_DIR
    / "deploy_openbao.py"
)
OPENBAO_ACCESS_SCRIPT = SCRIPTS_DIR / "openbao_access.py"

NETBOX_DEPLOY_SCRIPT = (
    SCRIPTS_DIR
    / "deploy_netbox.py"
)
OXIDIZED_DEPLOY_SCRIPT = SCRIPTS_DIR / "deploy_oxidized.py"
ZABBIX_DEPLOY_SCRIPT = SCRIPTS_DIR / "deploy_zabbix.py"
BACKEND_DEPLOY_SCRIPT = SCRIPTS_DIR / "deploy_backend.py"
PROXY_DEPLOY_SCRIPT = SCRIPTS_DIR / "deploy_proxy.py"

OPENBAO_IDENTITY_FILE = (
    ROOT
    / ".runtime"
    / "openbao-approle.json"
)
OPENBAO_BACKEND_IDENTITY_FILE = (
    ROOT
    / ".runtime"
    / "openbao-backend.json"
)
OPENBAO_MONITORING_IDENTITY_FILE = (
    ROOT
    / ".runtime"
    / "openbao-monitoring.json"
)
OPENBAO_CREDENTIAL_WRITER_IDENTITY_FILE = (
    ROOT
    / ".runtime"
    / "openbao-credential-writer.json"
)
OPENBAO_VPN_PROFILE_WRITER_IDENTITY_FILE = (
    ROOT
    / ".runtime"
    / "openbao-vpn-profile-writer.json"
)
OPENBAO_VPN_WORKER_IDENTITY_FILE = (
    ROOT
    / ".runtime"
    / "openbao-vpn-worker.json"
)

OPENBAO_BACKEND_RUNTIME_IDENTITIES = {
    "atlas-backend": OPENBAO_BACKEND_IDENTITY_FILE,
    "atlas-monitoring-provisioner": OPENBAO_MONITORING_IDENTITY_FILE,
    "atlas-credential-writer": OPENBAO_CREDENTIAL_WRITER_IDENTITY_FILE,
    "atlas-vpn-profile-writer": OPENBAO_VPN_PROFILE_WRITER_IDENTITY_FILE,
    "atlas-vpn-worker": OPENBAO_VPN_WORKER_IDENTITY_FILE,
}

OPENBAO_URL = os.environ.get(
    "OPENBAO_URL",
    "http://127.0.0.1:18200",
)


# ===========================================================================
# CLI
# ===========================================================================


def parse_args():
    parser = argparse.ArgumentParser(
        description=(
            "Deploy the Aricoma Atlas stack"
        )
    )

    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help=(
            "Prepare the Atlas core, selected optional components and Nginx runtimes "
            "and secrets "
            "without starting their containers. "
            "OpenBao is still started because it "
            "is the secrets source of truth."
        ),
    )

    parser.add_argument(
        "--verbose",
        action="store_true",
        help=(
            "Show full output from the "
            "Atlas NetBox bootstrap"
        ),
    )

    parser.add_argument(
        "--enable-lab-ui", action="store_true",
        help="Add Atlas HTTPS and replace the legacy Atlas LAB CA and server certificate once",
    )
    return parser.parse_args()


# ===========================================================================
# Output
# ===========================================================================


def header(title):
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def info(message):
    print(
        f"[INFO] {message}"
    )


def ok(message):
    print(
        f"[OK] {message}"
    )


# ===========================================================================
# Script execution
# ===========================================================================


def require_script(path):
    if not path.exists():
        raise RuntimeError(
            f"Required deployment script not found: "
            f"{path}"
        )


def run_script(
    path,
    args=None,
    env=None,
    pass_fds=(),
):
    require_script(path)

    command = [
        sys.executable,
        str(path),
    ]

    if args:
        command.extend(args)

    process_env = os.environ.copy()

    if env:
        process_env.update(
            env
        )

    result = subprocess.run(
        command,
        cwd=ROOT,
        env=process_env,
        pass_fds=pass_fds,
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"Deployment stage failed: "
            f"{path.name} "
            f"(exit code {result.returncode})"
        )


# ===========================================================================
# OpenBao readiness gate
# ===========================================================================


def missing_openbao_runtime_identities():
    return tuple(
        name
        for name, path in OPENBAO_BACKEND_RUNTIME_IDENTITIES.items()
        if path.is_symlink() or not path.is_file()
    )


def reconcile_missing_openbao_runtime_identities():
    missing = missing_openbao_runtime_identities()
    if not missing:
        return False

    info(
        "OpenBao runtime identity reconciliation required: "
        + ", ".join(missing)
    )
    run_script(
        OPENBAO_ACCESS_SCRIPT,
        ["--reconcile-runtime-roles"],
    )
    remaining = missing_openbao_runtime_identities()
    if remaining:
        raise RuntimeError(
            "OpenBao runtime identity reconciliation did not create: "
            + ", ".join(remaining)
        )
    return True


def verify_openbao_ready():
    header(
        "VERIFY OPENBAO"
    )

    if not OPENBAO_IDENTITY_FILE.exists():
        raise RuntimeError(
            "OpenBao is running but the Atlas "
            "deployer identity is missing: "
            f"{OPENBAO_IDENTITY_FILE}"
        )

    client = OpenBaoClient(
        OPENBAO_URL
    )

    try:
        status = client.seal_status()
    except OpenBaoError as exc:
        raise RuntimeError(
            "OpenBao API is not ready: "
            f"{exc}"
        ) from exc

    if not status.get(
        "initialized"
    ):
        raise RuntimeError(
            "OpenBao is not initialized"
        )

    if status.get(
        "sealed"
    ):
        raise RuntimeError(
            "OpenBao is still sealed"
        )

    token = None

    try:
        token = client.login_from_identity(
            OPENBAO_IDENTITY_FILE
        )
    except OpenBaoError as exc:
        raise RuntimeError(
            "Atlas deployer cannot authenticate "
            "to OpenBao: "
            f"{exc}"
        ) from exc

    if not token:
        raise RuntimeError(
            "OpenBao AppRole login returned "
            "no token"
        )

    # This token exists only for the readiness check.
    # Revoke it immediately so deploy_atlas.py does not
    # leave an unnecessary short-lived service token behind.
    try:
        client.revoke_self(
            token
        )
    except OpenBaoError as exc:
        raise RuntimeError(
            "OpenBao authentication succeeded, "
            "but the readiness token could not "
            "be revoked: "
            f"{exc}"
        ) from exc

    if not OPENBAO_BACKEND_IDENTITY_FILE.exists():
        raise RuntimeError(
            "Atlas backend OpenBao identity is missing. Run "
            "'sudo atlasctl openbao' and select "
            "'2. Reconcile Atlas backend roles', then deploy again."
        )

    backend_token = None
    try:
        backend_token = client.login_from_identity(
            OPENBAO_BACKEND_IDENTITY_FILE
        )
    except OpenBaoError as exc:
        raise RuntimeError(
            "Atlas backend cannot authenticate to OpenBao. Run "
            "'sudo atlasctl openbao' and select "
            "'2. Reconcile Atlas backend roles', then deploy again."
        ) from exc

    try:
        client.revoke_self(backend_token)
    except OpenBaoError as exc:
        raise RuntimeError(
            "Atlas backend OpenBao authentication succeeded, but its "
            "readiness token could not be revoked"
        ) from exc

    if not OPENBAO_MONITORING_IDENTITY_FILE.exists():
        raise RuntimeError(
            "Atlas monitoring OpenBao identity is missing. Run "
            "'sudo atlasctl openbao' and select "
            "'2. Reconcile Atlas backend roles', then deploy again."
        )

    try:
        monitoring_token = client.login_from_identity(
            OPENBAO_MONITORING_IDENTITY_FILE
        )
        client.revoke_self(monitoring_token)
    except OpenBaoError as exc:
        raise RuntimeError(
            "Atlas monitoring provisioner cannot authenticate to OpenBao. Run "
            "'sudo atlasctl openbao' and select "
            "'2. Reconcile Atlas backend roles', then deploy again."
        ) from exc

    if not OPENBAO_CREDENTIAL_WRITER_IDENTITY_FILE.exists():
        raise RuntimeError(
            "Atlas credential writer OpenBao identity is missing. Run "
            "'sudo atlasctl openbao' and select "
            "'2. Reconcile Atlas backend roles', then deploy again."
        )

    try:
        writer_token = client.login_from_identity(
            OPENBAO_CREDENTIAL_WRITER_IDENTITY_FILE
        )
        client.revoke_self(writer_token)
    except OpenBaoError as exc:
        raise RuntimeError(
            "Atlas credential writer cannot authenticate to OpenBao. Run "
            "'sudo atlasctl openbao' and select "
            "'2. Reconcile Atlas backend roles', then deploy again."
        ) from exc

    ok(
        "OpenBao is initialized, unsealed "
        "and Atlas deployer/runtime AppRole authentication works"
    )


# ===========================================================================
# Deployment stages
# ===========================================================================


def deploy_openbao():
    header(
        "ATLAS STAGE 1/6 - OPENBAO"
    )

    read_fd, write_fd = os.pipe()

    try:
        try:
            run_script(
                OPENBAO_DEPLOY_SCRIPT,
                env={
                    "ATLAS_UNSEAL_KEYS_FD":
                        str(write_fd),
                },
                pass_fds=(write_fd,),
            )
        finally:
            os.close(
                write_fd
            )

        raw = b""

        while True:
            chunk = os.read(
                read_fd,
                65536,
            )

            if not chunk:
                break

            raw += chunk

    finally:
        os.close(
            read_fd
        )

    initial_unseal = None

    if raw:
        try:
            initial_unseal = json.loads(
                raw.decode("utf-8")
            )
        except (
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as exc:
            raise RuntimeError(
                "OpenBao returned invalid "
                "fresh-install key data"
            ) from exc

        keys = initial_unseal.get(
            "keys"
        )

        if (
            not isinstance(keys, list)
            or
            len(keys) != int(
                initial_unseal.get(
                    "shares",
                    0,
                )
            )
        ):
            raise RuntimeError(
                "OpenBao returned incomplete "
                "fresh-install unseal keys"
            )

    reconcile_missing_openbao_runtime_identities()

    verify_openbao_ready()

    ok(
        "OpenBao stage completed"
    )

    return initial_unseal


def deploy_netbox(args):
    header(
        "ATLAS STAGE 2/6 - NETBOX"
    )

    netbox_args = []

    if args.prepare_only:
        netbox_args.append(
            "--prepare-only"
        )

    if args.verbose:
        netbox_args.append(
            "--verbose"
        )

    run_script(
        NETBOX_DEPLOY_SCRIPT,
        netbox_args,
    )

    ok(
        "NetBox stage completed"
    )


def deploy_oxidized(args):
    header("ATLAS STAGE 3/6 - OXIDIZED")
    run_script(
        OXIDIZED_DEPLOY_SCRIPT,
        ["--prepare-only"] if args.prepare_only else [],
    )


def deploy_zabbix(args):
    header("ATLAS STAGE 4/6 - ZABBIX")
    run_script(
        ZABBIX_DEPLOY_SCRIPT,
        ["--prepare-only"] if args.prepare_only else [],
    )


def deploy_backend(args):
    header("ATLAS STAGE 5/6 - ATLAS BACKEND")
    run_script(
        BACKEND_DEPLOY_SCRIPT,
        ["--prepare-only"] if args.prepare_only else [],
    )


def deploy_proxy(args):
    header("ATLAS STAGE 6/6 - NGINX HTTPS INGRESS")
    run_script(
        PROXY_DEPLOY_SCRIPT,
        ["--prepare-only"] if args.prepare_only else [],
    )


# ===========================================================================
# Final output
# ===========================================================================


def print_initial_unseal_keys(initial_unseal):
    if not initial_unseal:
        return

    keys = initial_unseal[
        "keys"
    ]

    shares = initial_unseal[
        "shares"
    ]

    threshold = initial_unseal[
        "threshold"
    ]

    header(
        "IMPORTANT: OPENBAO UNSEAL KEYS"
    )

    print(
        "Store these keys outside this Atlas server."
    )
    print(
        "They are NOT stored by Atlas."
    )
    print()

    for index, key in enumerate(
        keys,
        start=1,
    ):
        print(
            f"Unseal Key {index}: {key}"
        )

    print()
    print(
        f"Threshold: {threshold} of {shares}"
    )
    print()
    print(
        "This is the final display of these keys "
        "by this deployment process."
    )


def print_result(args):
    header(
        "ARICOMA ATLAS READY"
    )

    print(
        "OpenBao: ready"
    )

    if args.prepare_only:
        print(
            "NetBox:  prepared only"
        )
    else:
        print(
            "NetBox:  ready"
        )

    print()
    print(
        "Secrets source of truth: OpenBao"
    )
    selection = load_components()
    if selection.enabled("oxidized"):
        print(
            "Oxidized: prepared only"
            if args.prepare_only
            else "Oxidized: ready (waits for inventory when empty)"
        )
    else:
        print("Oxidized: not selected")
    print(
        "Atlas backend: prepared only"
        if args.prepare_only
        else "Atlas backend: ready on 127.0.0.1:8081"
    )
    if selection.enabled("zabbix"):
        print("Zabbix: prepared only" if args.prepare_only else "Zabbix: ready")
    else:
        print("Zabbix: not selected")
    print("Nginx: prepared only" if args.prepare_only else "Nginx: ready")


# ===========================================================================
# Main
# ===========================================================================


def main():
    args = parse_args()
    selection = load_components()

    try:
        if getattr(args, "enable_lab_ui", False):
            from scripts.lab_ui import enable_lab_ui

            installed = ROOT / ".runtime/proxy.yaml"
            if Path(os.environ.get("ATLAS_PROXY_CONFIG", installed)) != installed:
                raise ValueError("LAB migration requires the installed proxy configuration")
            backup = enable_lab_ui(ROOT)
            if backup:
                info(f"Previous LAB TLS and proxy configuration saved in {backup}")
                info(f"Trust the new public LAB CA on clients from {ROOT}/.runtime/tls/ca.crt")
        # Validate customer DNS, subnets and CA certificates before any deployment.
        proxy = load_proxy_config()
        if "atlas" in proxy["services"]:
            info(f"Atlas UI {public_service_urls(proxy)['atlas']} on {proxy['proxy']['listen_address']}")
        header(
            "ARICOMA ATLAS DEPLOY"
        )

        info(
            f"Python interpreter: {sys.executable}"
        )

        initial_unseal = deploy_openbao()

        # NetBox must never start unless the OpenBao
        # deployment and readiness gate completed.
        deploy_netbox(
            args
        )
        if selection.enabled("oxidized"):
            deploy_oxidized(args)
        else:
            info("Oxidized was not selected; skipping stage")
        if selection.enabled("zabbix"):
            deploy_zabbix(args)
        else:
            info("Zabbix was not selected; skipping stage")
        deploy_backend(args)
        if not args.prepare_only:
            if "atlas" in proxy["services"] or Path("/etc/atlas/checkpoint-origin").is_file():
                run_script(SCRIPTS_DIR / "deploy_checkpoint.py")
            elif Path("/usr/local/lib/atlas-checkpoint/cli-only").is_file():
                run_script(SCRIPTS_DIR / "deploy_checkpoint.py", args=["--worker-only"])
        deploy_proxy(args)

        print_result(
            args
        )

        # On a fresh install only, repeat the unseal keys at the very end
        # for the administrator. The keys existed only in process memory.
        print_initial_unseal_keys(
            initial_unseal
        )

    except KeyboardInterrupt:
        print()
        raise SystemExit(
            "[ERROR] Interrupted"
        )

    except Exception as exc:
        print()
        raise SystemExit(
            f"[ERROR] {exc}"
        )


if __name__ == "__main__":
    main()
