#!/usr/bin/env python3
"""Store Request bill: MFG, EXP, batch number and remarks from Main Stores, on the phone and on the A4 print."""
import asyncio, json, os, sys, threading, http.server, functools, re, subprocess, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_cupboard as T
from test_cupboard import check, sql, ADMIN, STAFF, TODAY
from test_store_items import refused, bill
from test_store_names import DRAFT, ITEMS, SECRET
from playwright.async_api import async_playwright
J = lambda v: '$j$' + json.dumps(v) + '$j$::jsonb'
read = lambda no: json.loads(sql(f"select public.snacks_store_bill('{no}','{SECRET}')"))
isq = lambda no, lines, key: f"select public.snacks_store_bill_issue('{no}','{SECRET}',{J(lines)},'Imashi','{key}')"
issue = lambda no, lines, key=None: json.loads(sql(isq(no, lines, key or uuid.uuid4())))
TRACE = {'mfg': '2026-12-01', 'exp': '2027-01-01', 'batch': 'B001', 'remarks': 'මල්ල ඉරිලා <b>x</b>'}


def setup():
    T.fresh()
    sql("insert into recipe_private.store_items(item_id,en,si,unit,price) values " + ','.join(f"('{a}','{b}','{c}','{d}',123.45)" for a, b, c, d in ITEMS + [('O1', 'Vegetable oil', 'එළවළු තෙල්', 'l')]))
    sql("create or replace function snacks_private.bridge_ok(bridge_secret text) returns boolean language sql stable as $$ select bridge_secret = repeat('a',64) $$")


def db_tests():
    print('── Database rules')
    A = 'SR261230-TRC1'
    items = [{'name': 'Onion X', 'unit': 'kg', 'recipe': 1.5, 'qty': 2, 'sid': 'N1', 'was': ['රට ළූණු']}, {'name': 'රතු ළූණු', 'unit': 'g', 'recipe': 15, 'qty': 15, 'newItem': True, 'priceUnit': 'kg', 'price': 480}, {'name': 'Veg', 'unit': 'kg', 'recipe': None, 'qty': None}]
    bill(ADMIN, items, A); r = read(A)['items']
    check('Main Stores gets the recipe quantity', [i['recipe'] for i in r] == [1.5, 15, None] and [i['requested'] for i in r] == [2, 15, None], r)
    check('…and still the corrected name, the new item with its price and the exact item', r[0]['fixed'] is True and r[0]['sid'] == 'N1' and r[1]['newItem'] == {'unit': 'kg', 'price': 480}, r)
    good = [{'line': 1, 'qty': 2, **TRACE}, {'line': 2, 'qty': 10, 'exp': '2027-02-28'}, {'line': 3, 'qty': 0, 'mfg': '', 'exp': None, 'batch': '  ', 'remarks': ''}]
    for bad in ({'mfg': '2026-02-30'}, {'exp': '2026-11-30'}, {'exp': '01-01-2027'}, {'exp': 'tomorrow'}, {'batch': 'X' * 81}, {'remarks': 'X' * 201}, {'remarks': 5}, {'mfg': ['2026-12-01']}, {'qty': None}, {'qty': -1}):
        check(f'Refused, nothing recorded: {str(bad)[:40]}', refused(isq(A, [{**good[0], **bad}, *good[1:]], uuid.uuid4())) and read(A)['status'] == 'WAITING')
    key = str(uuid.uuid4()); r = issue(A, good, key)
    check('Dates, batch and remarks are kept with the line', r['status'] == 'ISSUED' and all(r['issued'][0][k] == v for k, v in TRACE.items()), r['issued'])
    check('Empty ones are left out', r['issued'][1] == {'line': 2, 'name': 'රතු ළූණු', 'unit': 'g', 'requested': 15, 'qty': 10, 'exp': '2027-02-28'} and not set(TRACE) & set(r['issued'][2]), r['issued'][1:])
    check('Sent again by Main Stores: counted once', issue(A, good, key).get('duplicate') is True and refused(isq(A, good, uuid.uuid4())) and sql(f"select count(*) from snacks_private.change_log where summary like 'Store request issued%' and ref='{A}'") == '1')
    check('Change Log keeps them', json.loads(sql(f"select detail from snacks_private.change_log where summary like 'Store request issued%' and ref='{A}'"))[0]['batch'] == 'B001')
    b = json.loads(sql(f"select public.snacks_store_requests('{TODAY}', '[]')", STAFF))['bills'][0]; check('Snacks phones receive them', b['_issued'] == r['issued'], b)
    check('Limits are exactly those of Main Stores (80 and 200 letters, Sinhala too)', bill(ADMIN, items, 'SR261230-TRC2') is not None and issue('SR261230-TRC2', [{'line': 1, 'qty': 1, 'mfg': '2028-02-29', 'exp': '2028-02-29', 'batch': 'ක' * 80, 'remarks': 'ක' * 200}])['status'] == 'ISSUED')
    bill(ADMIN, items, 'SR261230-TRC3'); r = issue('SR261230-TRC3', [{'line': n, 'qty': 1} for n in (1, 2, 3)]); check('An older Main Stores version without them still works', r['status'] == 'ISSUED' and not any(set(TRACE) & set(x) for x in r['issued']))
    bill(ADMIN, items, 'SR261230-TRC4'); sql("select public.snacks_store_delete('SR261230-TRC4', 'trial')", ADMIN); check('A deleted bill still cannot be loaded', refused(f"select public.snacks_store_bill('SR261230-TRC4','{SECRET}')"))
    issue('SR261230-TRC4', good); check('Issued in the same moment as deleted: the bill counts again, with its batch', read('SR261230-TRC4')['issued'][0]['batch'] == 'B001')
    f = 'public.snacks_store_bill_issue(text,text,jsonb,text,text)'; check('Access is as before', [sql(f"select has_function_privilege('{r}','{o}','execute')") for r, o in (('anon', f), ('authenticated', f), ('anon', 'snacks_private.store_bill_json(snacks_private.store_requests)'), ('authenticated', 'snacks_private.store_bill_json(snacks_private.store_requests)'))] == ['t', 'f', 'f', 'f'])
    before = sql("select md5(string_agg(s::text, '|' order by id)) from snacks_private.store_requests s"); subprocess.run(T.PG + ['-f', os.path.join(T.HERE, '../2026-12-30-store-trace.sql')], check=True, capture_output=True)
    check('Running the script again changes no bill', before == sql("select md5(string_agg(s::text, '|' order by id)) from snacks_private.store_requests s"))
    sql("delete from snacks_private.store_requests; delete from snacks_private.change_log; delete from snacks_private.store_names; delete from snacks_private.store_new_items")


