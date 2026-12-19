"""Local connection observations and explicitly selected personal checks."""
import csv
import datetime as dt
import ipaddress
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import urlsplit

DAY = 86400
MAX_GAP = 420
LABELS = {"none": "Network disconnected", "portal": "Sign-in required",
          "limited": "Limited internet access", "dns": "DNS lookup failed",
          "route": "Route unavailable", "tls": "Secure connection failed",
          "unknown": "Unverified", "full": "Internet reachable"}
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def diagnosis(state, network, now):
    if network in ("none", "portal", "limited"):
        return network
    checked = state.get("connectionChecked", 0)
    reason = state.get("connectionReason")
    if (state.get("probe") and state.get("allFeedsFailed") and state.get("connection") == "unverified"
            and checked == state.get("failedBatchAt") and 0 <= now - checked <= 330):
        return reason if reason in ("dns", "route", "tls") else "unknown"
    return "full" if network == "full" else "unknown"


def observe(state, network, now, uptime):
    """Close observations at the last sample across suspend, restarts and clock jumps."""
    if not state.get("recordHealth"):
        return None
    history = state.setdefault("connectionLog", [])
    last = history[-1] if history else None
    status = diagnosis(state, network, now)
    if last:
        elapsed = now - last["end"]
        continuous = (0 <= elapsed <= MAX_GAP and abs(elapsed - (uptime - last["uptime"])) < 3
                      and last.get("session") == state.get("monitorSession"))
        if continuous:
            last.update(end=now, uptime=uptime)
            if last["status"] == status:
                last["start"] = max(last["start"], now - 30 * DAY)
                state["connectionLog"] = [r for r in history if r["end"] >= now - 30 * DAY]
                return None
        else:
            last = None
    history.append(dict(status=status, start=now, end=now, uptime=uptime, session=state.get("monitorSession")))
    state["connectionLog"] = [r for r in history if r["end"] >= now - 30 * DAY][-4000:]
    if not last or "unknown" in (last["status"], status):
        return None
    if status == "full":
        return "Internet access restored", "NetworkManager reports full connectivity."
    if last["status"] == "full":
        return "Connection problem", LABELS[status]
    return None


def report(state, days, now):
    if days not in (7, 30):
        raise ValueError("Choose 7 or 30 days.")
    start = now - days * DAY
    rows = []
    observed = interrupted = longest = count = run = 0
    previous = None
    for span in state.get("connectionLog", []):
        left, right = max(start, span["start"]), min(now, span["end"])
        if right < left:
            continue
        length = right - left
        status = span["status"]
        if status != "unknown":
            observed += length
        if status in ("full", "unknown"):
            run = 0
            previous = None
            continue
        if previous != left:
            count += 1
            run = 0
        previous = right
        run += length
        interrupted += length
        longest = max(longest, run)
        rows.append(dict(start=left, end=right, duration=length, reason=LABELS[status]))
    return dict(days=days, count=count, observed=observed, interrupted=interrupted,
                longest=longest, rows=rows[::-1])


def export_report(summary, folder):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=Path(folder).expanduser(),
                                     prefix="Canary-internet-", suffix=".csv", delete=False) as file:
        writer = csv.writer(file)
        writer.writerow(["Days", "Observed seconds", "Interruptions", "Affected seconds", "Longest seconds"])
        writer.writerow([summary["days"], round(summary["observed"]), summary["count"],
                         round(summary["interrupted"]), round(summary["longest"])])
        writer.writerow(["First observed", "Observed until", "Seconds", "Observation"])
        for row in summary["rows"]:
            dates = [dt.datetime.fromtimestamp(row[k]).astimezone().isoformat(timespec="seconds")
                     for k in ("start", "end")]
            writer.writerow([*dates, round(row["duration"]), row["reason"]])
        return file.name


def target_address(kind, address, validate_url):
    if kind == "device":
        try:
            ip = ipaddress.IPv4Address(address.strip())
        except ValueError:
            ip = None
        if not ip or not any(ip in net and ip not in (net.network_address, net.broadcast_address) for net in PRIVATE):
            raise ValueError("Enter one private IPv4 address, such as 192.168.1.20.")
        return str(ip)
    if kind != "website":
        raise ValueError("Choose a website or device.")
    url = validate_url(address)
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.port not in (None, 443) or parsed.query or parsed.fragment:
        raise ValueError("Use a public HTTPS address without a query or fragment.")
    try:
        address_ip = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        if "." not in parsed.hostname or parsed.hostname.endswith((".local", ".localhost", ".internal")):
            raise ValueError("Use a public website address.")
    else:
        if not address_ip.is_global or address_ip.is_multicast:
            raise ValueError("Use a public website address.")
    return url


def ping(address):
    target_address("device", address, None)
    result = subprocess.run(["ping", "-n", "-c", "1", "-W", "3", address],
                            capture_output=True, timeout=5, check=False)
    if result.returncode == 0:
        return "Responding"
    return "No ping reply" if result.returncode == 1 else "Unverified"


def update_target(target, result, now):
    if now <= target.get("checked", 0):
        return None
    if now - target.get("checked", now) > MAX_GAP:
        target["misses"] = 0
    target.update(checked=now, result=result)
    if result in ("Unverified", "Connection unavailable", "Redirect received"):
        target["misses"] = 0
        return None
    healthy = result == "Responding"
    target["misses"] = 0 if healthy else target.get("misses", 0) + 1
    if not healthy and target["misses"] < 2:
        return None
    prior = target.get("healthy")
    if prior is None and not healthy:
        return None
    target["healthy"] = healthy
    if prior is None or prior == healthy or not target.get("alert"):
        return None
    return target["name"], "Responding again" if healthy else result + " on two checks"
