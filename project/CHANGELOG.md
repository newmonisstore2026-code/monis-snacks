# New Monis Snacks – changes

| Version | Date | What changed | Database |
|---|---|---|---|
| 1.0.42 | 2026-12-22 | New Daily Production tab: every batch sheet of the day as a row (product, qty, batch no, MFD, EXP, made by, entered by), bar chart + total, pick any date, Edit (qty, MFD, EXP, made by, reason) shared with all phones with who/when (works offline, sent later), A4 print with Prepared/Checked/Approved lines. Phone view shows one card per batch. | project/2026-12-22-daily-production.sql |
| 1.0.41 | 2026-12-21 | Upper Bakery Stock → spices cupboard: "Cupboard now" cards (left / Low / Out), low-stock warning level per item (also on Admin Dashboard), refill with pack batch number, stock count, unit "boxes", date & time + who for every entry (server time), production batch sheet automatically takes the Upper Bakery recipe amounts out (g↔kg, ml↔l). Unit choice no longer resets when a sync redraws the screen. Laptop copy brought up to 1.0.40+ (it was still 1.0.39). | project/2026-12-21-spices-cupboard.sql |
