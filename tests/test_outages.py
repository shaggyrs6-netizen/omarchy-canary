import contextlib
import datetime as dt
import errno
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

import outages
from outages import FeedResult


class OutageTests(unittest.TestCase):
    def setUp(self):
        # Existing incident checks stay offline when maintenance is due in their fixtures.
        self.read_maintenance = outages.read_maintenance
        self.enterContext(patch.object(outages, "read_maintenance", return_value=[]))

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
                    patch.object(outages, "read_source", return_value=FeedResult([muted])) as read, \
                    patch.object(outages, "notify_incidents") as notify, \
                    patch.object(outages, "notification_session", return_value=None), \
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
                read.return_value = FeedResult([later, muted])
                outages.run_refresh("refresh")
                self.assertEqual(notify.call_count, 1)
                self.assertEqual(notify.call_args.args[0][0][2], [("notice", later)])

    def test_morning_digest_collects_filtered_starts_and_recoveries_once(self):
        evening = dt.datetime(2026, 12, 3, 22, 30).timestamp()
        morning = dt.datetime(2026, 12, 4, 8).timestamp()
        old = {**outages.incident("old", "Already active", "active"), "componentIds": ["actions"]}
        start = {**outages.incident("new", "New incident", "active"), "componentIds": ["actions"]}
        excluded = {**outages.incident("other", "Filtered incident", "active"), "componentIds": ["copilot"]}
        restored = {**old, "state": "resolved"}
        baseline, _ = outages.merge({}, [old], evening - 600)
        with tempfile.TemporaryDirectory() as folder, patch.multiple(
            outages, STATE=Path(folder), SOURCES={"github": outages.SOURCES["github"]},
        ), patch.object(outages, "read_source", return_value=FeedResult([old, start, excluded])) as read, \
                patch.object(outages, "send_notification", return_value=23) as send, \
                patch.object(outages.time, "time", return_value=evening) as clock:
            outages.save({"quiet": True, "background": True, "alerts": ["github"],
                          "alertComponents": {"github": ["actions"]}, "sources": {"github": baseline}})
            outages.run_refresh("poll")
            clock.return_value = morning - 60
            read.return_value = FeedResult([restored, start, excluded])
            outages.run_refresh("poll")
            persisted = outages.read_state()
            self.assertEqual(persisted["quietDigest"], {
                "until": morning, "services": {"github": {"started": 1, "resolved": 1}},
            })
            send.assert_not_called()

            clock.return_value = morning
            delivered = outages.run_refresh("poll", "offline")
            self.assertNotIn("quietDigest", delivered)
            send.assert_called_once_with(
                "While you were away", "1 started · 1 resolved during quiet hours",
                [{"label": "Open Canary", "argv": ["omarchy-shell", "shaggyrs6.service-outages", "show"]}],
                low=True,
            )
            self.assertEqual(read.call_count, 2)
            clock.return_value += 300
            outages.run_refresh("poll", "offline")
            send.assert_called_once()

    def test_morning_digest_respects_manual_pause_and_retries_failed_delivery(self):
        morning = dt.datetime(2026, 12, 4, 8).timestamp()
        initial = {"quiet": True, "snooze": morning + 300, "background": True, "alerts": ["github"],
                   "quietDigest": {"until": morning, "services": {"github": {"started": 1, "resolved": 0}}}}
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)), \
                patch.object(outages, "send_notification", side_effect=[None, 23]) as send, \
                patch.object(outages.time, "time", return_value=morning) as clock:
            outages.save(initial)
            self.assertIn("quietDigest", outages.run_refresh("poll", "offline"))
            send.assert_not_called()
            clock.return_value += 300
            self.assertIn("quietDigest", outages.run_refresh("poll", "offline"))
            clock.return_value += 300
            self.assertNotIn("quietDigest", outages.run_refresh("poll", "offline"))
            clock.return_value += 300
            outages.run_refresh("poll", "offline")
            self.assertEqual(send.call_count, 2)

    def test_digest_is_restored_on_notification_launch_error(self):
        now = dt.datetime(2026, 12, 4, 9).timestamp()
        digest = {"until": now - 3600, "services": {"github": {"started": 1, "resolved": 0}}}
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)), \
                patch.object(outages, "send_notification", side_effect=[OSError(), 19]) as send, \
                patch.object(outages, "diagnostic"):
            outages.save({"quiet": True, "alerts": ["github"], "quietDigest": digest})
            outages.send_quiet_digest(now)
            self.assertEqual(outages.read_state()["quietDigest"], digest)
            outages.send_quiet_digest(now + 300)
            self.assertNotIn("quietDigest", outages.read_state())
            self.assertEqual(send.call_count, 2)

    def test_missing_maintenance_retries_after_a_day_or_address_change(self):
        source = outages.SOURCES["github"]
        with patch.object(outages, "fetch", side_effect=HTTPError(source[2], 404, "Missing", {}, None)):
            self.assertIs(self.read_maintenance(source), outages.NO_MAINTENANCE_ENDPOINT)
        custom = ("Example", "custom-statuspage", source[2], source[3])
        with patch.object(outages, "fetch_custom_feed", side_effect=outages.FeedNotFound()):
            self.assertIs(self.read_maintenance(custom), outages.NO_MAINTENANCE_ENDPOINT)
        state = {"alerts": ["github"], "favourites": []}
        with patch.object(outages, "read_maintenance", return_value=outages.NO_MAINTENANCE_ENDPOINT) as read, \
                patch.object(outages, "read_source", return_value=FeedResult([])), \
                patch.object(outages.time, "time", return_value=10000) as clock:
            outages.refresh(state, False, selected_only=True)
            entry = state["maintenance"]["github"]
            self.assertTrue(outages.maintenance_due(entry, "changed", 10001, False))
            clock.return_value += 86399
            outages.refresh(state, True, selected_only=True)
            self.assertEqual(read.call_count, 1)
            clock.return_value += 6
            read.return_value = []
            outages.refresh(state, True, selected_only=True)
            self.assertEqual(read.call_count, 2)
            self.assertNotIn("missingFeed", entry)

    def test_component_warning_tracks_available_incident_labels(self):
        events = []
        state = {"sources": {"github": {"checked": time.time(), "events": events}}}
        def warning():
            return next(row for row in outages.view(state)["rows"] if row["id"] == "github")["noComponentLabels"]
        self.assertFalse(warning())
        events.append(outages.incident("a", "Test", "active"))
        self.assertTrue(warning())
        events[0]["componentIds"] = ["actions"]
        self.assertFalse(warning())

    @unittest.skipUnless(shutil.which("node"), "Node.js runs the dashboard JavaScript")
    def test_coverage_and_directory_filters(self):
        dashboard = Path(outages.__file__).with_name("Dashboard.qml").read_text()
        start = dashboard.index("    function coverageFor")
        script = dashboard[start:dashboard.index("    function hasCurrentStatus", start)]
        script += dashboard[dashboard.index("    function searchText"):dashboard.index("    function goBack")]
        body = dashboard.split("readonly property var visibleServices: {", 1)[1].split("\n    }", 1)[0]
        script += "function visible() {" + body + "}\n" + r"""
const assert = require("node:assert/strict");
const settings=false, showingStatusKey=false, pickingCountry=false, addingCustom=false,
      confirmingRemoval=false, pickingComponents=false, directory=true;
const dataModel={rows:[
    {kind:"feed", name:"GitHub", alert:true, favourite:true, inDirectory:true},
    {kind:"link", name:"Example", aliases:["ISP"], category:"Internet", favourite:true, inDirectory:true},
    {kind:"feed", name:"Notices", noticeOnly:true, inDirectory:true},
    {kind:"feed", name:"Elsewhere", alert:true, inDirectory:false}
]};
let serviceKind="", query="", serviceCategory="";
assert.deepEqual(coverageFor(dataModel.rows), {alerts:2, favourites:2, manual:1});
assert.equal(visible().length, 3);
serviceKind="feed";
assert.deepEqual(visible().map(row=>row.name), ["GitHub","Notices"]);
serviceKind="link";
serviceCategory="Internet";
query="isp";
assert.deepEqual(visible().map(row=>row.name), ["Example"]);
serviceKind="feed";
assert.equal(visible().length, 0);
"""
        subprocess.run(["node", "-e", script], check=True, timeout=5)

    def test_skips_morning_digest_after_opt_out_or_new_quiet_window(self):
        morning = dt.datetime(2026, 12, 4, 8).timestamp()
        initial = {"quiet": True, "background": True, "alerts": ["github"],
                   "quietDigest": {"until": morning, "services": {"github": {"started": 1, "resolved": 0}}}}
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)), \
                patch.object(outages, "send_notification") as send, \
                patch.object(outages.time, "time", return_value=morning) as clock:
            for command in (["alert", "github"], ["quiet", "false"]):
                outages.save(initial)
                with contextlib.redirect_stdout(io.StringIO()):
                    outages.main(command)
                self.assertNotIn("quietDigest", outages.run_refresh("poll", "offline"))
            outages.save(initial)
            clock.return_value = dt.datetime(2026, 12, 4, 22).timestamp()
            self.assertNotIn("quietDigest", outages.run_refresh("poll", "offline"))
            send.assert_not_called()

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

    def test_feed_suggestions_are_optional_and_hide_only_saved_feeds(self):
        initial = {"alerts": ["github"], "favourites": ["github"], "country": "US"}
        model = outages.view(initial)
        suggestions = {item["name"]: item["url"] for item in model["suggestedFeeds"]}
        self.assertEqual(suggestions, outages.SUGGESTED_FEEDS)
        self.assertTrue(all(outages.statuspage_endpoint(url) for url in suggestions.values()))
        self.assertFalse(set(suggestions) & {row["name"] for row in model["rows"]})
        self.assertEqual(initial, {"alerts": ["github"], "favourites": ["github"], "country": "US"})

        url = suggestions["Figma"]
        endpoint = outages.statuspage_endpoint(url)
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)), \
                patch.object(outages, "read_custom_feed", side_effect=[None, FeedResult([])]) as read:
            outages.save(initial)
            for expected_kind in ("link", "feed"):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    outages.main(["add-custom", "Figma", url])
                model = json.loads(output.getvalue())
                row = next(row for row in model["rows"] if row["id"] == model["added"])
                self.assertEqual(row["kind"], expected_kind)
                self.assertTrue(row["favourite"])
                self.assertFalse(row.get("alert", False))
                self.assertEqual(any(item["name"] == "Figma" for item in model["suggestedFeeds"]),
                                 expected_kind == "link")
            saved = outages.read_state()
            self.assertEqual(saved["alerts"], ["github"])
            self.assertEqual(len(saved["custom"]), 1)
            self.assertEqual(next(iter(saved["custom"].values()))["feed"], endpoint)
            self.assertEqual([call.args[0] for call in read.call_args_list], [endpoint, endpoint])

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

    def test_component_catalogue_uses_the_public_endpoint_and_stable_ids(self):
        feed = "https://status.example.org/api/v2/incidents.json"
        document = {"components": [
            {"id": "us", "name": "US", "group": True},
            {"id": "checkout-us", "name": "Checkout", "group_id": "us"},
            {"id": "checkout-eu", "name": "Checkout", "group_id": "eu"},
            {"id": "invalid id", "name": "Invalid ID"},
        ]}
        with patch.object(outages, "fetch_custom_feed", return_value=json.dumps(document)) as fetch:
            components = outages.read_components(("Store", "custom-statuspage", feed, "https://status.example.org/"))
        fetch.assert_called_once_with("https://status.example.org/api/v2/components.json")
        self.assertEqual(components, [{"id": "checkout-eu", "name": "Checkout"},
                                      {"id": "checkout-us", "name": "US · Checkout"}])

    def test_component_filter_preserves_service_incidents_and_only_filters_alerts(self):
        def item(key, component_ids, phase="investigating", impact="minor"):
            return {"id": key, "name": key, "status": phase, "impact": impact,
                    "components": [{"id": code, "name": code} for code in component_ids]}

        def parse(*items):
            return outages.parse("github", json.dumps({"incidents": items}))

        selected = item("actions", ["actions"])
        other = item("copilot", ["copilot"])
        untagged = item("general", [])
        state = {"alerts": ["github"], "sources": {"github": {"checked": 900}},
                 "alertComponents": {"github": ["actions"]}}
        catalog = {"github": outages.SOURCES["github"]}
        with patch.object(outages, "SOURCES", catalog), patch.object(outages.time, "time", return_value=1000), \
                patch.object(outages, "read_source", return_value=FeedResult(parse(selected, other, untagged))):
            changes = outages.refresh(state, True)[0][2]
            self.assertEqual([(kind, event["id"]) for kind, event in changes],
                             [("active", "actions"), ("active", "general")])
            row = outages.view(state)["rows"]
            github = next(item for item in row if item["id"] == "github")
            self.assertEqual(github["status"], "3 active incidents")
            self.assertEqual(github["alertComponents"], ["actions"])
            self.assertIn("copilot", state["sources"]["github"]["events"][1]["componentIds"])

        expanded = item("copilot", ["copilot", "actions"])
        escalated = item("actions", ["actions"], impact="major")
        with patch.object(outages, "SOURCES", catalog), patch.object(outages.time, "time", return_value=1010), \
                patch.object(outages, "read_source", return_value=FeedResult(parse(expanded, escalated, untagged))):
            changes = outages.refresh(state, True)[0][2]
            self.assertEqual([(kind, event["id"]) for kind, event in changes],
                             [("escalated", "copilot"), ("escalated", "actions")])

        resolution = parse(item("actions", ["actions"], phase="resolved"), expanded, untagged)
        with patch.object(outages, "SOURCES", catalog), patch.object(outages.time, "time", return_value=1020), \
                patch.object(outages, "read_source", return_value=FeedResult(resolution)):
            changes = outages.refresh(state, True)[0][2]
            self.assertEqual([(kind, event["id"]) for kind, event in changes], [("resolved", "actions")])

    def test_saving_and_clearing_component_choices_keeps_existing_subscriptions(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            state = {"alerts": ["github", "slack"], "favourites": ["github"], "country": "GB"}
            outages.save(state)
            outages.main(["alert-components", "github", "actions", "actions"])
            self.assertEqual(outages.read_state()["alertComponents"], {"github": ["actions"]})
            outages.main(["alert-components", "slack", "unsupported"])
            self.assertIn("inputError", json.loads(output.getvalue().splitlines()[-1]))
            outages.main(["alert-components", "github"])
            saved = outages.read_state()
            self.assertNotIn("alertComponents", saved)
            self.assertEqual({key: saved[key] for key in state if key != "revision"},
                             {key: value for key, value in state.items() if key != "revision"})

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

    def test_upcoming_maintenance_parses_only_valid_future_windows(self):
        def item(key, start, end, status="scheduled"):
            return dict(id=key, name=key, status=status, scheduled_for=start, scheduled_until=end)

        body = json.dumps({"scheduled_maintenances": [
            item("later", "2026-12-05T01:00:00Z", "2026-12-05T02:00:00Z"),
            item("earlier", "2026-12-04T17:30:00-06:00", "2026-12-04T18:00:00-06:00"),
            item("no time zone", "2026-12-04T17:00:00", "2026-12-04T18:00:00Z"),
            item("already started", "2026-12-03T17:00:00Z", "2026-12-04T18:00:00Z"),
            item("started early", "2026-12-04T17:00:00Z", "2026-12-04T18:00:00Z", "in_progress"),
            item("reversed", "2026-12-04T23:00:00Z", "2026-12-04T22:00:00Z"),
        ]})
        source = ("Example", "custom-statuspage", "https://status.example.org/api/v2/incidents.json", "")
        now = dt.datetime(2026, 12, 4, tzinfo=dt.timezone.utc).timestamp()
        with patch.object(outages.time, "time", return_value=now), \
                patch.object(outages, "fetch_custom_feed", return_value=body) as fetch:
            windows = self.read_maintenance(source)
        fetch.assert_called_once_with("https://status.example.org/api/v2/scheduled-maintenances/upcoming.json")
        self.assertEqual([window["title"] for window in windows], ["earlier", "later"])
        self.assertEqual(windows[0]["start"], now + 23.5 * 3600)

    def test_maintenance_cache_never_alerts_or_changes_incident_status(self):
        now = 10000
        window = {"title": "Scheduled work", "start": now + 7200, "end": now + 10800}
        selected = {"favourites": [], "alerts": ["github"], "background": True,
                    "sources": {"github": {"checked": now - 300, "events": []}}}
        catalog = {key: outages.SOURCES[key] for key in ("github", "cloudflare")}
        with tempfile.TemporaryDirectory() as folder, patch.multiple(outages, STATE=Path(folder), SOURCES=catalog), \
                patch.object(outages.time, "time", return_value=now) as clock, \
                patch.object(outages, "read_source", return_value=FeedResult([])), \
                patch.object(outages, "read_maintenance", return_value=[window]) as read, \
                patch.object(outages, "notify_incidents") as notify:
            outages.save(selected)
            model = outages.view(outages.run_refresh("poll"))
            self.assertEqual([row["title"] for row in model["upcomingMaintenance"]], ["Scheduled work"])
            self.assertEqual(model["upcomingMaintenance"][0]["name"], "GitHub")
            github = next(row for row in model["rows"] if row["id"] == "github")
            self.assertTrue(github["healthKnown"])
            self.assertFalse(github["active"] or github["cachedActive"])
            self.assertEqual(github["details"], [])
            self.assertEqual(model["recoveries"], [])
            read.assert_called_once_with(catalog["github"])

            read.reset_mock()
            clock.return_value = now + 300
            outages.run_refresh("poll")
            read.assert_not_called()
            clock.return_value = now + 600
            read.return_value = None
            model = outages.view(outages.run_refresh("refresh"))
            self.assertTrue(model["upcomingMaintenance"][0]["retryPending"])

            clock.return_value = now + 900
            read.return_value = []
            self.assertEqual(outages.view(outages.run_refresh("refresh"))["upcomingMaintenance"], [])
            notify.assert_not_called()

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
    feedFailureText(1), feedFailureText(2), feedFailureText(0),
    incidentServices([active, {...unavailable, name: "Cached"}, {...unavailable, alert: false}], now, false),
    incidentServices([active, {...unavailable, name: "Cached"}, {...unavailable, alert: false}], now, true),
    incidentServices([active], now + 901, true),
    incidentCardStatus(unavailable, now, true),
    incidentCardStatus(active, now + 901, true),
    incidentCardStatus(active, now, false),
    incidentCardStatus(awaiting, now, false),
    serviceIndicator([active, {...active, name: "Another service"}, unavailable], now)
]));
"""
        result = subprocess.run(
            ["node", "-e", script, json.dumps(dict(now=now, awaiting=awaiting, unavailable=unavailable, active=active))],
            capture_output=True, text=True, check=True, timeout=5,
        )
        (pending, failed, stale, mixed, one_failure, two_failures, no_failures,
         current_rows, cached_rows, aged_rows, cached_label, stale_label,
         active_label, awaiting_label, several) = json.loads(result.stdout)
        self.assertEqual(pending["level"], "neutral")
        self.assertTrue(pending["stale"])
        self.assertIn("Awaiting confirmation: GitHub", pending["detail"])
        self.assertNotIn("Unavailable:", pending["detail"])
        for result in (failed, stale):
            self.assertEqual(result["level"], "unknown")
            self.assertIn("Unavailable: GitHub", result["detail"])
        self.assertEqual(mixed["level"], "amber")
        self.assertEqual(mixed["affectedCount"], 1)
        self.assertIn("Awaiting confirmation: GitHub", mixed["detail"])
        self.assertTrue(mixed["stale"])
        self.assertTrue(one_failure.startswith("One status feed"))
        self.assertTrue(two_failures.startswith("2 status feeds"))
        self.assertEqual(no_failures, "")
        self.assertEqual([row["name"] for row in current_rows], ["GitHub"])
        self.assertEqual([row["name"] for row in cached_rows], ["Cached"])
        self.assertEqual(cached_rows[0]["details"][0]["title"], "Disappeared incident")
        self.assertEqual([row["name"] for row in aged_rows], ["GitHub"])
        self.assertEqual(cached_label, "Last known · status feed unavailable")
        self.assertEqual(stale_label, "Last known · status check is stale")
        self.assertEqual(active_label, "1 active incident")
        self.assertEqual(awaiting_label, "Last known incident · awaiting confirmation")
        self.assertEqual(several["level"], "red")
        self.assertEqual(several["affectedCount"], 2)

    def test_reconnect_respects_background_and_individual_retries(self):
        now = 1000
        catalog = {key: outages.SOURCES[key] for key in ("github", "slack", "claude")}
        with tempfile.TemporaryDirectory() as folder, \
                patch.multiple(outages, STATE=Path(folder), SOURCES=catalog), \
                patch.object(outages.time, "time", return_value=now), \
                patch.object(outages, "read_source", return_value=FeedResult([])) as read, \
                patch.object(outages, "notify_incidents") as notify:
            original = {"background": False, "attempt": now - 20, "favourites": ["github", "slack"], "sources": {
                "github": {"checked": now - 300, "failures": 2, "retry": now + 280, "retryAfterConnection": True},
                "slack": {"checked": now - 300, "failures": 3, "retry": now + 900, "retryAfterConnection": False},
            }}
            outages.save(original)
            outages.run_refresh("reconnect")
            read.assert_not_called()

            original["background"] = True
            outages.save(original)
            old_revision = original["revision"]
            offline = outages.run_refresh("poll", "offline")
            read.assert_not_called()
            self.assertEqual(offline["revision"], old_revision)
            self.assertEqual(offline["sources"], original["sources"])

            recovered = outages.run_refresh("reconnect")
            read.assert_called_once_with("github")
            self.assertEqual(recovered["sources"]["github"]["checked"], now)
            self.assertNotIn("retryAfterConnection", recovered["sources"]["github"])
            self.assertEqual(recovered["sources"]["slack"], original["sources"]["slack"])
            notify.assert_not_called()

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed to run the actual QML JavaScript")
    def test_connectivity_events_schedule_refresh_and_rechecks_are_bounded(self):
        dashboard = Path(outages.__file__).with_name("Dashboard.qml").read_text()
        self.assertIn("connectivityName(Networking.connectivity)", dashboard)
        self.assertNotIn('interval: 3000\n', dashboard)
        start = dashboard.index("    function connectivityName")
        functions = dashboard[start:dashboard.index("    function verdictFor", start)]
        change = dashboard.split("    onConnectivityChanged: {\n", 1)[1].split("\n    }", 1)[0]
        script = functions + "function connectivityChanged() {\n" + change + "\n}\n" + r"""
