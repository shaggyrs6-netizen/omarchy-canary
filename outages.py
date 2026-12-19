"""Local incident cache and desktop notification helper."""
import base64
import contextlib
from dataclasses import dataclass, field
import datetime as dt
from email.utils import parsedate_to_datetime
import errno
import fcntl
from functools import partial
import http.client
import ipaddress
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import socket
import ssl
import subprocess
import sys
import tempfile
from threading import Thread
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
import xml.etree.ElementTree as ET

import monitoring
import portable

SOURCES = {
    "openai": ("OpenAI / ChatGPT", "rss", "https://status.openai.com/feed.rss", "https://status.openai.com/"),
    "claude": ("Claude", "summary", "https://status.claude.com/api/v2/incidents.json", "https://status.claude.com/"),
    "grok": ("Grok Bot", "rss", "https://status.x.ai/feed.xml", "https://status.x.ai/grok-bot"),
    "router": ("OpenRouter", "rss", "https://status.openrouter.ai/history.rss", "https://status.openrouter.ai/"),
    "github": ("GitHub", "summary", "https://www.githubstatus.com/api/v2/incidents.json", "https://www.githubstatus.com/"),
    "cloudflare": ("Cloudflare", "summary", "https://www.cloudflarestatus.com/api/v2/incidents.json", "https://www.cloudflarestatus.com/"),
    "aws": ("AWS public notices", "notices", "https://status.aws.amazon.com/rss/all.rss", "https://health.aws.amazon.com/health/status"),
    "gcp": ("Google Cloud", "google", "https://status.cloud.google.com/incidents.json", "https://status.cloud.google.com/"),
    "workspace": ("Google Workspace", "google", "https://www.google.com/appsstatus/dashboard/incidents.json", "https://www.google.com/appsstatus/dashboard/"),
    "discord": ("Discord", "summary", "https://discordstatus.com/api/v2/incidents.json", "https://discordstatus.com/"),
    "reddit": ("Reddit", "summary", "https://www.redditstatus.com/api/v2/incidents.json", "https://www.redditstatus.com/"),
    "twitch": ("Twitch", "summary", "https://status.twitch.com/api/v2/incidents.json", "https://status.twitch.com/"),
    "zoom": ("Zoom", "summary", "https://www.zoomstatus.com/api/v2/incidents.json", "https://www.zoomstatus.com/"),
    "slack": ("Slack", "slack", "https://slack-status.com/api/v2.0.0/history", "https://slack-status.com/"),
    "azure": ("Azure public notices", "notices", "https://rssfeed.azure.status.microsoft/en-us/status/feed/", "https://azure.status.microsoft/en-us/status/"),
    "epic": ("Epic Games / Fortnite", "custom-statuspage", "https://status.epicgames.com/api/v2/incidents.json", "https://status.epicgames.com/"),
    "cash-app": ("Cash App", "custom-statuspage", "https://status.cash.app/api/v2/incidents.json", "https://status.cash.app/"),
    "se-swish": ("Swish", "custom-statuspage", "https://status.swish.nu/api/v2/incidents.json", "https://status.swish.nu/"),
}
SOURCE_COUNTRIES = {"cash-app": "US", "se-swish": "SE"}
COUNTRIES = {"global": "Other / global", **json.loads(
    Path(__file__).with_name("countries.json").read_text(encoding="utf-8"))}
# ID -> country, name, kind of check, provider page, provider alert help (optional).
CATALOGUE = json.loads(Path(__file__).with_name("catalogue.json").read_text(encoding="utf-8"))
LINKS = {key: tuple(row) for key, row in CATALOGUE["LINKS"].items()}
CATEGORIES = {name: tuple(ids) for name, ids in CATALOGUE["CATEGORIES"].items()}
CATEGORY_BY_ID = {key: name for name, keys in CATEGORIES.items() for key in keys}
SEARCH_ALIASES = {key: tuple(names) for key, names in CATALOGUE["SEARCH_ALIASES"].items()}
LINK_LABELS = CATALOGUE["LINK_LABELS"]
DEFAULT_FAVOURITES = ("openai", "grok", "xfinity", "facebook", "youtube")
SUGGESTED_FEEDS = {
    "1Password": "https://status.1password.com/",
    "Docker": "https://www.dockerstatus.com/",
    "Dropbox": "https://status.dropbox.com/",
    "Figma": "https://status.figma.com/",
    "Notion": "https://www.notion-status.com/",
    "npm": "https://status.npmjs.org/",
    "Shopify": "https://www.shopifystatus.com/",
    "Tailscale": "https://status.tailscale.com/",
    "Vercel": "https://www.vercel-status.com/",
}
RELEASES_API = "https://api.github.com/repos/shaggyrs6-netizen/omarchy-canary/releases/latest"
RELEASE_TAG_URL = "https://github.com/shaggyrs6-netizen/omarchy-canary/releases/tag/"
LIMIT = 4 * 1024 * 1024
STATE = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "omarchy-service-outages"

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def response_validators(headers):
    validators = {}
    etag = headers.get("ETag")
    if isinstance(etag, str) and len(etag) <= 512 and re.fullmatch(r'(?:W/)?"[!#-~]*"', etag):
        validators["ETag"] = etag
    modified = headers.get("Last-Modified")
    if isinstance(modified, str) and re.fullmatch(r"[A-Za-z0-9,: -]{1,64}", modified):
        try:
            if parsedate_to_datetime(modified).tzinfo is not None:
                validators["Last-Modified"] = modified
        except (ValueError, OverflowError):
            pass
    return validators

def conditional_headers(validators):
    names = {"ETag": "If-None-Match", "Last-Modified": "If-Modified-Since"}
    return {names[name]: value for name, value in response_validators(validators or {}).items()}

def response_body(response):
    data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("Feed exceeds size limit")
    return data

def fetch(url, validators=None):
    opener = urllib.request.build_opener(NoRedirect())
    conditional = conditional_headers(validators)
    request = urllib.request.Request(url, headers={"User-Agent": "Omarchy-Canary", **conditional})
    try:
        with opener.open(request, timeout=5) as response:
            if validators is None:
                return response_body(response)
            if response.status != 200:
                raise ValueError(f"Feed returned HTTP {response.status}")
            return response_body(response), response_validators(response.headers)
    except urllib.error.HTTPError as error:
        if error.code == 304 and conditional:
            with error:
                return None, response_validators(error.headers)
        raise

def service_url(value):
    value = value.strip()
    try:
        url = urlsplit(value)
        if (len(value) > 2048 or re.search(r"[\s\\\x00-\x1f\x7f]", value)
                or url.scheme not in ("http", "https") or not url.hostname
                or url.username is not None or url.password is not None
                or url.netloc.endswith(":") or (url.port is not None and not 0 < url.port <= 65535)):
            raise ValueError
        host = url.hostname.encode("idna").decode("ascii")
        if ":" in host:
            host = f"[{ipaddress.IPv6Address(host)}]"
        elif not re.fullmatch(r"[a-z0-9.-]+", host):
            raise ValueError
        port = f":{url.port}" if url.port is not None else ""
        return urlunsplit((url.scheme, host + port, url.path or "/", url.query, url.fragment))
    except (ValueError, UnicodeError):
        raise ValueError("Enter a valid web address starting with https:// or http://.") from None

UPCOMING_MAINTENANCE_PATH = "scheduled-maintenances/upcoming.json"

def statuspage_endpoint(url):
    page = urlsplit(url)
    if (page.scheme != "https" or page.port not in (None, 443) or page.query
            or page.path.rstrip("/") not in ("", "/history", "/api", "/api/v2/status.json", "/api/v2/summary.json",
                                             "/api/v2/incidents.json", "/api/v2/incidents/unresolved.json",
                                             "/api/v2/components.json", "/api/v2/" + UPCOMING_MAINTENANCE_PATH)):
        return None
    return urlunsplit(("https", page.netloc, "/api/v2/incidents.json", "", ""))

@contextlib.contextmanager
def public_connection(endpoint):
    addresses = socket.getaddrinfo(endpoint.hostname, 443, type=socket.SOCK_STREAM)
    for _, _, _, _, sockaddr in addresses:
        address = ipaddress.ip_address(sockaddr[0])
        if (not address.is_global or address.is_multicast
                or (address.version == 6 and address not in ipaddress.ip_network("2000::/3"))):
            raise ValueError("Feed resolved to a non-public address")
    context = ssl.create_default_context()
    with contextlib.closing(http.client.HTTPSConnection(endpoint.hostname, context=context, timeout=4)) as conn:
        for family, socktype, protocol, _, sockaddr in addresses:
            with socket.socket(family, socktype, protocol) as transport:
                transport.settimeout(4)
                try:
                    transport.connect(sockaddr)
                except OSError:
                    continue
                conn.sock = context.wrap_socket(transport, server_hostname=endpoint.hostname)
                break
        if conn.sock is None:
            raise OSError("Could not connect to public feed")
        yield conn

