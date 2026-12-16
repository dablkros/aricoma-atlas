import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
NETBOX = "docker.io/netboxcommunity/netbox:v4.7.1-5.1.1"


class ComposeImageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copyfile(ROOT / ".github/scripts/ci-compose-pull.sh", self.root / "docker")
        self.script("sleep", 'echo "sleep $*" >>calls')
        self.script("docker-real", """
echo "$*" >>calls
case "$1" in
  compose) if [[ "$*" == *"config --images" ]]; then echo "$IMAGES"; fi ;;
  image) [[ "$MODE" == cached ]] ;;
  pull) [[ "$MODE" == hub || ("$MODE" == mirror && "$2" == mirror.gcr.io/*) ]] ;;
  tag|build) exit 0 ;;
  *) exit 1 ;;
esac
""")

    def script(self, name, code):
        path = self.root / name
        path.write_text("#!/bin/bash\n" + code)
        path.chmod(0o700)

    def simulate(self, mode, *args, images=NETBOX):
        result = subprocess.run(
            ["bash", "./docker", *args], cwd=self.root, capture_output=True, text=True,
            env=dict(os.environ, RUNNER_ENVIRONMENT="github-hosted", MODE=mode,
                     IMAGES=images, PATH=f"{self.root}:{os.environ['PATH']}"),
        )
        self.assertEqual(result.returncode, int(mode == "down"), result.stderr)
        return (self.root / "calls").read_text().splitlines()

    def test_direct_hub_and_retag(self):
        calls = self.simulate("hub", "compose", "pull")
        self.assertTrue(calls[2].startswith("pull docker.io/netboxcommunity/netbox@sha256:"))
        self.assertEqual(calls[3], "tag " + calls[2][5:] + " " + NETBOX)
        self.assertEqual(calls[-1], "compose pull --policy missing")

    def test_cache_uses_same_digest(self):
        calls = self.simulate("mirror", "compose", "-p", "atlas", "-f", "a.yml", "pull")
        self.assertEqual(calls[3], calls[2].replace("docker.io", "mirror.gcr.io"))
        self.assertEqual(calls[-1], "compose -p atlas -f a.yml pull --policy missing")

    def test_repeated_deploy(self):
        calls = self.simulate("cached", "compose", "pull", images=NETBOX + "\ndocker.io/postgres:18-alpine")
        self.assertEqual(sum(c.startswith("image inspect ") for c in calls), 2)
        self.assertFalse(any(c.startswith("pull ") for c in calls))

    def test_both_down(self):
        calls = self.simulate("down", "compose", "pull")
        self.assertEqual(sum(c.startswith("pull ") for c in calls), 6)
        self.assertEqual([c for c in calls if c.startswith("sleep ")], ["sleep 10", "sleep 30"])
        self.assertFalse(any(c.startswith("tag ") for c in calls))

    def test_build_unchanged(self):
        self.assertEqual(self.simulate("hub", "compose", "build", "--pull"), ["compose build --pull"])

    def test_unrelated_registry_stays_on_compose(self):
        calls = self.simulate("hub", "compose", "pull", images="registry.example/private:1")
        self.assertEqual(calls, ["compose config --images", "compose pull --policy missing"])
