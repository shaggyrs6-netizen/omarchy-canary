import datetime as dt
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

import outages
import portable


class PersonalTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(outages, "STATE", self.folder))

    def test_settings_round_trip_excludes_runtime_and_keeps_cache(self):
        key = "custom-" + "1" * 32
        url = "https://status.example.org/"
        state = {"country": "GB", "favourites": [key, "github"], "alerts": ["github"],
                 "custom": {key: {"name": "Test", "url": url, "feed": outages.statuspage_endpoint(url)}},
                 "alertComponents": {"github": ["actions"]}, "background": True,
                 "quietStart": 1365, "groups": {"Work": [key, "github"]},
                 "notificationRefs": {"test": 15}, "sources": {"github": {"checked": 42}}}
        outages.save(state)
        path = outages.preference_command(["export", str(self.folder)])["exported"]
        doc = json.loads(Path(path).read_text())
        self.assertNotIn("sources", doc["settings"])
        self.assertNotIn("notificationRefs", doc["settings"])
        preview = outages.preference_command(["preview-import", path])["preview"]
        self.assertEqual(preview["custom"], [url])
        outages.save({"sources": state["sources"], "snooze": 1234})
        outages.preference_command(["import", path, preview["checksum"]])
        restored = outages.read_state()
        self.assertEqual(restored["snooze"], 1234)
        self.assertEqual(restored["sources"]["github"]["checked"], 42)
        self.assertTrue(restored["sources"]["github"]["baselinePending"])
        self.assertEqual(portable.preferences(restored, outages.favourite_ids(restored)), doc["settings"])

    def test_changed_file_and_malformed_settings_leave_state_alone(self):
        outages.save({"country": "US"})
        path = Path(outages.preference_command(["export", str(self.folder)])["exported"])
        original = outages.read_state()
        checksum = outages.preference_command(["preview-import", str(path)])["preview"]["checksum"]
        path.write_text(path.read_text() + " ")
        with self.assertRaises(ValueError):
            outages.preference_command(["import", str(path), checksum])
        doc = json.loads(path.read_text())
        for field, value in [("quietStart", -1), ("alerts", ["steam"]), ("groups", {"Bad": ["unknown"]}),
                             ("background", "yes"), ("custom", {"github": {"url": "file:///test"}})]:
            invalid = dict(doc, settings={**doc["settings"], field: value})
            path.write_text(json.dumps(invalid))
            with self.assertRaises(ValueError):
                outages.preference_command(["preview-import", str(path)])
        self.assertEqual(outages.read_state(), original)

    def test_groups_change_alert_context_and_leave_subscriptions_alone(self):
        outages.save({"alerts": ["github"]})
        for name in ("Trading", "Development"):
            outages.preference_command(["group", "", name, "github"])
        state = outages.read_state()
        event = outages.incident("one", "API", "active")
        with patch.object(outages, "send_notification", return_value=1) as send:
            outages.notify_incidents([("GitHub", outages.SOURCES["github"][3], [("active", event)])],
                                     {}, None, state)
        self.assertIn("Trading, Development", send.call_args.args[1])
        outages.preference_command(["group", "Trading", "Work", "github"])
        outages.preference_command(["group", "Work", ""])
        self.assertEqual(outages.read_state()["groups"], {"Development": ["github"]})
        self.assertEqual(outages.read_state()["alerts"], ["github"])

    def test_history_preserves_provider_and_local_times(self):
        now = time.time()
        row = dict(outages.incident("issue", "Test", "active"), startedAt=now - 300)
        cache, _ = outages.merge({}, [row], now - 200)
        cache, _ = outages.merge(cache, [row], now - 100)
        cache, _ = outages.merge(cache, [dict(row, state="resolved", resolvedAt=now - 30)], now)
        state = {"sources": {"github": cache}}
        history = outages.history_for(state, "github")
        self.assertEqual(history[0]["seen"], now - 200)
        self.assertEqual(history[0]["end"], now - 30)
        self.assertTrue(history[0]["providerEnd"])
        with patch.object(outages.time, "time", return_value=now + 31 * 86400):
            self.assertEqual(outages.history_for(state, "github"), [])

    def test_schedules_and_digest_choice(self):
        def stamp(day, hour, minute):
            return dt.datetime(2026, 12, day, hour, minute).timestamp()
        for start, end, expected in [("09:15", "17:45", stamp(4, 17, 45)),
                                     ("09:15", "06:30", stamp(5, 6, 30))]:
            outages.preference_command(["schedule", start, end])
            state = outages.read_state()
            self.assertEqual(outages.quiet_hours_end(stamp(4, 9, 15), state), expected)
            self.assertFalse(outages.quiet_hours_end(expected, state))
        with self.assertRaises(ValueError):
            outages.preference_command(["schedule", "12:00", "12:00"])
        state.update(quiet=True, digest=False, alerts=["github"],
                     quietDigest={"until": expected, "services": {"github": {"started": 1, "resolved": 0}}})
        outages.save(state)
        self.assertIsNone(outages.take_quiet_digest(expected))

    def test_discovery_is_opt_in_and_does_not_save(self):
        self.assertEqual(outages.discover("https://github.com/org")["candidate"], outages.SOURCES["github"][3])
        with patch.object(outages, "read_custom_feed", return_value=outages.FeedResult([])) as read:
            self.assertEqual(outages.discover("https://example.org/path")["candidate"], "https://status.example.org/")
            read.assert_called_once_with("https://status.example.org/api/v2/incidents.json")
        self.assertEqual(outages.read_state(), {})

    @unittest.skipUnless(shutil.which("qrencode"), "Requires qrencode")
    def test_offline_qr(self):
        qr = outages.preference_command(["qr", "https://example.org/"])["qr"]
        self.assertTrue(qr.startswith("data:image/png;base64,iVBOR"))
        with self.assertRaises(ValueError):
            outages.preference_command(["qr", "file:///test"])

    def test_old_parser_caches_require_new_body(self):
        entry = {"checked": 1, "events": [], "validatorUrl": "url", "validators": {"ETag": '"abc"'}}
        self.assertEqual(outages.cached_validators(entry, "url"), {})