def fetch_custom_feed(url, validators=None):
    """Use public HTTPS only, with no proxies, redirects or second DNS lookup."""
    endpoint = urlsplit(url)
    feed = statuspage_endpoint(url)
    if not feed or url not in (feed, feed.removesuffix("incidents.json") + "components.json",
                                feed.removesuffix("incidents.json") + UPCOMING_MAINTENANCE_PATH):
        raise ValueError("Unsupported feed address")
    with public_connection(endpoint) as conn:
        conditional = conditional_headers(validators)
        conn.request("GET", endpoint.path, headers={
            "User-Agent": "Omarchy-Canary", "Accept": "application/json", **conditional,
        })
        with conn.getresponse() as response:
            if response.status == 304 and conditional:
                return None, response_validators(response.headers)
            if response.status == 404:
                raise FeedNotFound("Feed returned HTTP 404")
            if response.status != 200:
                raise ValueError(f"Feed returned HTTP {response.status}")
            data = response_body(response)
            return data if validators is None else (data, response_validators(response.headers))

def clean(value, limit=180):
    # Labels and notifications can safely be passed to controls that support markup.
    return " ".join(str(value or "").replace("<", "‹").replace(">", "›").replace("&", "＆").split())[:limit]

def incident(key, title, state, severity=0, scope=(), resolved_at=None):
    if not key or not title:
        raise ValueError("Incident is missing an ID or title")
    event = {"id": str(key)[:240], "title": clean(title), "state": state, "severity": severity,
             "scope": sorted({clean(x, 90) for x in scope if x})[:30]}
    if state == "resolved" and (timestamp := provider_timestamp(resolved_at)) is not None:
        event["resolvedAt"] = timestamp
    return event

STATUSPAGE_KINDS = ("summary", "custom-statuspage")
MAX_STATUSPAGE_COMPONENTS = 2000

def valid_component_id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value) is not None

def provider_timestamp(value):
    if isinstance(value, str):
        try:
            timestamp = dt.datetime.fromisoformat(value)
            if timestamp.tzinfo is not None:
                return timestamp.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None

def parse(source, data, kind=None):
    kind = kind or SOURCES[source][1]
    if kind in STATUSPAGE_KINDS:
        doc = json.loads(data)
        rows = doc["incidents"]
        maintenance = {"scheduled", "in_progress", "verifying", "completed"}
        if kind == "custom-statuspage":
            if not isinstance(doc["page"]["id"], str) or not doc["page"]["id"] or not isinstance(rows, list):
                raise ValueError("Missing Statuspage metadata")
            phases = {"investigating", "identified", "monitoring", "resolved", "postmortem"}
            for row in rows:
                if (row["status"] not in phases | maintenance
                        or not isinstance(row["id"], str) or not isinstance(row["name"], str)):
                    raise ValueError("Unsupported Statuspage incident")
        rows = [row for row in rows if row["status"] not in maintenance and row["impact"] != "maintenance"]
        events = []
        for row in rows[:250]:
            components = row.get("components") or []
            event = incident(row["id"], row["name"],
                             "resolved" if row["status"] in ("resolved", "postmortem") else "active",
                             {"minor": 1, "major": 2, "critical": 3}.get(row["impact"], 0),
                             [component["name"] for component in components], row.get("resolved_at"))
            started = provider_timestamp(row.get("created_at"))
            if started:
                event["startedAt"] = started
            ids = {component["id"] for component in components if valid_component_id(component.get("id"))}
            if ids:
                event["componentIds"] = sorted(ids)
            events.append(event)
        return events
    if kind == "slack":
        return [incident(row["id"], row["title"],
                         "resolved" if row["status"] == "resolved" else "active",
                         2 if row["type"] == "outage" else 1, row.get("services", []))
                for row in json.loads(data)[:250] if row["type"] in ("incident", "outage")]
    if kind == "google":
        return [incident(row["id"], row["external_desc"].splitlines()[0]
                         if not row["external_desc"].startswith("**Summary:**\n")
                         else row["external_desc"].splitlines()[1],
                         "resolved" if row.get("end") else "active",
                         {"SERVICE_DISRUPTION": 1, "SERVICE_OUTAGE": 2}.get(row.get("severity"), 0),
                         [p["title"] for p in row.get("affected_products", [])], row.get("end"))
                for row in json.loads(data)[:250]]
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise ValueError("Unexpected XML declaration")
    channel = ET.fromstring(data).find("channel")
    if channel is None or not channel.findtext("title"):
        raise ValueError("Missing RSS channel")
    rows = []
    for item in channel.findall("item")[:350]:
        title = item.findtext("title", "")
        desc = item.findtext("description", "").lower()
        categories = {c.text.lower() for c in item.findall("category") if c.text}
        key = item.findtext("guid") or item.findtext("link")
        if kind == "notices":
            state = "notice"
        elif source == "grok":
            if not title.startswith("[Grok Bot]"):
                continue
            title = title.removeprefix("[Grok Bot]").strip()
            state = "resolved" if "resolved" in categories else "active" if "active" in categories else "notice"
        elif "maintenance" in categories:
            continue
        else:
            match = re.search(r"status:\s*(investigating|identified|monitoring|resolved|postmortem)\b", desc)
            if not match and source == "router":
                match = re.search(r"<strong>\s*(investigating|identified|monitoring|resolved|postmortem)\s*</strong>", desc)
            phase = match[1] if match else ""
            state = "resolved" if phase in ("resolved", "postmortem") else "active" if phase else "notice"
        severity = 2 if "outage" in categories else 1 if "disruption" in categories else 0
        event = incident(key, title, state, severity)
        if state == "notice" and (published := item.findtext("pubDate")):
            try:
                timestamp = parsedate_to_datetime(published)
                event["publishedAt"] = timestamp.replace(tzinfo=timestamp.tzinfo or dt.timezone.utc).timestamp()
            except (ValueError, OverflowError, OSError):
                pass
        rows.append(event)
    return rows

CHECK_DEADLINE = 18
POLL_INTERVAL = 300
POLL_RETRY_SLACK = 5
REOPEN_RETRY_INTERVAL = 60
MISSING_INCIDENT_GRACE = 24 * 60 * 60
MAINTENANCE_INTERVAL = 30 * 60
MAINTENANCE_MAX_AGE = 60 * 60
PROBES = {
    "connection-google": ("https://connectivitycheck.gstatic.com/generate_204", b""),
    "connection-cloudflare": ("https://www.cloudflare.com/cdn-cgi/trace", b"fl="),
}

def diagnostic(key, reason):
    print(f"Omarchy Canary: {key}: {reason}", file=sys.stderr, flush=True)

@dataclass(frozen=True)
class FeedResult:
    # A missing body in a successful result specifically means HTTP 304.
    events: list | None
    validators: dict = field(default_factory=dict)

def read_source(source, validators=None):
    data, received = fetch(SOURCES[source][2], validators or {})
    return FeedResult(parse(source, data) if data is not None else None, received)

def read_custom_feed(url, validators=None):
    data, received = fetch_custom_feed(url, validators or {})
    return FeedResult(parse(None, data, "custom-statuspage") if data is not None else None, received)

def source_catalog(state):
    return {**SOURCES, **{
        key: (entry["name"], "custom-statuspage", entry["feed"], entry["url"])
        for key, entry in state.get("custom", {}).items() if entry.get("feed")
    }}

def read_components(source):
    _, kind, feed, _ = source
    url = feed.removesuffix("incidents.json") + "components.json"
    doc = json.loads((fetch_custom_feed if kind == "custom-statuspage" else fetch)(url))
    components = doc["components"]
    if not isinstance(components, list) or len(components) > MAX_STATUSPAGE_COMPONENTS:
        raise ValueError("Invalid component list")
    groups = {item["id"]: clean(item.get("name"), 90) for item in components
              if item.get("group") and valid_component_id(item.get("id"))}
    choices = {}
    for item in components:
        key = item.get("id")
        name = clean(item.get("name"), 100)
        if valid_component_id(key) and name and not item.get("group"):
            group = groups.get(item.get("group_id"))
            choices[key] = {"id": key, "name": f"{group} · {name}" if group else name}
    return sorted(choices.values(), key=lambda item: item["name"].casefold())

