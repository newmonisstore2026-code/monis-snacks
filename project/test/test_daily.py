#!/usr/bin/env python3
"""Daily Production tab tests (real snacks_daily_production on local Postgres + two phones)."""
import asyncio, json, os, sys, threading, http.server, functools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cupboard as T
from test_cupboard import check, sql, ADMIN, STAFF, TODAY
from playwright.async_api import async_playwright
HERE = os.path.dirname(os.path.abspath(__file__))


def daily(uid, day, changes):
    return json.loads(sql("select public.snacks_daily_production($j$" + day + "$j$::date, $j$" + json.dumps(changes) + "$j$::jsonb)", uid))


def db_tests():
    print('── Database rules')
    T.fresh()
    req = {'id': 'R1', 'date': TODAY, 'staff': ['Rajini'], 'enteredBy': 'maheesha', 'products': [{'name': 'Rolls', 'quantity': 50, 'batchNumber': 'RL-1', 'expiryDate': '', 'lines': []}]}
    sql("insert into snacks_private.requests(request_id,payload,received_by) values ('R1', $j$" + json.dumps(req) + f"$j$::jsonb, '{STAFF}')")
    r = daily(ADMIN, TODAY, [])
    check('Every member sees the day\'s batch sheets', len(r['requests']) == 1 and r['edits'] == {})
    r = daily(STAFF, TODAY, [{'id': 'e0000001', 'key': 'R1#RL-1', 'quantity': 48, 'mfd': TODAY, 'exp': '', 'staff': 'Rajini', 'note': '2 broken'}])
    e = r['edits'].get('R1#RL-1', {})
    check('Correction saved with who and server time', e.get('quantity') == 48 and e.get('_by') == 'maheesha' and e.get('_at', '').startswith(TODAY), e)
    r = daily(STAFF, TODAY, [{'id': 'e0000001', 'key': 'R1#RL-1', 'quantity': 48, 'mfd': TODAY, 'exp': '', 'staff': 'Rajini', 'note': '2 broken'}])
    check('Same change sent twice is saved once', sql("select count(*) from snacks_private.production_edits") == '1')
    for bad, why in (({'quantity': -1}, 'negative qty'), ({'mfd': ''}, 'no MFD'), ({'exp': '2000-01-01'}, 'EXP before MFD'), ({'quantity': 'x'}, 'text qty')):
        c = {'id': 'bad' + why.replace(' ', '')[:20], 'key': 'R1#RL-1', 'quantity': 1, 'mfd': TODAY, 'exp': '', 'staff': '', 'note': ''}; c.update(bad)
        try: daily(STAFF, TODAY, [c]); ok = True
        except RuntimeError: ok = False
        check(f'Refused: {why}', not ok)
    try: sql("select public.snacks_daily_production(current_date, '[]')", '00000000-0000-0000-0000-0000000000ff'); ok = True
    except RuntimeError: ok = False
    check('Non-member refused', not ok)
    check('anon cannot run it', sql("select has_function_privilege('anon','public.snacks_daily_production(date,jsonb)','execute')") == 'f')


