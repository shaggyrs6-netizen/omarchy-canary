"""Canary settings v1. No platform paths, credentials, delivery IDs or incident cache."""
import hashlib
import json
from pathlib import Path
import re
import tempfile

FLAGS = {"background": False, "probe": False, "showAll": False, "quiet": False, "digest": True}
DEFAULTS = {**FLAGS, "country": "US", "quietStart": 1320, "quietEnd": 480,
            "custom": {}, "alertComponents": {}, "groups": {}, "alerts": []}
MAX_BYTES = 2 * 1024 * 1024


def preferences(state, favourites):
    result = {key: state.get(key, default) for key, default in DEFAULTS.items()}
    result["favourites"] = sorted(favourites)
    return result


def encode(settings):
    data = json.dumps({"format": "canary-settings", "version": 1, "settings": settings},
                      indent=2, ensure_ascii=False, sort_keys=True).encode()
    if len(data) > MAX_BYTES:
        raise ValueError("Settings exceed the 2 MB export limit.")
    return data


def export(settings, directory):
    directory = Path(directory).expanduser()
    if not directory.is_dir():
        raise ValueError("Choose an existing export folder.")
    data = encode(settings)
    with tempfile.NamedTemporaryFile(dir=directory, prefix="Canary-settings-", suffix=".json", delete=False) as file:
        file.write(data)
    return file.name


def require(condition):
    if not condition:
        raise ValueError("Invalid or unsupported Canary settings. Nothing was imported.")


def ids(values, allowed):
    require(isinstance(values, list) and all(isinstance(key, str) and key in allowed for key in values))
    require(len(values) == len(set(values)))


def validate_groups(groups, allowed):
    require(isinstance(groups, dict) and len(groups) <= 50)
    for name, members in groups.items():
        require(isinstance(name, str) and name == name.strip() and 1 <= len(name) <= 40
                and name.isprintable() and name not in ("__proto__", "constructor", "prototype"))
        ids(members, allowed)
        require(members)


def load(path, countries, links, sources, service_url, endpoint, component_id):
    path = Path(path).expanduser()
    require(path.is_file() and path.suffix.lower() == ".json")
    with path.open("rb") as file:
        data = file.read(MAX_BYTES + 1)
    require(len(data) <= MAX_BYTES)
    doc = json.loads(data)
    require(isinstance(doc, dict) and doc.get("format") == "canary-settings"
            and type(doc.get("version")) is int and doc["version"] == 1)
    settings = doc["settings"]
    require(isinstance(settings, dict) and set(settings) == set(DEFAULTS) | {"favourites"})
    require(settings["country"] in countries)
    require(all(type(settings[key]) is bool for key in FLAGS))
    start, end = settings["quietStart"], settings["quietEnd"]
    require(all(type(t) is int and 0 <= t < 1440 for t in (start, end)) and start != end)
    custom = settings["custom"]
    require(isinstance(custom, dict) and len(custom) <= 500)
    feeds = set(sources)
    for key, row in custom.items():
        require(re.fullmatch(r"custom-[0-9a-f]{32}", key) and isinstance(row, dict)
                and set(row) <= {"url", "name", "feed"})
        require(isinstance(row["name"], str) and 0 < len(row["name"].strip()) <= 80 and row["name"].isprintable())
        require(isinstance(row["url"], str) and service_url(row["url"]) == row["url"])
        if "feed" in row:
            require(row["feed"] and row["feed"] == endpoint(row["url"]))
            feeds.add(key)
    known = set(links) | set(sources) | set(custom)
    ids(settings["favourites"], known)
    ids(settings["alerts"], feeds)
    validate_groups(settings["groups"], known)
    filters = settings["alertComponents"]
    require(isinstance(filters, dict))
    for key, values in filters.items():
        require(key in feeds and isinstance(values, list) and len(values) <= 2000 and all(map(component_id, values)))
    return settings, hashlib.sha256(data).hexdigest()
