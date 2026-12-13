#!/usr/bin/python3 -I
"""Provision one operator's workstation on an Ubuntu Atlas host."""
import argparse
import fcntl
import os
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import REGISTRY, SHELL, account, operator_index, public, restricted_key, pairing


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        tmp.write(data)
        os.fchmod(tmp.fileno(), 0o644)
    os.replace(tmp.name, path)


def verify_sshd(user, config=None):
    settings = subprocess.check_output(["/usr/sbin/sshd", "-T", *(["-f", str(config)] if config else []), "-C",
        f"user={user},addr=127.0.0.1,host=localhost"], text=True).splitlines()
    settings = {parts[0].lower() + " " + parts[1] for row in settings
                if len(parts := row.split(None, 1)) == 2}
    for line in ("disableforwarding yes", "permittty no", "permituserrc no",
                 "authenticationmethods publickey", "authorizedkeysfile .ssh/authorized_keys",
                 "authorizedkeyscommand none", "trustedusercakeys none",
                 "forcecommand atlas-workstation"):
        if line not in settings:
            sys.exit("Missing effective SSH restriction: " + line)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["register", "revoke", "status"])
    parser.add_argument("operator")
    parser.add_argument("key", nargs="?")
    args = parser.parse_args()
    if os.getuid() != 0:
        sys.exit("Host administrator required")
    os.umask(0o022)
    index = operator_index(args.operator)
    REGISTRY.mkdir(exist_ok=True)
    with (REGISTRY / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        bindings = REGISTRY / "bindings"
        binding = bindings / index
        if args.action == "status":
            print(pairing(args.operator)[0])
            return
        if args.action == "revoke":
            user, uid = pairing(args.operator)
            binding.unlink()
            (REGISTRY / user / ".ssh/authorized_keys").unlink()
            subprocess.run(["pkill", "-KILL", "-u", str(uid)], check=False)
            print("Revoked", user)
            return
        key = public(args.key or "")
        user = account(key)
        verify_sshd(user)
        home = REGISTRY / user
        if binding.exists() and binding.read_text().strip() != user:
            sys.exit("Revoke the existing workstation before replacement")
        if (home / "operator").exists() and (home / "operator").read_text().strip() != index:
            sys.exit("Workstation belongs to another operator")
        try:
            entry = pwd.getpwnam(user)
        except KeyError:
            subprocess.run(["useradd", "-M", "-U", "-d", str(home), "-s", SHELL, user], check=True)
            entry = pwd.getpwnam(user)
        if (entry.pw_shell != SHELL or entry.pw_dir != str(home) or entry.pw_uid < 1000
                or entry.pw_uid == 65534 or entry.pw_gid == 0
                or set(os.getgrouplist(user, entry.pw_gid)) != {entry.pw_gid}):
            sys.exit("Unexpected account configuration")
        verify_sshd(user)
        for folder in (REGISTRY, home, home / ".ssh"):
            folder.mkdir(exist_ok=True)
            if folder.is_symlink() or folder.stat().st_uid or folder.stat().st_mode & 0o022:
                sys.exit("Unsafe registration directory")
        write(home / "operator", index + "\n")
        write(home / ".ssh/authorized_keys", restricted_key(key))
        bindings.mkdir(exist_ok=True)
        if bindings.is_symlink() or bindings.stat().st_uid or bindings.stat().st_mode & 0o022:
            sys.exit("Unsafe bindings directory")
        write(binding, user + "\n")
        print("Registered", pairing(args.operator)[0])
        print("Verify via the trusted console:", public(Path("/etc/ssh/ssh_host_ed25519_key.pub").read_text()))


if __name__ == "__main__":
    main()
