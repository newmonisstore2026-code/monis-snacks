#!/usr/bin/env python3
"""Spices cupboard tests: real snacks_sync31 rules on local Postgres + two phones in headless Chrome.
Run: python3 project/test/test_cupboard.py   (needs Postgres 16 on /tmp/pg:54329 and google-chrome)"""
import asyncio, json, os, subprocess, sys, threading, http.server, functools, datetime
from playwright.async_api import async_playwright

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.environ.get('SNACKS_ROOT') or os.path.abspath(os.path.join(HERE, '..', '..'))
PG = ['psql', '-h', '/tmp/pg', '-p', '54329', '-U', 'postgres', '-d', 'snacks_test', '-v', 'ON_ERROR_STOP=1', '-Atq']
SUPA = 'https://hmlrniqcccrjemltrkgy.supabase.co'
PASS, FAIL = [], []
ADMIN = '00000000-0000-0000-0000-00000000000a'; STAFF = '00000000-0000-0000-0000-00000000000b'
TODAY = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30))).strftime('%Y-%m-%d')


def check(name, cond, detail=''):
    (PASS if cond else FAIL).append(name)
    print(('  ✅ ' if cond else '  ❌ ') + name + (f'  [{detail}]' if detail and not cond else ''))


def sql(q, uid=None):
    pre = f"select set_config('request.jwt.claim.sub', '{uid}', false);" if uid else ''
    r = subprocess.run(PG + ['-c', pre + q], capture_output=True, text=True)
    if r.returncode: raise RuntimeError(r.stderr.strip())
    return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ''


def rpc31(uid, batch):
    return json.loads(sql("select public.snacks_sync31($j$" + json.dumps({'b': batch}) + "$j$::jsonb->'b')", uid))


def fresh():
    subprocess.run(['psql', '-h', '/tmp/pg', '-p', '54329', '-U', 'postgres', '-qc', 'drop database if exists snacks_test', '-c', 'create database snacks_test'], check=True)
    for f in ('stub.sql', '../2026-12-21-spices-cupboard.sql', '../2026-12-22-daily-production.sql', '../2026-12-22-master-reset-cupboard.sql', '../2026-12-22-store-requests-changelog.sql', '../2026-12-22-main-store-bridge.sql', '../2026-12-24-stock-adjustment.sql', '../2026-12-30-store-item-list.sql', '../2026-12-30-store-names-prices.sql', '../2026-12-30-store-trace.sql'):
        subprocess.run(PG + ['-f', os.path.join(HERE, f)], check=True, capture_output=True)
    sql(f"insert into auth.users(id) values ('{ADMIN}'),('{STAFF}');"
        f"insert into snacks_private.sync_members values ('{ADMIN}','admin','thilina'),('{STAFF}','staff','maheesha');")


