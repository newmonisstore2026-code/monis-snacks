#!/usr/bin/env python3
"""Store Request bills (from today's batch sheets, editable, printable) and the Admin change log."""
import asyncio, json, os, sys, threading, http.server, functools, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cupboard as T
from test_cupboard import check, sql, ADMIN, STAFF, TODAY
from playwright.async_api import async_playwright
HERE = os.path.dirname(os.path.abspath(__file__))


async def make_sheet(page, product, qty, batch):
    await page.evaluate("openView('work')"); await page.fill('#staff', 'Rajini')
    row = page.locator('#items .row').first
    await row.locator('select').select_option(product); await row.locator('input').fill(qty)
    await page.wait_for_timeout(200); await page.locator('#live input[type=text]').first.fill(batch)
    await page.evaluate("document.getElementById('request').requestSubmit()"); await page.wait_for_timeout(1500)


async def main(port):
    print('── Store request + change log')
    T.fresh()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        sp, serr = await T.phone(b, STAFF, 'maheesha', port)
        await sp.evaluate("window.print = () => { window.__printed = (window.__printed||0)+1; };")
        await make_sheet(sp, 'Patties', '100', 'PT-SR1')
        await make_sheet(sp, 'Samosa', '50', 'SM-SR1')
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(1500)
        await sp.evaluate("openView('store-request')"); await sp.wait_for_timeout(2000)
        check('Status shows 2 batch sheets not on a bill', '2 batch sheet(s) not on a bill' in await sp.inner_text('#sr-status'), await sp.inner_text('#sr-status'))
        await sp.click('#sr-new'); await sp.wait_for_timeout(300)
        rows = await sp.locator('#sr-items tbody tr').all_inner_texts()
        check('Bill filled with Main Stores items from both recipes', len(rows) >= 3 and '2 batch sheet(s)' in await sp.inner_text('#sr-from'), rows[:5])
        bakery_in = any('ගම්මිරිස්' in r for r in rows)
        check('Upper Bakery (cupboard) items are not on the store bill', not bakery_in)
        name = (await sp.locator('#sr-items tbody tr').first.locator('td').first.evaluate('x => x.firstChild.textContent')).strip()
        # change first qty, remove second, add an item
        q0 = sp.locator('#sr-items tbody tr').first.locator('input')
        old = await q0.input_value()
        await q0.fill(str(round(float(old) + 1, 3)))
        check('Changed quantity is highlighted', 'changed' in (await sp.locator('#sr-items tbody tr').first.get_attribute('class') or ''))
        n_before = await sp.locator('#sr-items tbody tr').count()
        await sp.locator('#sr-items tbody tr').nth(1).locator('button').last.click()
        await sp.fill('#sr-add-name', 'Sugar'); await sp.fill('#sr-add-qty', '3'); await sp.select_option('#sr-add-unit', 'kg'); await sp.click('#sr-add')
        check('Remove and add item work', await sp.locator('#sr-items tbody tr').count() == n_before)
        await sp.click('#sr-save')
        check('Two-step confirm', 'Confirm & save' in await sp.inner_text('#sr-confirm'))
        await sp.click('#sr-save'); await sp.wait_for_timeout(2500)
        bills = await sp.inner_text('#sr-bills')
        bill = re.search(r'SR\d{6}-[A-Z0-9]{4}', bills).group(0)
        check('Bill saved with number, maker and time', 'maheesha' in bills and TODAY in bills, bills)
        srv = json.loads(sql(f"select payload from snacks_private.store_requests where id = '{bill}'"))
        check('Server has the bill with recipe and requested qty', any(i['name'] == 'Sugar' and i['qty'] == 3 and i['recipe'] is None for i in srv['items'])
              and any(i['name'] == name and i['qty'] == round(float(old) + 1, 3) and i['recipe'] == float(old) for i in srv['items']), srv['items'][:3])
        check('No more "not on a bill" sheets', 'not on a bill' not in await sp.inner_text('#sr-status'))
        # print
        await sp.locator('.sr-bill', has_text=bill).locator('button', has_text='Print').click(); await sp.wait_for_timeout(300)
        sheet = await sp.inner_text('#sheet')
        check('Print: title, bill no, maker, 3 signatures, issued column',
              all(x in sheet for x in ('Request Ingredients from Main Stores', bill, 'maheesha', 'Checked by', 'Bakery Supervisor', 'Collected by', 'Issued')), sheet[:300])
        check('Print has a barcode', await sp.locator('#sheet canvas').count() == 1)
        await sp.emulate_media(media='print'); await sp.pdf(path=os.path.join(HERE, 'store_bill.pdf'), format='A4', print_background=True); await sp.emulate_media(media='screen')
        # edit later
        await sp.locator('.sr-bill', has_text=bill).locator('button', has_text='Edit').click()
        await sp.locator('#sr-items tbody tr', has_text='Sugar').locator('input').fill('2')
        await sp.click('#sr-save'); await sp.click('#sr-save'); await sp.wait_for_timeout(2500)
        check('Edit saved as version 2', sql(f"select version from snacks_private.store_requests where id = '{bill}'") == '2')
        # a later sheet goes to a new bill only
        await make_sheet(sp, 'Fish Cutlet', '50', 'FC-SR1')
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(1500)
        await sp.evaluate("openView('store-request')"); await sp.wait_for_timeout(2000)
        await sp.click('#sr-new'); await sp.wait_for_timeout(300)
        check('Later batch sheet → new bill with only that sheet', '1 batch sheet(s)' in await sp.inner_text('#sr-from'))
        await sp.click('#sr-cancel')
        # recipe change by admin directly in the database (as the app does through sync_recipe_catalog)
        sql("update snacks_private.recipe_catalog set recipes = recipes || $j$" + json.dumps({'Test Roll': {'base': 50, 'lines': [{'name': 'Flour', 'unit': 'g', 'amount': 500, 'source': 'store'}]}}) + "$j$::jsonb", ADMIN)
        sql("update snacks_private.recipe_catalog set recipes = recipes || $j$" + json.dumps({'Test Roll': {'base': 50, 'lines': [{'name': 'Flour', 'unit': 'g', 'amount': 550, 'source': 'store'}]}}) + "$j$::jsonb", ADMIN)
        # admin change log
        ap, aerr = await T.phone(b, ADMIN, 'thilina', port)
        await ap.evaluate("window.print = () => { window.__printed = (window.__printed||0)+1; };")
        await ap.evaluate('syncRequests()'); await ap.wait_for_timeout(1500)
        check('Change Log button only for Admin', await ap.is_visible('#changelog-tab') and not await sp.is_visible('#changelog-tab'))
        await ap.evaluate("openView('change-log')"); await ap.wait_for_timeout(3000)
        log = await ap.inner_text('#log-table')
        check('Log: recipe change with before → after', 'Recipe changed: Test Roll' in log and '500 g → 550 g' in log and 'thilina' in log, log[:500])
        check('Log: store bill created and changed by maheesha', f'Store request created: {bill}' in log and f'Store request changed: {bill}' in log and 'Sugar 3 → 2 kg' in log, log[:800])
        check('Log: batch sheets saved', 'Batch sheet saved: Patties × 100' in log)
        await ap.select_option('#log-kind', 'recipe')
        check('Filter by type', 'Store request' not in await ap.inner_text('#log-table'))
        await ap.click('#log-print')
        check('Log prints', 'Change Log' in await ap.inner_text('#sheet') and await ap.evaluate('window.__printed || 0') >= 1)
        await ap.screenshot(path=os.path.join(HERE, 'changelog_phone.png'))
        await sp.evaluate("openView('store-request')"); await sp.wait_for_timeout(800)
        await sp.screenshot(path=os.path.join(HERE, 'store_phone.png'))
        check('No JavaScript errors', not serr and not aerr, serr + aerr)
        await b.close()

if __name__ == '__main__':
  srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8795), functools.partial(T.Quiet, directory=os.environ.get('SNACKS_ROOT', T.ROOT)))
  threading.Thread(target=srv.serve_forever, daemon=True).start()
  asyncio.run(main(8795)); srv.shutdown()
  print(f'\nStore request tests: {len(T.PASS)} passed, {len(T.FAIL)} failed')
  sys.exit(1 if T.FAIL else 0)
