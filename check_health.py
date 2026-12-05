"""Run the repository's public link and feed checks without opening Canary state."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit

import outages


ROOT = Path(__file__).resolve().parent


def catalogue_links():
    return sorted({url for entry in outages.LINKS.values() for url in entry[3:]}
                  | {entry[3] for entry in outages.SOURCES.values()}
                  | set(outages.SUGGESTED_FEEDS.values()))


def link_findings(report):
    broken = set()
    review = set()
    for kind in ("error_map", "timeout_map"):
        for entries in report[kind].values():
            for entry in entries:
                url = entry["url"]
                status = entry["status"]
                code = status.get("code")
                finding = (url, f"HTTP {code}" if code else status["text"].splitlines()[0][:160])
                findings = broken if code in (404, 410) or url.startswith("file:") else review
                findings.add(finding)
    return sorted(broken), sorted(review)


def print_findings(heading, findings):
    if findings:
        print(f"### {heading}\n")
        for url, status in findings:
            address = url.replace("`", "%60").replace("\n", "").replace("\r", "")[:400]
            label = status.replace("`", "'")
            print(f"- `{label}` · `{address}`")
        print()


def check_links(lychee):
    with tempfile.TemporaryDirectory(prefix="canary-links-") as directory:
        catalogue = Path(directory) / "catalogue.txt"
        catalogue.write_text("\n".join(catalogue_links()) + "\n", encoding="utf-8")
        result = subprocess.run(
            [lychee, "--format", "json", "--verbose", "--no-progress", "--exclude-all-private",
             "--timeout", "10", "--max-retries", "1", "--max-concurrency", "16",
             "README.md", str(catalogue)],
            cwd=ROOT, text=True, capture_output=True, timeout=240,
        )
    if result.returncode not in (0, 2):
        raise ValueError(f"Lychee exited with code {result.returncode}")
    report = json.loads(result.stdout)
    broken, review = link_findings(report)
    print("## Documentation and catalogue links\n")
    print(f"{report['unique']} unique links checked · {len(broken)} broken · "
          f"{len(review)} need review · {report['redirects']} redirected\n")
    print_findings("Broken links", broken)
    print_findings("Check manually", review)
    redirects = set()
    for entries in report["redirect_map"].values():
        for entry in entries:
            final = urlsplit(entry["redirects"][-1]["url"])
            destination = urlunsplit((final.scheme, final.hostname or "", final.path, "", ""))
            redirects.add((entry["origin"], "Redirects to " + destination[:160]))
    print_findings("Redirected links", sorted(redirects))
    return int(bool(broken))


def check_feed(task):
    reader, argument = task
    try:
        result = reader(argument)
    except HTTPError as error:
        with error:
            return f"HTTP {error.code}"
    if result.events is None:
        return "Unexpected unchanged response without a cache"
    return len(result.events)


def check_feeds():
    builtins = {name: (url, outages.read_source, key) for key, (name, _, url, _) in outages.SOURCES.items()}
    suggestions = {}
    for name, page in outages.SUGGESTED_FEEDS.items():
        url = outages.statuspage_endpoint(page)
        if not url:
            raise ValueError(f"Invalid suggested feed: {name}")
        suggestions[name] = (url, outages.read_custom_feed, url)
    feeds = {**builtins, **suggestions}
    tasks = {name: (check_feed, (reader, argument)) for name, (_, reader, argument) in feeds.items()}
    results = dict(outages.completed_checks(tasks, outages.CHECK_DEADLINE))

    print("## Official feed health\n")
    passed = sum(isinstance(result, int) for result in results.values())
    print(f"{passed}/{len(feeds)} feeds downloaded and parsed ({len(builtins)} built-in, "
          f"{len(suggestions)} suggested).\n")
    findings = []
    for name, (url, _, _) in sorted(feeds.items()):
        result = results.get(name)
        if isinstance(result, int):
            print(f"- {name} · {result} records parsed")
        else:
            reason = result or ("Fetch or parser error" if name in results else "Check deadline exceeded")
            findings.append((url, f"{name}: {reason}"))
    print()
    print_findings("Feed failures", findings)
    return int(bool(findings))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("links", "feeds"))
    parser.add_argument("--lychee", default="lychee", help="Path to the Lychee executable")
    args = parser.parse_args()
    try:
        return check_links(args.lychee) if args.check == "links" else check_feeds()
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        parser.exit(2, f"Health check could not run: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
