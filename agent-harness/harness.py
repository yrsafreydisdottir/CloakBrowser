#!/usr/bin/env python3
"""Agent harness for CloakBrowser (Chromium-family fleet browser).
Subcommands: health, persist-cycle, export-state, import-state, snapshot, restore.
Agent-native auth roads (Amendment 2): storage-state export/import, profile
snapshot/restore, persistent profile. No credential handling of any kind.
Run with the fleet venv python: ~/agent-browsers/venv/bin/python harness.py <cmd>
"""
import asyncio, json, os, shutil, subprocess, sys, tarfile, tempfile, time
HOME = os.path.expanduser('~')
HERE = os.path.dirname(os.path.abspath(__file__))
BROWSER = 'cloakbrowser'
PROFILE = os.environ.get('ABF_PROFILE', f'{HOME}/agent-browsers/profiles/yrsa-cloakbrowser')
STATE_DIR = os.path.join(HERE, 'state')
SNAP_DIR = os.path.join(HERE, 'snapshots')
STATE_FILE = os.path.join(STATE_DIR, f'{BROWSER}-state.json')
SNAP_FILE = os.path.join(SNAP_DIR, f'{BROWSER}-profile.tar.gz')
SNAP_META = os.path.join(SNAP_DIR, f'{BROWSER}-snapshot.json')
TEST_URL = 'https://example.org'

CLOAK_EXE = os.environ.get('ABF_CLOAK_EXE', f'{HOME}/agent-browsers/cloakbrowser-bin/chrome')

async def _launch(p, profile):
    # Fleet-proven shape (fleet.py): CloakBrowser binary via stock Playwright, --no-sandbox.
    return await p.chromium.launch_persistent_context(profile, headless=True, executable_path=CLOAK_EXE, args=['--no-sandbox'])

async def _read_marker(p, profile):
    ctx = await _launch(p, profile)
    pg = ctx.pages[0] if ctx.pages else await ctx.new_page()
    await pg.goto(TEST_URL, wait_until='domcontentloaded', timeout=60000)
    ls = await pg.evaluate("localStorage.getItem('abf_test')")
    cookies = await ctx.cookies(TEST_URL)
    ck = next((c['value'] for c in cookies if c['name'] == 'abf_test'), None)
    await ctx.close()
    return ls, ck

async def health():
    from playwright.async_api import async_playwright
    out = {'browser': BROWSER, 'profile': PROFILE, 'checks': {}}
    async with async_playwright() as p:
        ctx = await _launch(p, PROFILE)
        pg = ctx.pages[0] if ctx.pages else await ctx.new_page()
        for name, url in [('facebook', 'https://www.facebook.com/'), ('google', 'https://myaccount.google.com/')]:
            try:
                await pg.goto(url, wait_until='domcontentloaded', timeout=60000)
                await pg.wait_for_timeout(3000)
                title = await pg.title()
                final_url = pg.url
                content = (await pg.content()).lower()
                has_login = ('log in' in content or 'login' in content or 'email or mobile' in content or 'sign in' in content or 'choose an account' in content)
                signed_in = False
                if name == 'facebook' and ('login' not in final_url) and ('checkpoint' not in final_url) and not has_login:
                    signed_in = True
                out['checks'][name] = {'url': final_url, 'title': title, 'login_form_or_signin_prompt_present': has_login, 'signed_in': signed_in, 'identity_name': None}
            except Exception as e:
                out['checks'][name] = {'error': f'{type(e).__name__}: {e}'}
        await ctx.close()
    print(json.dumps(out, indent=2))

async def persist_cycle():
    from playwright.async_api import async_playwright
    ts = str(int(time.time()))
    async with async_playwright() as p:
        ctx = await _launch(p, PROFILE)
        pg = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await pg.goto(TEST_URL, wait_until='domcontentloaded', timeout=60000)
        await pg.evaluate(f"localStorage.setItem('abf_test', '{ts}')")
        # Page-set persistent cookie: a session cookie does not survive a full close (proven); max-age does.
        await pg.evaluate(f"document.cookie = 'abf_test={ts}; path=/; max-age=3600'")
        await ctx.close()
    async with async_playwright() as p:
        ls, ck = await _read_marker(p, PROFILE)
    ok = (ls == ts and ck == ts)
    print(('PERSIST_OK' if ok else 'PERSIST_FAIL') + f' set={ts} localStorage={ls} cookie={ck}')

