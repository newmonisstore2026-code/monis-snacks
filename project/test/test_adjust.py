#!/usr/bin/env python3
"""Stock Adjustment tab tests (real snacks_stock_adjust on local Postgres + admin and staff phones)."""
import asyncio, json, os, sys, threading, http.server, functools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cupboard as T
from test_cupboard import check, sql, ADMIN, STAFF, TODAY
from playwright.async_api import async_playwright
SHOTS = os.environ.get('SHOTS', '/tmp')
KEY = 'R1#PS1037'


def adj(uid, **c):
    ch = "$j$" + json.dumps(c) + "$j$::jsonb" if c else 'null'
    return json.loads(sql(f"select public.snacks_stock_adjust('{TODAY}'::date, {ch})", uid))


def refused(name, uid, **c):
    try: adj(uid, **c); ok = True
    except RuntimeError: ok = False
    check('Refused: ' + name, not ok)


def seed():
    T.fresh()
    req = {'id': 'R1', 'date': TODAY, 'createdAt': '2026-01-01T00:00:00Z', 'staff': ['Rajini'], 'enteredBy': 'maheesha', 'products': [
        {'name': 'Patties', 'quantity': 175, 'batchNumber': 'PS1037', 'expiryDate': '', 'lines': []},
        {'name': 'Fish Rolls', 'quantity': 150, 'batchNumber': 'FR1508', 'expiryDate': '', 'lines': []}]}
    sql("insert into snacks_private.requests(request_id,payload,received_by) values ('R1', $j$" + json.dumps(req) + f"$j$::jsonb, '{STAFF}')")


def db_tests():
    print('── Database rules')
    seed()
    refused('staff', STAFF, id='adj00001', kind='remove', key=KEY, qty=1, reason='Wrong entry')
    try: sql(f"select public.snacks_stock_adjust('{TODAY}', null)", STAFF); ok = True
    except RuntimeError: ok = False
    check('Staff cannot even read through the admin function', not ok)
    good = dict(id='adj00002', kind='remove', key=KEY, qty=100, reason='Wrong entry')
    r = adj(ADMIN, **good); adj(ADMIN, **good)
    check('Same adjustment sent twice counts once', sql('select count(*) from snacks_private.stock_adjustments') == '1')
    a = r['adjustments'][0]
    check('Batch number, reason, who and time come back', a['batch'] == 'PS1037' and a['_by'] == 'thilina' and a['_at'].startswith(TODAY) and a['reason'] == 'Wrong entry', a)
    refused('more than what is left (75)', ADMIN, id='adj00003', kind='remove', key=KEY, qty=76, reason='Wrong entry')
    adj(ADMIN, id='adj00004', kind='remove', key=KEY, qty=75, reason='Wrong entry')
    refused('empty batch', ADMIN, id='adj00005', kind='remove', key=KEY, qty=1, reason='Wrong entry')
    refused('no reason', ADMIN, id='adj00006', kind='add', key=KEY, qty=1, reason=' ')
    refused('zero', ADMIN, id='adj00007', kind='add', key=KEY, qty=0, reason='Recount')
    refused('fraction', ADMIN, id='adj00008', kind='add', key=KEY, qty=1.5, reason='Recount')
    refused('unknown batch', ADMIN, id='adj00009', kind='add', key='R9#X', qty=1, reason='Recount')
    refused('new batch with a used number', ADMIN, id='adj00010', kind='add', key='', product='Patties', batch='ps1037', qty=5, reason='Recount')
    adj(ADMIN, id='adj00011', kind='add', key='', product='Rose', batch='RO1', qty=30, reason='Not entered before')
    adj(ADMIN, id='adj00012', kind='remove', key='ADJ-adj00011', qty=10, reason='Recount')
    refused('added batch below zero', ADMIN, id='adj00013', kind='remove', key='ADJ-adj00011', qty=21, reason='Recount')
    check('Adjusted batch numbers count as taken', json.loads(sql("select public.snacks_batch_numbers_taken(array['ro1','zz'])", STAFF)) == ['RO1'])
    check('Change log has every adjustment', sql("select count(*) from snacks_private.change_log where kind='adjust' and summary like '%batch%'") == '4')
    check('anon cannot run it', sql("select has_function_privilege('anon','public.snacks_stock_adjust(date,jsonb)','execute')") == 'f')
    check('No table access for phones', sql("select has_table_privilege('authenticated','snacks_private.stock_adjustments','select')") == 'f')
    sql("select public.reset_snacks_requests(1, 'RESET')", ADMIN)
    check('Master Reset archives them', sql("select (select count(*) from snacks_private.stock_adjustments) || '/' || (select count(*) from snacks_private.archived_stock_adjustments)") == '0/4')
    T.subprocess.run(T.PG + ['-f', os.path.join(T.HERE, '../2026-12-24-stock-adjustment.sql')], check=True, capture_output=True)
    check('SQL can be run again', True)