class FeedNotFound(ValueError):
    pass

NO_MAINTENANCE_ENDPOINT = object()

def maintenance_due(entry, feed, now, force):
    last = entry.get("attempt", float("-inf"))
    if entry.get("missingFeed"):
        return entry["missingFeed"] != feed or now >= last + 86400
    return force or now >= last + MAINTENANCE_INTERVAL

def read_maintenance(source):
    _, kind, feed, _ = source
    url = feed.removesuffix("incidents.json") + UPCOMING_MAINTENANCE_PATH
    try:
        doc = json.loads((fetch_custom_feed if kind == "custom-statuspage" else fetch)(url))
    except FeedNotFound:
        return NO_MAINTENANCE_ENDPOINT
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        error.close()
        return NO_MAINTENANCE_ENDPOINT
    rows = doc["scheduled_maintenances"]
    if not isinstance(rows, list):
        raise ValueError("Invalid maintenance schedule")
    now = time.time()
    windows = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("status") != "scheduled":
            continue
        key = row.get("id")
        title = clean(row["name"]) if isinstance(row.get("name"), str) else ""
        start = provider_timestamp(row.get("scheduled_for"))
        end = provider_timestamp(row.get("scheduled_until"))
        if isinstance(key, str) and key and title and start is not None and end is not None and now < start < end:
            windows[key[:240]] = dict(title=title, start=start, end=end)
    return sorted(windows.values(), key=lambda window: window["start"])[:50]

def probe(target):
    url, marker = target
    try:
        body = fetch(url)
    except OSError as error:
        cause = error.reason if isinstance(error, urllib.error.URLError) else error
        if isinstance(cause, socket.gaierror):
            return "dns"
        if isinstance(cause, ssl.SSLError):
            return "tls"
        if isinstance(cause, OSError) and cause.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH):
            return "route"
        raise
    return body.startswith(marker) if marker else body == b""

def completed_checks(tasks, timeout):
    """Yield finished network checks until the deadline.

    This CLI runs one batch per process. A stuck network thread has no access
    to the cache, locks or stderr, and cannot delay process exit.
    """
    results = Queue()

    def check(key, function, argument):
        try:
            result = function(argument)
        except urllib.error.HTTPError as error:
            error.close()
            results.put((key, None, f"HTTP {error.code}"))
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError,
                AttributeError, IndexError, ET.ParseError) as error:
            results.put((key, None, type(error).__name__))
        else:
            results.put((key, result, None))

    deadline = time.monotonic() + timeout
    pending = set(tasks)
    for key, (function, argument) in tasks.items():
        Thread(target=check, args=(key, function, argument), daemon=True).start()

    while pending:
        try:
            key, result, error = results.get(timeout=max(0, deadline - time.monotonic()))
        except Empty:
            break
        pending.remove(key)
        if error:
            diagnostic(key, error)
        yield key, result

def connection():
    tasks = {key: (probe, target) for key, target in PROBES.items()}
    results = []
    for _, result in completed_checks(tasks, CHECK_DEADLINE):
        results.append(result)
        if result is True:
            break
    return results

def record_connection(state, reachable, probe_results, checked):
    if checked < state.get("connectionChecked", 0):
        return
    state["connection"] = "reachable" if reachable else "unverified"
    state["connectionChecked"] = checked
    # Only name a layer when both endpoints independently failed there.
    reason = ""
    if not reachable and len(probe_results) == len(PROBES) and len(set(probe_results)) == 1:
        if probe_results[0] in ("dns", "route", "tls"):
            reason = probe_results[0]
    state["connectionReason"] = reason

def release_version(value):
    match = re.fullmatch(r"v?([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})", value)
    if not match:
        raise ValueError("Expected a stable release version")
    return tuple(map(int, match.groups()))

def read_latest_release(url):
    release = json.loads(fetch(url))
    if release.get("draft") is not False or release.get("prerelease") is not False:
        raise ValueError("Expected a published stable release")
    tag = release["tag_name"]
    release_version(tag)
    return tag

def check_update():
    manifest = Path(__file__).with_name("manifest.json")
    installed = release_version(json.loads(manifest.read_text(encoding="utf-8"))["version"])
    checks = {"update check": (read_latest_release, RELEASES_API)}
    tag = next((result for _, result in completed_checks(checks, 8)), None)
    if tag is None:
        return {"updateError": True}

    latest = release_version(tag)
    result = {"installedVersion": ".".join(map(str, installed)), "latestVersion": ".".join(map(str, latest))}
    if latest > installed:
        result["releaseUrl"] = RELEASE_TAG_URL + tag
    return result

def merge(previous, incoming, now):
    if incoming is None:
        return dict(previous, failures=previous.get("failures", 0) + 1), []
    known = {
        row["id"]: dict(row, confirmed=row.get("confirmed", previous.get("checked", 0)))
        for row in previous.get("events", [])
    }
    changes = []
    reported_ids = set()
    for row in incoming:
        reported_ids.add(row["id"])
        old = known.get(row["id"])
        state = row["state"]
        if previous.get("checked") and not previous.get("baselinePending"):
            if state in ("active", "notice") and old is None:
                changes.append((state, row))
            elif state == "active" and old and old["state"] not in ("active", "unlisted"):
                changes.append(("active", row))
            elif state == "active" and old and (row["severity"] > old["severity"]
                                                or set(row["scope"]) - set(old["scope"])
                                                or (old.get("componentIds") and
                                                    set(row.get("componentIds", [])) - set(old["componentIds"]))):
                changes.append(("escalated", row))
            elif state == "resolved" and old and old["state"] == "active":
                changes.append(("resolved", row))
        event = dict(row, confirmed=now)
        if state == "active":
            event["observedAt"] = old.get("observedAt", now) if old and old["state"] == "active" else now
        if old and state in ("active", "resolved"):
            for field in ("startedAt", "observedAt", "observedConnection"):
                if field in old and (state == "resolved" or old["state"] == "active"):
                    event.setdefault(field, old[field])
        if state == "notice":
            event["firstSeenAt"] = old.get("firstSeenAt", 0) if old else now
            if old and "publishedAt" in old:
                event.setdefault("publishedAt", old["publishedAt"])
        if state == "resolved" and old:
            if old["state"] == "active":
                event["recoverySeenAt"] = now
            elif old["state"] == "resolved":
                for field in ("resolvedAt", "recoverySeenAt"):
                    if field in old:
                        event.setdefault(field, old[field])
        known[row["id"]] = event
    for key, event in known.items():
        if key in reported_ids or event["state"] != "active":
            continue
        missing_since = event.setdefault("missingSince", now)
        # A later successful omission confirms this was more than a single missing response.
        if now - missing_since >= MISSING_INCIDENT_GRACE:
            event.update(state="unlisted", unlistedAt=now)
    events = list(known.values())
    active = [row for row in events if row["state"] == "active"]
    history = [row for row in events if row["state"] != "active"]
    return {"events": active[:350] + history[-600:], "checked": now, "failures": 0}, changes

# Increment when the parser adds fields that require a fresh provider response.
PARSER_VERSION = 2

def cached_validators(entry, url):
    if entry.get("parserVersion") != PARSER_VERSION:
        return {}
    if entry.get("checked") and isinstance(entry.get("events"), list) and entry.get("validatorUrl") == url:
        validators = entry.get("validators")
        if isinstance(validators, dict):
            return response_validators(validators)
    return {}

def merge_feed(previous, result, url, now):
    if result is None:
        return merge(previous, None, now)
    events = result.events
    validators = result.validators
    if events is None:
        cached = cached_validators(previous, url)
        if not cached:
            return merge(previous, None, now)
        previous_check = previous["checked"]
        # Only rows present in the last provider response get a fresh confirmation.
        events = [event for event in previous["events"] if event.get("confirmed") == previous_check]
        validators = {**cached, **validators}
    entry, changes = merge(previous, events, now)
    if validators:
        entry.update(validators=validators, validatorUrl=url, parserVersion=PARSER_VERSION)
    return entry, changes if result.events is not None else []