const assert = require("node:assert/strict");
const NetworkConnectivity = {Unknown: 0, None: 1, Portal: 2, Limited: 3, Full: 4};
assert.deepEqual([0, 1, 2, 3, 4].map(connectivityName), ["unknown", "none", "portal", "limited", "full"]);
assert.equal(readConnectivityCheck(0, "u 4\n"), "full");
assert.equal(readConnectivityCheck(0, "u 1"), "none");
assert.equal(readConnectivityCheck(0, "u 42"), "unknown");
assert.equal(readConnectivityCheck(1, "u 4"), "unknown");

let connectivity = "unknown", failedFeedBatch = 0, recheckedBatch = 0;
let recheckStarted = 0, recheckResult = "unknown", sawConnectionLoss = false, opened = false;
let now = 2000, reconnects = 0, pending = false;
Date.now = () => now * 1000;
const dataModel = {background: true};
const reconnectTimer = {restart() { pending = true; reconnects++; }, stop() { pending = false; }};
const connectivityCheck = {running: false};
const root = {recheckConnectivity};
const Qt = {callLater(fn) { fn(); }};
connectivity = "full";
connectivityChanged();
assert.equal(reconnects, 0);
connectivity = "none";
connectivityChanged();
connectivity = "full";
connectivityChanged();
assert.equal(reconnects, 1);
assert.equal(pending, true);
connectivity = "limited";
connectivityChanged();
assert.equal(pending, false);
dataModel.background = false;
connectivity = "full";
connectivityChanged();
assert.equal(reconnects, 1);

