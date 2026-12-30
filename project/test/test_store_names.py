#!/usr/bin/env python3
"""Store Request bill: correct an ingredient name for every recipe, price an item that Main Stores does not have, clear save step."""
import asyncio, json, os, sys, threading, http.server, functools, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cupboard as T
from test_cupboard import check, sql, ADMIN, STAFF, TODAY
from test_store_items import refused, bill
from playwright.async_api import async_playwright
SECRET = 'a' * 64
ITEMS = [('N1', 'Onion', 'ලූනුලූනු', 'kg'), ('F1', 'Wheat flour', 'තිරිඟු පිටි', 'kg'), ('C1', 'Carrot', 'කැරට්', 'kg')]
names = lambda uid=STAFF: json.loads(sql('select public.snacks_store_items()', uid))


def db_tests():
    print('── Database rules')
    sql("insert into recipe_private.store_items(item_id,en,si,unit,price) values " + ','.join(f"('{a}','{b}','{c}','{d}',123.45)" for a, b, c, d in ITEMS))
    sql("create or replace function snacks_private.bridge_ok(bridge_secret text) returns boolean language sql stable as $$ select bridge_secret = repeat('a',64) $$")
    L = lambda name, **k: {'name': name, 'unit': 'kg', 'recipe': 1, 'qty': 1, **k}
    bill(STAFF, [L('රට ලූනු', was=['රට ළූණු'])], 'SR261230-STAF')
    check('Staff correction stays on that bill', names()['names'] == {} and 'රට ලූනු' in sql("select payload::text from snacks_private.store_requests where id='SR261230-STAF'"))
    bill(ADMIN, [L('රට ලූණු', was=['රට ළූණු'])], 'SR261230-ADM1'); check('Admin correction is for every phone', names()['names'] == {'රට ළූණු': 'රට ලූණු'}, names()['names'])
    check('The old name is not kept on the bill', '"was"' not in sql("select payload::text from snacks_private.store_requests where id='SR261230-ADM1'"))
    n = sql("select count(*) from snacks_private.change_log"); bill(ADMIN, [L('රට ලූණු', was=['රට ළූණු'])], 'SR261230-ADM1'); check('Same bill sent again changes nothing', n == sql("select count(*) from snacks_private.change_log"))
    bill(ADMIN, [L('B onion', was=['රට ලූණු'])], 'SR261230-ADM2'); check('Corrected again: older names follow', names()['names'] == {'රට ළූණු': 'B onion', 'රට ලූණු': 'B onion'}, names()['names'])
    bill(ADMIN, [L('රට ළූණු', was=['B onion'])], 'SR261230-ADM3'); check('Changed back: no name points at itself', names()['names'] == {'රට ලූණු': 'රට ළූණු', 'b onion': 'රට ළූණු'}, names()['names'])
    bill(STAFF, [L('රතු ළූණු', newItem=True, priceUnit='kg', price=480)], 'SR261230-NEW1'); r = names()['newItems']
    check('New item with its price is kept', r == {'රතු ළූණු': {'unit': 'kg', 'priced': True, 'price': 480}}, r)
    sql("insert into auth.users(id) values ('00000000-0000-0000-0000-00000000000c'); insert into snacks_private.sync_members values ('00000000-0000-0000-0000-00000000000c','staff','dewni')")
    check('Admin sees the price, other staff only that there is one', names(ADMIN)['newItems']['රතු ළූණු']['price'] == 480 and names('00000000-0000-0000-0000-00000000000c')['newItems'] == {'රතු ළූණු': {'unit': 'kg', 'priced': True}})
    check('Price is not on the bill and Main Stores prices are not in the list', '480' not in sql("select payload::text from snacks_private.store_requests where id='SR261230-NEW1'") and '123.45' not in json.dumps(names(ADMIN)))
    bill('00000000-0000-0000-0000-00000000000c', [L('රතු ළූණු', newItem=True, priceUnit='kg', price=None)], 'SR261230-NEW2'); check('An empty price does not wipe the known one', names(ADMIN)['newItems']['රතු ළූණු']['price'] == 480)
    q = lambda **k: "select public.snacks_store_requests('%s', $j$%s$j$::jsonb)" % (TODAY, json.dumps([{'id': 'SR261230-BADD', 'items': [L('x', newItem=True, **{'priceUnit': 'kg', 'price': 5, **k})]}]))
    check('Bad price or unit is refused', refused(q(price=-1), STAFF) and refused(q(price='5'), STAFF) and refused(q(priceUnit='box'), STAFF) and refused(q(price=1e9), STAFF))
    v = json.loads(sql(f"select public.snacks_store_bill('SR261230-NEW1', '{SECRET}')"))['items'][0]; check('Main Stores receives the new item, its unit and price', v['newItem'] == {'unit': 'kg', 'price': 480} and v['fixed'] is False, v)
    v = json.loads(sql(f"select public.snacks_store_bill('SR261230-ADM3', '{SECRET}')"))['items'][0]; check('Main Stores is told which name was corrected', v['fixed'] is True and v['newItem'] is None, v)
    check('No direct access to the tables or helpers', all(sql(f"select has_{k}_privilege('{r}','{o}','{a}')") == 'f' for r in ('anon', 'authenticated') for k, o, a in (('table', 'snacks_private.store_names', 'select'), ('table', 'snacks_private.store_new_items', 'select'), ('function', 'snacks_private.store_rename(uuid,text,text,text)', 'execute'), ('function', 'snacks_private.store_price(uuid,text,text,text,numeric)', 'execute'))))
    check('Not for people outside the Snacks app', refused('select public.snacks_store_items()', '00000000-0000-0000-0000-0000000000ff') and sql("select has_function_privilege('anon','public.snacks_store_items()','execute')") == 'f')
    sql("delete from snacks_private.store_requests; delete from snacks_private.change_log; delete from snacks_private.store_names; delete from snacks_private.store_new_items")


