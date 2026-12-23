#!/usr/bin/env python3
"""Generate source.json (AltStore Classic / SideStore) from GitHub releases.

For every app in config.json: find the newest published release with a
matching .ipa asset, download that IPA, and read bundle id, version, build,
minimum iOS, privacy usage strings, entitlements and the app icon straight
from the IPA itself. Metadata can therefore never drift from the binary
AltStore/SideStore will verify at install time.

Apps with no IPA release yet are skipped (they appear automatically once a
release is published). Set GH_TOKEN in CI to avoid API rate limits; the
token is only sent to api.github.com.
"""
import fnmatch
import io
import json
import os
import plistlib
import struct
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "config.json").read_text())
BASE = CONFIG["baseURL"].rstrip("/")


def http_get(url, accept="application/vnd.github+json"):
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "squirtledev-ipa-source"})
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token and url.startswith("https://api.github.com/"):
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def latest_ipa(repo, pattern):
    releases = json.loads(http_get(f"https://api.github.com/repos/{repo}/releases?per_page=100"))
    candidates = []
    for rel in releases:
        if rel.get("draft"):
            continue
        for asset in rel.get("assets", []):
            if asset.get("state") == "uploaded" and fnmatch.fnmatch(asset["name"].lower(), pattern.lower()):
                candidates.append((rel.get("published_at") or rel.get("created_at") or "", rel, asset))
    if not candidates:
        return None, None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1], candidates[0][2]


# --- Mach-O entitlements (LC_CODE_SIGNATURE superblob, slot 5 = XML plist) ---
def _entitlements_from_macho(data, offset=0):
    if len(data) < offset + 32:
        return set()
    magic = struct.unpack_from(">I", data, offset)[0]
    if magic == 0xCAFEBABE:  # fat
        n = struct.unpack_from(">I", data, offset + 4)[0]
        out = set()
        for i in range(n):
            arch_off = struct.unpack_from(">I", data, offset + 8 + i * 20 + 8)[0]
            out |= _entitlements_from_macho(data, offset + arch_off)
        return out
    if magic not in (0xFEEDFACF, 0xFEEDFACE, 0xCFFAEDFE, 0xCEFAEDFE):
        return set()
    endian = ">" if magic in (0xFEEDFACF, 0xFEEDFACE) else "<"
    is64 = magic in (0xFEEDFACF, 0xCFFAEDFE)
    header = 32 if is64 else 28
    ncmds = struct.unpack_from(endian + "I", data, offset + 16)[0]
    pos = offset + header
    for _ in range(ncmds):
        if pos + 8 > len(data):
            break
        cmd, cmdsize = struct.unpack_from(endian + "II", data, pos)
        if cmd == 0x1D and cmdsize >= 16:  # LC_CODE_SIGNATURE
            sig_off, sig_size = struct.unpack_from(endian + "II", data, pos + 8)
            return _entitlements_from_superblob(data[offset + sig_off: offset + sig_off + sig_size])
        if cmdsize <= 0:
            break
        pos += cmdsize
    return set()


def _entitlements_from_superblob(blob):
    if len(blob) < 12 or struct.unpack_from(">I", blob, 0)[0] != 0xFADE0CC0:
        return set()
    count = struct.unpack_from(">I", blob, 8)[0]
    for i in range(count):
        if 12 + i * 8 + 8 > len(blob):
            break
        slot, off = struct.unpack_from(">II", blob, 12 + i * 8)
        if slot == 5 and off + 8 <= len(blob):  # CSSLOT_ENTITLEMENTS
            length = struct.unpack_from(">I", blob, off + 4)[0]
            try:
                parsed = plistlib.loads(blob[off + 8: off + length])
                if isinstance(parsed, dict):
                    return set(parsed.keys())
            except Exception:
                pass
    return set()


def parse_ipa(blob):
    zf = zipfile.ZipFile(io.BytesIO(blob))
    names = zf.namelist()
    app_plists = [n for n in names if n.startswith("Payload/") and n.count("/") == 2 and n.endswith(".app/Info.plist")]
    if not app_plists:
        raise ValueError("no Payload/*.app/Info.plist in IPA")
    app_dir = app_plists[0].rsplit("/", 1)[0]
    info = plistlib.loads(zf.read(app_plists[0]))

    privacy = {}
    entitlements = set()

    def collect(prefix, plist):
        for key, value in plist.items():
            if key.startswith("NS") and key.endswith("UsageDescription") and isinstance(value, str):
                privacy[key] = value
        exe = plist.get("CFBundleExecutable")
        if exe:
            path = f"{prefix}/{exe}"
            if path in names:
                entitlements.update(_entitlements_from_macho(zf.read(path)))

    collect(app_dir, info)
    for name in names:
        if "/PlugIns/" in name and name.endswith(".appex/Info.plist"):
            try:
                collect(name.rsplit("/", 1)[0], plistlib.loads(zf.read(name)))
            except Exception:
                continue
    entitlements.discard("application-identifier")
    entitlements.discard("com.apple.developer.team-identifier")

    # Icon: largest PNG that looks like an app icon inside the .app
    icon = None
    best_area = -1
    for name in names:
        low = name.lower()
        if not (name.startswith(app_dir + "/") and low.endswith(".png")):
            continue
        if "appicon" not in low and "icon" not in low:
            continue
        data = zf.read(name)
        if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
            continue
        width, height = png_dimensions(data)
        if width * height > best_area:
            best_area, icon = width * height, data

    return {
        "bundleIdentifier": info["CFBundleIdentifier"],
        "version": str(info.get("CFBundleShortVersionString", "1.0")),
        "buildVersion": str(info.get("CFBundleVersion", "1")),
        "minOSVersion": str(info["MinimumOSVersion"]) if info.get("MinimumOSVersion") else None,
        "privacy": privacy,
        "entitlements": sorted(entitlements),
        "icon": icon,
    }