failedFeedBatch = now;
recheckConnectivity();
assert.equal(connectivityCheck.running, false);
opened = true;
recheckConnectivity();
assert.equal(recheckedBatch, now);
assert.equal(recheckResult, "checking");
assert.equal(connectivityCheck.running, true);
connectivityCheck.running = false;
recheckResult = "unknown";
now++;
recheckConnectivity();
assert.equal(connectivityCheck.running, false);
failedFeedBatch = now;
recheckConnectivity();
assert.equal(connectivityCheck.running, false);
now += 60;
recheckConnectivity();
assert.equal(recheckedBatch, failedFeedBatch);
assert.equal(connectivityCheck.running, true);
"""
        subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True, timeout=5)

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed to run the actual QML JavaScript")
    def test_panel_verdict_and_relative_times_preserve_uncertainty(self):
        dashboard = Path(outages.__file__).with_name("Dashboard.qml").read_text()
        start = dashboard.index("    function hasCurrentStatus")
        functions = dashboard[start:dashboard.index("    Timer {", start)]
        script = functions + r"""
const assert = require("node:assert/strict");
const now = 100000;
const github = {name: "GitHub", kind: "feed", favourite: true,
                checked: now - 180, healthKnown: true, active: true};
const model = {rows: [github], attempt: now - 180};
assert.deepEqual(verdictFor(model, "full", now), {
    headline: "Internet reachable · GitHub reports an active incident", detail: ""
});
assert.deepEqual(verdictFor(model, "none", now), {
    headline: "Internet connection unavailable", detail: "GitHub reports an active incident"
});
assert.equal(verdictFor(model, "portal", now).headline, "This network needs you to sign in");
assert.equal(verdictFor(model, "limited", now).headline, "Internet connectivity is limited");
assert.equal(verdictFor(model, "unknown", now).detail, "Internet reachability not checked");
const cachedProbe = {...model, probe: true, connection: "reachable", attempt: now - 901};
assert.equal(verdictFor(cachedProbe, "unknown", now).detail, "Internet reachability unverified");
for (const [reason, label] of [
    ["dns", "DNS lookup failed"],
    ["route", "No network route to the check servers"],
    ["tls", "Secure connection failed (TLS)"]
]) {
    const failed = {...model, probe: true, connection: "unverified", connectionReason: reason,
                    connectionChecked: now - 1};
    const detail = "Last connection check · " + label;
    assert.equal(verdictFor(failed, "unknown", now).detail, detail);
    assert.equal(verdictFor(failed, "limited", now).detail, detail + "\nGitHub reports an active incident");
    assert.equal(verdictFor(failed, "none", now).detail, detail + "\nGitHub reports an active incident");
    assert.equal(verdictFor(failed, "full", now).detail, "");
    assert.equal(verdictFor(failed, "portal", now).detail, "GitHub reports an active incident");
    assert.equal(verdictFor({...failed, connectionChecked: now - 901}, "unknown", now).detail,
                 "Internet reachability unverified");
    assert.equal(verdictFor({...failed, probe: false}, "unknown", now).detail, "Internet reachability not checked");
}
const failedFeed = {...github, healthKnown: false, cachedActive: true};
assert.equal(verdictFor({...model, rows: [failedFeed]}, "full", now).headline,
             "Current status unavailable for 1 watched service");
