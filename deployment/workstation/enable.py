#!/usr/bin/python3 -I
"""Explicit Ubuntu host-admin action. Never invoked by an application update."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import register


def main():
    if os.getuid() != 0:
        sys.exit("Run as a host administrator")
    config = Path("/etc/ssh/sshd_config")
    if config.is_symlink() or config.stat().st_uid or config.stat().st_mode & 0o022:
        sys.exit("Check ownership and permissions of sshd_config")
    sshd = "/usr/sbin/sshd"
    policy = Path(__file__).with_name("sshd.match").read_bytes()
    original = config.read_bytes()
    if policy in original:
        register.verify_sshd("atlasws-0000000000000000")
        print("Workstation policy already configured.")
        return
    if b"atlasws-" in original:
        sys.exit("An Atlas SSH policy already exists. Review it before changing it.")
    print("Keep a second admin session and VM console access available.")
    print(policy.decode())
    if input("Reserve atlasws-* for Atlas, append this policy and reload SSH? Type YES: ") != "YES":
        sys.exit("Cancelled")
    with tempfile.TemporaryDirectory(dir=config.parent) as tmp:
        candidate = Path(tmp) / "sshd_config"
        shutil.copy2(config, candidate)
        candidate.write_bytes(original + b"\n" + policy)
        subprocess.run([sshd, "-t", "-f", str(candidate)], check=True)
        register.verify_sshd("atlasws-0000000000000000", candidate)
        if config.read_bytes() != original:
            sys.exit("Configuration changed. Retry.")
        backup = Path(tempfile.mkdtemp(prefix="atlas-ssh-", dir="/root")) / config.name
        shutil.copy2(config, backup)
        print("Backup:", backup)
        os.replace(candidate, config)
        try:
            subprocess.run([sshd, "-t"], check=True)
            subprocess.run(["systemctl", "reload", "ssh"], check=True)
        except BaseException:
            shutil.copy2(backup, candidate)
            os.replace(candidate, config)
            subprocess.run(["systemctl", "reload", "ssh"], check=True)
            raise
    print("Verify a separate administrator login before closing this session.")


if __name__ == "__main__":
    main()
