import json
import re
import unittest
from datetime import datetime, timezone

from atlas.prophylaxis.f5_health import CERTS, health, health_metrics
from atlas.prophylaxis.weekly_severity import filter_weekly
from automation.library.atlas_f5_tmsh import LTM_POLICY, PLATFORM, log_commands, sanitize


class F5HealthTests(unittest.TestCase):
    def setUp(self):
        self.report = {"device": {"platform": PLATFORM}, "mode": "full_collection",
                       "started_at": "2027-01-02T00:00:00Z", "outputs": {},
                       "f5_window": {"severity_filter": LTM_POLICY, "end": "2027-01-02T00:00:00Z"}}

    def add(self, command, stdout):
        self.report["outputs"][command] = {"status": "success", "stdout": stdout}

    def test_device_policy_and_recheck(self):
        command = log_commands("12/29/2026:11:49:55--12/22/2026:11:49:55")[0]
        self.assertLessEqual(len(command), 256)
        pattern = re.compile(command.split('"')[1])
        for event in ("Pool /P/a member /P/b:443 monitor status down.", "Pool /P/a now has available members",
                      "Node /P/b monitor status up.", "Virtual Address /P/v monitor status changed from UP to DOWN.",
                      "Incremental sync complete: group", "Going active", "ConfigSync failed"):
            line = "ltm 12-29 12:00:00 notice h mcpd[1]: " + event
            self.assertRegex(line, pattern)
            output, counts, _ = filter_weekly(line, nxos=False, limit=1024)
            self.assertEqual(output, line)
            self.assertEqual(counts["selected_notice"], 1)
            for other in (line.replace("notice", "debug"), line.replace("ltm", "audit"),
                          "ltm 12-29 12:00:00 notice h mcpd[1]: Pool /P/a created"):
                self.assertFalse(filter_weekly(other, nxos=False, limit=1024)[0])

    def test_aggregation_and_redaction(self):
        messages = ["Pool /P/a member /P/b:443 monitor status " + state for state in ("down", "up") * 2]
        messages += ["No members available for pool /P/a", "Pool /P/a now has available members",
                     "Incremental sync complete: group"]
        self.add("show sys log ltm range x", "\n".join(
            f"ltm {date} 11:10:01 notice h mcpd[12]: {msg}"
            for date, msg in zip(["01-01", "12-31"] * 4, messages)))
        raw = "security 01-01 10:11:12 err h httpd[2]: AUTHCACHE Error processing cookie secret-demo\n"
        self.assertNotIn("secret-demo", sanitize(raw))
        self.add("show sys log security range x", raw * 2)
        data = health(self.report, {})
        self.assertNotIn("secret-demo", json.dumps(data))
        pools = data["pools"]
        self.assertEqual([pools[k] for k in ("up", "down", "empty", "restored", "flapping", "syncs")],
                         [2, 2, 1, 1, 1, 1])
        self.assertTrue(pools["rows"][0]["first"].startswith("12-31"))
        self.assertTrue(pools["rows"][0]["last"].startswith("01-01"))
        self.assertEqual(pools["duplicate_groups"], 3)
        self.report["f5_window"]["severity_filter"] = "0-4"
        self.assertFalse(health(self.report, {})["pools"]["events_enabled"])

    def test_health_and_certificates_are_anchored(self):
        self.add("show cm failover-status", "Status   STANDBY\nSummary  3/3 standby")
        self.add("show cm sync-status", "Status   In Sync\nMode     high-availability")
        self.add("show cm traffic-group", "tg node standby true false -")
        self.add("list sys ntp", "servers { a b }\ntimezone UTC")
        self.add("show sys performance system", "Utilization 5 10 20\nSwap Used 25 25 25")
        anchor = int(datetime(2027, 1, 2, tzinfo=timezone.utc).timestamp())
        self.add(CERTS, "".join(f"sys file ssl-cert /P/{day}.crt {{\n expiration-date {anchor + day * 86400}\n}}\n"
                               for day in (-1, 30, 60, 90, 91)) + "sys file ssl-cert /P/x {\n}\n")
        data = health_metrics(self.report, {})
        self.assertEqual((data["cert_expired"], data["cert_due_90d"], data["certificates"]), (1, 3, 6))
        self.assertEqual((data["cpu"], data["swap"], data["ntp_servers_configured"]), ("5%", "25%", 2))
        self.assertEqual(data["ntp_synchronization"], "Unverified")
        self.assertEqual(data["ha_assessment"], "In sync")
        self.add("show cm sync-status", "Status   Changes Pending")
        self.assertEqual(health(self.report, {})["ha"]["Assessment"], "Review")
        self.report["outputs"][CERTS]["truncated"] = True
        self.assertFalse(health(self.report, {})["certificates"]["rows"])
        self.report["mode"] = "identity"
        self.assertEqual(health(self.report, {}), {})
