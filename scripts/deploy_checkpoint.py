#!/usr/bin/env python3
"""Build the three fixed Check Point images during deployment, never during a job."""
import subprocess
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]


def main():
    if not Path('/run/atlas-checkpoint/control').is_socket():
        raise RuntimeError('Runtime Manager socket is missing. Run the current install.sh first.')
    for role in ('worker', 'browser', 'collector'):
        subprocess.run(['docker', 'build', '--target', role, '-f',
                        str(ROOT / 'deployment/checkpoint/Dockerfile'), '-t',
                        f'atlas-checkpoint-{role}:6.7.2', str(ROOT)], check=True)
    print('[OK] Check Point runtime images prepared')


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.exit(f'[ERROR] Check Point runtime deployment failed ({type(exc).__name__})')