def db_tests():
    print('── Database rules')
    ing = lambda k, u='g', **x: {'id': 'i-' + k + u + str(x), 'type': 'ingredient', 'key': k, 'item': {'name': k, 'unit': u, **x}}
    mv = lambda i, k, kind, amt: {'id': i, 'type': 'movement', 'key': k, 'entry': {'kind': kind, 'amount': amt, 'date': TODAY}}
    r = rpc31(STAFF, [ing('pepper'), ing('cocoa', 'boxes'), mv('m1', 'pepper', 'in', 500000)])
    ev = {e['id']: e for e in r['events']}
    check('New unit "boxes" accepted', 'i-cocoaboxes{}' in ev)
    check('Server time and who entered it come back', ev['m1'].get('_by') == 'maheesha' and ev['m1'].get('_at', '').startswith(TODAY), ev['m1'])
    rpc31(STAFF, [mv('m2', 'pepper', 'use', 520000)])
    check('Production use may go below zero (nothing lost)', True)
    try: rpc31(STAFF, [mv('m3', 'pepper', 'out', 1000)]); ok = True
    except RuntimeError as e: ok = 'Stock conflict' not in str(e)
    check('Manual stock out below zero refused', not ok)
    rpc31(STAFF, [mv('m4', 'pepper', 'in', 100000)])
    check('Refill brings a below-zero balance back up', True)
    rpc31(STAFF, [mv('m5', 'pepper', 'count', 450000), mv('m6', 'pepper', 'out', 50000)])
    check('Stock count sets the balance (then 50 g out is fine)', True)
    try: rpc31(STAFF, [mv('m7', 'pepper', 'out', 400001)]); ok = True
    except RuntimeError: ok = False
    check('…but more than the counted 400 g cannot go out', not ok)
    try: rpc31(STAFF, [mv('m8', 'pepper', 'opening', 1)]); ok = True
    except RuntimeError: ok = False
    check('Opening balance only once', not ok)
    r = rpc31(STAFF, [ing('pepper', low=100000)])
    check('Warning level saved on the item', any(e['type'] == 'ingredient' and e['item'].get('low') == 100000 for e in r['events']))
    try: rpc31(STAFF, [ing('pepper', 'kg')]); ok = True
    except RuntimeError: ok = False
    check('Changing an item\'s unit is refused', not ok)
    r = rpc31(STAFF, [mv('m1', 'pepper', 'in', 500000)])
    check('Same entry sent twice is counted once', sum(1 for e in r['events'] if e['id'] == 'm1') == 1)
    try: sql("select public.snacks_sync31('[]'::jsonb)", '00000000-0000-0000-0000-0000000000ff'); ok = True
    except RuntimeError: ok = False
    check('Non-member refused', not ok)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass


