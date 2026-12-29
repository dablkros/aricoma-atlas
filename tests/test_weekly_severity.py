"""Weekly severity filtering uses only the vendor header."""
from unittest import TestCase

from atlas.prophylaxis.weekly_severity import filter_weekly, severity_metadata
from automation.library.atlas_f5_tmsh import LOG_TYPES


class SeverityTests(TestCase):
    def test_f5_severity_aliases_and_line_endings(self):
        for kind in LOG_TYPES:
            for names in ("emerg alert crit err warning notice info debug",
                          "panic alerts critical errors warn notifications informational debugging"):
                lines = [f"{kind} 12-15 09:00:00 {name} example error\r\n" for name in names.split()]
                text, counts, clipped = filter_weekly("".join(lines), nxos=False, limit=1024)
                self.assertEqual(text, "".join(lines[:5]))
                self.assertEqual([counts[str(n)] for n in range(8)], [1] * 8)
                self.assertFalse(clipped)

    def test_nexus_levels_and_message_content(self):
        lines = [f"2026 Dec  1 11:33:46.709 core %ETH_PORT_CHANNEL-{n}-FOP_CHANGED: %ABC-0-ERR: error\n"
                 for n in range(8)]
        text, counts, clipped = filter_weekly("".join(lines), nxos=True, limit=1024)
        self.assertEqual(text, "".join(lines[:6]))  # FOP_CHANGED is a selected level 5 event.
        self.assertEqual(counts["selected_notice"], 1)
        unrelated = lines[5].replace("FOP_CHANGED", "OTHER")
        self.assertEqual(filter_weekly(unrelated, nxos=True, limit=1024)[0], "")
        self.assertEqual(counts["unclassified"], 0)
        self.assertFalse(clipped)

    def test_unrecognized_records_remain_distinct_from_no_matches(self):
        for nxos, source in ((True, "unknown %ABC-3-ERR: error"),
                             (False, "ltm 12-15 09:00:00 unknown err warning")):
            text, counts, _ = filter_weekly(source, nxos=nxos, limit=1024)
            self.assertEqual(text, "")
            self.assertEqual(counts["unclassified"], 1)
            report = {"outputs": {"cmd": {"severity_counts": counts}}}
            self.assertEqual(severity_metadata(report, "cmd", text)["query_result"], "unclassified")
            self.assertEqual(severity_metadata({}, "cmd", text), {})

    def test_limit_preserves_whole_utf8_lines(self):
        line = "tmm 12-15 11:22:33 crit dátum\n"
        text, counts, clipped = filter_weekly(line * 3, nxos=False, limit=len(line.encode()) + 8)
        self.assertEqual(text, line)
        self.assertEqual(counts["2"], 3)
        self.assertTrue(clipped)
