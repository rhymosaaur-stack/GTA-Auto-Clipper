"""Authorized-sources list: which creators this setup may record and post.

Every live capture (clip.py) and every post (zernio_publish.py / publish.py)
checks the source against a private JSON file. A source must be listed, carry a
permission record, be inside its permission dates, and allow the destination
platform. Test runs (--test) skip the check and can never be published.

File location: authorized_sources.json next to this file, or the path in the
GTA_AUTHORIZED_SOURCES environment variable. The real file is git-ignored;
see authorized_sources.example.json for the format.
"""
import datetime as dt
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PATH = os.path.join(HERE, "authorized_sources.json")
PERMISSION_TYPES = {"own", "written", "campaign", "license"}
PLATFORMS = {"youtube", "instagram"}
_YT_CHANNEL = re.compile(r"^UC[0-9A-Za-z_-]{22}$")
_TWITCH = re.compile(r"^twitch:[a-z0-9_]{3,25}$")


class SourceNotAuthorized(Exception):
    """The source is missing, expired, or not allowed on a platform."""


def sources_path():
    return os.environ.get("GTA_AUTHORIZED_SOURCES") or DEFAULT_PATH


def source_key(info):
    """Stable key for a yt-dlp info dict: a YouTube channel ID (UC...) or twitch:<login>."""
    extractor = (info.get("extractor_key") or info.get("extractor") or "").lower()
    if extractor.startswith("twitch"):
        login = info.get("uploader_id") or info.get("uploader") or ""
        return f"twitch:{login.lower()}" if login else None
    return info.get("channel_id") or None


def _date(value, field, key):
    if value in (None, ""):
        return None
    try:
        return dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"{key}: permission.{field} must be YYYY-MM-DD, got {value!r}")


def validate_entry(entry):
    key = entry.get("channel_id")
    if not isinstance(key, str) or not (_YT_CHANNEL.match(key) or _TWITCH.match(key)):
        raise ValueError(f"channel_id must be a YouTube channel ID (UC + 22 chars) or twitch:<login>, got {key!r}")
    if not entry.get("credit"):
        raise ValueError(f"{key}: credit is required (shown on every clip)")
    perm = entry.get("permission")
    if not isinstance(perm, dict):
        raise ValueError(f"{key}: permission record is required")
    if perm.get("type") not in PERMISSION_TYPES:
        raise ValueError(f"{key}: permission.type must be one of {sorted(PERMISSION_TYPES)}")
    if not str(perm.get("reference") or "").strip():
        raise ValueError(f"{key}: permission.reference is required (campaign link, email/DM date, licence ID)")
    granted = _date(perm.get("granted_on"), "granted_on", key)
    if granted is None:
        raise ValueError(f"{key}: permission.granted_on is required")
    expires = _date(perm.get("expires"), "expires", key)
    if expires and expires < granted:
        raise ValueError(f"{key}: permission.expires is before granted_on")
    platforms = entry.get("platforms")
    if not isinstance(platforms, list) or not platforms or not set(platforms) <= PLATFORMS:
        raise ValueError(f"{key}: platforms must be a non-empty list from {sorted(PLATFORMS)}")
    return entry


def load_sources(path=None):
    """Return {channel_id: entry}. A missing file means nothing is authorized."""
    path = path or sources_path()
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as file:
        data = json.load(file)
    entries = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f"{path}: expected an object with a \"sources\" list")
    out = {}
    for entry in entries:
        validate_entry(entry)
        if entry["channel_id"] in out:
            raise ValueError(f"{path}: {entry['channel_id']} is listed twice")
        out[entry["channel_id"]] = entry
    return out


def check_source(key, sources, platform=None, today=None):
    """Return the entry for an authorized source or raise SourceNotAuthorized with the reason."""
    today = today or dt.date.today()
    if not key:
        raise SourceNotAuthorized("the source has no channel ID, so it cannot be matched to the authorized list")
    entry = sources.get(key)
    if not entry:
        raise SourceNotAuthorized(
            f"{key} is not in the authorized-sources list ({sources_path()}). "
            "Add it only after you have permission: a clipping campaign, the creator's written OK, or your own channel.")
    perm = entry["permission"]
    if dt.date.fromisoformat(perm["granted_on"]) > today:
        raise SourceNotAuthorized(f"{key}: permission starts on {perm['granted_on']}")
    if perm.get("expires") and dt.date.fromisoformat(perm["expires"]) < today:
        raise SourceNotAuthorized(f"{key}: permission expired on {perm['expires']}; renew it before using this source")
    if platform and platform not in entry["platforms"]:
        raise SourceNotAuthorized(f"{key}: permission does not cover {platform} (allowed: {', '.join(entry['platforms'])})")
    return entry


def authorization_record(entry):
    """Snapshot stored in clip metadata so every clip shows which permission it relied on."""
    perm = entry["permission"]
    return {
        "channel_id": entry["channel_id"],
        "type": perm["type"],
        "reference": perm["reference"],
        "granted_on": perm["granted_on"],
        "expires": perm.get("expires"),
        "platforms": list(entry["platforms"]),
    }
