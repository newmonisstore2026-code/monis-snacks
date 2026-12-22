#!/usr/bin/env python3
"""Master Reset clears requests, cupboard stock (to 0, items kept) and Daily Production edits."""
import asyncio, json, os, sys, threading, http.server, functools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cupboard as T
from test_cupboard import check, sql, ADMIN, STAFF, TODAY
from playwright.async_api import async_playwright


async def main(port):
    print('── Master Reset')
    T.fresh()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        sp, serr = await T.phone(b, STAFF, 'maheesha', port)
        await sp.evaluate("openView('bakery-stock')")
        await sp.select_option('#bakery-stock-product', label='ගම්මිරිස්')
        await sp.select_option('#bakery-stock-kind', 'in'); await sp.fill('#bakery-stock-quantity', '500'); await sp.click('#save-bakery-stock')
        await sp.select_option('#bakery-low-product', label='ගම්මිරිස් (g)'); await sp.fill('#bakery-low-amount', '100'); await sp.click('#bakery-low-form button')
        await sp.evaluate("openView('work')"); await sp.fill('#staff', 'Rajini')
        row = sp.locator('#items .row').first
        await row.locator('select').select_option('Patties'); await row.locator('input').fill('50')
        await sp.wait_for_timeout(200); await sp.locator('#live input[type=text]').first.fill('PT-T1')
        await sp.evaluate("document.getElementById('request').requestSubmit()"); await sp.wait_for_timeout(2000)
        await sp.evaluate("openView('daily-production')"); await sp.wait_for_timeout(1500)
        await sp.locator('#daily-table tbody tr', has_text='Patties').locator('button').click()
        await sp.fill('#daily-edit-qty', '45'); await sp.click('#daily-edit button:not([type=button])'); await sp.wait_for_timeout(2000)
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(1500)
        before = sql("select count(*) from snacks_private.events31 where body->>'type'='movement'")
        check('Trial data on the server (refill + production use)', int(before) >= 2, before)
        # an offline trial entry on the staff phone that never synced
        await sp.context.set_offline(True)
        await sp.evaluate("openView('bakery-stock')")
        await sp.select_option('#bakery-stock-product', label='ගම්මිරිස්')
        await sp.select_option('#bakery-stock-kind', 'in'); await sp.fill('#bakery-stock-quantity', '99'); await sp.click('#save-bakery-stock')
        await sp.wait_for_timeout(300)
        # admin resets
        ap, aerr = await T.phone(b, ADMIN, 'thilina', port)
        await ap.evaluate('syncRequests()'); await ap.wait_for_timeout(1500)
        await ap.evaluate("openView('saved')"); await ap.wait_for_timeout(300)
        check('Reset panel explains the cupboard goes to 0', '0 වෙනවා' in await ap.text_content('#reset-panel') and 'cupboard stock' in await ap.text_content('#reset-submit'))
        await ap.evaluate("document.getElementById('reset-panel').open = true; document.getElementById('reset-panel').dispatchEvent(new Event('toggle'))")
        await ap.wait_for_timeout(1000)
        await ap.fill('#reset-confirm', 'RESET'); await ap.click('#reset-submit'); await ap.wait_for_timeout(2500)
        st = await ap.text_content('#reset-status')
        check('Reset message says items → 0', 'Cupboard:' in st and '→ 0' in st, st)
        check('Requests archived', sql('select count(*) from snacks_private.requests') == '0' and sql('select count(*) from snacks_private.archived_requests') != '0')
        check('Stock entries archived, one zero count per item', sql("select count(*) from snacks_private.archived_events31") == before and
              sql("select count(*) from snacks_private.events31 where body->>'type'='movement'") == sql("select count(distinct body->>'key') from snacks_private.events31 where body->>'type'='ingredient'"))
        check('Daily Production edits archived', sql('select count(*) from snacks_private.production_edits') == '0' and sql('select count(*) from snacks_private.archived_production_edits') == '1')
        check('Items and warning level kept', sql("select count(*) from snacks_private.events31 where body->>'type'='ingredient' and body#>>'{item,low}'='100000'") == '1')
        await ap.evaluate("openView('bakery-stock')"); await ap.wait_for_timeout(500)
        cards = await ap.inner_text('#cupboard-cards')
        check('Admin phone: pepper now 0 g', '0 g' in cards and '500' not in cards, cards)
        # staff phone comes back online: its unsent trial entry is dropped, it sees 0
        await sp.context.set_offline(False); await sp.evaluate("window.dispatchEvent(new Event('online'))")
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(2500)
        await sp.evaluate("renderBakeryStock()")
        scards = await sp.inner_text('#cupboard-cards')
        check('Staff phone: offline trial entry dropped, shows 0 g', '0 g' in scards and '99' not in scards, scards)
        check('…and it never reached the server', sql("select count(*) from snacks_private.events31 where body#>>'{entry,amount}'='99000'") == '0')
        hist = await sp.text_content('#bakery-stock-entries')
        check('History shows "Master reset"', 'Master reset' in hist, hist[:200])
        await sp.evaluate("openView('daily-production')"); await sp.wait_for_timeout(1500)
        check('Daily Production empty after reset', 'No batch sheets' in await sp.inner_text('#daily-status'))
        # new work after the reset counts normally
        await sp.evaluate("openView('bakery-stock')")
        await sp.select_option('#bakery-stock-product', label='ගම්මිරිස්')
        await sp.select_option('#bakery-stock-kind', 'in'); await sp.fill('#bakery-stock-quantity', '300'); await sp.click('#save-bakery-stock')
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(2000); await sp.evaluate("renderBakeryStock()")
        check('Refill after reset counts from 0 → 300 g', '300 g' in await sp.inner_text('#cupboard-cards'))
        check('No JavaScript errors', not serr and not aerr, serr + aerr)
        await b.close()

srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8794), functools.partial(T.Quiet, directory=os.environ.get('SNACKS_ROOT', T.ROOT)))
threading.Thread(target=srv.serve_forever, daemon=True).start()
asyncio.run(main(8794)); srv.shutdown()
print(f'\nMaster reset tests: {len(T.PASS)} passed, {len(T.FAIL)} failed')
sys.exit(1 if T.FAIL else 0)
