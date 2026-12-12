"""Ephemeral sandboxed browser. Challenge URLs stay out of files and logs."""
import json
import os
from pathlib import Path
import socket
import subprocess
import time

root = Path('/lease')
os.environ.update(DISPLAY=':99', HOME='/tmp')
children = []


def start(*args):
    children.append(subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))


def check():
    if any(c.poll() is not None for c in children):
        raise RuntimeError('browser_process_exited')


def keyboard(*args, input=None):
    subprocess.run(['xdotool', *args], input=input, text=True, timeout=5,
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


try:
    hosts = json.loads((root / 'hosts').read_text())
    policy = dict(URLBlocklist=['*'], URLAllowlist=['https://.' + h + ':443' for h in hosts]
                  + ['http://127.0.0.1:7779'], DownloadRestrictions=3,
                  DeveloperToolsAvailability=2, PasswordManagerEnabled=False,
                  BrowserSignin=0, PrintingEnabled=False, BrowserAddPersonEnabled=False,
                  IncognitoModeAvailability=1, SavingBrowserHistoryDisabled=True,
                  ExtensionInstallBlocklist=['*'], AllowFileSelectionDialogs=False)
    Path('/tmp/policy.json').write_text(json.dumps(policy))
    start('Xvfb', ':99', '-screen', '0', '1280x800x24', '-nolisten', 'tcp')
    end = time.monotonic() + 30
    while not Path('/tmp/.X11-unix/X99').exists():
        check()
        if time.monotonic() > end:
            raise TimeoutError()
        time.sleep(.1)
    start('x11vnc', '-display', ':99', '-localhost', '-no6', '-rfbport', '5900',
          '-forever', '-nosel', '-noclipboard', '-nopw', '-noremote')
    start('socat', 'UNIX-LISTEN:/lease/view,mode=0666,fork', 'TCP4:127.0.0.1:5900')
    mapping = ', '.join(f'MAP {host} {addr}' for host, addr in hosts.items())
    start('chromium', '--no-first-run', '--disable-breakpad', '--disable-crash-reporter',
          '--disable-background-networking', '--disable-quic', '--disable-sync',
          '--user-data-dir=/tmp/profile', '--window-size=1280,800', '--window-position=0,0',
          '--host-resolver-rules=' + mapping + ', MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank')
    with socket.socket(socket.AF_UNIX) as server:
        server.bind('/lease/start')
        server.listen(1)
        while True:
            check()
            visible = subprocess.run(['xdotool', 'search', '--onlyvisible', '--class', 'chromium'],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
            if visible and (root / 'view').exists():
                break
            if time.monotonic() > end:
                raise TimeoutError()
            time.sleep(.1)
        (root / 'start').chmod(0o666)
        (root / 'ready').touch()
        server.settimeout(150)
        with server.accept()[0] as peer:
            url = json.load(peer.makefile('rb'))
    # The worker has validated the exact HTTPS destination. URL travels via stdin.
    keyboard('key', 'ctrl+l')
    keyboard('type', '--clearmodifiers', '--file', '-', input=url)
    keyboard('key', 'Return')
    del url
    while True:
        check()
        time.sleep(.25)
finally:
    (root / 'crash').touch()
    for child in reversed(children):
        if child.poll() is None:
            child.terminate()