const failedBatch = {...model, rows: [failedFeed, {...failedFeed, name: "Slack"}],
                     allFeedsFailed: true, failedBatchSize: 2, failedBatchAt: now - 5};
assert.equal(verdictFor(failedBatch, "full", now, "checking").detail, "Checking internet access");
assert.equal(verdictFor(failedBatch, "full", now).detail, "Internet reachability unverified");
assert.equal(verdictFor(failedBatch, "full", now, "unknown").detail, "Internet reachability unverified");
assert.equal(verdictFor(failedBatch, "full", now, "full").detail, "Internet reachable");
assert.equal(verdictFor(failedBatch, "full", now, "limited").headline, "Internet connectivity is limited");
assert.equal(verdictFor(failedBatch, "full", now, "none").headline, "Internet connection unavailable");
assert.equal(verdictFor(failedBatch, "none", now, "checking").headline, "Internet connection unavailable");
assert.equal(verdictFor({...failedBatch, failedBatchSize: 1}, "full", now).detail, "Internet reachable");
assert.equal(verdictFor({...failedBatch, failedBatchAt: now - 901}, "full", now).detail, "Internet reachable");
assert.equal(failedFeedBatchAt({...failedBatch, failedBatchAt: undefined}), model.attempt);
for (const connectionReason of ["dns", "route", "tls"]) {
    const single = {...failedBatch, rows: [failedFeed], failedBatchSize: 1, probe: true,
                    connection: "unverified", connectionReason, connectionChecked: failedBatch.failedBatchAt};
    assert.equal(failedFeedBatchAt(single), single.failedBatchAt);
    assert.equal(verdictFor(single, "full", now, "checking").detail, "Checking internet access");
    assert.equal(verdictFor(single, "full", now, "unknown").detail, "Internet reachability unverified");
    assert.equal(verdictFor(single, "full", now, "none").headline, "Internet connection unavailable");
    assert.equal(verdictFor(single, "full", now, "full").detail, "Internet reachable");
    assert.equal(failedFeedBatchAt({...single, connectionChecked: now - 100}), 0);
    assert.equal(failedFeedBatchAt({...single, probe: false}), 0);
    assert.equal(failedFeedBatchAt({...single, connectionReason: ""}), 0);
}
const staleFeed = {...github, checked: now - 901};
assert.equal(verdictFor({...model, rows: [staleFeed]}, "full", now).headline,
             "Current status unavailable for 1 watched service");
