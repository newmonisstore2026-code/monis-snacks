#!/usr/bin/env python3
"""Store Request bills with the real Main Stores item list: search, sacks, exact item on every line."""
import asyncio, json, os, sys, threading, http.server, functools, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cupboard as T
from test_cupboard import check, sql, ADMIN, STAFF, TODAY
from playwright.async_api import async_playwright
HERE = os.path.dirname(os.path.abspath(__file__))
SECRET = 'a' * 64
ITEMS = [('S1', 'Sugar 50KG', 'සීනි මිටි', 'pcs'), ('S2', 'Sugar KG', 'සීනි', 'kg'), ('F1', 'Wheat flour', 'තිරිඟු පිටි', 'kg'), ('F2', 'Corn flour', 'ඉරිඟු පිටි', 'kg'),
         ('E1', 'Cake essence', 'කේක් රසකාරක', 'pcs'), ('E2', 'Vanilla Esense', 'වැනිලා', 'L'), ('G1', 'Eggs', 'බිත්තර', 'pcs'), ('O1', 'Vegetable oil', 'එළවලු තෙල්', 'L'),
         ('N1', 'Onion', 'රට ලූණු', 'kg'), ('C1', 'Carrot', 'කැරට්', 'kg'), ('T1', 'Salmon', 'සැමන්', 'pcs'), ('H1', 'Chicken Breast', 'Chicken Breast', 'kg'), ('M1', 'Green chili', 'අමුමිරිස්', 'kg'), ('J1', 'Ginger', 'ඉඟුරු', 'kg'), ('P1', 'Peanut', 'රට කජු', 'kg'), ('W1', 'Fresh milk', 'නැවුම් කිරි', 'L'), ('X1', 'Old item', 'පරණ', 'kg')]


def refused(q, uid=None):
    try: sql(q, uid); return False
    except RuntimeError: return True


def bill(uid, items, no='SR261230-AAAA'):
    body = json.dumps([{'id': no, 'items': items, 'requestIds': [], 'note': ''}])
    return json.loads(sql(f"select public.snacks_store_requests('{TODAY}', $j${body}$j$::jsonb)", uid))


def db_tests():
    print('── Database rules')
    sql("insert into recipe_private.store_items(item_id,en,si,unit,price,active) values " + ','.join(f"('{a}','{b}','{c}','{d}',123.45,{str(a != 'X1').lower()})" for a, b, c, d in ITEMS))
    r = json.loads(sql('select public.snacks_store_items()', STAFF))
    check('Staff get the item list, without switched-off items', len(r['items']) == len(ITEMS) - 1 and {'id': 'F1', 'en': 'Wheat flour', 'si': 'තිරිඟු පිටි', 'u': 'kg'} in r['items'], r)
    check('No prices or stock in the list', '123.45' not in json.dumps(r) and set(r['items'][0]) == {'id', 'en', 'si', 'u'})
    check('Not for people outside the Snacks app', refused('select public.snacks_store_items()', '00000000-0000-0000-0000-0000000000ff') and sql("select has_function_privilege('anon','public.snacks_store_items()','execute')") == 'f')
    line = {'name': 'තිරිඟු පිටි', 'unit': 'kg', 'recipe': None, 'qty': 150, 'sid': 'F1', 'packs': 3, 'packSize': 50}
    out = bill(STAFF, [line, {'name': 'වෙන දෙයක්', 'unit': 'kg', 'recipe': 1, 'qty': 1}])['bills'][0]['items']
    check('Bill keeps the exact item and the sacks', out[0]['sid'] == 'F1' and out[0]['packs'] == 3 and out[0]['packSize'] == 50, out)
    check('A line without them stays exactly as before', set(out[1]) == {'name', 'unit', 'recipe', 'qty'}, out[1])
    q = lambda **k: "select public.snacks_store_requests('%s', $j$%s$j$::jsonb)" % (TODAY, json.dumps([{'id': 'SR261230-BADD', 'items': [{**line, **k}]}]))
    check('Sacks that do not match the quantity are refused', refused(q(qty=100), STAFF)); check('A strange item id is refused', refused(q(sid="x'; drop"), STAFF))
    r = json.loads(sql('select public.snacks_store_items()', STAFF)); check('Sack size and item choice are remembered for every phone', r['sacks'] == {'F1': 50} and r['links'] == {'තිරිඟු පිටි': 'F1'}, r)
    v = json.loads(sql("select jsonb_agg(version) from snacks_private.store_requests")); bill(STAFF, [line, {'name': 'වෙන දෙයක්', 'unit': 'kg', 'recipe': 1, 'qty': 1}])
    check('Same bill sent again is not a change', json.loads(sql("select jsonb_agg(version) from snacks_private.store_requests")) == v == [1])
    sql("delete from snacks_private.store_requests; delete from snacks_private.change_log")