HEADS = ['#', 'Item / භාණ්ඩය', 'Recipe qty', 'Requested / ඉල්ලූ', 'Issued / දුන්', 'MFG Date', 'EXP Date', 'Batch No.', 'Remarks']
CELLS = "t => [...t.querySelectorAll('tbody tr')].map(r => [...r.cells].map(c => c.textContent))"
SEEN = "t => [...t.querySelectorAll('tbody tr')].map(r => [...r.cells].filter(c => c.offsetParent).length)"


async def main(port):
    setup(); db_tests(); print('── Phones (headless Chrome)')
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        sp, serr = await T.phone(b, STAFF, 'maheesha', port)
        await sp.evaluate("window.print = () => {}; openView('store-request')"); await sp.wait_for_timeout(3000)
        await sp.evaluate(DRAFT, [('කැරට්', 'kg', 1.7), ('එළවළු තෙල්', 'l', 3.4), ('රතු ළූණු', 'g', 500), ('තිරිඟු පිටි', 'kg', 25)])
        rows = sp.locator('#sr-items tbody tr'); t = [await rows.nth(i).inner_text() for i in range(4)]
        check('Making a bill: the unit stands beside recipe and request', '3.4 L' in t[1] and [(await rows.nth(i).locator('.sr-qty-input').inner_text()).strip() for i in range(4)] == ['kg', 'L', 'g', 'kg'], t)
        w = await sp.evaluate("[document.documentElement.scrollWidth, innerWidth]"); check('Fits the phone', w[0] <= w[1], w)
        await rows.nth(1).locator('input').fill('4'); await sp.screenshot(path='/tmp/st_draft.png', full_page=True)
        await sp.click('#sr-save'); await sp.click('#sr-save'); await sp.wait_for_timeout(2500)
        no = re.search(r'SR\d{6}-[A-Z0-9]{4}', await sp.inner_text('#sr-bills')).group(0); card = sp.locator('.sr-bill', has_text=no)
        check('Bill is closed at first', not await card.locator('.sr-bill-table').count())
        await card.locator('summary').click(); await sp.wait_for_timeout(200); table = card.locator('.sr-bill-table'); c = await table.evaluate(CELLS)
        check('View bill shows every line before it is issued', c == [['1', 'කැරට්', '1.7 kg', '1.7 kg', '', '', '', '', ''], ['2', 'එළවළු තෙල්', '3.4 L', '4 L', '', '', '', '', ''], ['3', 'රතු ළූණු', '500 g', '500 g', '', '', '', '', ''], ['4', 'තිරිඟු පිටි', '25 kg', '25 kg', '', '', '', '', '']], c)
        check('On a phone only filled fields are shown', await table.evaluate(SEEN) == [4, 4, 4, 4])
        issue(no, [{'line': 1, 'qty': 1.5, **TRACE}, {'line': 2, 'qty': 4, 'exp': '2027-06-30', 'batch': 'OIL-77'}, {'line': 3, 'qty': 0, 'remarks': 'නැහැ'}, {'line': 4, 'qty': 25}])
        await sp.evaluate('syncDaily()'); await sp.wait_for_timeout(2000); table = card.locator('.sr-bill-table')
        check('The opened bill stays open when Main Stores issues it', await card.locator('details').get_attribute('open') is not None and await table.count() == 1)
        c = await table.evaluate(CELLS); want = [['1', 'කැරට්', '1.7 kg', '1.7 kg', '1.5 kg', *TRACE.values()], ['2', 'එළවළු තෙල්', '3.4 L', '4 L', '4 L', '', '2027-06-30', 'OIL-77', ''], ['3', 'රතු ළූණු', '500 g', '500 g', '0 g', '', '', '', 'නැහැ'], ['4', 'තිරිඟු පිටි', '25 kg', '25 kg', '25 kg', '', '', '', '']]
        check('Issued quantity, dates, batch and remarks appear; text stays text', c == want and await table.locator('td b').count() == 0, c)
        w = await sp.evaluate("[document.documentElement.scrollWidth, innerWidth]"); check('Issued bill fits the phone', w[0] <= w[1] and await table.evaluate(SEEN) == [9, 7, 6, 5], (w, await table.evaluate(SEEN)))
        await card.scroll_into_view_if_needed(); await sp.screenshot(path='/tmp/st_phone.png', full_page=True)
        await sp.set_viewport_size({'width': 1280, 'height': 900}); await sp.wait_for_timeout(200)
        check('On a laptop it is a table with its headings', [x.strip() for x in await table.locator('th').all_inner_texts()] == HEADS and await table.evaluate(SEEN) == [9] * 4); await sp.screenshot(path='/tmp/st_laptop.png', full_page=True)
        await sp.set_viewport_size({'width': 390, 'height': 844})
        await card.locator('button', has_text='Print').click(); await sp.wait_for_timeout(300); s = sp.locator('#sheet .sr-bill-table')
        check('The A4 print has the same nine columns and lines', [x.strip() for x in await s.locator('th').all_text_contents()] == HEADS and await s.evaluate(CELLS) == want and await sp.locator('#sheet canvas').count() == 1)
        await sp.emulate_media(media='print'); await sp.pdf(path='/tmp/st_bill.pdf', format='A4', print_background=True, prefer_css_page_size=True); await sp.emulate_media(media='screen')
        await sp.context.set_offline(True)
        await card.locator('summary').click(); await sp.wait_for_timeout(200); await sp.evaluate('renderStoreRequests()'); check('Closed stays closed', await card.locator('details').get_attribute('open') is None)
        await card.locator('summary').click(); await sp.wait_for_timeout(200); check('Without internet the saved bill still shows everything', await card.locator('.sr-bill-table').evaluate(CELLS) == want); await sp.context.set_offline(False)
        # a long bill over several pages
        await sp.evaluate(DRAFT, [(f'Item {i}', 'kg', i) for i in range(1, 71)]); await sp.click('#sr-save'); await sp.click('#sr-save'); await sp.wait_for_timeout(2500)
        await sp.locator('.sr-bill').first.locator('button', has_text='Print').click(); await sp.wait_for_timeout(300)
        await sp.emulate_media(media='print'); await sp.pdf(path='/tmp/st_long.pdf', format='A4', print_background=True, prefer_css_page_size=True); await sp.emulate_media(media='screen')
        pages = subprocess.run(['pdftotext', '-layout', '/tmp/st_long.pdf', '-'], capture_output=True, text=True).stdout.strip('\f\n').split('\f')
        check('A 70-line bill prints on several pages, headings on each, no line lost', len(pages) >= 2 and all('Batch No.' in x for x in pages if re.search(r'Item \d', x)) and all(re.search(rf'\bItem {i}\b', '\n'.join(pages)) for i in range(1, 71)), len(pages))
        check('No JavaScript errors', not serr, serr); await b.close()

if __name__ == '__main__':
  srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8811), functools.partial(T.Quiet, directory=os.environ.get('SNACKS_ROOT', T.ROOT)))
  threading.Thread(target=srv.serve_forever, daemon=True).start()
  asyncio.run(main(8811)); srv.shutdown()
  print(f'\nStore trace tests: {len(T.PASS)} passed, {len(T.FAIL)} failed')
  sys.exit(1 if T.FAIL else 0)
