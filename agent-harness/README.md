# CloakBrowser — Agent Harness

Fork: `yrsafreydisdottir/CloakBrowser` (of CloakHQ/CloakBrowser, MIT). Branch: `yrsa/agent-harness`.

CloakBrowser is a stealth-patched Chromium binary. In the fleet it is **not** driven by its own Python package: stock Playwright (`playwright 1.62.0`, fleet venv) launches the binary at `~/agent-browsers/cloakbrowser-bin/chrome` against Yrsa's persistent profile `~/agent-browsers/profiles/yrsa-cloakbrowser` (standard Chromium profile layout). The existing upstream-tracking clone at `~/agent-browsers/CloakBrowser` is a separate tree and is untouched by this project.

## Drive commands

```bash
cd ~/agent-browsers/projects/cloakbrowser/src/agent-harness
~/agent-browsers/venv/bin/python harness.py health
~/agent-browsers/venv/bin/python harness.py persist-cycle
~/agent-browsers/venv/bin/python harness.py export-state
~/agent-browsers/venv/bin/python harness.py import-state
~/agent-browsers/venv/bin/python harness.py snapshot
~/agent-browsers/venv/bin/python harness.py restore
```

- `health` — launches the fleet profile, visits facebook.com and myaccount.google.com, reports signed-in state read from page content (login form / sign-in prompt present = signed out; displayed identity = signed in, name only). JSON verdict.
- `persist-cycle` — sets cookie `abf_test`=<timestamp> (page-set, `max-age=3600`) + localStorage `abf_test` on https://example.org, closes fully, relaunches, reads both back. `PERSIST_OK`/`PERSIST_FAIL`. A session cookie does not survive a full close; the persistent cookie does.
- `export-state` / `import-state`, `snapshot` / `restore` — see Agent-native auth ways.

## Harness design

- Launch shape (proven in `~/agent-browsers/fleet.py`): `playwright.async_api.async_playwright().chromium.launch_persistent_context(profile, headless=True, executable_path=cloak-bin/chrome, args=['--no-sandbox'])`.
- One persistent profile per browser = the identity container; never shared between browsers.
- Health verdicts come from actual page content, never cookie presence alone.
- `restore` stages extraction on the same filesystem as the profile and swaps by rename with rollback (`/tmp` is tmpfs here; cross-device rename fails — found and fixed in the Patchright slice, carried here from the start).
- No credential handling of any kind. No password attempts. Checkpoint/CAPTCHA pages are recorded as facts, never fought.

## Agent-native auth ways

Per Volmarr's doctrine (2026-11-29): human-style form login is the last resort, not the road. Agents authenticate by state, not by typing. Supported **now**:

- **Persistent profile** — sessions landing in the fleet profile survive restarts (proven by `persist-cycle`).
- **Storage-state export/import** — `export-state` writes Playwright `storage_state()` (cookies + per-origin localStorage) to `state/cloakbrowser-state.json`; `import-state` injects it into a fresh temp profile (cookies via `add_cookies`, localStorage per origin) and proves the `abf_test` marker reads back there. Portable sessions without any form login. (State files gitignored — they can carry live session cookies.)
- **Profile snapshot/restore** — `snapshot` tars the whole fleet profile to `snapshots/cloakbrowser-profile.tar.gz` with a marker sidecar; `restore` atomically swaps it back (same-filesystem staging, rename swap, rollback) and proves the marker. The heavy road: full session + storage + preferences.

Not supported yet:

- **Vault-backed (Kista) session seeding** — no Kista seed road exists for CloakBrowser (or the Chromium family) yet; the existing seed road covers Camoufox only. **Named gap.** Closing mod: a `seed-from-kista` subcommand that pulls Yrsa's stored session material from her Kista vault on Mimir and injects it through the storage-state import road above.
- **API-token / OAuth roads** — the driver layer has no native token store; token-based sites belong to direct API clients, and any browser-side OAuth result still lands in the profile / storage-state roads.
- **No sessions seeded yet** — the profile holds no live Yrsa sessions; `health` reports signed-out on Facebook and Google by design until an agent-native seed road lands. Crew-typed passwords are out of scope for this forge.

## Session strengths / limits (honest)

- Strengths: the binary itself carries the stealth patches, so the driver can stay stock Playwright — full Playwright API + `storage_state` portability with a patched browser underneath. Profile is a plain directory; trivially snapshot-able.
- Limits: binary and Playwright versions move independently — a Playwright bump can outrun the binary's protocol surface; the harness pins nothing and relies on the fleet venv. Headless detection remains site-by-site. No Kista seed road (above).
