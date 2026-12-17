#!/usr/bin/env python3
"""Build the required Check Point images during deployment, never during a job."""
import subprocess
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]


def main(*, worker_only=False):
    if not Path('/run/atlas-checkpoint/control').is_socket():
        raise RuntimeError('Runtime Manager socket is missing. Run the current install.sh first.')
    roles = ('worker',) if worker_only else ('worker', 'browser', 'collector')
    for role in roles:
        subprocess.run(['docker', 'build', '--target', role, '-f',
                        str(ROOT / 'deployment/checkpoint/Dockerfile'), '-t',
                        f'atlas-checkpoint-{role}:6.7.2', str(ROOT)], check=True)
    print('[OK] Check Point runtime images prepared')


if __name__ == '__main__':
    try:
        import argparse
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("--worker-only", action="store_true")
        main(worker_only=parser.parse_args().worker_only)
    except Exception as exc:
        sys.exit(f'[ERROR] Check Point runtime deployment failed ({type(exc).__name__})')