def refresh(state, force, commit=None, selected_only=False, reopen=False, polling=False,
            reconnect=False, network_limited=False, only=None):
    now = time.time()
    sources = state.get("sources", {})
    catalog = source_catalog(state)
    selected = favourite_ids(state) | set(state.get("alerts", []))
    country = state.get("country", "US")
    eligible = [key for key in catalog if key in selected or (
        key in SOURCES and not selected_only and SOURCE_COUNTRIES.get(key, country) == country)]
    if only is not None:
        if only not in catalog:
            raise ValueError("This feed is no longer available.")
        if now - sources.get(only, {}).get("checked", 0) < 5:
            raise ValueError("This feed was checked in the last five seconds.")
        eligible = [only]
    # Retry a complete failure on an explicit open. An individual failing feed keeps its backoff.
    retry_batch = reopen and eligible and (state.get("allFeedsFailed")
                                          or all(sources.get(key, {}).get("failures") for key in eligible))
    last_attempt = state.get("attempt", 0)
    interval = 5 if force or reconnect else 270
    if retry_batch:
        interval = REOPEN_RETRY_INTERVAL
    elif not selected_only and not (force or reconnect):
        last_attempt = state.get("fullAttempt", last_attempt)
    if only is None and now - last_attempt < interval:
        return []
    retry_clock = now + (POLL_RETRY_SLACK if polling else 0)
    due = []
    for key in eligible:
        entry = sources.get(key, {})
        if only or force or retry_batch or retry_clock >= entry.get("retry", 0) or (
            reconnect and entry.get("retryAfterConnection")
        ):
            due.append(key)
    tasks = {key: (read_source, key) if key in SOURCES else (read_custom_feed, catalog[key][2])
             for key in due}
    for key, (reader, argument) in tasks.items():
        validators = cached_validators(sources.get(key, {}), catalog[key][2])
        if validators:
            tasks[key] = (partial(reader, validators=validators), argument)
    maintenance = state.get("maintenance", {})
    maintenance_tasks = {
        f"maintenance:{key}": key
        for key in catalog if only is None and key in selected and catalog[key][1] in STATUSPAGE_KINDS
        and maintenance_due(maintenance.get(key, {}), catalog[key][2], now, force)
    }
    tasks.update({task: (read_maintenance, catalog[key]) for task, key in maintenance_tasks.items()})
    pending_probes = set(PROBES) if not only and state.get("probe") else set()
    tasks.update({key: (probe, PROBES[key]) for key in pending_probes})
    if not tasks:
        return []
    pending_feeds = set(due)
    completed = {}
    pending_maintenance = set(maintenance_tasks)
    maintenance_results = {}
    probe_results = []
    reachable = False
    for key, result in completed_checks(tasks, CHECK_DEADLINE):
        if key in PROBES:
            pending_probes.discard(key)
            probe_results.append(result)
            reachable = reachable or result is True
        elif key in maintenance_tasks:
            pending_maintenance.remove(key)
            maintenance_results[maintenance_tasks[key]] = result
        else:
            pending_feeds.remove(key)
            completed[key] = result
            reachable = reachable or result is not None
        if not pending_feeds and not pending_maintenance and (reachable or not pending_probes):
            break
    all_failed = bool(due) and not any(result is not None for result in completed.values())
    retry_next_poll = all_failed and (len(due) > 1 or network_limited or bool(state.get("probe") and not reachable))

    def apply(current):
        alerts = []
        quiet_end = quiet_hours_end(time.time(), current) if current.get("quiet") else 0
        subscriptions = set(current.get("alerts", [])) & set(state.get("alerts", []))
        if not only and (due or state.get("probe")):
            current.setdefault("fullAttempt", current.get("attempt", 0))
            current["attempt"] = now
            if not selected_only:
                current["fullAttempt"] = now
        if due and not only:
            current["allFeedsFailed"] = all_failed
            current["failedBatchAt"] = now if all_failed else 0
            current["failedBatchSize"] = len(due) if all_failed else 0
        current_catalog = source_catalog(current)
        for key in maintenance_tasks.values():
            if key not in current_catalog or current_catalog[key][2] != catalog[key][2]:
                continue
            entry = current.setdefault("maintenance", {}).setdefault(key, {})
            entry["attempt"] = now
            result = maintenance_results.get(key)
            entry.pop("missingFeed", None)
            if result is NO_MAINTENANCE_ENDPOINT:
                entry["missingFeed"] = catalog[key][2]
                entry.pop("windows", None)
            elif result is not None:
                entry.update(checked=now, windows=result)
            elif now - entry.get("checked", 0) > MAINTENANCE_MAX_AGE:
                entry.pop("windows", None)
        current_sources = current.setdefault("sources", {})
        for key in due:
            if key not in current_catalog or current_catalog[key][2] != catalog[key][2]:
                continue
            if key in pending_feeds:
                diagnostic(key, "refresh deadline exceeded")
            result = completed.get(key)
            previous = current_sources.get(key, {})
            entry, changes = merge_feed(previous, result, catalog[key][2], now)
            if result is None:
                backoff_failures = previous.get("backoffFailures", previous.get("failures", 0))
                if not retry_next_poll:
                    backoff_failures += 1
                entry["backoffFailures"] = backoff_failures
                entry["retryAfterConnection"] = retry_next_poll
                delay = POLL_INTERVAL if retry_next_poll else min(
                    1800, POLL_INTERVAL * 2 ** min(backoff_failures - 1, 3))
                entry["retry"] = now + delay
            for event in entry.get("events", []):
                if event.get("observedAt") == now:
                    event["observedConnection"] = "reachable" if reachable else "unverified"
            current_sources[key] = entry
            if key in subscriptions and changes and current.get("servicePauses", {}).get(key, 0) <= time.time():
                components = set(current.get("alertComponents", {}).get(key, []))
                matching = [(change, event) for change, event in changes
                            if not components or not event.get("componentIds")
                            or components.intersection(event["componentIds"])]
                if matching:
                    if quiet_end:
                        if current.get("digest", True):
                            record_quiet_changes(current, quiet_end, key, matching)
                    else:
                        alerts.append((current_catalog[key][0], current_catalog[key][3], matching))
        if not only and current.get("probe") and state.get("probe"):
            record_connection(current, reachable, probe_results, now)
            if pending_probes and not reachable:
                diagnostic("connection", "refresh deadline exceeded")
        return alerts

    return commit(apply) if commit else apply(state)

def favourite_ids(state):
    country = state.get("country", "US")
    defaults = [key for key in DEFAULT_FAVOURITES if key not in LINKS or LINKS[key][0] in ("global", country)]
    return set(state.get("favourites", defaults))

def regional_outage_links(country):
    radar_url = LINKS["radar"][3]
    ioda_url = "https://ioda.inetintel.cc.gatech.edu/"
    if country in COUNTRIES and re.fullmatch(r"[A-Z]{2}", country):
        radar_url = "https://radar.cloudflare.com/traffic/" + country.lower()
        ioda_url += "country/" + country
    return [
        {"name": "Cloudflare Radar", "url": radar_url},
        {"name": "Georgia Tech IODA", "url": ioda_url},
    ]

def add_custom(state, key, name, url, endpoint, result):
    favourites = favourite_ids(state)
    if key is None and result is None:
        key = next((key for key, row in LINKS.items() if url == service_url(row[3])), None)
    if key is None:
        custom = state.setdefault("custom", {})
        key = next((key for key, entry in custom.items()
                    if entry["url"] == url or (endpoint and entry.get("feed") == endpoint)), None)
        key = key or "custom-" + uuid4().hex
        entry = custom.setdefault(key, {})
        entry.update(name=name, url=url)
        if result is not None and not entry.get("feed"):
            entry["feed"] = endpoint
            cache = state.setdefault("sources", {})
            cache[key], _ = merge_feed(cache.get(key, {}), result, endpoint, time.time())
    favourites.add(key)
    state["favourites"] = sorted(favourites)
    return key

