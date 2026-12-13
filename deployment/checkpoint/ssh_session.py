"""OpenSSH RemoteCommand on the VM. Never receives URLs or callback traffic."""
import os
import socket
import sys


def main():
    if not os.environ.get("SSH_CONNECTION") or os.getuid() == 0:
        sys.exit("Use the configured Atlas SSH account.")
    try:
        with socket.socket(socket.AF_UNIX) as control:
            control.settimeout(165)
            control.connect("/run/atlas-checkpoint/ssh/control")
            if control.recv(1) != b"1":
                sys.exit("This SSH account is not approved for the active sign-in.")
            print("Tunnel ready. Return to Atlas to sign in. Keep this terminal open.", flush=True)
            control.recv(1)
    except OSError:
        sys.exit("No pending Atlas browser sign-in. Start a new session in Atlas.")
    print("Atlas sign-in tunnel closed.")


if __name__ == "__main__":
    main()
