import asyncio, os, sys, threading, http.server, functools
sys.path.insert(0, os.path.dirname(__file__))
import test_cupboard as T
from playwright.async_api import async_playwright
OUT = '/home/claude/preview'; os.makedirs(OUT, exist_ok=True)

async def main(port):
    T.fresh()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome')
        sp, _ = await T.phone(b, T.STAFF, 'maheesha', port)
        await sp.set_viewport_size({'width': 390, 'height': 844})
        await sp.evaluate("openView('bakery-stock')")
        for name, unit, qty, batch in (('ගම්මිරිස්', 'g', '500', 'PP-1221'), ('මිරිස් කුඩු', 'kg', '1', 'CP-0912'), ('කෑලි මිරිස්', 'g', '400', 'KM-1130'), ('කහ කුඩු', 'g', '200', 'TU-0105'), ('ලුණු කුඩු', 'kg', '2', '')):
            await sp.select_option('#bakery-stock-product', label=name)
            if not await sp.is_disabled('#bakery-stock-unit'): await sp.select_option('#bakery-stock-unit', unit)
            await sp.select_option('#bakery-stock-kind', 'in'); await sp.fill('#bakery-stock-quantity', qty); await sp.fill('#bakery-stock-batch', batch)
            await sp.click('#save-bakery-stock'); await sp.wait_for_timeout(300)
        for name, low in (('ගම්මිරිස් (g)', '450'), ('කහ කුඩු (g)', '100'), ('කෑලි මිරිස් (g)', '100')):
            await sp.select_option('#bakery-low-product', label=name); await sp.fill('#bakery-low-amount', low); await sp.click('#bakery-low-form button'); await sp.wait_for_timeout(200)
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(1500)
        # production sheet
        await sp.evaluate("openView('work')")
        await sp.fill('#staff', 'Rajini')
        row = sp.locator('#items .row').first
        await row.locator('select').select_option('Patties'); await row.locator('input').fill('100')
        await sp.wait_for_timeout(300)
        await sp.locator('#live input[type=text]').first.fill('PT-1221')
        await sp.evaluate("document.getElementById('request').requestSubmit()"); await sp.wait_for_timeout(2500)
        await sp.evaluate("document.getElementById('notice').scrollIntoView({block:'center'})")
        await sp.screenshot(path=f'{OUT}/2-after-batch-sheet.png')
        await sp.evaluate('syncRequests()'); await sp.wait_for_timeout(1500)
        await sp.evaluate("openView('bakery-stock')"); await sp.wait_for_timeout(400)
        await sp.evaluate("window.scrollTo(0,0)")
        await sp.screenshot(path=f'{OUT}/1-cupboard-now.png')
        await sp.evaluate("document.getElementById('bakery-stock-form').scrollIntoView()")
        await sp.select_option('#bakery-stock-product', label='ගම්මිරිස්'); await sp.select_option('#bakery-stock-kind', 'in')
        await sp.fill('#bakery-stock-quantity', '500'); await sp.fill('#bakery-stock-batch', 'PP-1228')
        await sp.evaluate("document.getElementById('bakery-stock-form').scrollIntoView()")
        await sp.screenshot(path=f'{OUT}/3-refill-form.png')
        await sp.fill('#bakery-stock-quantity', ''); await sp.fill('#bakery-stock-batch', '')
        await sp.evaluate("document.getElementById('bakery-stock-history').open=true; document.getElementById('bakery-stock-history').scrollIntoView()")
        await sp.set_viewport_size({'width': 900, 'height': 700})
        await sp.wait_for_timeout(300)
        await sp.evaluate("document.getElementById('bakery-stock-history').scrollIntoView()")
        await sp.screenshot(path=f'{OUT}/4-history.png')
        ap, _ = await T.phone(b, T.ADMIN, 'thilina', port)
        await ap.evaluate('syncRequests()'); await ap.wait_for_timeout(1500)
        await ap.evaluate("openView('dashboard')"); await ap.wait_for_timeout(500)
        await ap.screenshot(path=f'{OUT}/5-admin-dashboard.png')
        await b.close()

srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8792), functools.partial(T.Quiet, directory=os.environ['SNACKS_ROOT']))
threading.Thread(target=srv.serve_forever, daemon=True).start()
asyncio.run(main(8792)); srv.shutdown(); print('done')
