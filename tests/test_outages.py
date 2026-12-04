import contextlib
import datetime as dt
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import outages


class OutageTests(unittest.TestCase):
    def test_update_check_compares_versions_and_uses_own_release_page(self):
        cases = [
            ("v0.4.1", "0.4.1", False),
            ("v0.4.2", "0.4.2", False),
            ("v0.4.10", "0.4.10", True),
        ]
        for tag, version, available in cases:
            with self.subTest(tag=tag), tempfile.TemporaryDirectory() as folder, \
                    patch.object(outages, "STATE", Path(folder)), \
                    patch.object(Path, "read_text", return_value='{"version": "0.4.2"}'), \
                    patch.object(outages, "fetch", return_value=json.dumps({
                        "tag_name": tag, "draft": False, "prerelease": False,
                        "html_url": "https://example.org/ignored",
                    }).encode()) as fetch, contextlib.redirect_stdout(io.StringIO()) as output:
                outages.main(["check-update"])
                fetch.assert_called_once_with(outages.RELEASES_API)
                result = json.loads(output.getvalue())
                self.assertEqual(result["installedVersion"], "0.4.2")
                self.assertEqual(result["latestVersion"], version)
                self.assertEqual(result.get("releaseUrl"), outages.RELEASE_TAG_URL + tag if available else None)
                self.assertEqual(list(Path(folder).iterdir()), [])

    def test_update_check_reports_failure_for_invalid_or_unavailable_release(self):
        responses = [
            b"not JSON",
            b'{"tag_name":"v0.5.0-beta","draft":false,"prerelease":true}',
            b'{"tag_name":"v0.5.0","draft":true,"prerelease":false}',
            b'{"tag_name":"v0.5.0/other","draft":false,"prerelease":false}',
            HTTPError(outages.RELEASES_API, 403, "rate limit", None, None),
        ]
        for response in responses:
            with self.subTest(response=response), patch.object(outages, "fetch") as fetch, \
                    contextlib.redirect_stderr(io.StringIO()):
                if isinstance(response, HTTPError):
                    fetch.side_effect = response
                else:
                    fetch.return_value = response
                self.assertEqual(outages.check_update(), {"updateError": True})

    def test_public_notices_show_newest_by_publication_without_claiming_health(self):
        def feed(*items):
            rows = "".join(
                f"<item><guid>{key}</guid><title>{title}</title><pubDate>{date}</pubDate></item>"
                for key, title, date in items
            )
            return f"<rss><channel><title>Public notices</title>{rows}</channel></rss>".encode()

        old = ("old", "Older notice", "Fri, 27 Nov 2026 08:00:00 GMT")
        newest = ("new", "Newest notice", "Sun, 29 Nov 2026 08:00:00 GMT")
        middle = ("middle", "Another new notice", "Sat, 28 Nov 2026 08:00:00 GMT")
        for source in ("aws", "azure"):
            now = dt.datetime(2026, 11, 30, tzinfo=dt.timezone.utc).timestamp()
            with self.subTest(source=source), patch.object(outages.time, "time", return_value=now):
                # Simulate a cache created before publication dates were stored.
                stored = {"checked": now - 60, "events": [outages.incident(*old[:2], "notice")]}
                incoming = outages.parse(source, feed(newest, middle, old))
                self.assertGreater(incoming[0]["publishedAt"], incoming[1]["publishedAt"])
                state, changes = outages.merge(stored, incoming, now)
                self.assertEqual(changes, [("notice", incoming[0]), ("notice", incoming[1])])
                result = outages.view({"sources": {source: state}, "alerts": [source]})
                row = next(row for row in result["rows"] if row["id"] == source)
                self.assertEqual(row["details"][0]["title"], "Newest notice")
                self.assertTrue(row["noticeOnly"] and row["checkSucceeded"])
                self.assertFalse(row["healthKnown"] or row["active"])
                failed, changes = outages.merge(state, None, now + 1)
                row = next(row for row in outages.view({"sources": {source: failed}})["rows"]
                           if row["id"] == source)
                self.assertFalse(row["checkSucceeded"])
                self.assertEqual(row["details"][0]["title"], "Newest notice")
                self.assertEqual(changes, [])

    def test_muted_checks_update_cache_without_sending_or_replaying_alerts(self):
        source = "aws"
        night = dt.datetime(2026, 11, 30, 7, 0).timestamp()
        day = dt.datetime(2026, 11, 30, 8, 0).timestamp()
        muted = outages.incident("muted", "Notice during mute", "notice")
        later = outages.incident("later", "Notice after mute", "notice")
        for prefs in ({"quiet": True}, {"snooze": day}):
            with self.subTest(prefs=prefs), tempfile.TemporaryDirectory() as folder, \
                    patch.multiple(outages, STATE=Path(folder), SOURCES={source: outages.SOURCES[source]}), \
                    patch.object(outages, "read_source", return_value=[muted]) as read, \
                    patch.object(outages, "notify_incidents") as notify, \
                    patch.object(outages.time, "time", return_value=night) as clock:
                outages.save({"alerts": [source], "sources": {source: {"checked": night - 60}}, **prefs})
                state = outages.run_refresh("refresh")
                self.assertEqual(state["sources"][source]["events"][0]["id"], "muted")
                self.assertEqual(outages.view(state)["snoozeUntil"], prefs.get("snooze", 0))
                notify.assert_not_called()
                clock.return_value = day
                outages.run_refresh("refresh")
                notify.assert_not_called()
                clock.return_value += 60
                read.return_value = [later, muted]
                outages.run_refresh("refresh")
                self.assertEqual(notify.call_count, 1)
                self.assertEqual(notify.call_args.args[0][0][2], [("notice", later)])

    def test_public_notices_without_dates_use_first_seen_time(self):
        item = b"<item><guid>new</guid><title>Undated notice</title><pubDate>invalid</pubDate></item>"
        new = outages.parse("aws", b"<rss><channel><title>Notices</title>" + item + b"</channel></rss>")[0]
        self.assertNotIn("publishedAt", new)
        old = outages.incident("old", "Older notice", "notice")
        now = time.time()
        baseline, changes = outages.merge({}, [old], now - 120)
        self.assertEqual(changes, [])
        current, _ = outages.merge(baseline, [new, old], now - 60)
        current, changes = outages.merge(current, [old, new], now)
        row = next(row for row in outages.view({"sources": {"aws": current}})["rows"] if row["id"] == "aws")
        self.assertEqual(row["details"][0]["title"], "Undated notice")
        self.assertEqual(changes, [])

    def test_directory_catalogue_integrity(self):
        feeds = set(outages.SOURCES)
        links = set(outages.LINKS)
        self.assertFalse(feeds & links)
        category_ids = [key for keys in outages.CATEGORIES.values() for key in keys]
        self.assertEqual(len(category_ids), len(set(category_ids)))
        self.assertLessEqual(set(category_ids) | set(outages.SEARCH_ALIASES), feeds | links)
        self.assertLessEqual(set(outages.LINK_LABELS), links)
        self.assertLessEqual(set(outages.SOURCE_COUNTRIES), feeds)
        url_ids = {}
        for key, (country, _, _, url, *alert_help) in outages.LINKS.items():
            with self.subTest(link=key):
                self.assertIn(country, outages.COUNTRIES)
                url_ids.setdefault(outages.service_url(url), set()).add(key)
                for help_url in alert_help:
                    self.assertTrue(outages.service_url(help_url))
        for key, (_, _, endpoint, page) in outages.SOURCES.items():
            with self.subTest(feed=key):
                self.assertIn(outages.SOURCE_COUNTRIES.get(key, "global"), outages.COUNTRIES)
                self.assertTrue(outages.service_url(endpoint))
                url_ids.setdefault(outages.service_url(page), set()).add(key)
        shared_pages = {frozenset(keys) for keys in url_ids.values() if len(keys) > 1}
        self.assertLessEqual(shared_pages, {
            frozenset({"att", "att-mobile"}),
            frozenset({"fios", "verizon-mobile"}),
        })

    def test_statuspage_and_grok_parsers(self):
        body = json.dumps({"incidents": [{
            "id": "abc", "name": "Service issue", "status": "resolved", "impact": "major",
            "components": [{"name": "API"}],
        }]}).encode()
        self.assertEqual(outages.parse("github", body), [
            outages.incident("abc", "Service issue", "resolved", 2, ["API"]),
        ])
        rss = b"""<rss><channel><title>Status</title>
          <item><guid>1</guid><title>[Grok Bot] Delay</title><category>active</category></item>
          <item><guid>2</guid><title>[Grok Web] Delay</title><category>active</category></item>
        </channel></rss>"""
        self.assertEqual(outages.parse("grok", rss), [
            outages.incident("1", "Delay", "active"),
        ])

    def test_alert_lifecycle_and_missing_incident(self):
        incident = outages.incident("abc", "Service issue", "active", 1)
        state, _ = outages.merge({}, [], 1)
        state, changes = outages.merge(state, [incident], 2)
        self.assertEqual(changes, [("active", incident)])
        state, changes = outages.merge(state, [incident], 3)
        self.assertEqual(changes, [])
        state, changes = outages.merge(state, [], 4)
        self.assertEqual(changes, [])
        self.assertEqual(state["events"][0]["confirmed"], 3)
        view = outages.view({"alerts": ["github"], "sources": {"github": state}})
        github = next(row for row in view["rows"] if row["id"] == "github")
        self.assertTrue(github["cachedActive"])
        self.assertFalse(github["active"])
        self.assertTrue(github["healthKnown"])
        self.assertTrue(github["missingActive"])
        self.assertFalse(github["details"][0]["current"])
        severity = dict(incident, severity=2)
        state, changes = outages.merge(state, [severity], 5)
        self.assertEqual(changes, [("escalated", severity)])
        resolved = dict(severity, state="resolved")
        state, changes = outages.merge(state, [resolved], 6)
        self.assertEqual(changes, [("resolved", resolved)])
        _, changes = outages.merge(state, [resolved], 7)
        self.assertEqual(changes, [])

    def test_statuspage_skips_maintenance_in_builtin_and_custom_feeds(self):
        maintenance = [
            {"id": status, "name": status, "status": status, "impact": "maintenance"}
            for status in ("scheduled", "in_progress", "verifying", "completed", "resolved")
        ]
        maintenance.append({"id": "scheduled-other", "name": "Planned work",
                            "status": "scheduled", "impact": "none"})
        issue = {"id": "real", "name": "Service problem", "status": "investigating", "impact": "major"}
        payload = json.dumps({"page": {"id": "test"}, "incidents": maintenance + [issue]})
        for kind in ("summary", "custom-statuspage"):
            with self.subTest(kind=kind):
                self.assertEqual(outages.parse(None, payload, kind), [
                    outages.incident("real", "Service problem", "active", 2),
                ])

    def test_missing_incident_ages_out_on_success_without_a_recovery_alert(self):
        incident = outages.incident("old", "Disappeared incident", "active", 1)
        cache, _ = outages.merge({}, [incident], 100)
        missing_at = 400
        expires = missing_at + outages.MISSING_INCIDENT_GRACE
        cache, _ = outages.merge(cache, [], missing_at)
        cache, _ = outages.merge(cache, [], expires - 1)
        cache, _ = outages.merge(cache, None, expires)
        self.assertEqual(cache["events"][0]["state"], "active")
        self.assertEqual(cache["events"][0]["missingSince"], missing_at)
        cache, changes = outages.merge(cache, [], expires + 1)
        self.assertEqual(changes, [])
        with patch.object(outages.time, "time", return_value=expires + 1):
            model = outages.view({"alerts": ["github"], "sources": {"github": cache}})
        github = next(row for row in model["rows"] if row["id"] == "github")
        self.assertTrue(github["healthKnown"])
        self.assertFalse(github["cachedActive"])
        self.assertFalse(github["missingActive"])
        self.assertEqual(github["details"][0]["title"], "Disappeared incident · No longer listed by provider")
        self.assertEqual(model["recoveries"], [])

        reappeared, changes = outages.merge(cache, [incident], expires + 2)
        self.assertEqual(changes, [])
        self.assertNotIn("missingSince", reappeared["events"][0])
        self.assertEqual(reappeared["events"][0]["state"], "active")
        _, changes = outages.merge(reappeared, [dict(incident, state="resolved")], expires + 3)
        self.assertEqual([change for change, _ in changes], ["resolved"])

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed to run the actual QML JavaScript")
    def test_qml_distinguishes_awaiting_confirmation_and_unavailable_feeds(self):
        now = 1000
        incident = outages.incident("old", "Disappeared incident", "active")
        cache, _ = outages.merge({}, [incident], now - 100)
        missing, _ = outages.merge(cache, [], now)
        failing, _ = outages.merge(missing, None, now + 1)
        with patch.object(outages.time, "time", return_value=now):
            def display(entry):
                return next(row for row in outages.view({"alerts": ["github"], "sources": {"github": entry}})["rows"]
                            if row["id"] == "github")

            awaiting = display(missing)
            unavailable = display(failing)
            active = display(cache)
        dashboard = Path(outages.__file__).with_name("Dashboard.qml").read_text()
        start = dashboard.index("    function hasCurrentStatus")
        functions = dashboard[start:dashboard.index("    Timer {", start)]
        script = functions + """
const {now, awaiting, unavailable, active} = JSON.parse(process.argv[1]);
console.log(JSON.stringify([
    serviceIndicator([awaiting], now),
    serviceIndicator([unavailable], now),
    serviceIndicator([awaiting], now + 901),
    serviceIndicator([awaiting, {...active, name: "Another service"}], now),
    feedFailureText(1), feedFailureText(2), feedFailureText(0)
]));
"""
        result = subprocess.run(
            ["node", "-e", script, json.dumps(dict(now=now, awaiting=awaiting, unavailable=unavailable, active=active))],
            capture_output=True, text=True, check=True, timeout=5,
        )
        pending, failed, stale, mixed, one_failure, two_failures, no_failures = json.loads(result.stdout)
        self.assertEqual(pending["level"], "neutral")
        self.assertTrue(pending["stale"])
        self.assertIn("Awaiting confirmation: GitHub", pending["detail"])
        self.assertNotIn("Unavailable:", pending["detail"])
        for result in (failed, stale):
            self.assertEqual(result["level"], "unknown")
            self.assertIn("Unavailable: GitHub", result["detail"])
        self.assertEqual(mixed["level"], "amber")
        self.assertIn("Awaiting confirmation: GitHub", mixed["detail"])
        self.assertTrue(mixed["stale"])
        self.assertTrue(one_failure.startswith("One status feed"))
        self.assertTrue(two_failures.startswith("2 status feeds"))
        self.assertEqual(no_failures, "")

    def test_background_poll_retries_complete_failures_on_next_interval(self):
        catalog = {key: outages.SOURCES[key] for key in ("github", "slack")}
        now = 1000
        for selected, probe_enabled in ((list(catalog), False), (["github"], True)):
            with self.subTest(selected=selected, probe=probe_enabled), tempfile.TemporaryDirectory() as folder, \
                    patch.multiple(outages, STATE=Path(folder), SOURCES=catalog), \
                    patch.object(outages.time, "time", return_value=now) as clock, \
                    patch.object(outages, "probe", return_value=False), \
                    patch.object(outages, "read_source", return_value=None) as read:
                outages.save({"background": True, "probe": probe_enabled, "favourites": selected})
                for i in range(3):
                    clock.return_value = now + i * outages.POLL_INTERVAL
                    state = outages.run_refresh("poll")
                    self.assertEqual(state["failedBatchSize"], len(selected))
                    for source in state["sources"].values():
                        self.assertEqual(source["failures"], i + 1)
                        self.assertEqual(source["backoffFailures"], 0)
                        self.assertEqual(source["retry"], clock.return_value + outages.POLL_INTERVAL)
                read.reset_mock()
                read.return_value = []
                clock.return_value += outages.POLL_INTERVAL
                state = outages.run_refresh("poll")
                self.assertEqual(read.call_count, len(selected))
                self.assertEqual(state["failedBatchSize"], 0)
                self.assertTrue(all(source["failures"] == 0 for source in state["sources"].values()))

    def test_poll_retry_slack_preserves_individual_backoff_and_batch_count(self):
        catalog = {key: outages.SOURCES[key] for key in ("github", "slack")}
        state = {"favourites": ["github"]}
        now = 1000
        with patch.object(outages, "SOURCES", catalog), \
                patch.object(outages, "read_source", return_value=None) as read, \
                patch.object(outages.time, "time", return_value=now) as clock:
            outages.refresh(state, False, selected_only=True, polling=True)
            self.assertEqual(outages.view(state)["failedBatchSize"], 1)
            read.reset_mock()
            clock.return_value = now + outages.POLL_INTERVAL - 0.05
            outages.refresh(state, False, selected_only=True)
            read.assert_not_called()
            outages.refresh(state, False, selected_only=True, polling=True)
            read.assert_called_once_with("github")
            retry = state["sources"]["github"]["retry"]
            self.assertEqual(retry, clock.return_value + 2 * outages.POLL_INTERVAL)
            read.reset_mock()
            read.return_value = []
            clock.return_value += outages.POLL_INTERVAL
            state["favourites"].append("slack")
            outages.refresh(state, False, selected_only=True, polling=True)
            read.assert_called_once_with("slack")
            self.assertEqual(state["sources"]["github"]["retry"], retry)
            self.assertEqual(outages.view(state)["failedBatchSize"], 0)

    def test_reopen_retries_a_failed_batch_with_its_own_rate_limit(self):
        catalog = {key: outages.SOURCES[key] for key in ("github", "slack")}
        state = {"attempt": 1000, "fullAttempt": 1000, "sources": {
            key: {"checked": 900, "events": [], "failures": 3, "retry": 2200}
            for key in catalog
        }}
        with patch.object(outages, "SOURCES", catalog), patch.object(outages, "read_source", return_value=None) as read:
            with patch.object(outages.time, "time", return_value=1030):
                outages.refresh(state, False, reopen=True)
                read.assert_not_called()
            with patch.object(outages.time, "time", return_value=1400):
                outages.refresh(state, False)
                read.assert_not_called()
                outages.refresh(state, False, reopen=True)
            self.assertEqual({call.args[0] for call in read.call_args_list}, set(catalog))
            self.assertTrue(outages.view(state)["allFeedsFailed"])
            read.reset_mock()
            with patch.object(outages.time, "time", return_value=1420):
                outages.refresh(state, False, reopen=True)
                read.assert_not_called()
            read.return_value = []
            with patch.object(outages.time, "time", return_value=1460):
                outages.refresh(state, False, reopen=True)
            self.assertEqual(read.call_count, 2)
            self.assertFalse(outages.view(state)["allFeedsFailed"])
            self.assertTrue(all(not entry["failures"] for entry in state["sources"].values()))

    def test_reopen_respects_an_individual_feed_backoff(self):
        catalog = {key: outages.SOURCES[key] for key in ("github", "slack")}
        state = {"attempt": 1000, "fullAttempt": 1000, "sources": {
            "github": {"checked": 900, "events": [], "failures": 3, "retry": 2200},
            "slack": {"checked": 1000, "events": [], "failures": 0},
        }}
        with patch.object(outages.time, "time", return_value=1400), \
                patch.object(outages, "SOURCES", catalog), patch.object(outages, "read_source", return_value=[]) as read:
            outages.refresh(state, False, reopen=True)
        read.assert_called_once_with("slack")
        self.assertFalse(state["allFeedsFailed"])
        self.assertEqual(state["sources"]["github"]["retry"], 2200)

    def test_bad_feed_and_deadline_keep_good_results_and_old_incidents(self):
        incident = outages.incident("abc", "Old issue", "active")
        old_cache, _ = outages.merge({}, [incident], 1)
        state = {"sources": {"github": old_cache, "claude": old_cache}}
        release = Event()

        def fetch_source(key):
            if key == "github":
                raise http.client.IncompleteRead(b"private response")
            if key == "claude":
                release.wait(3)
            return []

        catalog = {key: outages.SOURCES[key] for key in ("github", "claude", "slack")}
        log = io.StringIO()
        try:
            with patch.multiple(outages, SOURCES=catalog, read_source=fetch_source,
                                CHECK_DEADLINE=0.3), contextlib.redirect_stderr(log):
                outages.refresh(state, True)
        finally:
            release.set()
        self.assertEqual(state["sources"]["slack"]["checked"], state["attempt"])
        for key in ("github", "claude"):
            feed = state["sources"][key]
            self.assertEqual(feed["failures"], 1)
            self.assertEqual(feed["events"][0]["id"], "abc")
            self.assertGreater(feed["retry"], state["attempt"])
        self.assertIn("github: IncompleteRead", log.getvalue())
        self.assertIn("claude: refresh deadline exceeded", log.getvalue())
        self.assertNotIn("private response", log.getvalue())

    def test_cli_exits_and_saves_while_network_check_is_stuck(self):
        code = """
import time
import outages

outages.SOURCES = {key: outages.SOURCES[key] for key in ("github", "slack")}
outages.CHECK_DEADLINE = 0.2

def read_source(key):
    if key == "github":
        time.sleep(10)
    return []

outages.read_source = read_source
outages.main(["refresh"])
"""
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run(
                [sys.executable, "-B", "-c", code],
                cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, "XDG_STATE_HOME": folder},
                capture_output=True, text=True, check=True, timeout=3,
            )
            state = json.loads((Path(folder) / "omarchy-service-outages/state.json").read_bytes())
            self.assertEqual(state["sources"]["slack"]["checked"], state["attempt"])
            self.assertEqual(state["sources"]["github"]["failures"], 1)
            self.assertIn("github: refresh deadline exceeded", result.stderr)

    def test_successful_feed_does_not_wait_for_probe(self):
        release = Event()
        finished = Event()

        def stalled_probe(_):
            release.wait(3)
            finished.set()
            return False

        state = {"probe": True}
        try:
            with patch.multiple(outages, SOURCES={"github": outages.SOURCES["github"]},
                                read_source=lambda _: [], probe=stalled_probe):
                outages.refresh(state, True)
                self.assertFalse(finished.is_set())
        finally:
            release.set()
        self.assertEqual(state["connection"], "reachable")

    def test_failed_save_preserves_existing_json(self):
        with tempfile.TemporaryDirectory() as folder:
            state_dir = Path(folder)
            saved = state_dir / "state.json"
            saved.write_text('{"country": "US"}')
            with patch.object(outages, "STATE", state_dir):
                with self.assertRaises(TypeError):
                    outages.save({"unserialisable": object()})
            self.assertEqual(json.loads(saved.read_bytes()), {"country": "US"})
            self.assertEqual(list(state_dir.iterdir()), [saved])

    def test_custom_link_and_country_persist_and_feed_can_be_enabled(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)):
            def run(*args):
                output = io.StringIO()
                with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                    self.assertIsNone(outages.main(args))
                return json.loads(output.getvalue())

            self.assertEqual(run("country", "DE")["country"], "DE")
            self.assertIn("inputError", run("add-custom", "Invalid", "file:///etc/passwd"))
            with patch.object(outages, "read_custom_feed", side_effect=ValueError):
                result = run("add-custom", "My provider", "https://status.example.org/")
            key = result["added"]
            row = next(row for row in result["rows"] if row["id"] == key)
            self.assertEqual(row["kind"], "link")
            self.assertTrue(row["favourite"])
            self.assertNotIn("alert", row)
            self.assertFalse(next(row for row in result["rows"] if row["id"] == "xfinity")["inDirectory"])

            baseline = outages.incident("old", "Existing incident", "active")
            with patch.object(outages, "read_custom_feed", return_value=[baseline]), \
                    patch.object(outages, "send_notification") as notify:
                result = run("add-custom", "My provider", "https://status.example.org/")
                self.assertEqual(result["added"], key)
                row = next(row for row in result["rows"] if row["id"] == key)
                self.assertEqual(row["kind"], "feed")
                self.assertFalse(row["alert"])
                self.assertTrue(row["active"])
                run("alert", key)
                notify.assert_not_called()

            with patch.multiple(outages, SOURCES={}, read_custom_feed=lambda _: [dict(baseline, state="resolved")]), \
                    patch.object(outages, "send_notification") as notify:
                run("refresh")
                notify.assert_called_once_with(
                    "My provider · resolved · Existing incident",
                    [{"label": "Open status page", "argv": ["xdg-open", "https://status.example.org/"]}],
                )
            run("country", "GB")
            self.assertTrue(next(row for row in run("status")["rows"] if row["id"] == key)["favourite"])

    def test_remove_custom_link_and_feed_preserves_other_services(self):
        incident = outages.incident("old", "Existing incident", "active")
        checker = {"name": "Local outage checker", "url": "https://example.org/outages"}
        feed = {"name": "Custom feed", "url": "https://example.org/",
                "feed": "https://example.org/api/v2/incidents.json"}
        state = {
            "country": "GB", "background": True,
            "custom": {"custom-link": checker, "custom-feed": feed},
            "favourites": ["custom-link", "custom-feed", "github"],
            "alerts": ["custom-feed", "github"],
            "sources": {"custom-feed": {"events": [incident]}, "github": {}},
        }
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)):
            outages.save(state)
            for key in ("github", "custom-link", "custom-feed", "custom-feed"):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    outages.main(["remove-custom", key])
                rows = json.loads(output.getvalue())["rows"]
                self.assertTrue(any(row["id"] == "github" and row["favourite"] and row["alert"] for row in rows))
                if key != "github":
                    self.assertFalse(any(row["id"] == key for row in rows))

            saved = json.loads((Path(folder) / "state.json").read_bytes())
            self.assertEqual(saved, {
                "country": "GB", "background": True, "custom": {},
                "favourites": ["github"], "alerts": ["github"], "sources": {"github": {}},
                "revision": 5,
            })

    def test_custom_feed_requires_statuspage_metadata_and_ignores_maintenance(self):
        with self.assertRaises(KeyError):
            outages.parse(None, b'{"incidents":[]}', "custom-statuspage")
        data = json.dumps({"page": {"id": "public"}, "incidents": [
            {"id": "a", "name": "Maintenance", "status": "in_progress", "impact": "maintenance"},
            {"id": "b", "name": "<b>Failure</b>", "status": "identified", "impact": "major"},
        ]}).encode()
        self.assertEqual(outages.parse(None, data, "custom-statuspage"), [
            outages.incident("b", "‹b›Failure‹/b›", "active", 2),
        ])

    def test_custom_feed_does_not_connect_to_private_or_mixed_dns_answers(self):
        for addr in ("127.0.0.1", "10.0.0.1", "::ffff:127.0.0.1", "ff02::1"):
            with self.subTest(addr=addr), patch.object(outages.socket, "getaddrinfo", return_value=[
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, 443)),
            ]), patch.object(outages.socket, "socket") as connect:
                with self.assertRaises(ValueError):
                    outages.fetch_custom_feed("https://status.example.org/api/v2/incidents.json")
                connect.assert_not_called()

    def test_manual_test_alert_reports_result_and_preserves_settings(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)):
            saved = Path(folder) / "state.json"
            original = '{"alerts":[],"quiet":true,"snooze":9999999999}'
            saved.write_text(original)
            for returncode, sent in ((0, True), (1, False)):
                output = io.StringIO()
                result = subprocess.CompletedProcess(["notify-send"], returncode)
                with patch.object(outages.subprocess, "run", return_value=result) as notify, \
                        contextlib.redirect_stdout(output):
                    outages.main(["test-alert"])
                self.assertEqual(json.loads(output.getvalue()), {"testAlertSent": sent})
                icon = Path(outages.__file__).resolve().with_name("notification-icon.png")
                self.assertTrue(icon.is_file())
                action = [{"label": "Open status page", "argv": ["xdg-open", outages.SOURCES["github"][3]]}]
                notify.assert_called_once_with(
                    ["notify-send", "-a", "Omarchy Canary", "-h", f"string:image-path:{icon}",
                     "-h", "string:omarchy-actions:" + json.dumps(action), "--", "Omarchy Canary",
                     "Test alert · GitHub · example incident\nAPI requests failing"], timeout=4, check=False,
                )
            self.assertEqual(saved.read_text(), original)
            self.assertEqual(list(Path(folder).iterdir()), [saved])

    def test_incident_notification_titles_scopes_and_actions(self):
        active = outages.incident("voice", "Voice calls failing", "active", 2, ["Voice"])
        resolved = outages.incident("chat", "Delayed messages", "resolved", 1)
        with patch.object(outages, "send_notification") as send:
            outages.notify_incidents([
                ("Discord", "https://discordstatus.com/", [("active", active), ("resolved", resolved)]),
                ("Example", "file:///home/example", [("escalated", active)]),
            ])
        send.assert_called_once_with(
            "Discord · new incident · Voice calls failing · Voice\n"
            "Discord · resolved · Delayed messages\n"
            "Example · impact increased · Voice calls failing · Voice",
            [{"label": "Open Discord", "argv": ["xdg-open", "https://discordstatus.com/"]}],
        )

        with patch.object(outages, "send_notification") as send:
            outages.notify_incidents([
                (f"Service {i}", f"https://service{i}.example.com/", [("active", active)])
                for i in range(5)
            ])
        message, actions = send.call_args.args
        self.assertTrue(message.endswith("\n+1 more updates"))
        self.assertEqual(len(actions), 3)
        self.assertEqual(actions[-1]["argv"], ["omarchy-shell", "shaggyrs6.service-outages", "show"])

    def test_current_incidents_take_precedence_over_cached_incidents(self):
        cached = outages.incident("old", "Cached incident", "active")
        fresh = outages.incident("current", "Current incident", "active", scope=["API"])
        state, _ = outages.merge({}, [cached], 1)
        state, _ = outages.merge(state, [fresh], 2)
        result = outages.view({"sources": {"github": state}, "alerts": ["github"], "favourites": []})
        github = next(row for row in result["rows"] if row["id"] == "github")
        self.assertTrue(github["active"])
        self.assertTrue(github["missingActive"])
        self.assertEqual(github["details"], [
            {"title": "Current incident · API", "confirmed": 2, "active": True, "current": True},
            {"title": "Cached incident", "confirmed": 1, "active": True, "current": False},
        ])

    def test_builtin_history_and_api_urls_match_existing_service(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)), \
                patch.object(outages, "read_custom_feed") as read:
            for url in ("https://status.openai.com/history", "https://status.openai.com/api/v2/incidents.json",
                        "https://www.githubstatus.com/history"):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    outages.main(["add-custom", "Example", url])
                self.assertEqual(json.loads(output.getvalue())["added"], "openai" if "openai" in url else "github")
            read.assert_not_called()
            self.assertFalse(outages.read_state().get("custom"))

    def test_recent_recoveries_use_stable_timestamps(self):
        active = outages.incident("active", "Observed recovery", "active")
        resolved = dict(active, state="resolved")
        old = outages.incident("old", "Old recovery", "resolved", resolved_at="2025-01-01T12:00:00Z")
        recent = outages.incident("recent", "Provider recovery", "resolved",
                                  resolved_at="2025-01-02T12:00:00Z")
        now = recent["resolvedAt"] + 50
        cache, _ = outages.merge({}, [active, old], now - 100)
        cache, _ = outages.merge(cache, [resolved, old, recent], now)
        cache, changes = outages.merge(cache, [resolved, old, recent], now + 200)
        self.assertEqual(changes, [])
        with patch.object(outages.time, "time", return_value=now + 200):
            items = outages.view({"favourites": ["github"], "sources": {"github": cache}})["recoveries"]
        self.assertEqual([(item["title"], item["at"], item["reported"]) for item in items],
                         [("Observed recovery", now, False),
                          ("Provider recovery", recent["resolvedAt"], True)])

    def test_background_scope_does_not_throttle_full_directory_check(self):
        catalog = {key: outages.SOURCES[key] for key in ("github", "slack")}
        state = {"favourites": [], "alerts": ["github"]}
        with patch.object(outages, "SOURCES", catalog), patch.object(outages, "read_source", return_value=[]) as read:
            outages.refresh(state, False, selected_only=True)
            read.assert_called_once_with("github")
            read.reset_mock()
            outages.refresh(state, False)
            self.assertEqual({call.args[0] for call in read.call_args_list}, {"github", "slack"})

    def test_directory_categories_keep_regional_services_and_links_distinct(self):
        us, gb, ca = (outages.view({"country": country}) for country in ("US", "GB", "CA"))
        def rows(model):
            return {row["id"]: row for row in model["rows"] if row["inDirectory"]}

        for model in (us, gb, ca):
            directory = rows(model)
            self.assertIn("Gaming", model["categories"])
            self.assertEqual(directory["epic"]["kind"], "feed")
            self.assertEqual(directory["steam"]["sourceLabel"], "Community status dashboard")
            self.assertEqual(directory["m365"]["category"], "Apps & cloud")
            self.assertIn("MS Teams", directory["m365"]["aliases"])
        self.assertEqual(rows(us)["chase"]["sourceLabel"], "Provider support")
        self.assertEqual(rows(us)["cash-app"]["kind"], "feed")
        self.assertEqual(rows(gb)["lloyds"]["category"], "Banking")
        self.assertEqual(rows(ca)["interac"]["category"], "Payments")
        self.assertNotIn("chase", rows(gb))
        self.assertNotIn("cash-app", rows(ca))
        self.assertNotIn("lloyds", rows(us))

    def test_expanded_country_directory_keeps_local_links_scoped(self):
        examples = {
            "BR": ("br-cemig", "Power & utilities", "Provider maintenance notices"),
            "CH": ("ch-swisscom", "Internet & mobile", "Provider status page"),
            "DE": ("de-ing-deutschland", "Banking", "Provider maintenance notices"),
            "ES": ("es-orange", "Internet & mobile", "Provider support"),
            "FR": ("fr-la-poste", "Shopping & delivery", "Provider known issues"),
            "ID": ("id-gopay", "Payments", "Provider support"),
            "IE": ("ie-uisce-eireann", "Power & utilities", "Provider outage checker"),
            "IN": ("in-delhi-power", "Power & utilities", "Official maintenance notices"),
            "IT": ("it-areti", "Power & utilities", "Provider outage checker"),
            "JP": ("jp-paypay", "Payments", "Provider status page"),
            "KR": ("kr-kt-notices", "Internet & mobile", "Provider status page"),
            "MX": ("mx-cfe", "Power & utilities", "Provider support"),
            "NZ": ("nz-vector", "Power & utilities", "Provider outage checker"),
            "PH": ("ph-gcash", "Payments", "Provider status page"),
            "PL": ("pl-energa", "Power & utilities", "Provider outage checker"),
            "SE": ("se-ellevio", "Power & utilities", "Provider outage checker"),
            "TR": ("tr-ayedas", "Power & utilities", "Provider outage checker"),
            "ZA": ("za-vuma", "Internet & mobile", "Provider status page"),
        }
        us = {row["id"]: row for row in outages.view({"country": "US"})["rows"]}
        for country, (key, category, label) in examples.items():
            with self.subTest(country=country):
                model = outages.view({"country": country})
                rows = {row["id"]: row for row in model["rows"] if row["inDirectory"]}
                self.assertIn(country, model["providerCountries"])
                self.assertIn("steam", rows)
                self.assertEqual(rows[key]["category"], category)
                self.assertEqual(rows[key]["sourceLabel"], label)
                self.assertEqual(rows[key]["kind"], "link")
                self.assertFalse(us[key]["inDirectory"])

        ireland = {row["id"]: row for row in outages.view({"country": "IE"})["rows"]}
        self.assertEqual(ireland["ie-uisce-eireann"]["alertHelp"], "https://www.water.ie/water-service-updates")
        japan = {row["id"]: row for row in outages.view({"country": "JP"})["rows"]}
        self.assertIn("PayPay", japan["jp-paypay"]["name"])
        self.assertIn("ペイペイ", japan["jp-paypay"]["aliases"])

    def test_regional_feeds_are_checked_elsewhere_only_if_selected(self):
        for key, country in (("cash-app", "US"), ("se-swish", "SE")):
            with self.subTest(feed=key), \
                    patch.object(outages, "SOURCES", {key: outages.SOURCES[key]}), \
                    patch.object(outages, "read_source", return_value=[]) as read:
                local = next(row for row in outages.view({"country": country})["rows"] if row["id"] == key)
                abroad = next(row for row in outages.view({"country": "GB"})["rows"] if row["id"] == key)
                self.assertTrue(local["inDirectory"])
                self.assertEqual(local["category"], "Payments")
                self.assertEqual(local["kind"], "feed")
                self.assertFalse(local["alert"])
                self.assertFalse(abroad["inDirectory"])
                outages.refresh({"country": country}, False)
                read.assert_called_once_with(key)
                read.reset_mock()
                outages.refresh({"country": "GB"}, False)
                read.assert_not_called()
                outages.refresh({"country": "GB", "alerts": [key]}, False)
                read.assert_called_once_with(key)

    def test_preference_changes_can_finish_during_refresh_and_survive_commit(self):
        code = """
import time
import outages

outages.SOURCES = {"github": outages.SOURCES["github"]}
def read_source(key):
    (outages.STATE / "started").touch()
    while not (outages.STATE / "finish").exists():
        time.sleep(0.02)
    return []
outages.read_source = read_source
outages.main(["refresh"])
"""
        with tempfile.TemporaryDirectory() as folder:
            env = {**os.environ, "XDG_STATE_HOME": folder}
            state = Path(folder) / "omarchy-service-outages"
            state.mkdir()
            with subprocess.Popen([sys.executable, "-B", "-c", code], env=env,
                                  stdout=subprocess.PIPE, text=True) as refreshing:
                try:
                    deadline = time.monotonic() + 3
                    while not (state / "started").exists() and time.monotonic() < deadline:
                        time.sleep(0.02)
                    self.assertTrue((state / "started").exists())
                    for command in ("favourite", "alert"):
                        subprocess.run([sys.executable, "-B", str(Path(outages.__file__)), command, "github"],
                                       env=env, stdout=subprocess.DEVNULL, check=True, timeout=1.5)
                    self.assertIsNone(refreshing.poll())
                finally:
                    (state / "finish").touch()
                output, _ = refreshing.communicate(timeout=3)
                self.assertEqual(refreshing.returncode, 0)
            snapshot = json.loads(output)
            row = next(row for row in snapshot["rows"] if row["id"] == "github")
            self.assertTrue(row["favourite"] and row["alert"] and row["checked"])


if __name__ == "__main__":
    unittest.main()
