# Main Store app – "Scan Store Request" (instructions to paste into the Main Store app's ChatGPT builder)

Copy everything below the line into the Main Store app's ChatGPT conversation (the project that hosts
https://new-monis-store.tastycrown129.chatgpt.site/). Then follow the "After it is built" steps at the end.

---

## Task

Add a **"Scan Store Request"** screen to the Main Store app. The New Monis **Snacks** app now prints
**Store Request bills** (bill number like `SR261222-H8RK`, printed as a Code 128 barcode). When a bill comes
to Main Store, the storekeeper scans it, checks the quantities, and approves. On approval:

1. the issued quantities are taken **out of Main Store stock** (recorded as a normal **Issue**, so they also
   appear in the daily Issue PDF report), and
2. the bill is marked **Issued** in the Snacks app (with the storekeeper's name and time).

Keep every existing feature, item ID, barcode and stock history unchanged. Bump the app version.

## Server link (Supabase, project `new-monis`)

- URL: `https://hmlrniqcccrjemltrkgy.supabase.co`
- Public key (publishable, safe to keep in server config): `sb_publishable_gEhLUpB0uhEwlSX0lAEqFQ_XEUCT1va`
- Secret: **`SNACKS_BRIDGE_SECRET`** – a 64-character value given separately by the owner. Store it **only as a
  server-side secret / environment variable** of the Main Store worker. Never put it in browser code, in the
  page, in logs or in Git.

All calls go **from the Main Store server (worker)**, not from the browser:

```
POST https://hmlrniqcccrjemltrkgy.supabase.co/rest/v1/rpc/<function>
Headers: apikey: <publishable key>
         Authorization: Bearer <publishable key>
         Content-Type: application/json
```

### 1. Read a bill – `snacks_store_bill`

Body: `{"bill_code": "SR261222-H8RK", "bridge_secret": SNACKS_BRIDGE_SECRET}`

Reply:
```json
{
  "bill_no": "SR261222-H8RK", "day": "2026-12-22", "note": "", "version": 1,
  "made_by": "maheesha", "made_at": "2026-12-22 11:16",
  "status": "WAITING",                       // or "ISSUED"
  "items": [ {"line": 1, "name": "අල", "unit": "kg", "requested": 2.2},
             {"line": 2, "name": "එළවළු තෙල්", "unit": "kg", "requested": 1},
             {"line": 11, "name": "Sugar", "unit": "kg", "requested": null} ],   // null = "as needed"
  "issued": null, "issued_by": null, "issued_at": null
}
```
Errors (HTTP 4xx with a message): not a Store Request bill, bill not found (Snacks phone not synced yet –
ask to try again), access denied (wrong secret).

### 2. Approve – `snacks_store_bill_issue`

Body:
```json
{ "bill_code": "SR261222-H8RK",
  "bridge_secret": SNACKS_BRIDGE_SECRET,
  "issued": [ {"line": 1, "qty": 2.0}, {"line": 2, "qty": 1}, {"line": 11, "qty": 3} ],
  "storekeeper": "Indrani",
  "issue_key": "8f6c2a8e-3c1b-4b7e-9d43-2b1f0f7a9c55" }
```
- `line` = the line number from the bill, `qty` = quantity actually given, in the **bill's unit** (0 allowed).
- `issue_key` = a UUID made **once** for this approval and reused if the call is retried. Sending the same
  approval again returns the bill with `"duplicate": true` (counted once).
- A bill that was already issued with a different `issue_key` is refused ("already issued by … at …").
- Reply: the bill (as in 1) with `"status": "ISSUED"`.

## Screen and flow

1. **Scan Store Request** button (Main Store / storekeeper roles only). Camera barcode scan (Code 128) with a
   typed fallback. Accept upper or lower case.
2. Show the bill: number, date, made by, time, note, and each line: name, unit, **Requested**, and an
   **Issued** box pre-filled with the requested quantity (empty for "as needed"). Show the Main Store stock
   on hand for each line.
3. **Match each line to a Main Store stock item** (by name; Sinhala names are used). If there is no sure
   match, the storekeeper picks the item once; **remember that mapping** for next time. Convert units
   (g↔kg, ml↔L) to the Main Store item's unit. A line can be skipped (issued 0).
4. If the bill's status is already **ISSUED**, show who issued it and when, and do **not** allow another issue.
5. **Approve** needs a two-step confirm and the storekeeper's name (default: signed-in user).
6. On approve, in this order:
   a. Make `issue_key` (UUID) and **save the Main Store Issue** (stock out) for all lines **in one transaction**,
      tagged with the bill number and `issue_key`. Refuse if stock would go below zero (show which items).
      If an Issue with this `issue_key` already exists, do not deduct again.
   b. Call `snacks_store_bill_issue` with the same `issue_key`. If it fails because of the network, keep it
      in a **pending queue** and retry automatically (and on app open); show "Waiting to send to Snacks".
      If it fails with "already issued", show the message to the Admin (stock was already deducted once –
      check the earlier issue).
7. Show a success screen and allow printing the issue note (bill no, items, issued qty, storekeeper,
   date/time Asia/Colombo, signature lines).
8. Record all times in Asia/Colombo.

## Tests before publishing

- Scan a real SR bill → items appear → approve → Main Store stock goes down by the issued quantities →
  the Snacks app shows "✓ Issued by Main Store · <name>".
- Approve twice / double-tap / network drop → stock deducted only once.
- Already issued bill → refused, no stock change.
- Unknown or mistyped code → clear message, no change.
- Existing Issue PDF report includes the new issues.

---

## After it is built (owner steps)

1. In the Main Store app's hosting settings, add the secret **`SNACKS_BRIDGE_SECRET`** with the value from the
   private file (`Snacks-Bridge-Secret-PRIVATE.txt`). Do not paste it into the chat or the code.
2. Publish the Main Store update, then test with one Store Request bill.
3. Tell Claude in the Snacks chat if anything does not match; the Snacks side can be checked from the
   server log.
