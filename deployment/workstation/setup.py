"""Run once from the Atlas workstation archive. No credentials in the archive."""
import getpass
import hashlib
import hmac
import json
from pathlib import Path
import subprocess
import sys
import urllib.parse

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bridge import account


def main():
    info = json.loads((HERE / "enrollment.json").read_text())
    print("Atlas operator", info["admin"], "on", info["origin"])
    print("SSH endpoint", info["host"], info["port"])
    print("Server fingerprint", info["fingerprint"])
    if input("Verify the fingerprint with the VM administrator. Type YES to continue: ") != "YES":
        return
    mac = [sys.executable, "-IB", str(HERE / "mac.py")]
    key = subprocess.check_output(mac + ["key"], text=True).strip()
    if info["expected"] and account(key) != info["expected"]:
        sys.exit("This Mac does not own the registered key.")
    code = getpass.getpass("Paste the one-time pairing code from Atlas: ").strip()
    proof = hmac.new(code.encode(), (info["nonce"] + "\n" + key).encode(), hashlib.sha256).hexdigest()
    print("Compare this workstation fingerprint with Atlas:")
    subprocess.run(["/usr/bin/ssh-keygen", "-lf", "-"], input=key + "\n", text=True, check=True)
    fragment = urllib.parse.urlencode(dict(key=key, proof=proof))
    subprocess.run(["/usr/bin/open", info["origin"] + "/#atlas-pair=" + fragment], check=True)
    if input("After approving this fingerprint in Atlas, press Return to install (or type cancel): "):
        return
    subprocess.run(mac + ["enroll", "--host", info["host"], "--port", str(info["port"]),
                          "--host-key", info["host_key"]], check=True)
    print("LaunchAgent installed. Choose Test connection in Atlas.")


if __name__ == "__main__":
    main()
