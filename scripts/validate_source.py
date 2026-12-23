#!/usr/bin/env python3
"""Validate source.json against the AltStore Classic / SideStore format.

Checks required keys/types from https://faq.altstore.io/developers/make-a-source
plus local invariants: unique bundle ids, https URLs, positive sizes,
ISO dates, valid categories/tint colors, featured apps exist.
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATEGORIES = {"developer", "entertainment", "games", "lifestyle", "other", "photo-video", "social", "utilities"}
HEX = re.compile(r"^#?[0-9A-Fa-f]{6}$")


def fail(msg):
    print(f"INVALID: {msg}")
    sys.exit(1)


def main(path=None):
    source = json.loads(Path(path or ROOT / "source.json").read_text())
    if not isinstance(source.get("name"), str) or not source["name"]:
        fail("source.name missing")
    apps = source.get("apps")
    if not isinstance(apps, list) or not apps:
        fail("source.apps must be a non-empty array")
    if "tintColor" in source and not HEX.match(source["tintColor"]):
        fail("source.tintColor not hex")

    seen = set()
    for app in apps:
        for key in ("name", "bundleIdentifier", "developerName", "localizedDescription", "iconURL", "versions", "appPermissions"):
            if key not in app:
                fail(f"{app.get('name', '?')}: missing {key}")
        bid = app["bundleIdentifier"]
        if bid in seen:
            fail(f"duplicate bundleIdentifier {bid}")
        seen.add(bid)
        if not app["iconURL"].startswith("https://"):
            fail(f"{bid}: iconURL not https")
        if app.get("category", "other") not in CATEGORIES:
            fail(f"{bid}: bad category {app.get('category')}")
        if "tintColor" in app and not HEX.match(app["tintColor"]):
            fail(f"{bid}: tintColor not hex")
        perms = app["appPermissions"]
        if not isinstance(perms.get("entitlements"), list) or not isinstance(perms.get("privacy"), dict):
            fail(f"{bid}: appPermissions needs entitlements[] and privacy{{}}")
        if not app["versions"]:
            fail(f"{bid}: no versions")
        for v in app["versions"]:
            for key in ("version", "date", "downloadURL", "size"):
                if key not in v:
                    fail(f"{bid}: version missing {key}")
            if not v["downloadURL"].startswith("https://") or ".ipa" not in v["downloadURL"]:
                fail(f"{bid}: downloadURL not an https IPA link")
            if not isinstance(v["size"], int) or v["size"] <= 0:
                fail(f"{bid}: size must be a positive integer")
            try:
                datetime.fromisoformat(v["date"].replace("Z", "+00:00"))
            except Exception:
                fail(f"{bid}: date not ISO 8601: {v['date']}")
        for shot in app.get("screenshots", []):
            url = shot["imageURL"] if isinstance(shot, dict) else shot
            if not url.startswith("https://"):
                fail(f"{bid}: screenshot not https")

    for bid in source.get("featuredApps", []):
        if bid not in seen:
            fail(f"featuredApps references unknown bundle id {bid}")

    print(f"OK: {source['name']} source, {len(apps)} apps: " + ", ".join(a["name"] for a in apps))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
