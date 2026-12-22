#!/usr/bin/env python3
"""Main Store link: read an SR bill by barcode, storekeeper approves (issued qty), Snacks shows Issued."""
import asyncio, json, os, sys, threading, http.server, functools, re, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cupboard as T
from test_cupboard import check, sql, ADMIN, STAFF, TODAY
from test_store import make_sheet
from playwright.async_api import async_playwright
SECRET = 'a' * 64


def bridge(fn, *args):
    return json.loads(sql(f"select public.{fn}(" + ', '.join(args) + ")"))


async def main(port):
    print('── Main Store link')
    T.fresh()
    # tests use their own bridge secret
    sql("create or replace function snacks_private.bridge_ok(bridge_secret text) returns boolean language sql stable as $$ select coalesce(length(bridge_secret)=64 and encode(extensions.digest(bridge_secret,'sha256'),'hex') = encode(extensions.digest(repeat('a',64),'sha256'),'hex'), false) $$")
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        sp, serr = await T.phone(b, STAFF, 'maheesha', port)
        await sp.evaluate("window.print = () => {};")
        await make_sheet(sp, 'Patties', '100', 'PT-BR1')
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(1500)
        await sp.evaluate("openView('store-request')"); await sp.wait_for_timeout(1500)
        await sp.click('#sr-new'); await sp.wait_for_timeout(300)
        await sp.click('#sr-save'); await sp.click('#sr-save'); await sp.wait_for_timeout(2500)
        bill = re.search(r'SR\d{6}-[A-Z0-9]{4}', await sp.inner_text('#sr-bills')).group(0)
        check('Bill shows "Waiting for Main Store"', 'Waiting for Main Store' in await sp.inner_text('#sr-bills'))
        # Main Store side
        try: bridge('snacks_store_bill', f"'{bill}'", "'wrong'"); ok = True
        except RuntimeError: ok = False
        check('Wrong bridge secret refused', not ok)
        r = bridge('snacks_store_bill', f"'{bill.lower()}'", f"'{SECRET}'")
        check('Main Store reads the bill by barcode (any case)', r['bill_no'] == bill and r['status'] == 'WAITING' and len(r['items']) >= 3 and r['made_by'] == 'maheesha', r)
        items = r['items']
        issued = [{'line': i['line'], 'qty': i['requested']} for i in items]
        issued[0]['qty'] = round(issued[0]['qty'] - 0.5, 3) if issued[0]['qty'] else 1
        key = str(uuid.uuid4())
        r = bridge('snacks_store_bill_issue', f"'{bill}'", f"'{SECRET}'", "$j$" + json.dumps(issued) + "$j$::jsonb", "'Indrani'", f"'{key}'")
        check('Storekeeper approves → ISSUED with name', r['status'] == 'ISSUED' and r['issued_by'] == 'Indrani')
        r2 = bridge('snacks_store_bill_issue', f"'{bill}'", f"'{SECRET}'", "$j$" + json.dumps(issued) + "$j$::jsonb", "'Indrani'", f"'{key}'")
        check('Same approval sent twice counts once', r2.get('duplicate') is True)
        try: bridge('snacks_store_bill_issue', f"'{bill}'", f"'{SECRET}'", "$j$" + json.dumps(issued) + "$j$::jsonb", "'Other'", f"'{uuid.uuid4()}'"); ok = True
        except RuntimeError as e: ok = 'already issued' not in str(e)
        check('A second, different approval is refused', not ok)
        try: bridge('snacks_store_bill_issue', f"'{bill}'", f"'{SECRET}'", "$j$[{\"line\":99,\"qty\":1}]$j$::jsonb", "'X'", f"'{uuid.uuid4()}'"); ok = True
        except RuntimeError: ok = False
        check('Unknown line refused', not ok)
        log = sql("select summary from snacks_private.change_log where summary like 'Store request issued%'")
        check('Change log: issued by Indrani with the difference', 'by Indrani' in log and '→' in log, log)
        # Snacks phone shows it
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(2000)
        await sp.evaluate("renderStoreRequests()")
        card = await sp.inner_text('#sr-bills')
        check('Snacks shows ✓ Issued by Main Store · Indrani', '✓ Issued by Main Store' in card and 'Indrani' in card, card)
        check('Edit hidden after issue', not await sp.locator('.sr-bill', has_text=bill).locator('button', has_text='Edit').is_visible())
        await sp.locator('.sr-bill', has_text=bill).locator('button', has_text='Print').click(); await sp.wait_for_timeout(300)
        sheet = await sp.inner_text('#sheet')
        check('Print fills the Issued column and names the storekeeper', 'Issued by Main Store: Indrani' in sheet and str(issued[0]['qty']).rstrip('0').rstrip('.') in sheet, sheet[:400])
        # an issued bill cannot be changed from Snacks (server refuses)
        try: sql("select public.snacks_store_requests(current_date, $j$" + json.dumps([{'id': bill, 'items': [{'name': 'X', 'unit': 'g', 'recipe': None, 'qty': 1}], 'requestIds': [], 'note': ''}]) + "$j$::jsonb)", STAFF); ok = True
        except RuntimeError as e: ok = 'already issued' not in str(e)
        check('Server refuses changes to an issued bill', not ok)
        check('anon can only use the bridge with the secret; authenticated cannot', sql("select has_function_privilege('authenticated','public.snacks_store_bill_issue(text,text,jsonb,text,text)','execute')") == 'f')
        check('No JavaScript errors', not serr, serr)
        await b.close()

srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8796), functools.partial(T.Quiet, directory=os.environ.get('SNACKS_ROOT', T.ROOT)))
threading.Thread(target=srv.serve_forever, daemon=True).start()
asyncio.run(main(8796)); srv.shutdown()
print(f'\nMain Store link tests: {len(T.PASS)} passed, {len(T.FAIL)} failed')
sys.exit(1 if T.FAIL else 0)
