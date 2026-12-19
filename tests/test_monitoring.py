import csv
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import monitoring
import outages
import portable


class MonitoringTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(outages, "STATE", self.folder))
        self.send = self.enterContext(patch.object(outages, "send_notification", return_value=1))

    def test_single_refresh_respects_pause_without_touching_batch_or_other_feeds(self):
        now = 100000
        original = {"checked": 99000, "events": []}
        state = {"alerts": ["github", "slack"], "attempt": now - 1, "probe": True,
                 "sources": {"github": original, "slack": original}}
        outages.save(state)
        issue = outages.incident("test", "Incident", "active")
        with patch.object(outages.time, "time", return_value=now) as clock, \
                patch.object(outages, "read_source", return_value=outages.FeedResult([issue])) as read, \
                patch.object(outages, "probe") as probe, patch.object(outages, "read_maintenance") as schedule, \
                patch.object(outages, "notification_session", return_value=None):
            outages.monitor_action(["snooze-service", "github", "15"])
            outages.monitor_action(["refresh-one", "github"])
            read.assert_called_once_with("github")
            probe.assert_not_called()
            schedule.assert_not_called()
            self.send.assert_not_called()
            result = outages.read_state()
            self.assertEqual(result["attempt"], now - 1)
            self.assertEqual(result["sources"]["slack"], original)
            self.assertEqual(result["sources"]["github"]["events"][0]["state"], "active")
            outages.monitor_action(["refresh-one", "slack"])
            self.send.assert_called_once()
            clock.return_value += 901
            read.return_value = outages.FeedResult([dict(issue, state="resolved")])
            outages.monitor_action(["refresh-one", "github"])
            self.assertEqual(self.send.call_count, 2)
            outages.monitor_action(["snooze-service", "github", "0"])
            self.assertEqual(outages.read_state()["servicePauses"], {})

    def test_clipboard_contains_only_public_incident_details(self):
        event = outages.incident("id", "Delayed jobs", "active")
        outages.save({"alerts": ["github"], "groups": {"Private": ["github"]},
                      "sources": {"github": {"checked": 42, "events": [event]}}})
        with patch.object(subprocess, "run") as run:
            outages.monitor_action(["copy-incident", "github"])
            body = run.call_args.kwargs["input"]
            self.assertIn("Delayed jobs", body)
            self.assertIn(outages.SOURCES["github"][3], body)
            self.assertNotIn("Private", body)

    def test_connection_log_requires_opt_in_and_counts_contiguous_stages_once(self):
        state = {}
        monitoring.observe(state, "none", 30, 30)
        self.assertEqual(state, {})
        state["recordHealth"] = True
        for status, now in [("full", 30), ("none", 70), ("limited", 130), ("full", 150)]:
            monitoring.observe(state, status, now, now)
        summary = monitoring.report(state, 7, 150)
        self.assertEqual((summary["count"], summary["interrupted"], summary["longest"]), (1, 80, 80))
        self.assertEqual(summary["observed"], 120)

    def test_excludes_sleep_restart_unverified_and_clock_gaps(self):
        state = {"recordHealth": True}
        for now, uptime in [(10, 10), (30, 30), (300, 40), (310, 50), (1000, 740)]:
            monitoring.observe(state, "none", now, uptime)
        state["monitorSession"] = "new"
        self.assertIsNone(monitoring.observe(state, "full", 1020, 760))
        monitoring.observe(state, "unknown", 1040, 780)
        monitoring.observe(state, "full", 1070, 810)
        summary = monitoring.report(state, 7, 1070)
        self.assertEqual(summary["interrupted"], 30)
        self.assertEqual(summary["observed"], 50)

    def test_clipped_report_and_private_csv(self):
        day = monitoring.DAY
        state = {"connectionLog": [{"status": "limited", "start": day, "end": day + 300},
                                   {"status": "none", "start": 3 * day - 100, "end": 3 * day + 200}]}
        week = monitoring.report(state, 7, 10 * day)
        month = monitoring.report(state, 30, 10 * day)
        self.assertEqual(week["interrupted"], 200)
        self.assertEqual(month["interrupted"], 600)
        path = Path(monitoring.export_report(month, self.folder))
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.assertEqual(list(csv.reader(io.StringIO(path.read_text())))[1][2:], ["2", "600", "300"])

    def test_correlates_only_contemporaneous_failures(self):
        state = dict(allFeedsFailed=True, connection="unverified", probe=True, connectionReason="dns",
                     failedBatchAt=100, connectionChecked=100)
        self.assertEqual(monitoring.diagnosis(state, "full", 110), "dns")
        self.assertEqual(monitoring.diagnosis(state, "portal", 110), "portal")
        self.assertEqual(monitoring.diagnosis(state, "full", 500), "full")
        state["connectionChecked"] = 80
        self.assertEqual(monitoring.diagnosis(state, "full", 110), "full")

    def test_recovery_once_and_global_pause(self):
        outages.save({"recordHealth": True, "connectionAlerts": True})
        for status in ("full", "none", "none", "full", "full"):
            outages.monitor_action(["observe", status, "session"])
        self.assertEqual([item.args[0] for item in self.send.call_args_list],
                         ["Connection problem", "Internet access restored"])
        state = outages.read_state()
        state["snooze"] = 9999999999
        outages.save(state)
        outages.monitor_action(["observe", "none", "session"])
        self.assertEqual(self.send.call_count, 2)

    def test_separate_local_and_public_inputs(self):
        for kind, value in [("website", "https://127.0.0.1/"), ("website", "https://192.168.1.1/"),
                            ("website", "https://example.org/?key=value"), ("website", "http://example.org/"),
                            ("device", "example.org"), ("device", "8.8.8.8"), ("device", "192.168.1.0/24")]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                monitoring.target_address(kind, value, outages.service_url)
        with patch.object(subprocess, "run") as ping:
            ping.return_value.returncode = 0
            self.assertEqual(monitoring.ping("192.168.1.20"), "Responding")
            self.assertEqual(ping.call_args.args[0][-1], "192.168.1.20")

    def test_website_redirect_is_not_followed_private_dns_rejected(self):
        with patch.object(outages.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("10.0.0.2", 443))]), \
                patch.object(outages.socket, "socket") as sock:
            self.assertEqual(outages.check_website("https://example.org/"), "Unverified")
            sock.assert_not_called()
        with patch.object(outages, "public_connection") as transport:
            conn = transport.return_value.__enter__.return_value
            conn.getresponse.return_value.__enter__.return_value.status = 302
            self.assertEqual(outages.check_website("https://example.org/"), "Redirect received")
            self.assertEqual(conn.request.call_count, 1)

    def test_manual_target_lifecycle_and_alerts(self):
        created = outages.monitor_action(["add-target", "website", "Site", "https://example.org/"])
        key = created["addedTarget"]
        self.assertFalse(created["targets"][0]["alert"])
        outages.monitor_action(["target-alert", key, "true"])
        with patch.object(outages, "check_target") as check, patch.object(outages.time, "time", return_value=10000) as clock:
            outages.monitor_action(["monitor-poll", "full", "session"])
            outages.monitor_action(["check-target", "none", "session", key])
            check.assert_not_called()
            for response in ("Responding", "HTTP 503", "HTTP 503", "HTTP 503", "Responding"):
                clock.return_value += 300
                check.return_value = response
                outages.monitor_action(["check-target", "full", "session", key])
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(self.send.call_args.args[1], "Responding again")
        self.assertNotIn("targets", portable.preferences(outages.read_state(), []))
        outages.monitor_action(["remove-target", key])
        self.assertEqual(outages.read_state()["targets"], {})

    @unittest.skipUnless(shutil.which("node"), "Requires Node for dashboard JavaScript")
    def test_dashboard_correlation_and_group_suggestions(self):
        source = Path(outages.__file__).with_name("Dashboard.qml").read_text()
        start = source.index("    function hasCurrentStatus")
        functions = source[start:source.index("    Timer {", start)]
        body = source.split("readonly property var suggestions: {", 1)[1].split("\n    }", 1)[0]
        script = functions + "\nfunction suggest(dataModel) {" + body + "\n}\n" + """
const assert = require('node:assert/strict');
const rows = ['github','openai','steam'].map(id => ({id, favourite:true, kind:'feed'}));
assert.deepEqual(suggest({rows}), [{name:'Development', members:['github','openai']}]);
assert.deepEqual(suggest({rows, groups:{Development:['github']}}), []);
const model = {rows, attempt:1000, failedBatchAt:1000, allFeedsFailed:true, failedBatchSize:3,
    connectionChecked:1000, probe:true, connection:'unverified', connectionReason:'dns'};
assert.equal(verdictFor(model, 'full', 1001, 'unknown').headline, 'Possible DNS problem');
assert.equal(verdictFor(model, 'portal', 1001).headline, 'This network needs you to sign in');
"""
        subprocess.run(["node", "-e", script], check=True, timeout=5)