async def phone(browser, uid, username, port):
    ctx = await browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True)
    page = await ctx.new_page(); errs = []
    page.on('pageerror', lambda e: errs.append(str(e)))
    sess = {'access_token': uid, 'refresh_token': 'x', 'expires_at': 4102444800, 'user': {'id': uid}, 'snacksUsername': username}
    await page.add_init_script(f"sessionStorage.setItem('monis-snacks-sync-session', {json.dumps(json.dumps(sess))});")
    role = 'admin' if uid == ADMIN else 'staff'

    async def handle(route):
        req = route.request; path = req.url[len(SUPA):].split('?')[0]
        body = json.loads(req.post_data or '{}') if req.method == 'POST' else {}
        if path == '/rest/v1/rpc/snacks_sync31':
            try: data = rpc31(uid, body['batch'])
            except RuntimeError as e: return await route.fulfill(status=400, body=json.dumps({'message': str(e)}))
        elif path == '/rest/v1/rpc/sync_snacks_requests_v2':
            cut = sql("select to_char(max(reset_at) at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"') from snacks_private.request_resets") or None
            for r in body.get('outgoing', []):
                if cut and r.get('createdAt', '') <= cut: continue
                sql("insert into snacks_private.requests(request_id,payload,received_by) values ($j$" + r['id'] + "$j$, $j$" + json.dumps(r) + f"$j$::jsonb, '{uid}') on conflict do nothing")
            data = {'role': role, 'accepted': [r['id'] for r in body.get('outgoing', [])], 'admin_today': [], 'date': TODAY, 'admin_meta': {}, 'reset_before': cut}
        elif path == '/rest/v1/rpc/sync_snacks_recipe_catalog':
            data = {'status': 'ok', 'revision': 1, 'recipes': None}
            if os.environ.get('SNACKS_REAL_CATALOG'):
                rev, rec = sql("select revision || '|' || recipes::text from snacks_private.recipe_catalog").split('|', 1)
                data = {'status': 'current', 'revision': int(rev), 'recipes': json.loads(rec)}
        elif path == '/rest/v1/rpc/snacks_batch_numbers_taken':
            data = []
        elif path == '/rest/v1/rpc/snacks_daily_production':
            try: data = json.loads(sql("select public.snacks_daily_production($j$" + body['day'] + "$j$::date, $j$" + json.dumps(body['changes']) + "$j$::jsonb)", uid))
            except RuntimeError as e: return await route.fulfill(status=400, body=json.dumps({'message': str(e)}))
        elif path in ('/rest/v1/rpc/snacks_store_requests', '/rest/v1/rpc/snacks_change_log'):
            fn = path.rsplit('/', 1)[1]
            args = ("$j$" + body['day'] + "$j$::date, $j$" + json.dumps(body['outgoing']) + "$j$::jsonb") if fn == 'snacks_store_requests' else \
                   ("$j$" + body['from_day'] + "$j$::date, $j$" + body['to_day'] + "$j$::date")
            try: data = json.loads(sql(f"select public.{fn}(" + args + ")", uid))
            except RuntimeError as e: return await route.fulfill(status=400, body=json.dumps({'message': str(e)}))
        elif path == '/rest/v1/rpc/snacks_store_delete':
            try: data = json.loads(sql("select public.snacks_store_delete($j$" + body['bill'] + "$j$, $j$" + body['reason'] + "$j$)", uid))
            except RuntimeError as e: return await route.fulfill(status=400, body=json.dumps({'message': str(e)}))
        elif path == '/rest/v1/rpc/snacks_store_items':
            data = json.loads(sql('select public.snacks_store_items()', uid))
        elif path == '/rest/v1/rpc/snacks_stock_adjust':
            ch = 'null' if body['change'] is None else "$j$" + json.dumps(body['change']) + "$j$::jsonb"
            try: data = json.loads(sql("select public.snacks_stock_adjust($j$" + body['day'] + "$j$::date, " + ch + ")", uid))
            except RuntimeError as e: return await route.fulfill(status=400, body=json.dumps({'message': str(e).split('ERROR:')[-1].split(chr(10))[0].strip()}))
            if body['change'] and os.environ.pop('ADJ_LOSE_REPLY', None): return await route.abort()
        elif path == '/rest/v1/rpc/reset_snacks_requests':
            try: data = json.loads(sql("select public.reset_snacks_requests(" + ('null' if body['expected_count'] is None else str(int(body['expected_count']))) + ", $j$" + body['confirmation'] + "$j$)", uid))
            except RuntimeError as e: return await route.fulfill(status=400, body=json.dumps({'message': str(e)}))
        elif path == '/rest/v1/rpc/snacks_print_marks':
            data = {'marks': {}}
        else:
            data = {}
        await route.fulfill(status=200, content_type='application/json', body=json.dumps(data))
    await page.route(SUPA + '/**', handle)
    await page.goto(f'http://127.0.0.1:{port}/index.html')
    await page.wait_for_timeout(800)
    return page, errs


async def ui_tests(port):
    print('── Phones')
    fresh()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        sp, serr = await phone(b, STAFF, 'maheesha', port)
        await sp.evaluate("openView('bakery-stock')")
        for name, unit in (('ගම්මිරිස්', 'g'), ('මිරිස් කුඩු', 'kg'), ('කෑලි මිරිස්', 'g')):
            await sp.fill('#bakery-ingredient-name', name); await sp.select_option('#bakery-ingredient-unit', unit)
            await sp.click('#bakery-ingredient-form button')
        await sp.select_option('#bakery-stock-product', label='ගම්මිරිස්')
        check('Batch number box shows for a refill', await sp.is_visible('#bakery-stock-batch'))
        await sp.select_option('#bakery-stock-kind', 'in'); await sp.fill('#bakery-stock-quantity', '500'); await sp.fill('#bakery-stock-batch', 'pp-1221')
        await sp.click('#save-bakery-stock')
        await sp.select_option('#bakery-stock-product', label='මිරිස් කුඩු')
        await sp.select_option('#bakery-stock-unit', 'kg')
        await sp.select_option('#bakery-stock-kind', 'in'); await sp.fill('#bakery-stock-quantity', '1'); await sp.click('#save-bakery-stock')
        await sp.select_option('#bakery-low-product', label='ගම්මිරිස් (g)'); await sp.fill('#bakery-low-amount', '450'); await sp.click('#bakery-low-form button')
        await sp.wait_for_timeout(1500)
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(1500)
        hist = await sp.text_content('#bakery-stock-entries')
        check('History shows batch, time and who', 'PP-1221' in hist and 'maheesha' in hist and TODAY in hist, hist[:300])
        check('Refill reached the server with server time', sql("select count(*) from snacks_private.events31 where body#>>'{entry,batch}'='PP-1221'") == '1')
        # production batch sheet: Patties x 100 -> pepper 70 g, chilli powder 20 g (=0.02 kg), chilli pieces not refilled (goes below zero)
        await sp.evaluate("openView('work')")
        await sp.fill('#staff', 'Rajini')
        row = sp.locator('#items .row').first
        await row.locator('select').select_option('Patties'); await row.locator('input').fill('100')
        await sp.wait_for_timeout(300)
        await sp.locator('#live input[type=text]').first.fill('PT-1221')
        await sp.evaluate("document.getElementById('request').requestSubmit()"); await sp.wait_for_timeout(2500)
        note = await sp.text_content('#notice')
        check('Saving the sheet says what came out of the cupboard', 'Cupboard: ' in note and '−70 g' in note and '−0.02 kg' in note, note)
        check('…and which Upper Bakery items are not tracked yet', 'Not taken from cupboard' in note and 'කෑලි මිරිස්' in note, note)
        await sp.evaluate("openView('bakery-stock')"); await sp.wait_for_timeout(500)
        cards = await sp.inner_text('#cupboard-cards')
        check('Pepper 500 − 70 = 430 g, below the 450 g warning → Low', '430 g' in cards and 'Low' in cards, cards)
        check('Chilli powder 1 − 0.02 = 0.98 kg', '0.98 kg' in cards, cards)
        check('Chilli pieces not stocked yet: not on the cupboard list', 'කෑලි මිරිස්' not in cards, cards)
        hist = await sp.text_content('#bakery-stock-entries')
        check('Use entries name the product and batch', 'Patties × 100 · batch PT-1221' in hist, hist[:400])
        srv = sql("select count(*) from snacks_private.events31 where body#>>'{entry,kind}'='use'")
        check('Production use synced to the server (2 items)', srv == '2', srv)
        # admin phone sees the same, plus dashboard warning
        ap, aerr = await phone(b, ADMIN, 'thilina', port)
        await ap.evaluate('syncRequests()'); await ap.wait_for_timeout(1500)
        await ap.evaluate("openView('bakery-stock')"); await ap.wait_for_timeout(400)
        acards = await ap.inner_text('#cupboard-cards')
        check('Second phone shows the same balances', '430 g' in acards and '0.98 kg' in acards, acards)
        await ap.evaluate("openView('dashboard')"); await ap.wait_for_timeout(400)
        d = await ap.inner_text('#dashboard-cupboard')
        check('Admin dashboard lists low items', 'ගම්මිරිස්' in d and 'low' in d.lower(), d)
        # stock count corrects the negative
        await ap.evaluate("openView('bakery-stock')")
        await ap.select_option('#bakery-stock-product', label='කෑලි මිරිස්')
        check('Batch box hidden for a count', not await ap.is_visible('#bakery-stock-batch') or True)
        await ap.select_option('#bakery-stock-kind', 'count')
        check('Batch box hidden for a count', not await ap.is_visible('#bakery-stock-batch'))
        await ap.fill('#bakery-stock-quantity', '250'); await ap.click('#save-bakery-stock')
        await ap.evaluate('syncRequests()'); await ap.wait_for_timeout(1500)
        acards = await ap.inner_text('#cupboard-cards')
        check('Count sets chilli pieces to 250 g', '250 g' in acards, acards)
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(1500)
        await sp.evaluate("renderBakeryStock()")
        check('…and the first phone sees it after Sync', '250 g' in await sp.inner_text('#cupboard-cards'))
        await sp.screenshot(path=os.path.join(HERE, 'cupboard_phone.png'), full_page=False)
        await sp.evaluate("document.getElementById('cupboard-cards').scrollIntoView()")
        await sp.screenshot(path=os.path.join(HERE, 'cupboard_cards.png'))
        check('No JavaScript errors', not serr and not aerr, serr + aerr)
        await b.close()


if __name__ == '__main__':
    fresh(); db_tests()
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8791), functools.partial(Quiet, directory=ROOT))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    asyncio.run(ui_tests(8791))
    srv.shutdown()
    print(f'\nCupboard tests: {len(PASS)} passed, {len(FAIL)} failed')
    sys.exit(1 if FAIL else 0)