async def ui_tests(port):
    print('── Phones')
    seed()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        sp, serr = await T.phone(b, STAFF, 'maheesha', port)
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(1200)
        await sp.evaluate("openView('stock-adjust')")
        check('Staff: tab hidden and cannot be opened', await sp.locator('#adjust-tab').is_hidden() and await sp.locator('#stock-adjust').is_hidden())
        ap, aerr = await T.phone(b, ADMIN, 'thilina', port)
        await ap.evaluate('syncRequests()'); await ap.wait_for_timeout(1500)
        check('Admin: tab visible', await ap.locator('#adjust-tab').is_visible())
        await ap.click('#adjust-tab'); await ap.wait_for_timeout(2500)
        card = ap.locator('#adj-batches .sr-bill', has_text='PS1037')
        check('Batches of the day are listed', '175' in await card.inner_text())
        await card.locator('button', has_text='Remove').click()
        check('Remove fills the whole quantity', await ap.input_value('#adj-qty') == '175')
        await ap.click('#adj-save'); await ap.wait_for_timeout(300)
        check('Nothing saved without a reason', sql('select count(*) from snacks_private.stock_adjustments') == '0')
        await ap.fill('#adj-qty', '176'); await ap.select_option('#adj-reason', 'Wrong entry'); await ap.evaluate("document.getElementById('adj-form').noValidate=true"); await ap.click('#adj-save')
        check('More than left is refused on the phone', '175' in await ap.inner_text('#adj-confirm'))
        await ap.fill('#adj-qty', '175'); await ap.click('#adj-save'); await ap.wait_for_timeout(300)
        check('Two-step confirm', 'Tap again' in await ap.inner_text('#adj-confirm') and sql('select count(*) from snacks_private.stock_adjustments') == '0')
        await ap.screenshot(path=SHOTS + '/adjust_form.png')
        os.environ['ADJ_LOSE_REPLY'] = '1'
        await ap.click('#adj-save'); await ap.wait_for_timeout(2500)
        check('Lost reply: asks to try again', await ap.inner_text('#adj-save') == 'Try again' and await ap.locator('#adj-qty').is_disabled())
        await ap.click('#adj-save'); await ap.wait_for_timeout(2500)
        check('…and is counted once', sql("select count(*) || ':' || sum(qty) from snacks_private.stock_adjustments") == '1:175' and await ap.locator('#adj-form').is_hidden())
        check('Batch now 0, Remove off', await card.locator('button', has_text='Remove').is_disabled())
        await ap.click('#adj-new'); await ap.fill('#adj-product', 'Rose'); await ap.fill('#adj-batch', 'fr1508'); await ap.fill('#adj-qty', '40')
        await ap.click('#adj-save'); await ap.click('#adj-save'); await ap.wait_for_timeout(2500)
        check('Used batch number: clear message, form stays', 'already used' in await ap.inner_text('#adj-confirm'), await ap.inner_text('#adj-confirm'))
        await ap.fill('#adj-batch', 'ro01'); await ap.click('#adj-save'); await ap.click('#adj-save'); await ap.wait_for_timeout(2500)
        log = await ap.inner_text('#adj-log')
        check('Missing batch added and in the log', 'Rose' in log and 'RO01' in log and 'PS1037' in log and 'thilina' in log, log)
        await ap.evaluate("document.getElementById('stock-adjust').scrollIntoView()"); await ap.screenshot(path=SHOTS + '/adjust_list.png', full_page=True)
        await sp.evaluate("openView('daily-production')"); await sp.wait_for_timeout(2500)
        check('Staff Daily Production total 150 + 40 = 190', '190' in await sp.inner_text('#daily-status'), await sp.inner_text('#daily-status'))
        row = sp.locator('#daily-table tbody tr', has_text='PS1037')
        check('Adjusted batch explained, not editable by staff', 'Adjusted −175 by thilina' in await row.inner_text() and await row.locator('button').count() == 0, await row.inner_text())
        check('Print sheet has it too', '190' in await sp.text_content('#sheet') and 'Adjusted −175' in await sp.text_content('#sheet'))
        await ap.evaluate("openView('change-log')"); await ap.wait_for_timeout(2500)
        await ap.select_option('#log-kind', 'adjust')
        check('Change Log filter shows both', '2 change' in await ap.inner_text('#log-status') and 'Stock adjustment' in await ap.inner_text('#log-table'))
        check('No JavaScript errors', not serr and not aerr, serr + aerr)
        await b.close()


if __name__ == '__main__':
    db_tests()
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8797), functools.partial(T.Quiet, directory=T.ROOT))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    asyncio.run(ui_tests(8797)); srv.shutdown()
    print(f'\nStock adjustment tests: {len(T.PASS)} passed, {len(T.FAIL)} failed')
    sys.exit(1 if T.FAIL else 0)