def view(state):
    now = time.time()
    rows = []
    recoveries = []
    upcoming = []
    country = state.get("country", "US")
    favourites = favourite_ids(state)
    subscriptions = set(state.get("alerts", []))
    selected = favourites | subscriptions
    custom = state.get("custom", {})
    for key, (name, kind, _, url) in source_catalog(state).items():
        data = state.get("sources", {}).get(key, {})
        events = data.get("events", [])
        if key in selected:
            schedule = state.get("maintenance", {}).get(key, {})
            if kind in STATUSPAGE_KINDS and now - schedule.get("checked", 0) <= MAINTENANCE_MAX_AGE:
                upcoming.extend(dict(window, name=name, url=url, checked=schedule["checked"],
                                     retryPending=schedule.get("attempt", 0) > schedule["checked"])
                                for window in schedule.get("windows", []) if window["start"] > now)
            for event in events:
                when = event.get("resolvedAt") or event.get("recoverySeenAt")
                if event["state"] == "resolved" and when and 0 <= now - when < 86400:
                    recoveries.append(dict(name=name, title=event["title"], url=url, at=when,
                                           reported=bool(event.get("resolvedAt"))))
        active = [e for e in events if e["state"] == "active"]
        checked = data.get("checked", 0)
        latest_notice = max((e for e in events if e["state"] == "notice"),
                            key=lambda e: (e.get("publishedAt", e.get("firstSeenAt", 0)),
                                           e.get("firstSeenAt", 0)),
                            default=None)
        if data.get("failures", 0) >= 3 or (checked and now - checked > 900):
            status = "Status unknown"
        elif not checked:
            status = "Check failed" if data.get("failures") else "Awaiting first check"
        elif data.get("failures"):
            status = "Last check failed"
        elif active:
            status = f"{len(active)} active incident" + ("s" if len(active) != 1 else "")
        elif kind == "notices":
            status = "Official notice feed"
        elif latest_notice:
            status = "No confirmed active incident"
        else:
            status = "No active incident reported"
        fresh_active = [e for e in active if e.get("confirmed", checked) == checked]
        stale_active = [e for e in active if e not in fresh_active]
        unlisted = [e for e in events if e["state"] == "unlisted"
                    and 0 <= now - e.get("unlistedAt", 0) < MISSING_INCIDENT_GRACE]
        if stale_active and not fresh_active and not data.get("failures") and now - checked <= 900:
            status = "Last known incident · awaiting confirmation"
        elif fresh_active and stale_active and not data.get("failures") and now - checked <= 900:
            status = f"{len(fresh_active)} currently reported · {len(stale_active)} awaiting confirmation"
        details = fresh_active + stale_active + unlisted[-1:]
        if not details and latest_notice:
            details = [latest_notice]
        check_succeeded = bool(checked and not data.get("failures"))
        notice_only = kind == "notices"
        rows.append(dict(id=key, name=name, url=url, status=status, checked=checked,
                         active=bool(fresh_active), cachedActive=bool(active), missingActive=bool(stale_active), alert=key in state.get("alerts", []),
                         pausedUntil=state.get("servicePauses", {}).get(key, 0),
                         noticeOnly=notice_only, checkSucceeded=check_succeeded,
                         healthKnown=check_succeeded and not notice_only,
                         kind="feed", sourceLabel="Canary alerts", aliases=SEARCH_ALIASES.get(key, ()),
                         supportsComponents=kind in STATUSPAGE_KINDS,
                         noComponentLabels=bool(events) and not any(e.get("componentIds") for e in events),
                         alertComponents=state.get("alertComponents", {}).get(key, []),
                         category="Custom services" if key in custom else CATEGORY_BY_ID.get(key, "Apps & cloud"),
                         custom=key in custom, favourite=key in favourites,
                         inDirectory=SOURCE_COUNTRIES.get(key, country) == country,
                         details=[dict(title=e["title"] + (" · " + ", ".join(e["scope"]) if e["scope"] else "")
                                            + (" · No longer listed by provider" if e["state"] == "unlisted" else ""),
                                       confirmed=e.get("confirmed", checked), active=e["state"] == "active",
                                       current=e in fresh_active)
                                  for e in details[:4]]))
    for key, (region, name, label, url, *alert_help) in LINKS.items():
        rows.append(dict(id=key, name=name, url=url, kind="link", status=label,
                         sourceLabel=LINK_LABELS.get(key, ("Provider support" if label.endswith("support")
                                                          else "Provider outage checker")),
                         category=CATEGORY_BY_ID.get(key, "Apps & cloud" if region == "global" else "Internet & mobile"),
                         aliases=SEARCH_ALIASES.get(key, ()),
                         favourite=key in favourites, details=[], inDirectory=region in ("global", country),
                         alertHelp=alert_help[0] if alert_help else ""))
    for key, entry in custom.items():
        if not entry.get("feed"):
            rows.append(dict(id=key, name=entry["name"], url=entry["url"], kind="link", custom=True,
                             sourceLabel="Provider outage checker", category="Custom services",
                             status="Outage checker", favourite=key in favourites, details=[], inDirectory=True))
    rows.sort(key=lambda row: (not row["favourite"], row["name"].casefold()))
    present_categories = {row["category"] for row in rows if row["inDirectory"]}
    installed_feeds = {entry.get("feed") for entry in custom.values()}
    suggested_feeds = [dict(name=name, url=url) for name, url in SUGGESTED_FEEDS.items()
                       if statuspage_endpoint(url) not in installed_feeds]
    return dict(rows=rows, revision=state.get("revision", 0),
                recordHealth=state.get("recordHealth", False), connectionAlerts=state.get("connectionAlerts", False),
                health={str(days): monitoring.report(state, days, now) for days in (7, 30)},
                targets=[dict(target, id=key) for key, target in state.get("targets", {}).items()],
                groups=state.get("groups", {}), quietStart=state.get("quietStart", 1320),
                quietEnd=state.get("quietEnd", 480), digest=state.get("digest", True),
                suggestedFeeds=suggested_feeds,
                regionalOutageLinks=regional_outage_links(country),
                upcomingMaintenance=sorted(upcoming, key=lambda window: window["start"])[:20],
                categories=[name for name in CATEGORIES if name in present_categories],
                recoveries=sorted(recoveries, key=lambda event: event["at"], reverse=True)[:12],
                background=state.get("background", False), country=country, countries=COUNTRIES,
                providerCountries=sorted(({row[0] for row in LINKS.values()} | set(SOURCE_COUNTRIES.values())) - {"global"}),
                showAll=state.get("showAll", False),
                probe=state.get("probe", False), connection=state.get("connection", "unchecked"),
                connectionChecked=state.get("connectionChecked", state.get("attempt", 0)),
                connectionReason=state.get("connectionReason", ""),
                quiet=state.get("quiet", False), snooze=state.get("snooze", 0) > now,
                snoozeUntil=state.get("snooze", 0),
                attempt=state.get("attempt", 0), allFeedsFailed=state.get("allFeedsFailed", False),
                failedBatchSize=state.get("failedBatchSize", 0),
                failedBatchAt=state.get("failedBatchAt", state.get("attempt", 0)))

def save(state):
    state["revision"] = state.get("revision", 0) + 1
    file = tempfile.NamedTemporaryFile(mode="w", dir=STATE, delete=False)
    try:
        with file:
            json.dump(state, file)
        os.replace(file.name, STATE / "state.json")
    finally:
        Path(file.name).unlink(missing_ok=True)

def notification_bus_call(destination, path, interface, method, *args):
    result = subprocess.run(
        ["busctl", "--user", "--json=short", "--", "call", destination, path, interface, method, *args],
        timeout=2, capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)["data"][0]

def notification_session():
    bus = "org.freedesktop.DBus"
    notifications = "org.freedesktop.Notifications"
    try:
        bus_id = notification_bus_call(bus, "/org/freedesktop/DBus", bus, "GetId")
        owner = notification_bus_call(bus, "/org/freedesktop/DBus", bus, "GetNameOwner", "s", notifications)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError):
        return None
    return [bus_id, owner]

