#!/usr/bin/env python3
"""The Admin deletes a Store Request bill that Main Stores has not issued."""
import asyncio, json, os, sys, threading, http.server, functools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cupboard as T
from test_cupboard import check, sql, ADMIN, STAFF, TODAY
from test_store_items import refused
from playwright.async_api import async_playwright
SECRET = 'a' * 64
L = {'name': 'පිටි', 'unit': 'kg', 'recipe': 1, 'qty': 1}


def bill(no, uid=STAFF, reqs=(), **k):
    return json.loads(sql(f"select public.snacks_store_requests('{TODAY}', $j${json.dumps([{'id': no, 'items': [{**L, **k}], 'requestIds': list(reqs), 'note': ''}])}$j$::jsonb)", uid))['bills']


dele = lambda no, uid=ADMIN, why='Trial': f"select public.snacks_store_delete('{no}', '{why}')"
issue = lambda no: f"select public.snacks_store_bill_issue('{no}', '{SECRET}', '[{{\"line\":1,\"qty\":1}}]'::jsonb, 'keeper', '{'a1b2c3d4' * 4}')"


def db_tests():
    print('── Database rules'); sql("create or replace function snacks_private.bridge_ok(bridge_secret text) returns boolean language sql stable as $$ select bridge_secret = repeat('a',64) $$")
    A, B, C = 'SR261230-DELA', 'SR261230-DELB', 'SR261230-DELC'; bill(A), bill(B), bill(C)
    check('Staff cannot delete', refused(dele(A), STAFF)); check('A reason is required', refused(dele(A, why='  '), ADMIN)); sql(dele(A), ADMIN)
    check('Deleted bill leaves the list', [b['id'] for b in bill(B)] == [B, C]); check('Main Stores cannot load it', refused(f"select public.snacks_store_bill('{A}', '{SECRET}')"))
    r = [b['id'] for b in bill(A, qty=5)]; check('A late change from another phone does not bring it back', r == [B, C] and sql(f"select payload->'items'->0->>'qty' from snacks_private.store_requests where id='{A}'") == '1', r)
    check('Deleting twice is one record', json.loads(sql(dele(A), ADMIN)).get('duplicate') and sql("select count(*) from snacks_private.change_log where summary like 'Store request deleted%Trial'") == '1'); check('The bill is kept in the Change Log', json.loads(sql("select detail from snacks_private.change_log where summary like 'Store request deleted%'"))['items'][0]['name'] == 'පිටි')
    sql(issue(B)); check('An issued bill cannot be deleted', refused(dele(B), ADMIN)); sql(dele(C), ADMIN); sql(issue(C)); check('Goods given at the same moment: the bill counts again', [b['id'] for b in bill(B)] == [B, C])
    check('Not open without a sign-in; Main Stores access as before', [sql(f"select has_function_privilege('{r}','public.{f}','execute')") for r, f in (('anon', 'snacks_store_delete(text,text)'), ('anon', 'snacks_store_bill(text,text)'), ('authenticated', 'snacks_store_bill(text,text)'), ('anon', 'snacks_store_bill_issue(text,text,jsonb,text,text)'), ('authenticated', 'snacks_store_bill_issue(text,text,jsonb,text,text)'))] == ['f', 't', 'f', 't', 'f'])
    sql("delete from snacks_private.store_requests; delete from snacks_private.change_log")


async def main(port):
    T.fresh(); db_tests(); print('── Phones (headless Chrome)')
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome'); ap, e1 = await T.phone(b, ADMIN, 'thilina', port); sp, e2 = await T.phone(b, STAFF, 'maheesha', port); A = 'SR261230-UIAA'
        sheet = {'id': '20261230-SHEET0000001', 'date': TODAY, 'createdAt': TODAY + 'T03:00:00.000Z', 'products': [{'name': 'x', 'qty': 5, 'lines': [{'name': 'පිටි', 'unit': 'kg', 'amount': 1, 'source': 'store'}]}]}
        sql(f"insert into snacks_private.requests(request_id,payload,received_by) values ('{sheet['id']}', $j${json.dumps(sheet)}$j$::jsonb, '{STAFF}')"); bill(A, reqs=[sheet['id']])
        for x in (ap, sp): await x.evaluate("window.print=()=>{}; openView('store-request')")
        await ap.wait_for_timeout(3000); card = ap.locator('.sr-bill', has_text=A); check('Admin sees Delete, staff do not', await card.locator('text=Delete').count() == 1 and await sp.locator('.sr-bill', has_text=A).count() == 1 and await sp.locator('.sr-bill >> text=Delete').count() == 0)
        await card.locator('text=Delete').click(); go = card.locator('.sr-panel button').first; await go.click(); check('Reason is asked for', 'Write the reason' in await card.inner_text()); await card.locator('.sr-panel input').fill('Trial'); await go.click(); check('One tap is not enough', sql("select count(*) from snacks_private.store_requests where deleted_at is null") == '1'); await ap.screenshot(path='/tmp/sr_delete.png', full_page=True)
        await go.click(); await ap.wait_for_timeout(2500); check('Bill is gone and its batch sheet can go on a new bill', await ap.locator('.sr-bill').count() == 0 and '1 batch sheet(s) not on a bill yet' in await ap.inner_text('#sr-status'), await ap.inner_text('#sr-status'))
        bill('SR261230-UIBB'); await ap.evaluate('syncDaily()'); await ap.wait_for_timeout(2000); sql(issue('SR261230-UIBB')); card = ap.locator('.sr-bill', has_text='UIBB'); await card.locator('text=Delete').click(); go = card.locator('.sr-panel button').first; await card.locator('.sr-panel input').fill('x'); await go.click(); await go.click(); await ap.wait_for_timeout(1000)
        check('Issued a moment ago: refused, and it says why', 'already issued' in await card.inner_text() or 'Issued by Main Store' in await card.inner_text(), await card.inner_text()); check('No JavaScript errors', not e1 and not e2, (e1 + e2)[:3]); await b.close()
    print(f'\nStore bill delete tests: {len(T.PASS)} passed, {len(T.FAIL)} failed'); return len(T.FAIL)


if __name__ == '__main__':
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(T.Quiet, directory=T.ROOT)); threading.Thread(target=srv.serve_forever, daemon=True).start()
    sys.exit(1 if asyncio.run(main(srv.server_address[1])) else 0)