async def ui_tests(port):
    print('── Phones')
    T.fresh()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        sp, serr = await T.phone(b, STAFF, 'maheesha', port)
        await sp.add_init_script("window.print = () => { window.__printed = (window.__printed||0)+1; };")
        for prod, qty, batch in (('Patties', '50', 'RL-1222'), ('Fish Cutlet', '50', 'CT-1222'), ('Samosa', '40', 'SM-1222')):
            await sp.evaluate("openView('work')")
            await sp.fill('#staff', 'Rajini')
            row = sp.locator('#items .row').first
            await row.locator('select').select_option(prod); await row.locator('input').fill(qty)
            await sp.wait_for_timeout(200)
            await sp.locator('#live input[type=text]').first.fill(batch)
            await sp.evaluate("document.getElementById('request').requestSubmit()"); await sp.wait_for_timeout(1500)
        await sp.evaluate("openView('daily-production')"); await sp.wait_for_timeout(2000)
        txt = await sp.inner_text('#daily-production')
        check('Today\'s batch sheets appear automatically', all(x in txt for x in ('Patties', 'Fish Cutlet', 'Samosa', 'RL-1222', 'CT-1222', 'SM-1222')), txt[:400])
        check('Chart and total (50+50+40 = 140)', '140' in await sp.inner_text('#daily-status') and await sp.locator('.daily-bar').count() == 3)
        check('MFD = production date, made by = staff', TODAY in txt and 'Rajini' in txt)
        # edit Rolls quantity + expiry
        await sp.locator('#daily-table tbody tr', has_text='Patties').locator('button').click()
        await sp.fill('#daily-edit-qty', '47'); await sp.fill('#daily-edit-exp', '2026-12-25'); await sp.fill('#daily-edit-note', '3 broken')
        await sp.click('#daily-edit button:not([type=button])'); await sp.wait_for_timeout(2500)
        row = await sp.inner_text('#daily-table tbody tr:has-text("Patties")')
        check('Edited row shows new qty, old qty and who', '47' in row and 'was 50' in row and 'maheesha' in row and '3 broken' in row, row)
        check('Edit reached the server', sql("select edit->>'quantity' from snacks_private.production_edits") == '47')
        check('Total now 137', '137' in await sp.inner_text('#daily-status'))
        # second phone (admin) sees all, including the edit
        ap, aerr = await T.phone(b, ADMIN, 'thilina', port)
        await ap.evaluate("window.print = () => { window.__printed = (window.__printed||0)+1; };")
        await ap.evaluate("openView('daily-production')"); await ap.wait_for_timeout(2500)
        atxt = await ap.inner_text('#daily-production')
        check('Another phone sees the same table and the correction', all(x in atxt for x in ('RL-1222', 'CT-1222', 'SM-1222', '47', '2026-12-25', '137')), atxt[:400])
        # print
        await ap.click('#daily-print'); await ap.wait_for_timeout(300)
        sheet = await ap.inner_text('#sheet')
        check('A4 print has the table, total and signatures', all(x in sheet for x in ('Daily Production', TODAY, 'RL-1222', '137', 'Checked by')) and await ap.evaluate('window.__printed || 0') >= 1, sheet[:300])
        await ap.emulate_media(media='print')
        await ap.pdf(path=os.path.join(HERE, 'daily_print.pdf'), format='A4', print_background=True)
        await ap.emulate_media(media='screen')
        # offline edit is kept and sent later
        await ap.context.set_offline(True)
        await ap.locator('#daily-table tbody tr', has_text='Samosa').locator('button').click()
        await ap.fill('#daily-edit-qty', '42'); await ap.click('#daily-edit button:not([type=button])'); await ap.wait_for_timeout(500)
        check('Offline edit kept on the phone', 'not synced' in await ap.inner_text('#daily-table tbody tr:has-text("Samosa")'))
        await ap.context.set_offline(False); await ap.evaluate("window.dispatchEvent(new Event('online'))")
        await ap.evaluate('syncRequests()'); await ap.wait_for_timeout(2500)
        check('…and sent when back online', sql("select count(*) from snacks_private.production_edits where edit->>'quantity'='42'") == '1')
        await sp.evaluate("openView('daily-production')"); await sp.wait_for_timeout(300)
        await sp.evaluate("window.scrollTo(0,0)"); await sp.evaluate("document.getElementById('daily-production').scrollIntoView()")
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(2500)
        await sp.screenshot(path=os.path.join(HERE, 'daily_phone.png'), full_page=False)
        check('No JavaScript errors', not serr and not aerr, serr + aerr)
        await b.close()


if __name__ == '__main__':
    db_tests()
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8793), functools.partial(T.Quiet, directory=os.environ.get('SNACKS_ROOT', T.ROOT)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    asyncio.run(ui_tests(8793)); srv.shutdown()
    print(f'\nDaily production tests: {len(T.PASS)} passed, {len(T.FAIL)} failed')
    sys.exit(1 if T.FAIL else 0)