def send_notification(title, body, actions=(), *, session=None, replace=0, low=False):
    icon = Path(__file__).resolve().with_name("notification-icon.png")
    encoded_actions = json.dumps(actions)
    if session:
        # Address the original daemon directly, since a new daemon may reuse the same numeric ID.
        hints = ["image-path", "s", str(icon), "urgency", "y", "0" if low else "1"]
        if actions:
            hints.extend(("omarchy-actions", "s", encoded_actions))
        return notification_bus_call(
            session[1], "/org/freedesktop/Notifications", "org.freedesktop.Notifications", "Notify",
            "susssasa{sv}i", "Omarchy Canary", str(replace), "", title, body, "0",
            str(len(hints) // 3), *hints, "-1",
        )

    command = ["notify-send", "-p", "-u", "low" if low else "normal",
               "-a", "Omarchy Canary", "-h", f"string:image-path:{icon}"]
    if actions:
        command.extend(("-h", "string:omarchy-actions:" + encoded_actions))
    result = subprocess.run(command + ["--", title, body], timeout=4, capture_output=True, text=True, check=False)
    value = result.stdout.strip()
    return int(value) if result.returncode == 0 and value.isdecimal() else None

def grouped_incidents(state, references, replace, updates):
    """Find other incidents sharing this toast, including any awaiting confirmation."""
    changed = {update[0] for update in updates}
    siblings = {key for key, value in references.items() if value == replace and key not in changed}
    remaining = {}
    if not siblings:
        return remaining
    now = time.time()
    catalog = source_catalog(state)
    for key in state.get("alerts", []):
        if key not in catalog:
            continue
        source = state.get("sources", {}).get(key, {})
        checked = source.get("checked", 0)
        fresh = not source.get("failures") and 0 < checked <= now <= checked + 900
        for event in source.get("events", []):
            if event["state"] != "active":
                continue
            ref = json.dumps([catalog[key][3], event["id"]])
            if ref in siblings:
                remaining[ref] = fresh and event.get("confirmed", checked) == checked
    return remaining

def notify_incidents(alerts, references, session, state=None):
    labels = {"active": "incident reported", "notice": "new notice", "escalated": "impact increased", "resolved": "resolved"}
    replacements = {}
    new_updates = []
    for name, url, changes in alerts:
        for change, event in changes:
            key = json.dumps([url, event["id"]])
            update = (key, name, url, change, event)
            replace = references.get(key, 0) if change in ("escalated", "resolved") else 0
            if replace:
                replacements.setdefault(replace, []).append(update)
            else:
                new_updates.append(update)

    groups = list(replacements.items())
    if len(new_updates) >= 3:
        groups.append((0, new_updates))
    else:
        groups.extend((0, [update]) for update in new_updates)

    for replace, updates in groups:
        others = grouped_incidents(state, references, replace, updates) if replace and state else {}
        _, name, _, change, event = updates[0]
        if len(updates) == 1:
            label = labels[change]
            title = clean(name, 38 - len(label)) + ": " + label
            lines = [clean(event["title"], 66)]
            if event["scope"]:
                lines.append("Affected: " + clean(", ".join(event["scope"][:2]), 52))
        else:
            title = f"{len(updates)} service updates"
            lines = [clean(name, 44) + ": " + labels[change]]
            if len(updates) == 2:
                lines.append(clean(updates[1][1], 44) + ": " + labels[updates[1][3]])
            else:
                lines.append(f"+{len(updates) - 1} more updates")

        actions = []
        seen_urls = set()
        for _, service_name, url, _, _ in updates:
            try:
                url = service_url(url)
            except ValueError:
                continue
            if url in seen_urls:
                continue
            seen_urls.add(url)
            label = "Open status page" if len(updates) == 1 else "Open " + clean(service_name, 50)
            actions.append({"label": label, "argv": ["xdg-open", url]})
        if len(actions) > 3:
            actions = actions[:2] + [{"label": "Open Canary",
                                     "argv": ["omarchy-shell", "shaggyrs6.service-outages", "show"]}]

        if others:
            active = sum(others.values())
            pending = len(others) - active
            summary = []
            if active:
                summary.append(f"{active} other incident" + ("s" if active != 1 else "") + " still active")
            if pending:
                summary.append(f"{pending} awaiting confirmation")
            if len(updates) > 1:
                lines = [f"{sum(item[3] == 'resolved' for item in updates)} resolved · "
                         f"{sum(item[3] == 'escalated' for item in updates)} escalated"]
            lines = [lines[0], " · ".join(summary)]
            actions = actions[:2] + [{"label": "Open Canary",
                                     "argv": ["omarchy-shell", "shaggyrs6.service-outages", "show"]}]

        if state and state.get("groups"):
            urls = {update[2] for update in updates}
            impacted = {key for key, source in source_catalog(state).items() if source[3] in urls}
            names = [name for name, ids in state["groups"].items() if impacted.intersection(ids)]
            if names:
                lines[0] = clean(", ".join(names) + " · " + lines[0], 80)
        notification_id = send_notification(
            title, "\n".join(lines), actions, session=session, replace=replace,
            low=all(update[3] == "resolved" for update in updates),
        )
        if notification_id:
            # The daemon can issue a new ID if the original notification expired.
            for ref in others:
                references[ref] = notification_id
            for key, _, _, change, _ in updates:
                references.pop(key, None)
                if session and change in ("active", "escalated"):
                    references[key] = notification_id

def quiet_hours_end(now, state=None):
    state = state or {}
    start, end = state.get("quietStart", 1320), state.get("quietEnd", 480)
    local = dt.datetime.fromtimestamp(now)
    minute = local.hour * 60 + local.minute
    if (minute - start) % 1440 >= (end - start) % 1440:
        return 0
    finish = local.replace(hour=end // 60, minute=end % 60, second=0, microsecond=0)
    if minute >= end:
        finish += dt.timedelta(days=1)
    return finish.timestamp()

def record_quiet_changes(state, until, key, changes):
    started = sum(change == "active" for change, _ in changes)
    resolved = sum(change == "resolved" for change, _ in changes)
    if not (started or resolved):
        return
    digest = state.get("quietDigest")
    if not digest or digest["until"] != until:
        digest = state["quietDigest"] = {"until": until, "services": {}}
    counts = digest["services"].setdefault(key, {"started": 0, "resolved": 0})
    counts["started"] += started
    counts["resolved"] += resolved

def take_quiet_digest(now):
    with locked_state() as state:
        digest = state.get("quietDigest")
        if not digest or now < digest["until"]:
            return None
        daytime = (state.get("quietStart", 1320) - state.get("quietEnd", 480)) % 1440
        end = dt.datetime.fromtimestamp(digest["until"])
        expires = (end + dt.timedelta(minutes=daytime)).timestamp()
        current = state.get("quiet") and state.get("digest", True) and now < expires and not quiet_hours_end(now, state)
        if current and state.get("snooze", 0) > now:
            return None
        # Claim the digest before delivery so a restart cannot send it twice.
        state.pop("quietDigest")
        save(state)
        if not current:
            return None
        subscribed = set(state.get("alerts", []))
        counts = [tally for key, tally in digest["services"].items() if key in subscribed]
        return digest, sum(tally["started"] for tally in counts), sum(tally["resolved"] for tally in counts)

def send_quiet_digest(now):
    pending = take_quiet_digest(now)
    if not pending:
        return
    digest, started, resolved = pending
    if not (started or resolved):
        return
    actions = [{"label": "Open Canary",
                "argv": ["omarchy-shell", "shaggyrs6.service-outages", "show"]}]
    try:
        delivered = send_notification(
            "While you were away", f"{started} started · {resolved} resolved during quiet hours",
            actions, low=True,
        )
    except (OSError, subprocess.SubprocessError):
        diagnostic("quiet hours digest", "notification delivery failed")
        delivered = False
    if not delivered:
        with locked_state() as state:
            if state.get("quiet") and state.get("digest", True) and not state.get("quietDigest"):
                state["quietDigest"] = digest
                save(state)

def read_state():
    try:
        return json.loads((STATE / "state.json").read_text())
    except FileNotFoundError:
        return {}

@contextlib.contextmanager
def locked_state():
    with (STATE / "lock").open("a") as lock:
        deadline = time.monotonic() + 2
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("another command is still running") from None
                time.sleep(0.05)
        yield read_state()

def commit_refresh(apply):
    with locked_state() as state:
        alerts = apply(state)
        save(state)
        return alerts

def run_refresh(command, network="unknown", only=None):
    with (STATE / "refresh.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if only:
                raise ValueError("A check is already running. Try again shortly.")
            return read_state()
        state = read_state()
        background = command in ("poll", "reconnect")
        if background and not state.get("background"):
            return state
        alerts = []
        if not (background and network == "offline"):
            alerts = refresh(state, command == "refresh", commit_refresh,
                             selected_only=background and not state.get("showAll"),
                             reopen=command == "open", polling=command == "poll",
                             reconnect=command == "reconnect", network_limited=network == "limited", only=only)
            state = read_state()
        now = time.time()
        if not only and state.get("quietDigest") and now >= state["quietDigest"]["until"]:
            send_quiet_digest(now)
        muted = state.get("snooze", 0) > now or (state.get("quiet") and quiet_hours_end(now, state))
        if alerts and not muted:
            session = notification_session()
            previous_refs = state.get("notificationRefs", {})
            refs = dict(previous_refs) if session and state.get("notificationSession") == session else {}
            try:
                notify_incidents(alerts, refs, session, state)
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError):
                pass
            if session and (refs != previous_refs or session != state.get("notificationSession")):
                with locked_state() as current:
                    current["notificationSession"] = session
                    current["notificationRefs"] = dict(list(refs.items())[-256:])
                    save(current)
    return read_state()

def discover(url):
    host = urlsplit(service_url(url)).hostname.removeprefix("www.")
    if "." not in host or ":" in host or host.replace(".", "").isdigit():
        raise ValueError("Enter the service’s public website.")
    for name, _, _, page in SOURCES.values():
        if host in (urlsplit(page).hostname.removeprefix("status."), urlsplit(page).hostname.removeprefix("www.")):
            return {"candidate": page, "candidateName": name}
    aliases = {"chatgpt.com": "openai", "github.com": "github", "discord.com": "discord",
               "cloudflare.com": "cloudflare", "reddit.com": "reddit", "slack.com": "slack",
               "zoom.us": "zoom", "epicgames.com": "epic", "twitch.tv": "twitch"}
    if host in aliases:
        name, _, _, page = SOURCES[aliases[host]]
        return {"candidate": page, "candidateName": name}
    known = {"docker.com": "Docker", "notion.so": "Notion", "notion.com": "Notion",
             "shopify.com": "Shopify", "dropbox.com": "Dropbox"}
    page = SUGGESTED_FEEDS.get(known.get(host), "https://status." + host + "/")
    if host.startswith("status."):
        page = "https://" + host + "/"
    result = next((value for _, value in completed_checks(
        {"discovery": (read_custom_feed, statuspage_endpoint(page))}, 7)), None)
    if result is None:
        raise ValueError("No compatible feed found. You can still save the original link.")
    return {"candidate": page, "candidateName": known.get(host, host)}


def history_for(state, key):
    now = time.time()
    data = state.get("sources", {}).get(key, {})
    rows = []
    for event in data.get("events", []):
        start = event.get("startedAt")
        seen = event.get("observedAt")
        resolved = event.get("resolvedAt") or event.get("recoverySeenAt")
        last = resolved or event.get("unlistedAt") or seen or start
        if not last or last < now - 30 * 86400 or event["state"] == "notice":
            continue
        status = event["state"]
        if status == "active" and (data.get("failures") or now - data.get("checked", 0) > 900
                                   or event.get("confirmed") != data.get("checked")):
            status = "awaiting confirmation"
        rows.append(dict(title=event["title"], status=status, start=start, seen=seen, end=resolved,
                         providerEnd=bool(event.get("resolvedAt")), scope=event.get("scope", []),
                         connection=event.get("observedConnection"), last=last))
    return sorted(rows, key=lambda row: row["last"], reverse=True)[:100]


def check_website(address):
    url = monitoring.target_address("website", address, service_url)
    endpoint = urlsplit(url)
    try:
        with public_connection(endpoint) as conn:
            conn.request("GET", endpoint.path, headers={"User-Agent": "Omarchy-Canary"})
            with conn.getresponse() as response:
                if 200 <= response.status < 300:
                    return "Responding"
                if 300 <= response.status < 400:
                    return "Redirect received"
                return f"HTTP {response.status}"
    except ValueError:
        return "Unverified"
    except (OSError, http.client.HTTPException):
        return "HTTPS check failed"


def check_target(target):
    if target["kind"] == "device":
        return monitoring.ping(target["address"])
    return check_website(target["address"])


def monitor_update(args):
    command, network, session = args[:3]
    snapshot = read_state()
    now = time.time()
    targets = snapshot.get("targets", {})
    single = args[3] if command == "check-target" else None
    if single and single not in targets:
        raise ValueError("This monitor was removed.")
    automatic = command == "monitor-poll"
    if automatic and not snapshot.get("background"):
        return view(snapshot)
    tasks = {}
    results = {}
    online = monitoring.diagnosis(snapshot, network, now) == "full"
    if command != "observe":
        for key, target in targets.items():
            if single and key != single:
                continue
            if now - target.get("checked", 0) < (270 if automatic else 5):
                continue
            if target["kind"] == "website" and not online:
                results[key] = "Connection unavailable"
            elif target["kind"] == "device" and network in ("none", "portal"):
                results[key] = "Connection unavailable"
            else:
                tasks[key] = (check_target, target)
    if tasks:
        done = dict(completed_checks(tasks, 8))
        for key in tasks:
            results[key] = done.get(key) or "Unverified"
    notifications = []
    with locked_state() as state:
        if automatic and not state.get("background"):
            return view(state)
        if command == "observe" and state.get("recordHealth"):
            state["monitorSession"] = session
            event = monitoring.observe(state, network, time.time(), time.monotonic())
            if event and state.get("connectionAlerts"):
                notifications.append(event)
        for key, result in results.items():
            target = state.get("targets", {}).get(key)
            if target is None or target["address"] != targets[key]["address"]:
                continue
            if target.get("checked") != targets[key].get("checked"):
                continue
            event = monitoring.update_target(target, result, now)
            if event and targets[key].get("alert"):
                notifications.append(event)
        if results or (command == "observe" and state.get("recordHealth")):
            save(state)
    if state.get("snooze", 0) <= now and not (state.get("quiet") and quiet_hours_end(now, state)):
        if len(notifications) > 1:
            names = ", ".join(name for name, _ in notifications)
            notifications = [(f"{len(notifications)} personal monitors changed", names)]
        for title, body in notifications:
            try:
                send_notification(clean(title, 70), clean(body, 100))
            except (OSError, subprocess.SubprocessError):
                diagnostic("monitor", "notification delivery failed")
    return view(state)


def monitor_action(args):
    command = args[0]
    if command == "observe":
        return monitor_update(args)
    if command in ("monitor-poll", "check-target", "check-targets"):
        with (STATE / "targets.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if command == "monitor-poll":
                    return view(read_state())
                raise ValueError("A personal check is already running. Try again shortly.") from None
            return monitor_update(args)
    if command == "health-export":
        summary = monitoring.report(read_state(), int(args[1]), time.time())
        return {"reportPath": monitoring.export_report(summary, args[2])}
    if command == "refresh-one":
        key = args[1]
        if key not in source_catalog(read_state()):
            raise ValueError("This service has no status feed.")
        return view(run_refresh(command, only=key))
    if command == "copy-incident":
        row = next((item for item in view(read_state())["rows"] if item["id"] == args[1]), None)
        if not row or not row["details"]:
            raise ValueError("No incident details available.")
        lines = [row["name"], row["status"]]
        for detail in row["details"]:
            lines.append(detail["title"])
            if detail["confirmed"]:
                lines.append("Last reported " + dt.datetime.fromtimestamp(detail["confirmed"]).astimezone().isoformat(timespec="minutes"))
        lines.append(row["url"])
        subprocess.run(["wl-copy", "--type", "text/plain"], input="\n".join(lines), text=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3, check=True)
        return {"copied": True}
    with locked_state() as state:
        if command == "snooze-service":
            key, minutes = args[1], int(args[2])
            if key not in state.get("alerts", []) or minutes not in (0, 15, 60, 240):
                raise ValueError("Choose a subscribed feed and a valid pause.")
            pauses = state.setdefault("servicePauses", {})
            if minutes:
                pauses[key] = time.time() + 60 * minutes
            else:
                pauses.pop(key, None)
        elif command == "add-target":
            kind, name = args[1], clean(args[2], 60)
            address = monitoring.target_address(kind, args[3], service_url)
            targets = state.setdefault("targets", {})
            if not name or len(targets) >= 20:
                raise ValueError("Enter a name. Up to 20 personal monitors are supported.")
            if any(item["address"] == address for item in targets.values()):
                raise ValueError("That address is already monitored.")
            added = uuid4().hex
            targets[added] = dict(kind=kind, name=name, address=address, alert=False)
        elif command in ("remove-target", "target-alert"):
            targets = state.get("targets", {})
            if args[1] not in targets:
                raise ValueError("This monitor was removed.")
            if command == "remove-target":
                targets.pop(args[1])
            else:
                targets[args[1]]["alert"] = args[2] == "true"
        save(state)
    result = view(state)
    if command == "add-target":
        result["addedTarget"] = added
    return result


def preference_command(args):
    command = args[0]
    if command == "discover":
        return discover(args[1])
    if command == "history":
        return {"history": history_for(read_state(), args[1]), "serviceId": args[1]}
    if command == "qr":
        url = service_url(args[1])
        image = subprocess.run(["qrencode", "-t", "PNG", "-s", "6", "-o", "-", "--", url],
                               check=True, capture_output=True, timeout=4).stdout
        return {"qr": "data:image/png;base64," + base64.b64encode(image).decode(), "url": url}
    if command == "export":
        state = read_state()
        settings = portable.preferences(state, favourite_ids(state))
        return {"exported": portable.export(settings, args[1])}
    if command in ("preview-import", "import"):
        settings, checksum = portable.load(args[1], COUNTRIES, LINKS, SOURCES, service_url,
                                           statuspage_endpoint, valid_component_id)
        if command == "preview-import":
            return {"preview": {"checksum": checksum, "country": COUNTRIES[settings["country"]],
                                "alerts": len(settings["alerts"]), "favourites": len(settings["favourites"]),
                                "custom": [entry["url"] for entry in settings["custom"].values()],
                                "background": settings["background"], "probe": settings["probe"]}}
        if args[2] != checksum:
            raise ValueError("The file changed. Preview it again.")
    with locked_state() as state:
        if command == "import":
            existing = state.get("custom", {})
            for key, entry in settings["custom"].items():
                if key in existing and existing[key] != entry:
                    raise ValueError("A custom service has changed. Review the conflicting settings.")
            settings["custom"] = {**existing, **settings["custom"]}
            if len(settings["custom"]) > 500:
                raise ValueError("Import would exceed 500 custom services.")
            for key in set(settings["alerts"]) - set(state.get("alerts", [])):
                if key in state.get("sources", {}):
                    state["sources"][key]["baselinePending"] = True
            state.update(settings)
            for key in ("notificationRefs", "quietDigest", "connectionChecked", "connectionReason", "connection"):
                state.pop(key, None)
        elif command == "schedule":
            def minutes(value):
                if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
                    raise ValueError("Use 24-hour times such as 22:00 and 08:00.")
                return int(value[:2]) * 60 + int(value[3:])
            start, end = map(minutes, args[1:3])
            if start == end:
                raise ValueError("Choose different start and end times.")
            if (start, end) != (state.get("quietStart", 1320), state.get("quietEnd", 480)):
                state.update(quietStart=start, quietEnd=end)
                state.pop("quietDigest", None)
        elif command == "group":
            old, name = args[1], clean(args[2], 40)
            groups = state.setdefault("groups", {})
            if old and old not in groups:
                raise ValueError("This group has changed. Open it again.")
            if not name and args[3:]:
                raise ValueError("Name your group.")
            if name != old and name in groups:
                raise ValueError("That group name is already in use.")
            groups.pop(old, None)
            if name:
                groups[name] = args[3:]
            elif not old:
                raise ValueError("Name your group.")
            portable.validate_groups(groups, set(SOURCES) | set(LINKS) | set(state.get("custom", {})))
        save(state)
    return view(state)


def run_command(args):
    command = args[0]
    monitor_commands = ("observe", "monitor-poll", "check-target", "check-targets", "add-target",
                        "target-alert", "remove-target", "health-export", "refresh-one", "snooze-service", "copy-incident")
    if command in monitor_commands or command in ("preview-import", "import", "export", "group", "schedule", "history", "qr", "discover"):
        STATE.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            result = monitor_action(args) if command in monitor_commands else preference_command(args)
        except (KeyError, TypeError, ValueError, IndexError, AttributeError, RecursionError, OSError, subprocess.SubprocessError) as error:
            message = "Could not complete this action. Check the file or selection."
            if type(error) is ValueError:
                message = str(error)
            elif command == "qr":
                message = "QR code unavailable. Check that qrencode is installed."
            result = {"inputError": message}
        print(json.dumps(result))
        return
    if command == "components":
        key = args[1]
        source = source_catalog(read_state()).get(key)
        components = None
        if source and source[1] in STATUSPAGE_KINDS:
            components = next((result for _, result in completed_checks(
                {"component list": (read_components, source)}, 7)), None)
        print(json.dumps({"componentService": key, "components": components}))
        return
    if command == "alert-components":
        components = args[2:]
        if len(components) > MAX_STATUSPAGE_COMPONENTS or not all(map(valid_component_id, components)):
            print(json.dumps({"inputError": "Could not save these components. Try again."}))
            return
    if command == "check-update":
        print(json.dumps(check_update()))
        return
    if command == "test-alert":
        try:
            sent = bool(send_notification(
                "Test alert · GitHub",
                "Example incident · API requests failing",
                [{"label": "Open status page", "argv": ["xdg-open", SOURCES["github"][3]]}],
                low=True,
            ))
        except (OSError, subprocess.TimeoutExpired):
            sent = False
        print(json.dumps({"testAlertSent": sent}))
        return
    if command == "add-custom":
        try:
            name = clean(args[1], 80)
            if not name:
                raise ValueError("Enter a service name.")
            url = service_url(args[2])
        except ValueError as error:
            print(json.dumps({"inputError": str(error)}))
            return
        endpoint = statuspage_endpoint(url)
        builtin = next((key for key, (_, _, feed, page) in SOURCES.items()
                        if url in (service_url(feed), service_url(page))
                        or (endpoint and endpoint == statuspage_endpoint(page))), None)
        result = None
        if endpoint and builtin is None:
            result = next((result for _, result in completed_checks(
                {"custom feed": (read_custom_feed, endpoint)}, 7)), None)

    STATE.mkdir(parents=True, mode=0o700, exist_ok=True)
    if command in ("refresh", "open", "visit", "poll", "reconnect"):
        network = args[1] if command == "poll" and len(args) > 1 else "unknown"
        print(json.dumps(view(run_refresh(command, network))))
        return
    if command == "status":
        print(json.dumps(view(read_state())))
        return

    added = None
    with locked_state() as state:
        if command in ("background", "probe", "quiet", "showAll", "digest", "recordHealth", "connectionAlerts"):
            state[command] = args[1] == "true"
            if command in ("recordHealth", "background") and not state[command] and state.get("connectionLog"):
                state.pop("monitorSession", None)
                state["connectionLog"][-1]["session"] = "ended"
            if command == "recordHealth" and not state[command]:
                state["connectionAlerts"] = False
            if command in ("quiet", "digest") and not state[command]:
                state.pop("quietDigest", None)
            if command == "probe" and not state[command]:
                state["connection"] = "unchecked"
                state.pop("connectionChecked", None)
                state.pop("connectionReason", None)
        elif command == "add-custom":
            added = add_custom(state, builtin, name, url, endpoint, result)
        elif command == "remove-custom":
            key = args[1]
            if key in state.get("custom", {}):
                state["favourites"] = sorted(favourite_ids(state) - {key})
                state["alerts"] = [choice for choice in state.get("alerts", []) if choice != key]
                state.get("sources", {}).pop(key, None)
                state.get("maintenance", {}).pop(key, None)
                state.get("alertComponents", {}).pop(key, None)
                state.get("quietDigest", {}).get("services", {}).pop(key, None)
                for name, members in list(state.get("groups", {}).items()):
                    if key in members:
                        members.remove(key)
                        if not members:
                            del state["groups"][name]
                state.get("servicePauses", {}).pop(key, None)
                del state["custom"][key]
        elif command == "alert-components":
            key = args[1]
            source = source_catalog(state).get(key)
            if not source or source[1] not in STATUSPAGE_KINDS:
                print(json.dumps({"inputError": "This service does not support component alerts."}))
                return
            if components:
                state.setdefault("alertComponents", {})[key] = sorted(set(components))
            elif "alertComponents" in state:
                state["alertComponents"].pop(key, None)
                if not state["alertComponents"]:
                    del state["alertComponents"]
        elif command == "alert" and args[1] in source_catalog(state):
            choices = set(state.get("alerts", []))
            if args[1] in choices:
                choices.remove(args[1])
                state.get("servicePauses", {}).pop(args[1], None)
                state.get("quietDigest", {}).get("services", {}).pop(args[1], None)
            else:
                choices.add(args[1])
                entry = state.get("sources", {}).get(args[1])
                if entry and time.time() - entry.get("checked", 0) > 900:
                    entry["baselinePending"] = True
            state["alerts"] = sorted(choices)
        elif command == "country" and args[1] in COUNTRIES:
            state["country"] = args[1]
        elif command == "favourite" and (args[1] in SOURCES or args[1] in LINKS or args[1] in state.get("custom", {})):
            choices = favourite_ids(state)
            choices.symmetric_difference_update([args[1]])
            state["favourites"] = sorted(choices)
        elif command == "snooze":
            state["snooze"] = time.time() + 3600 if args[1] == "true" else 0
        else:
            raise ValueError("Unknown command")
        save(state)

    if command == "background" and state["background"]:
        state = run_refresh("poll", args[2] if len(args) > 2 else "unknown")
    elif command == "probe" and state["probe"]:
        checked = time.time()
        results = connection()
        attempt = state.get("attempt")
        with locked_state() as state:
            if state.get("probe") and state.get("attempt") == attempt:
                record_connection(state, any(result is True for result in results), results, checked)
                save(state)
    result = view(state)
    if added:
        result["added"] = added
    print(json.dumps(result))

def main(args):
    try:
        return run_command(args)
    except TimeoutError:
        diagnostic("state", "another command is still running")
        return 1

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