const missingIncident = {...github, active: false, missingActive: true};
assert.equal(verdictFor({...model, rows: [missingIncident]}, "full", now).headline,
             "Previous incidents await confirmation");
const notice = {...github, healthKnown: false, active: false, noticeOnly: true, checkSucceeded: true};
assert.equal(verdictFor({...model, rows: [notice]}, "full", now).headline, "Public notice feeds checked");
assert.equal(relativeTime(now + 1, now), "just now");
assert.equal(relativeTime(now - 59, now), "just now");
assert.equal(relativeTime(now - 60, now), "1 min ago");
assert.equal(relativeTime(now - 3599, now), "59 min ago");
assert.equal(relativeTime(now - 3600, now), "1 hour ago");
assert.equal(relativeTime(now - 86400, now), "1 day ago");
const local = (day, hour, minute) => new Date(2026, 11, day, hour, minute).getTime() / 1000;
assert.equal(quietHoursEnd(local(4, 7, 59)), local(4, 8, 0));
assert.equal(quietHoursEnd(local(4, 8, 0)), 0);
assert.equal(quietHoursEnd(local(4, 21, 59)), 0);
assert.equal(quietHoursEnd(local(4, 22, 0)), local(5, 8, 0));
"""
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_offline_outage_links_use_the_selected_country_or_worldwide(self):
        cases = {
            "US": ("https://radar.cloudflare.com/traffic/us", "https://ioda.inetintel.cc.gatech.edu/country/US"),
            "GB": ("https://radar.cloudflare.com/traffic/gb", "https://ioda.inetintel.cc.gatech.edu/country/GB"),
            "NL": ("https://radar.cloudflare.com/traffic/nl", "https://ioda.inetintel.cc.gatech.edu/country/NL"),
            "global": ("https://radar.cloudflare.com/outage-center", "https://ioda.inetintel.cc.gatech.edu/"),
        }
        for country, urls in cases.items():
            with self.subTest(country=country):
                links = outages.view({"country": country})["regionalOutageLinks"]
                self.assertEqual([link["name"] for link in links], ["Cloudflare Radar", "Georgia Tech IODA"])
                self.assertEqual(tuple(link["url"] for link in links), urls)
        self.assertEqual(outages.regional_outage_links("US?unexpected"), outages.regional_outage_links("global"))

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed to run the actual QML JavaScript")
    def test_external_service_link_labels_describe_the_destination(self):
        model = outages.view({"custom": {"custom-example": {
            "name": "Example", "url": "https://example.org/outages",
        }}})
        expected = {
            "github": "Status page", "aws": "Public notices", "mte": "Outage map",
            "xfinity": "Outage checker", "starlink": "Support page", "facebook": "Outage reports",
            "steam": "Status dashboard", "de-ing-deutschland": "Maintenance notices",
            "youtube": "Known issues", "custom-example": "Outage checker",
            "za-eskom": "Fault reporting", "kr-kt": "Diagnostics",
            "se-tele2": "Status and support", "tmobile-home": "Support page",
        }
        rows = [row for row in model["rows"] if row["id"] in expected]
        self.assertEqual(len(rows), len(expected))
        for key in ("za-eskom", "kr-kt", "se-tele2", "tmobile-home"):
            self.assertIn(key, outages.LINK_LABELS)
        dashboard = Path(outages.__file__).with_name("Dashboard.qml").read_text()
        start = dashboard.index("    function serviceLinkLabel")
        function = dashboard[start:dashboard.index("    function serviceIndicator", start)]
        script = function + """
const rows = JSON.parse(process.argv[1]);
console.log(JSON.stringify(Object.fromEntries(rows.map(row => [row.id, serviceLinkLabel(row)]))));
"""
        result = subprocess.run(["node", "-e", script, json.dumps(rows)], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), expected)

    def test_resume_ends_pause_without_disabling_quiet_hours_or_editing_subscriptions(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)):
            initial = {"quiet": True, "snooze": time.time() + 3600, "alerts": ["github"],
                       "favourites": ["slack"], "country": "GB", "background": True}
            outages.save(initial)
            with contextlib.redirect_stdout(io.StringIO()) as output:
                outages.main(["snooze", "false"])
            self.assertEqual(json.loads(output.getvalue())["snoozeUntil"], 0)
            saved = outages.read_state()
            self.assertEqual(saved.pop("snooze"), 0)
            self.assertGreater(saved.pop("revision"), initial.pop("revision"))
            initial.pop("snooze")
            self.assertEqual(saved, initial)

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed to run the actual QML JavaScript")
    def test_affected_favourites_without_alerts_are_explained_without_changing_bar_count(self):
        dashboard = Path(outages.__file__).with_name("Dashboard.qml").read_text()
        start = dashboard.index("    function hasCurrentStatus")
        functions = dashboard[start:dashboard.index("    Timer {", start)]
        script = functions + """
