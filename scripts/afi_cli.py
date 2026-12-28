"""Configure AFI credentials in OpenBao from an interactive Atlas host."""

import argparse
import getpass
import sys
import warnings
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from atlas.openbao_client import OpenBaoClient, OpenBaoError, OpenBaoNotFound
from atlas.prophylaxis.afi import AfiClient, AfiError
from scripts.deploy_backend import OPENBAO_URL, afi_settings


def update_token(role, clear=False, root=ROOT):
    value = {}
    if not clear:
        settings = afi_settings(root)
        url = settings.get("ATLAS_AFI_BASE_URL")
        if not url:
            raise AfiError("DISABLED")
        ca = root / ".runtime/afi-ca.pem"
        if ca.is_symlink():
            raise AfiError("INVALID_CA_PATH")
        client = AfiClient(url, ca if ca.is_file() else None)
        client.health()
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            token = getpass.getpass(f"AFI {role} client token: ")
        client.verify(token, role == "discovery")
        value = {"origin": client.url.netloc, "token": token}
    vault = OpenBaoClient(OPENBAO_URL)
    session = vault.login_from_identity(root / ".runtime/openbao-approle.json")
    path = "integrations/afi/" + role
    try:
        version = vault.kv_read_metadata(session, path)["current_version"]
    except OpenBaoNotFound:
        version = 0
    vault.kv_write(session, path, value, cas=version)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("set", "clear"))
    parser.add_argument("role", choices=("read", "discovery"))
    args = parser.parse_args()
    try:
        update_token(args.role, args.action == "clear")
    except AfiError as exc:
        sys.exit(str(exc))
    except (yaml.YAMLError, OpenBaoError, KeyError, TypeError, OSError, ValueError, EOFError, getpass.GetPassWarning):
        sys.exit("AFI credential update failed. Check config, terminal and OpenBao.")
    print("AFI credential updated.")


if __name__ == "__main__":
    main()
