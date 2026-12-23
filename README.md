# SquirtleDev — AltStore / SideStore source

Add this source once and every SquirtleDev IPA release shows up as an
install/update in AltStore or SideStore. No hunting through GitHub releases.

**Source URL**

```text
https://squirtledev.github.io/ipa-source/source.json
```

- **SideStore:** Sources → `+` → paste the URL, or open
  `sidestore://source?url=https://squirtledev.github.io/ipa-source/source.json`
- **AltStore:** Browse → `+` (top-left) → paste the URL, or open
  `altstore://source?url=https://squirtledev.github.io/ipa-source/source.json`

Landing page with one-tap add buttons: https://squirtledev.github.io/ipa-source/

## Apps

Sonic: Shattered Reality, ArchiveX, Killer Instinct SNES, Sonic 1 Genesis,
Secret of Mana SNES, Contra III SNES, Super Mario World SNES and Donkey Kong
Country SNES. GTA 6 iOS and God of War iOS are already wired in `config.json`
and appear automatically when their first public IPA release is published.

All IPAs are unsigned; AltStore/SideStore re-signs them with your own Apple
ID at install time (free accounts refresh every 7 days, 3-app limit applies).
Game ports are import-only — bring your own legally obtained ROM/disc files,
nothing copyrighted is bundled.

## How it stays updated

`scripts/update_source.py` reads `config.json`, finds the newest IPA release
in each app repo, downloads the IPA, and pulls the bundle identifier,
version, build number, minimum iOS version, privacy usage strings,
entitlements and icon straight out of the binary — so the source metadata
can never drift from what AltStore/SideStore verifies at install time.
`scripts/validate_source.py` checks the result against the
[AltStore source format](https://faq.altstore.io/developers/make-a-source).
The **Update source** workflow runs both hourly (and on demand) and commits
any change; GitHub Pages serves the result.

> Update detection: AltStore/SideStore offer an update when the version or
> build number changes, so app builds must increment `CFBundleVersion`
> (build number) on every release for updates to appear.

## Adding an app

1. Publish a GitHub release with the `.ipa` attached in the app's repo.
2. Add an entry to `apps` in `config.json` (copy an existing one).
3. Run `python3 scripts/update_source.py && python3 scripts/validate_source.py`,
   or just push and let the workflow do it.