def png_dimensions(data):
    """(width, height) from the IHDR chunk. iOS CgBI-optimized PNGs put a
    CgBI chunk before IHDR, so the dimensions are not at a fixed offset."""
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        if data[pos + 4: pos + 8] == b"IHDR":
            return struct.unpack_from(">II", data, pos + 8)
        pos += 12 + length
    return (0, 0)


def png_size(path):
    return png_dimensions(Path(path).read_bytes())


def main():
    apps = []
    featured = []
    for entry in CONFIG["apps"]:
        rel, asset = latest_ipa(entry["repo"], entry.get("asset", "*.ipa"))
        if asset is None:
            print(f"skip {entry['slug']}: no IPA release in {entry['repo']} yet")
            continue
        print(f"{entry['slug']}: {rel['tag_name']} {asset['name']} ({asset['size']} bytes)")
        blob = http_get(asset["browser_download_url"], accept="application/octet-stream")
        if len(blob) != asset["size"]:
            raise SystemExit(f"{entry['slug']}: downloaded {len(blob)} bytes, expected {asset['size']}")
        meta = parse_ipa(blob)

        icon_rel = f"icons/{entry['slug']}.png"
        icon_path = ROOT / icon_rel
        if meta["icon"]:
            # Keep a larger committed icon (some IPAs only ship a 120px loose
            # icon, or none at all with the real one inside Assets.car).
            new_w = png_dimensions(meta["icon"])[0]
            old_w = png_size(icon_path)[0] if icon_path.exists() else 0
            if new_w >= old_w:
                icon_path.parent.mkdir(parents=True, exist_ok=True)
                data = meta["icon"]
                try:
                    from PIL import Image
                    im = Image.open(io.BytesIO(data)).convert("RGB")
                    im.thumbnail((512, 512))
                    buf = io.BytesIO()
                    im.save(buf, "PNG", optimize=True)
                    data = buf.getvalue()
                except Exception:
                    pass
                icon_path.write_bytes(data)
            icon_url = f"{BASE}/{icon_rel}"
        elif icon_path.exists():
            icon_url = f"{BASE}/{icon_rel}"
        else:
            icon_url = f"{BASE}/source-icon.png"

        version = {
            "version": meta["version"],
            "buildVersion": meta["buildVersion"],
            "marketingVersion": f"{meta['version']} ({meta['buildVersion']})",
            "date": rel.get("published_at") or rel.get("created_at"),
            "localizedDescription": (rel.get("body") or f"{entry['name']} {rel['tag_name']}").strip(),
            "downloadURL": asset["browser_download_url"],
            "size": asset["size"],
        }
        if meta["minOSVersion"]:
            version["minOSVersion"] = meta["minOSVersion"]

        app = {
            "name": entry["name"],
            "bundleIdentifier": meta["bundleIdentifier"],
            "developerName": "SquirtleDev",
            "subtitle": entry.get("subtitle", ""),
            "localizedDescription": entry["description"],
            "iconURL": icon_url,
            "tintColor": entry.get("tintColor", CONFIG["tintColor"]),
            "category": entry.get("category", "other"),
            "versions": [version],
            "appPermissions": {
                "entitlements": meta["entitlements"],
                "privacy": meta["privacy"],
            },
        }
        shots = []
        for rel_path in entry.get("screenshots", []):
            local = ROOT / rel_path
            if local.exists():
                w, h = png_size(local)
                shots.append({"imageURL": f"{BASE}/{rel_path}", "width": w, "height": h})
        if shots:
            app["screenshots"] = shots
        apps.append(app)
        if entry.get("featured"):
            featured.append(meta["bundleIdentifier"])

    if not apps:
        raise SystemExit("no apps with IPA releases found; refusing to write an empty source")

    source = {
        "name": CONFIG["name"],
        "subtitle": CONFIG["subtitle"],
        "description": CONFIG["description"],
        "iconURL": f"{BASE}/source-icon.png",
        "headerURL": f"{BASE}/header.jpg",
        "website": CONFIG["website"],
        "tintColor": CONFIG["tintColor"],
        "featuredApps": featured[:5],
        "apps": apps,
        "news": [],
    }
    (ROOT / "source.json").write_text(json.dumps(source, indent=2) + "\n")
    print(f"wrote source.json with {len(apps)} apps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