const assert = require("node:assert/strict");
const now = 100000;
const subscribed = {name: "GitHub", alert: true, checked: now, healthKnown: true, active: true};
const favourite = {...subscribed, name: "Slack", alert: false, favourite: true};
const cached = {...favourite, checked: now - 901, cachedActive: true};
const unselected = {...favourite, favourite: false};
const rows = [subscribed, favourite, cached, unselected];
assert.equal(incidentServices(rows, now, false).length, 2);
assert.equal(incidentServices(rows, now, true).length, 1);
const mixed = serviceIndicator(rows, now);
assert.equal(mixed.level, "amber");
assert.equal(mixed.affectedCount, 1);
assert.match(mixed.detail, /^1 alert-enabled service affected/);
assert.match(mixed.detail, /Affected favourites with alerts off: 1$/);
const onlyFavourite = serviceIndicator([favourite], now);
assert.equal(onlyFavourite.level, "neutral");
assert.equal(onlyFavourite.affectedCount, 0);
assert.match(onlyFavourite.detail, /Affected favourites with alerts off: 1$/);
assert.doesNotMatch(serviceIndicator([subscribed, cached, unselected], now).detail, /alerts off/);
"""
        result = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_limited_network_failure_keeps_single_feed_eligible_on_reconnect(self):
        now = 1000
        with tempfile.TemporaryDirectory() as folder, \
                patch.multiple(outages, STATE=Path(folder), SOURCES={"github": outages.SOURCES["github"]}), \
                patch.object(outages.time, "time", return_value=now) as clock, \
                patch.object(outages, "read_source", return_value=None) as read:
            outages.save({"background": True, "favourites": ["github"], "probe": False})
            limited = outages.run_refresh("poll", "limited")
            self.assertEqual(limited["sources"]["github"]["backoffFailures"], 0)
            self.assertTrue(limited["sources"]["github"]["retryAfterConnection"])
            clock.return_value += 4
            outages.run_refresh("reconnect")
            self.assertEqual(read.call_count, 1)
            clock.return_value += 2
            read.return_value = FeedResult([])
            recovered = outages.run_refresh("reconnect")
            self.assertEqual(read.call_count, 2)
            self.assertEqual(recovered["sources"]["github"]["checked"], now + 6)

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
                    self.assertEqual(outages.view(state)["failedBatchAt"], clock.return_value)
                    for source in state["sources"].values():
                        self.assertEqual(source["failures"], i + 1)
                        self.assertEqual(source["backoffFailures"], 0)
                        self.assertEqual(source["retry"], clock.return_value + outages.POLL_INTERVAL)
                read.reset_mock()
                read.return_value = FeedResult([])
                clock.return_value += outages.POLL_INTERVAL
                state = outages.run_refresh("poll")
                self.assertEqual(read.call_count, len(selected))
                self.assertEqual(state["failedBatchSize"], 0)
                self.assertEqual(outages.view(state)["failedBatchAt"], 0)
                self.assertTrue(all(source["failures"] == 0 for source in state["sources"].values()))

    def test_probe_only_refresh_keeps_the_identity_of_the_failed_feed_batch(self):
        now = 2000
        state = {
            "favourites": ["github", "slack"], "probe": True,
            "attempt": now - 300, "allFeedsFailed": True,
            "failedBatchSize": 2, "failedBatchAt": now - 300,
            "sources": {key: {"retry": now + 300} for key in ("github", "slack")},
        }
        with patch.object(outages.time, "time", return_value=now), \
                patch.object(outages, "probe", return_value=False), \
                patch.object(outages, "read_source") as read, \
                patch.object(outages, "read_maintenance", return_value=[]):
            outages.refresh(state, False, selected_only=True)
        read.assert_not_called()
        self.assertEqual(state["attempt"], now)
        self.assertEqual(outages.view(state)["failedBatchAt"], now - 300)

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
            read.return_value = FeedResult([])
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
            read.return_value = FeedResult([])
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
                patch.object(outages, "SOURCES", catalog), patch.object(outages, "read_source", return_value=FeedResult([])) as read:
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
            return FeedResult([])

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
    return outages.FeedResult([])

outages.read_source = read_source
outages.read_maintenance = lambda _: []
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

    def test_probe_classifies_socket_errors_and_keeps_ambiguous_failures_generic(self):
        target = outages.PROBES["connection-google"]
        cases = [
            (URLError(socket.gaierror(socket.EAI_AGAIN, "temporary")), "dns"),
            (URLError(OSError(errno.ENETUNREACH, "unreachable network")), "route"),
            (OSError(errno.EHOSTUNREACH, "unreachable host"), "route"),
            (URLError(ssl.SSLCertVerificationError(1, "untrusted certificate")), "tls"),
        ]
        for error, reason in cases:
            with self.subTest(reason=reason, error=error), patch.object(outages, "fetch", side_effect=error):
                self.assertEqual(outages.probe(target), reason)
        with HTTPError(target[0], 503, "unavailable", None, io.BytesIO()) as unavailable:
            for error in (TimeoutError(), unavailable, URLError("unknown")):
                with self.subTest(error=error), patch.object(outages, "fetch", side_effect=error):
                    with self.assertRaises(type(error)):
                        outages.probe(target)
        with patch.object(outages, "fetch", return_value=b"unexpected response"):
            self.assertIs(outages.probe(target), False)

    def test_connection_reason_requires_agreement_and_clears_on_success(self):
        catalog = {"github": outages.SOURCES["github"]}
        with patch.object(outages, "SOURCES", catalog), patch.object(outages, "read_source", return_value=None):
            for results, expected in ((["dns", "dns"], "dns"), (["route", "tls"], ""),
                                      (["dns", None], ""), (["tls", True], "")):
                outcomes = dict(zip(outages.PROBES.values(), results))
                state = {"probe": True, "connectionReason": "route"}
                with patch.object(outages, "probe", side_effect=outcomes.get):
                    outages.refresh(state, True)
                model = outages.view(state)
                self.assertEqual(model["connectionReason"], expected)
                self.assertEqual(model["connection"], "reachable" if True in results else "unverified")
                self.assertEqual(model["connectionChecked"], state["attempt"])

    def test_enabling_extra_check_records_the_reason_before_any_feed_refresh(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)), \
                patch.object(outages, "probe", return_value="tls"), contextlib.redirect_stdout(io.StringIO()):
            outages.main(["probe", "true"])
            state = outages.read_state()
            self.assertEqual(state["connectionReason"], "tls")
            self.assertGreater(state["connectionChecked"], 0)
            self.assertNotIn("attempt", state)
            outages.main(["probe", "false"])
            self.assertNotIn("connectionReason", outages.read_state())

    def test_successful_feed_does_not_wait_for_probe(self):
        release = Event()
        finished = Event()

        def stalled_probe(_):
            release.wait(3)
            finished.set()
            return False

        state = {"probe": True, "connectionReason": "dns"}
        try:
            with patch.multiple(outages, SOURCES={"github": outages.SOURCES["github"]},
                                read_source=lambda _: FeedResult([]), probe=stalled_probe):
                outages.refresh(state, True)
                self.assertFalse(finished.is_set())
        finally:
            release.set()
        self.assertEqual(state["connection"], "reachable")
        self.assertEqual(state["connectionReason"], "")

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

    def test_conditional_checks_refresh_cache_and_only_alert_on_actual_changes(self):
        source = "github"
        url = outages.SOURCES[source][2]
        modified = "Fri, 04 Dec 2026 12:05:00 GMT"
        headers = {"ETag": 'W/"first"', "Last-Modified": modified}

        def response(impact, response_headers):
            stream = io.BytesIO(json.dumps({"incidents": [
                {"id": "incident", "name": "Issue", "status": "investigating", "impact": impact},
            ]}).encode())
            stream.status, stream.headers = 200, response_headers
            return stream

        untouched = io.BytesIO()
        not_modified = HTTPError(url, 304, "Not Modified", {"ETag": 'W/"first"'}, untouched)
        replies = [response("minor", headers), not_modified, response("major", {}), response("major", {})]
        with tempfile.TemporaryDirectory() as folder, patch.object(outages, "STATE", Path(folder)), \
                patch.object(outages, "SOURCES", {source: outages.SOURCES[source]}), \
                patch.object(outages.urllib.request, "build_opener") as opener, \
                patch.object(outages, "notify_incidents") as notify, \
                patch.object(outages, "notification_session", return_value=None), \
                patch.object(outages.time, "time", return_value=10000) as clock:
            get = opener.return_value.open
            get.side_effect = replies
            outages.save({"favourites": [source], "alerts": [source]})
            first = outages.run_refresh("refresh")["sources"][source]
            self.assertEqual(first["validators"], headers)
            clock.return_value += 300
            unchanged = outages.run_refresh("refresh")["sources"][source]
            self.assertEqual(unchanged["checked"], clock.return_value)
            self.assertEqual(unchanged["events"][0]["confirmed"], clock.return_value)
            self.assertEqual(unchanged["validators"], headers)
            self.assertEqual(unchanged["failures"], 0)
            self.assertTrue(untouched.closed)
            notify.assert_not_called()

            clock.return_value += 300
            changed = outages.run_refresh("refresh")["sources"][source]
            self.assertNotIn("validators", changed)
            self.assertEqual(notify.call_args.args[0][0][2][0][0], "escalated")
            clock.return_value += 300
            outages.run_refresh("refresh")
            notify.assert_called_once()
            requests = [dict(call.args[0].header_items()) for call in get.call_args_list]
            self.assertNotIn("If-none-match", requests[0])
            self.assertEqual(requests[1]["If-none-match"], headers["ETag"])
            self.assertEqual(requests[1]["If-modified-since"], modified)
            self.assertEqual(requests[2]["If-none-match"], headers["ETag"])
            self.assertNotIn("If-none-match", requests[3])

    def test_not_modified_does_not_reconfirm_omitted_incidents_or_replay_alerts(self):
        url = outages.SOURCES["github"][2]
        validators = {"ETag": '"latest"'}
        old = outages.incident("old", "No longer listed", "active")
        current = outages.incident("current", "Still listed", "active")
        cache, _ = outages.merge_feed({}, FeedResult([old, current]), url, 100)
        cache, _ = outages.merge_feed(cache, FeedResult([current], validators), url, 200)
        cache.update(failures=3, baselinePending=True, retry=1200)
        cache, changes = outages.merge_feed(cache, FeedResult(None), url, 500)
        events = {event["id"]: event for event in cache["events"]}
        self.assertEqual(events["old"]["confirmed"], 100)
        self.assertEqual(events["old"]["missingSince"], 200)
        self.assertEqual(events["current"]["confirmed"], 500)
        self.assertNotIn("retry", cache)
        self.assertNotIn("baselinePending", cache)
        self.assertEqual(cache["failures"], 0)
        self.assertEqual(changes, [])
        cache, changes = outages.merge_feed(cache, FeedResult(None), url, 200 + outages.MISSING_INCIDENT_GRACE)
        self.assertEqual(next(event for event in cache["events"] if event["id"] == "old")["state"], "unlisted")
        self.assertEqual(changes, [])
        self.assertEqual(outages.cached_validators(cache, url + "?changed"), {})

    def test_custom_feed_revalidates_without_reading_a_body_on_not_modified(self):
        url = "https://status.example.org/api/v2/incidents.json"
        validators = {"ETag": '"cached"'}
        response = MagicMock(status=304, headers={})
        response.__enter__.return_value = response
        with patch.object(outages.socket, "getaddrinfo", return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443)),
        ]), patch.object(outages.socket, "socket"), patch.object(outages.ssl, "create_default_context"), \
                patch.object(outages.http.client, "HTTPSConnection") as connect:
            connection = connect.return_value
            connection.sock = None
            connection.getresponse.return_value = response
            result = outages.read_custom_feed(url, validators)
            self.assertIsNone(result.events)
            self.assertEqual(connection.request.call_args.kwargs["headers"]["If-None-Match"], validators["ETag"])
            response.read.assert_not_called()
            with self.assertRaisesRegex(ValueError, "HTTP 304"):
                outages.read_custom_feed(url)
        self.assertEqual(outages.conditional_headers({"ETag": '"bad\r\nheader"', "Last-Modified": "invalid"}), {})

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
            with patch.object(outages, "read_custom_feed", return_value=FeedResult([baseline])), \
                    patch.object(outages, "send_notification") as notify:
                result = run("add-custom", "My provider", "https://status.example.org/")
                self.assertEqual(result["added"], key)
                row = next(row for row in result["rows"] if row["id"] == key)
                self.assertEqual(row["kind"], "feed")
                self.assertFalse(row["alert"])
                self.assertTrue(row["active"])
                run("alert", key)
                notify.assert_not_called()

            with patch.multiple(outages, SOURCES={}, read_custom_feed=lambda _: FeedResult([dict(baseline, state="resolved")])), \
                    patch.object(outages, "notification_session", return_value=None), \
                    patch.object(outages, "send_notification", return_value=10) as notify:
                run("refresh")
                notify.assert_called_once_with(
                    "My provider: resolved", "Existing incident",
                    [{"label": "Open status page", "argv": ["xdg-open", "https://status.example.org/"]}],
                    session=None, replace=0, low=True,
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
                result = subprocess.CompletedProcess(["notify-send"], returncode, stdout="12\n" if sent else "")
                with patch.object(outages.subprocess, "run", return_value=result) as notify, \
                        contextlib.redirect_stdout(output):
                    outages.main(["test-alert"])
                self.assertEqual(json.loads(output.getvalue()), {"testAlertSent": sent})
                icon = Path(outages.__file__).resolve().with_name("notification-icon.png")
                self.assertTrue(icon.is_file())
                action = [{"label": "Open status page", "argv": ["xdg-open", outages.SOURCES["github"][3]]}]
                notify.assert_called_once_with(
                    ["notify-send", "-p", "-u", "low", "-a", "Omarchy Canary", "-h", f"string:image-path:{icon}",
                     "-h", "string:omarchy-actions:" + json.dumps(action), "--", "Test alert · GitHub",
                     "Example incident · API requests failing"], timeout=4, capture_output=True, text=True, check=False,
                )
            self.assertEqual(saved.read_text(), original)
            self.assertEqual(list(Path(folder).iterdir()), [saved])

    def test_incident_notification_titles_scopes_and_actions(self):
        active = outages.incident("voice", "Voice calls failing", "active", 2, ["Voice"])
        resolved = outages.incident("chat", "Delayed messages", "resolved", 1)
        with patch.object(outages, "send_notification", return_value=13) as send:
            outages.notify_incidents([
                ("Discord", "https://discordstatus.com/", [("active", active), ("resolved", resolved)]),
                ("Example", "file:///home/example", [("escalated", active)]),
            ], {}, None)
        send.assert_called_once_with(
            "3 service updates", "Discord: incident reported\n+2 more updates",
            [{"label": "Open Discord", "argv": ["xdg-open", "https://discordstatus.com/"]}],
            session=None, replace=0, low=False,
        )

        with patch.object(outages, "send_notification") as send:
            outages.notify_incidents([
                (f"Service {i}", f"https://service{i}.example.com/", [("active", active)])
                for i in range(5)
            ], {}, None)
        title, message, actions = send.call_args.args
        self.assertEqual(title, "5 service updates")
        self.assertEqual(message.count("\n"), 1)
        self.assertTrue(message.endswith("\n+4 more updates"))
        self.assertEqual(len(actions), 3)
        self.assertEqual(actions[-1]["argv"], ["omarchy-shell", "shaggyrs6.service-outages", "show"])

    def test_group_recovery_tracks_other_incidents_across_replacement_ids(self):
        now = time.time()
        key = "github"
        events = [outages.incident(str(n), f"Incident {n}", "active", 1) for n in range(3)]
        replies = [events, [dict(events[0], state="resolved"), *events[1:]],
                   [dict(events[1], state="resolved")], [dict(events[2], state="resolved")]]
        with tempfile.TemporaryDirectory() as folder, \
                patch.multiple(outages, STATE=Path(folder), SOURCES={key: outages.SOURCES[key]}), \
                patch.object(outages, "notification_session", return_value=["bus", ":1.10"]), \
                patch.object(outages, "read_source", side_effect=[FeedResult(rows) for rows in replies]), \
                patch.object(outages, "send_notification", side_effect=[14, 15, 16, 17]) as send, \
                patch.object(outages.time, "time", side_effect=lambda: now):
            outages.save({"alerts": [key], "sources": {key: {"checked": now - 60}}})
            for _ in replies:
                now += 8
                state = outages.run_refresh("refresh")
        self.assertEqual([call.kwargs["replace"] for call in send.call_args_list], [0, 14, 15, 16])
        first, second, last = send.call_args_list[1:]
        self.assertIn("2 other incidents still active", first.args[1])
        self.assertEqual(first.args[2][-1]["label"], "Open Canary")
        self.assertIn("1 awaiting confirmation", second.args[1])
        self.assertNotIn("still active", second.args[1])
        self.assertEqual(last.args[1], "Incident 2")
        self.assertEqual(state["notificationRefs"], {})

    def test_group_counts_only_subscribed_incidents_and_flags_failed_sources(self):
        now = time.time()
        state = {"alerts": ["github", "slack"], "sources": {}}
        refs = {}
        for key in ("github", "slack", "discord"):
            state["sources"][key] = {"checked": now, "failures": int(key == "slack"),
                                     "events": [outages.incident(key, key, "active")]}
            refs[json.dumps([outages.SOURCES[key][3], key])] = 42
        self.assertEqual(sorted(outages.grouped_incidents(state, refs, 42, []).values()), [False, True])
        self.assertEqual(outages.grouped_incidents(state, refs, 43, []), {})

    def test_incident_notifications_replace_ids_and_persist_across_refreshes(self):
        key = "github"
        now = dt.datetime(2026, 12, 4, 12).timestamp()
        original = outages.incident("one", "API requests failing", "active", 1, ["API"])
        escalated = dict(original, severity=3)
        resolved = dict(escalated, state="resolved")
        reference = json.dumps([outages.SOURCES[key][3], "one"])
        session = ["bus", ":1.10"]
        with tempfile.TemporaryDirectory() as folder, \
                patch.multiple(outages, STATE=Path(folder), SOURCES={key: outages.SOURCES[key]}), \
                patch.object(outages, "notification_session", return_value=session), \
                patch.object(outages, "read_source", side_effect=[FeedResult([event]) for event in (original, escalated, resolved)]), \
                patch.object(outages, "send_notification", return_value=14) as send, \
                patch.object(outages.time, "time", side_effect=lambda: now):
            outages.save({"alerts": [key], "sources": {key: {"checked": now - 60}}})
            state = outages.run_refresh("refresh")
            self.assertEqual(state["notificationRefs"], {reference: 14})
            now += 8
            state = outages.run_refresh("refresh")
            self.assertEqual(state["notificationRefs"], {reference: 14})
            now += 8
            state = outages.run_refresh("refresh")
            self.assertEqual(state["notificationRefs"], {})
        self.assertEqual([call.kwargs["replace"] for call in send.call_args_list], [0, 14, 14])
        self.assertEqual([call.kwargs["low"] for call in send.call_args_list], [False, False, True])
        self.assertEqual([call.args[0] for call in send.call_args_list], [
            "GitHub: incident reported", "GitHub: impact increased", "GitHub: resolved",
        ])
        self.assertEqual(send.call_args.args[1], "API requests failing\nAffected: API")

    def test_incident_notification_ignores_ids_from_previous_daemon(self):
        key = "github"
        now = time.time()
        incident = outages.incident("one", "Example issue", "active", 1)
        cache, _ = outages.merge({}, [incident], now - 60)
        reference = json.dumps([outages.SOURCES[key][3], "one"])
        current = ["bus", ":1.11"]
        with tempfile.TemporaryDirectory() as folder, \
                patch.multiple(outages, STATE=Path(folder), SOURCES={key: outages.SOURCES[key]}), \
                patch.object(outages, "notification_session", return_value=current), \
                patch.object(outages, "read_source", return_value=FeedResult([dict(incident, severity=3)])), \
                patch.object(outages, "send_notification", return_value=20) as send:
            outages.save({"alerts": [key], "sources": {key: cache},
                          "notificationSession": ["bus", ":1.10"], "notificationRefs": {reference: 14}})
            state = outages.run_refresh("refresh")
        self.assertEqual(send.call_args.kwargs["replace"], 0)
        self.assertEqual(state["notificationRefs"], {reference: 20})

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
        with patch.object(outages, "SOURCES", catalog), patch.object(outages, "read_source", return_value=FeedResult([])) as read:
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
                    patch.object(outages, "read_source", return_value=FeedResult([])) as read:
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
    return outages.FeedResult([])
outages.read_source = read_source
outages.read_maintenance = lambda _: []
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