LINES = [('කැරට්', 'kg', 1.7), ('රට ළූණු', 'kg', 1.8), ('රට ලූණු', 'g', 200), ('රතු ළූණු', 'g', 500)]
DRAFT = "l => openStoreDraft({id:srNewId(srDay()), day:srDay(), isNew:true, items:l.map(([name,unit,qty])=>({name,unit,recipe:qty,qty})), requestIds:[], sheets:1, note:''})"
RECIPES = "n => Object.values(recipes).flatMap(r => r.lines).filter(l => l.name === n).length"


async def main(port):
    T.fresh(); db_tests(); print('── Phones (headless Chrome)')
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        ap, aerr = await T.phone(b, ADMIN, 'thilina', port); sp, serr = await T.phone(b, STAFF, 'maheesha', port)
        for x in (ap, sp): await x.evaluate("window.print = () => {}; openView('store-request')")
        await ap.wait_for_timeout(3000); rows = lambda pg: pg.locator('#sr-items tbody tr'); before = await ap.evaluate(RECIPES, 'රට ළූණු'); check('Recipes start with the old name', before > 0, before)
        await ap.evaluate(DRAFT, LINES); t = await ap.inner_text('#sr-items'); check('Red onion is marked as not in Main Stores', '⚠' in await rows(ap).nth(3).inner_text(), t)
        # save is never a dead end
        await ap.click('#sr-save'); c = await ap.inner_text('#sr-confirm'); check('First tap names what is not matched and says it can still be saved', 'රතු ළූණු' in c and 'පුළුවන්' in c and await ap.inner_text('#sr-save') == 'Confirm & save', c)
        # correct the name
        await rows(ap).nth(1).locator('.sr-pen').click(); await ap.screenshot(path='/tmp/sn_name.png', full_page=True); check('Name box opens with the present name', await ap.input_value('.sr-newname') == 'රට ළූණු')
        check('Admin is told it is for every recipe', 'හැම recipe' in await rows(ap).nth(1).inner_text()); await ap.fill('.sr-newname', '  බී   ලූනු '); await ap.keyboard.press('Enter')
        t = await rows(ap).nth(1).inner_text(); check('Line shows the corrected name and the old one', 'බී ලූනු' in t and 'කලින්: රට ළූණු' in t, t); check('Any change asks for Save again', await ap.inner_text('#sr-save') == 'Save bill')
        await rows(ap).nth(2).locator('.sr-pen').click(); await ap.fill('.sr-newname', 'බී ලූනු'); await ap.click('.sr-panel button:has-text("OK")')
        t = await rows(ap).nth(1).inner_text(); check('Two spellings of one item become one line: 1.8 kg + 200 g = 2 kg', await rows(ap).count() == 3 and await rows(ap).nth(1).locator('input').input_value() == '2' and 'රට ලූණු' in t and '1.8 kg + 200 g = 2 kg' in t, t)
        await rows(ap).nth(1).locator('.sr-link').click(); await ap.fill('#sr-items .sr-find', 'onion'); await ap.locator('#sr-items .sr-pick button').first.click(); check('…and still joins Main Stores Onion', '✓ Main Stores: ලූනුලූනු / Onion' in await rows(ap).nth(1).inner_text())
        await rows(ap).nth(1).locator('.sr-pen').click(); check('Main Stores names are offered in one tap', await rows(ap).nth(1).locator('.sr-panel .sr-pick button').all_inner_texts() == ['Main Stores නම: ලූනුලූනු', 'Main Stores නම: Onion']); await ap.click('.sr-panel button:has-text("Cancel")')
        check('Cancel leaves the name', 'බී ලූනු' in await rows(ap).nth(1).inner_text())
        # an item Main Stores does not have
        await rows(ap).nth(2).locator('.sr-new-item').click(); check('Price unit follows the line (g → kg)', await ap.input_value('.sr-panel select') == 'kg' and await ap.locator('.sr-panel option').count() == 2)
        await ap.fill('.sr-price', '0'); await ap.click('.sr-panel button:has-text("OK")'); check('Zero price is not taken, and the reason is beside it', 'Price must be' in await ap.inner_text('.sr-panel')); await ap.fill('.sr-price', '480'); await ap.screenshot(path='/tmp/sn_price.png', full_page=True); await ap.click('.sr-panel button:has-text("OK")')
        t = await rows(ap).nth(2).inner_text(); check('Shows as a new item with its price, no warning', 'රු. 480 / kg' in t and '⚠' not in t, t)
        await rows(ap).nth(2).locator('.sr-new-item').click(); await ap.fill('.sr-price', '495.5'); await ap.keyboard.press('Enter'); check('Price can be changed', 'රු. 495.5 / kg' in await rows(ap).nth(2).inner_text()); await ap.screenshot(path='/tmp/sn_done.png', full_page=True)
        await ap.click('#sr-save'); c = await ap.inner_text('#sr-confirm'); check('Nothing left to warn about', '⚠' not in c, c); await ap.click('#sr-save')
        check('This phone’s recipes show the new name at once', await ap.evaluate(RECIPES, 'බී ලූනු') == before and await ap.evaluate(RECIPES, 'රට ළූණු') == 0); await ap.wait_for_timeout(3000)
        no = re.search(r'SR\d{6}-[A-Z0-9]{4}', await ap.inner_text('#sr-bills')).group(0); v = json.loads(sql(f"select public.snacks_store_bill('{no}', '{SECRET}')"))['items']
        check('Server: right names, stock item and price for Main Stores', [(i['name'], i['sid'], i['requested'], i['fixed'], (i['newItem'] or {}).get('price')) for i in v] == [('කැරට්', 'C1', 1.7, False, None), ('බී ලූනු', 'N1', 2, True, None), ('රතු ළූණු', None, 500, False, 495.5)], v)
        await ap.locator('.sr-bill', has_text=no).locator('button', has_text='Print').click(); await ap.wait_for_timeout(300); t = await ap.inner_text('#sheet'); check('Paper says new item, without the price', 'රතු ළූණු (අලුත් / new)' in t and '495' not in t, t[:300]); await ap.evaluate("openView('store-request')")
        await ap.locator('.sr-bill', has_text=no).locator('button', has_text='Edit').click(); t = await ap.inner_text('#sr-items'); check('Opened again: still a new item with its price', 'රු. 495.5' in t and '⚠' not in t, t); await ap.click('#sr-cancel')
        # another phone, not even on the Store Request screen
        await sp.evaluate("openView('home') ; storeListAt = 0; syncRequests()"); await sp.wait_for_timeout(3000); check('Other phones get the corrected name in their recipes', await sp.evaluate(RECIPES, 'බී ලූනු') == before and await sp.evaluate(RECIPES, 'රට ළූණු') == 0)
        old = {'id': '20261230-OLDSHEET0001', 'date': TODAY, 'createdAt': TODAY + 'T03:00:00.000Z', 'products': [{'name': 'x', 'lines': [{'name': 'රට ළූණු', 'unit': 'g', 'amount': 300, 'source': 'store'}, {'name': 'රට ළූණු', 'unit': 'g', 'amount': 5, 'source': 'bakery'}]}]}
        r = await sp.evaluate("o => { dailyServer = {day:srDay(), requests:[o], edits:[], adjustments:[]}; return srFromSheets(srDay()).items; }", old); check('Batch sheets saved earlier with the old name use the new one; spices are left alone', [(i['name'], i['qty']) for i in r] == [('බී ලූනු', 300)], r)
        await sp.evaluate("openView('store-request')"); await sp.evaluate(DRAFT, [('බී ලූනු', 'kg', 1), ('රතු ළූණු', 'g', 100), ('රට ලූණු', 'kg', 1)]); t = await sp.inner_text('#sr-items'); check('Next bill: onion matches by itself, red onion is known, price hidden from other staff', 'Onion' in await rows(sp).nth(0).inner_text() and 'මිල දාලා තියෙනවා' in await rows(sp).nth(1).inner_text() and '495' not in t, t)
        await rows(sp).nth(0).locator('.sr-pen').click(); check('Staff are told it is for this bill only', 'bill එකේ විතරයි' in await rows(sp).nth(0).inner_text()); await sp.fill('.sr-newname', 'ලොකු ලූනු'); await sp.keyboard.press('Enter')
        await sp.click('#sr-save'); await sp.click('#sr-save'); await sp.wait_for_timeout(3000); check('Staff change does not touch the recipes', await sp.evaluate(RECIPES, 'බී ලූනු') == before and 'ලොකු ලූනු' not in sql('select coalesce(string_agg(to_name,\',\'),\'\') from snacks_private.store_names'))
        # offline: the correction waits in the queue with the bill
        off = lambda r: r.abort(); await ap.route(T.SUPA + '/**', off); await ap.evaluate(DRAFT, [('බී ලූනු', 'kg', 1)]); await rows(ap).nth(0).locator('.sr-pen').click(); await ap.fill('.sr-newname', 'රට ලූනු'); await ap.keyboard.press('Enter'); await ap.click('#sr-save'); await ap.click('#sr-save'); await ap.wait_for_timeout(500); await ap.reload(); await ap.wait_for_timeout(1500)
        check('Offline: kept after closing the app', await ap.evaluate(RECIPES, 'රට ලූනු') == before); await ap.unroute(T.SUPA + '/**', off); await ap.evaluate("syncRequests()"); await ap.wait_for_timeout(3500)
        check('Back online: every older name points at the last one', set(names()['names'].values()) == {'රට ලූනු'} and await ap.evaluate(RECIPES, 'රට ලූනු') == before, names()['names'])
        n = sql("select count(*) from snacks_private.change_log where summary like 'Ingredient name corrected%'"); check('Corrections are in the change log', n == '3', n)
        # quantity still missing after a unit change: goes to the box
        await ap.evaluate("openView('store-request')"); await ap.evaluate(DRAFT, [('කැරට්', 'packs', 2)]); await ap.click('#sr-save'); check('A missing quantity is named and its box is ready to type in', 'වලින් දාන්න' in await ap.inner_text('#sr-confirm') and await ap.evaluate("document.activeElement.dataset.i === '0'"))
        w = await ap.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'); check('Fits the phone width', w)
        check('No JavaScript errors', not serr and not aerr, (serr + aerr)[:3]); await b.close()
    print(f'\nStore name and price tests: {len(T.PASS)} passed, {len(T.FAIL)} failed'); return len(T.FAIL)


if __name__ == '__main__':
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(T.Quiet, directory=T.ROOT)); threading.Thread(target=srv.serve_forever, daemon=True).start()
    sys.exit(1 if asyncio.run(main(srv.server_address[1])) else 0)