async def add(p, text, pick, qty, unit=None, sack=None):
    await p.fill('#sr-add-name', text); await p.click(f'#sr-add-list button[data-id={pick}]')
    if unit: await p.select_option('#sr-add-unit', unit)
    if sack is not None: await p.fill('#sr-add-sack', sack)
    await p.fill('#sr-add-qty', qty); await p.click('#sr-add')


async def main(port):
    T.fresh(); db_tests()
    sql("create or replace function snacks_private.bridge_ok(bridge_secret text) returns boolean language sql stable as $$ select bridge_secret = repeat('a',64) $$")
    print('── Phones (headless Chrome)')
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        sp, serr = await T.phone(b, STAFF, 'maheesha', port); await sp.evaluate("window.print = () => {};")
        rows = lambda pg=sp: pg.locator('#sr-items tbody tr')
        await sp.evaluate("openView('store-request')"); await sp.wait_for_timeout(2500); await sp.click('#sr-blank')
        await sp.fill('#sr-add-name', 'පිටි'); check('Search finds both flours with their unit', sorted(await sp.locator('#sr-add-list button').evaluate_all('x=>x.map(e=>e.dataset.id)')) == ['F1', 'F2'])
        await sp.fill('#sr-add-name', 'essence'); check('Search works in English', await sp.locator('#sr-add-list button').count() == 2)
        await sp.fill('#sr-add-name', 'එසන්ස්'); check('…and with the everyday word', await sp.locator('#sr-add-list button').count() == 2)
        # the owner's example: 1 sack of sugar, 3 sacks of flour, essence
        await add(sp, 'සීනි', 'S1', '1'); await sp.fill('#sr-add-name', 'තිරිඟු'); await sp.click('#sr-add-list button[data-id=F1]')
        check('Flour can be asked in kg, g or sacks only', await sp.locator('#sr-add-unit option').evaluate_all('x=>x.map(e=>e.value)') == ['kg', 'g', 'sack'])
        await sp.select_option('#sr-add-unit', 'sack'); await sp.fill('#sr-add-qty', '3'); await sp.click('#sr-add')
        check('Sack size is asked the first time', await rows().count() == 1 and 'මිටියක' in await sp.inner_text('#sr-add-sack-label'))
        await sp.fill('#sr-add-sack', '50'); await sp.click('#sr-add'); await add(sp, 'essence', 'E1', '2')
        t = await sp.inner_text('#sr-items'); check('Bill shows 3 sacks × 50 kg = 150 kg', '3 මිටි × 50 kg' in t and await rows().nth(1).locator('input').input_value() == '150', t)
        check('Nothing is marked as not matched', '⚠' not in t); await sp.screenshot(path='/tmp/sr_form.png', full_page=True)
        await rows().nth(1).locator('input').fill('100'); check('Changing kg changes the sacks', '2 මිටි × 50 kg' in await sp.inner_text('#sr-items'))
        await rows().nth(1).locator('input').fill('0.0001'); await rows().nth(1).locator('input').fill('150'); check('Odd amounts drop the sacks instead of lying', 'මිටි ×' not in await sp.inner_text('#sr-items'))
        await rows().nth(1).locator('button').last.click(); await add(sp, 'තිරිඟු', 'F1', '3', 'sack'); check('Sack size is remembered', '3 මිටි × 50 kg' in await sp.inner_text('#sr-items'))
        await sp.fill('#sr-add-name', 'Tissue'); await sp.fill('#sr-add-qty', '1'); await sp.click('#sr-add'); n = await rows().count(); await sp.click('#sr-add')
        check('Something Main Stores does not have needs a second tap and is marked', n == 3 and await rows().count() == 4 and '⚠' in await rows().nth(3).inner_text())
        await sp.click('#sr-save'); check('Confirm says one item is not matched', '⚠ items 1' in await sp.inner_text('#sr-confirm')); await rows().nth(3).locator('button').last.click()
        await sp.click('#sr-save'); await sp.click('#sr-save'); await sp.wait_for_timeout(2500)
        no = re.search(r'SR\d{6}-[A-Z0-9]{4}', await sp.inner_text('#sr-bills')).group(0)
        got = json.loads(sql(f"select public.snacks_store_bill('{no}', '{SECRET}')"))['items']
        check('Main Stores receives the exact items', sorted((i['sid'], i['requested'], i['unit'], i['packs']) for i in got) == [('E1', 2, 'pcs', None), ('F1', 150, 'kg', 3), ('S1', 1, 'pcs', None)], got)
        await sp.locator('.sr-bill', has_text=no).locator('button', has_text='Print').click(); await sp.wait_for_timeout(300)
        check('Printed bill shows the sacks', '150 kg (3 මිටි × 50 kg)' in await sp.inner_text('#sheet')); await sp.screenshot(path='/tmp/sr_print.png', full_page=True)
        # recipe lines: spelling differences, tins, oil in kg while the store keeps litres, and an unknown name
        lines = [('කැරට්', 'kg', 1.7), ('රට ළූණු', 'kg', 1.8), ('බිත්තර', 'ගණන', 68), ('සැමන්', 'tin', 2), ('එළවළු තෙල්', 'kg', 3.4), ('මොසරෙල්ලා', 'g', 600), ('අමු මිරිස්', 'g', 15), ('ඉගුරු', 'g', 3), ('රටකජු', 'g', 50), ('කුකුළු මස්', 'g', 255)]
        await sp.evaluate("l => openStoreDraft({id:srNewId(srDay()), day:srDay(), isNew:true, items:l.map(([name,unit,qty])=>({name,unit,recipe:qty,qty})), requestIds:[], sheets:1, note:''})", lines)
        t = [await rows().nth(i).inner_text() for i in range(10)]
        check('Same name and near-same spelling match by themselves', '⚠' not in t[0] and 'රට ලූණු' in t[1]); unit = [(await rows().nth(i).locator('.sr-qty-input span').inner_text()).strip() for i in range(10)]; check('Eggs and tins take the store unit', unit[2:4] == ['pcs', 'pcs'], unit)
        check('Oil: recipe kg, store litres → litres filled in, marked as about', '3.4 kg ≈' in t[4] and unit[4] == 'L' and await rows().nth(4).locator('input').input_value() == '3.7', t[4]); check('Unknown name asks to choose', '⚠' in t[5])
        check('A space or ග/ඟ makes no difference', all('⚠' not in x and '✓' in x for x in t[6:9]), t[6:9])
        await rows().nth(9).locator('.sr-link').click(); hits = await rows().nth(9).locator('.sr-pick button').all_inner_texts(); check('කුකුළු මස් finds the chicken that is only in English', len(hits) == 1 and 'Chicken Breast' in hits[0], hits); await rows().nth(9).locator('.sr-pick button').first.click()
        await rows().nth(5).locator('.sr-link').click(); await rows().nth(5).locator('.sr-find').fill('vanilla'); await rows().nth(5).locator('.sr-pick button').first.click()
        await sp.click('#sr-save'); check('Cannot save before a quantity in the store unit is typed', 'වලින් දාන්න' in await sp.inner_text('#sr-confirm'))
        check('Choosing by hand works', 'Vanilla' in await rows().nth(5).inner_text()); await rows().nth(5).locator('input[type=number]').fill('1'); await sp.screenshot(path='/tmp/sr_recipe.png', full_page=True)
        await sp.click('#sr-save'); await sp.click('#sr-save'); await sp.wait_for_timeout(2500)
        # a second phone learns the choices
        ap, aerr = await T.phone(b, ADMIN, 'thilina', port); await ap.evaluate("openView('store-request')"); await ap.wait_for_timeout(2500)
        await ap.evaluate("openStoreDraft({id:srNewId(srDay()), day:srDay(), isNew:true, items:[{name:'මොසරෙල්ලා',unit:'g',recipe:600,qty:600}], requestIds:[], sheets:1, note:''})")
        check('Another phone uses the same choice next time', 'Vanilla' in await ap.inner_text('#sr-items'))
        await sp.route(T.SUPA + '/**', lambda r: r.abort()); await sp.reload(); await sp.wait_for_timeout(1200); await sp.evaluate("openView('store-request')"); await sp.click('#sr-blank'); await sp.fill('#sr-add-name', 'සීනි')
        check('Item list works offline', await sp.locator('#sr-add-list button').count() == 2)
        check('No JavaScript errors', not serr and not aerr, (serr + aerr)[:3]); await b.close()
    print(f'\nStore item tests: {len(T.PASS)} passed, {len(T.FAIL)} failed'); return len(T.FAIL)


if __name__ == '__main__':
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(T.Quiet, directory=T.ROOT)); threading.Thread(target=srv.serve_forever, daemon=True).start()
    sys.exit(1 if asyncio.run(main(srv.server_address[1])) else 0)