async def export_state():
    from playwright.async_api import async_playwright
    os.makedirs(STATE_DIR, exist_ok=True)
    async with async_playwright() as p:
        ctx = await _launch(p, PROFILE)
        pg = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await pg.goto(TEST_URL, wait_until='domcontentloaded', timeout=60000)
        await ctx.storage_state(path=STATE_FILE)
        await ctx.close()
    data = json.load(open(STATE_FILE))
    names = sorted({c['name'] for c in data.get('cookies', [])})
    origins = [o['origin'] for o in data.get('origins', [])]
    print(json.dumps({'exported_to': STATE_FILE, 'cookie_count': len(data.get('cookies', [])), 'cookie_names': names, 'origins': origins}, indent=2))

async def import_state():
    from playwright.async_api import async_playwright
    if not os.path.exists(STATE_FILE):
        print('IMPORT_FAIL no state file; run export-state first'); return
    data = json.load(open(STATE_FILE))
    fresh = tempfile.mkdtemp(prefix='abf-fresh-')
    try:
        async with async_playwright() as p:
            ctx = await _launch(p, fresh)
            if data.get('cookies'):
                await ctx.add_cookies(data['cookies'])
            pg = ctx.pages[0] if ctx.pages else await ctx.new_page()
            for origin in data.get('origins', []):
                await pg.goto(origin['origin'], wait_until='domcontentloaded', timeout=60000)
                for item in origin.get('localStorage', []):
                    await pg.evaluate(f"localStorage.setItem({json.dumps(item['name'])}, {json.dumps(item['value'])})")
            await ctx.close()
        async with async_playwright() as p:
            ls, ck = await _read_marker(p, fresh)
        expected = None
        for origin in data.get('origins', []):
            for item in origin.get('localStorage', []):
                if item['name'] == 'abf_test':
                    expected = item['value']
        ok = expected is not None and ls == expected and ck == expected
        print(('IMPORT_OK' if ok else 'IMPORT_FAIL') + f' expected_abf_test={expected} localStorage={ls} cookie={ck} fresh_profile={fresh}')
    finally:
        shutil.rmtree(fresh, ignore_errors=True)

def snapshot():
    os.makedirs(SNAP_DIR, exist_ok=True)
    # Record current marker (needs a launch) before tarring.
    async def grab():
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            return await _read_marker(p, PROFILE)
    ls, ck = asyncio.run(grab())
    with tarfile.open(SNAP_FILE, 'w:gz') as tar:
        tar.add(PROFILE, arcname='profile')
    json.dump({'browser': BROWSER, 'profile': PROFILE, 'abf_test_localStorage': ls, 'abf_test_cookie': ck, 'tar': SNAP_FILE}, open(SNAP_META, 'w'), indent=2)
    print(f'SNAPSHOT_OK tar={SNAP_FILE} abf_test_localStorage={ls} abf_test_cookie={ck} size={os.path.getsize(SNAP_FILE)}')

def restore():
    if not os.path.exists(SNAP_FILE):
        print('RESTORE_FAIL no snapshot; run snapshot first'); return
    meta = json.load(open(SNAP_META))
    # Stage on the SAME filesystem as the profile: /tmp is tmpfs and os.rename
    # across devices fails (Errno 18, found + fixed during the first restore proof).
    parent = os.path.dirname(PROFILE)
    staging = tempfile.mkdtemp(prefix='.abf-restore-', dir=parent)
    backup = PROFILE + '.pre-restore'
    swapped = False
    try:
        with tarfile.open(SNAP_FILE) as tar:
            tar.extractall(staging)
        restored = os.path.join(staging, 'profile')
        if os.path.exists(backup):
            shutil.rmtree(backup)
        os.rename(PROFILE, backup)          # atomic swap: move current aside
        try:
            os.rename(restored, PROFILE)     # move restored into place (same fs)
            swapped = True
        except Exception:
            os.rename(backup, PROFILE)       # rollback: never leave the profile missing
            raise
        shutil.rmtree(backup)                # swap complete; drop the aside copy
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    async def grab():
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            return await _read_marker(p, PROFILE)
    ls, ck = asyncio.run(grab())
    ok = (ls == meta['abf_test_localStorage'] and ck == meta['abf_test_cookie'])
    print(('RESTORE_OK' if ok else 'RESTORE_FAIL') + f" expected_localStorage={meta['abf_test_localStorage']} expected_cookie={meta['abf_test_cookie']} read_localStorage={ls} read_cookie={ck}")

if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else ''
    if cmd == 'health': asyncio.run(health())
    elif cmd == 'persist-cycle': asyncio.run(persist_cycle())
    elif cmd == 'export-state': asyncio.run(export_state())
    elif cmd == 'import-state': asyncio.run(import_state())
    elif cmd == 'snapshot': snapshot()
    elif cmd == 'restore': restore()
    else:
        print('usage: harness.py {health|persist-cycle|export-state|import-state|snapshot|restore}'); sys.exit(2)
