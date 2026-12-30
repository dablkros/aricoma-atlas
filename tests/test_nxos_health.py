import unittest

from atlas.prophylaxis.nxos_health import nxos_health, nxos_metrics
from atlas.prophylaxis.weekly_severity import NXOS_POLICY, filter_weekly


class NexusHealthTests(unittest.TestCase):
    def setUp(self):
        self.report = {"device": {"platform": "cisco-nxos"}, "mode": "full_collection",
                       "started_at": "2026-12-29T10:00:00Z", "outputs": {},
                       "nxos_window": {"severity_filter": NXOS_POLICY}}

    def add(self, command, stdout):
        self.report["outputs"][command] = {"stdout": stdout, "status": "success"}

    def test_system_and_expiry(self):
        self.add("show system resources", "CPU states : 3.02% user, 2.26% kernel, 94.70% idle\n"
                 "CPU0 states : 80% idle\nMemory usage: 100K total, 55K used, 45K free")
        self.add("show clock", "Time source is NTP")
        self.add("show ntp peer-status", "Total peers : 2\n* - selected for sync,\n*host local 3 64 377 0.1management")
        self.add("dir bootflash:", " 200 bytes used\n1000 bytes total")
        self.add("show environment", "Fan1(sys_fan1) model -- front-to-back Ok\n1 CPU 90 80 82 Warning")
        self.add("show crypto ca certificates", "Trustpoint: TEST\nCA certificate 0:\nnotAfter=Jan 11 08:41:19 2027 GMT\n"
                 "CA certificate 1:\nnotAfter=Jan 11 08:41:19 2026 GMT\nCA certificate 2:\nnotAfter=missing")
        metrics = nxos_metrics(self.report, {})
        self.assertEqual((metrics["cpu"], metrics["memory_used"], metrics["bootflash_used"]), ("5.30%", "55.0%", "20.0%"))
        self.assertEqual((metrics["reach"], metrics["environment"]), ("377", "Review"))
        self.assertEqual((metrics["cert_expired"], metrics["cert_due"], metrics["cert_unknown"]), (1, 1, 1))
        self.report["outputs"]["show crypto ca certificates"]["truncated"] = True
        self.assertEqual(nxos_metrics(self.report, {})["cert_total"], "Unverified")

    def test_vpc(self):
        text = """vPC domain id : 6
Peer status : peer adjacency formed ok
vPC keep-alive status : peer is alive
Configuration consistency status : success
Per-vlan consistency status : success
Type-2 consistency status : success
Number of vPCs configured : 1
vPC Peer-link status
1 Po1 up 10,20
vPC status
2 Po2 up success success 10"""
        for output, expected in ((text, "OK"), (text.replace("Po1 up", "Po1 down"), "Review"),
                                 (text.replace("Po2 up", "Po2 down"), "Review"), ("", "Unverified")):
            self.add("show vpc", output)
            self.assertEqual(nxos_metrics(self.report, {})["vpc_assessment"], expected)

    def test_event_families_and_counter_tables(self):
        self.add("show interface counters errors", "Port Align-Err FCS-Err\nEth1/1 0 2\nPort InDiscards\nEth1/1 9")
        lines = ["ETHPORT-5-IF_UP: Interface Ethernet1/1 is up",
                 "ETHPORT-5-IF_DOWN_LINK_FAILURE: Interface Ethernet1/1 is down"] * 2
        lines += ["ETH_PORT_CHANNEL-5-PORT_DOWN: port-channel1: Ethernet1/1 is down",
                  "VPC-5-STATE: test", "ETHPORT-5-SPEED: unrelated", "VSHD-5-CONFIG: %ETHPORT-5-IF_UP:",
                  "ETHPORT-6-IF_UP: test", "TAHUSD-SLOT1-4-BUFFER_THRESHOLD_EXCEEDED: test"]
        raw = "".join("2026 Dec 29 10:00:00.555 sw %" + line + "\n" for line in lines)
        kept, counts, _ = filter_weekly(raw, nxos=True, limit=10000)
        self.assertEqual(counts["selected_notice"], 6)
        self.assertEqual(len(kept.splitlines()), 7)
        self.add("show logging logfile sample", kept)
        ports = nxos_health(self.report, {})["ports"]
        self.assertEqual((ports["up"], ports["down"], ports["flapping"]), (2, 2, 1))
        self.assertEqual(ports["rows"][0]["left"], 1)
        self.assertEqual(ports["rows"][0]["counters"], "FCS-Err=2, InDiscards=9")
        self.report["nxos_window"]["severity_filter"] = "0-4"
        self.assertEqual(nxos_metrics(self.report, {})["port_up"], "Unverified")
        self.report["mode"] = "identity"
        self.assertFalse(nxos_health(self.report, {}))
