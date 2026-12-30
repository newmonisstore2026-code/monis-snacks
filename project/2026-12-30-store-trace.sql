-- New Monis Snacks – MFG date, EXP date, batch number and remarks from Main Stores on the Store Request bill (2026-12-30, app 1.0.50).
-- Run after 2026-12-30-store-names-prices.sql. Safe to run again. Two functions only: no table, no existing bill and no access is changed.
--   * store_bill_json: also gives Main Stores the recipe quantity of each line
--   * snacks_store_bill_issue: each issued line may bring mfg, exp (YYYY-MM-DD), batch (80) and remarks (200); all optional, older Main Stores versions do not send them
-- Corrected names, new items with their price, and deleted bills work as in 1.0.49.
create or replace function snacks_private.store_bill_json(s snacks_private.store_requests) returns jsonb
 language sql stable security definer set search_path to '' as $$
  select jsonb_build_object(
    'bill_no', s.id, 'day', s.day, 'note', s.payload->>'note', 'version', s.version,
    'made_by', (select m.username from snacks_private.sync_members m where m.user_id = s.created_by),
    'made_at', to_char(s.created_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'),
    'items', (select coalesce(jsonb_agg(jsonb_build_object('line', i.n, 'name', i.x->>'name', 'unit', i.x->>'unit',
                       'requested', i.x->'qty', 'recipe', i.x->'recipe', 'sid', i.x->'sid', 'packs', i.x->'packs', 'packSize', i.x->'packSize',
                       'fixed', exists (select 1 from snacks_private.store_names f where f.to_name = i.x->>'name'),
                       'newItem', (select jsonb_build_object('unit', w.unit, 'price', w.price) from snacks_private.store_new_items w
                                    where not i.x ? 'sid' and w.key = snacks_private.name_key(i.x->>'name'))) order by i.n), '[]'::jsonb)
                from jsonb_array_elements(s.payload->'items') with ordinality as i(x, n)),
    'status', case when s.issued_at is null then 'WAITING' else 'ISSUED' end,
    'issued', s.issued, 'issued_by', s.issued_by,
    'issued_at', to_char(s.issued_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'));
$$;
revoke all on function snacks_private.store_bill_json(snacks_private.store_requests) from public, anon, authenticated;

create or replace function public.snacks_store_bill_issue(bill_code text, bridge_secret text, issued jsonb,
                                                          storekeeper text, issue_key text)
 returns jsonb language plpgsql security definer set search_path to '' as $function$
declare s snacks_private.store_requests; it jsonb; lines jsonb := '[]'::jsonb; n int; q numeric; req jsonb; diff text := ''; trace jsonb; f text; v text;
begin
  if not snacks_private.bridge_ok(bridge_secret) then raise exception 'Bill issue denied' using errcode = '42501'; end if;
  if not coalesce(char_length(btrim(storekeeper)) between 1 and 80, false) then raise exception 'Storekeeper name required' using errcode = '22023'; end if;
  if not coalesce(issue_key ~ '^[0-9a-fA-F-]{16,64}$', false) then raise exception 'issue_key required' using errcode = '22023'; end if;
  select * into s from snacks_private.store_requests where id = upper(btrim(bill_code)) for update;
  if s.id is null then raise exception 'Bill not found' using errcode = 'P0002'; end if;
  if s.issued_at is not null then
    if s.issue_key = issue_key then return snacks_private.store_bill_json(s) || jsonb_build_object('duplicate', true); end if;
    raise exception 'Bill % was already issued by % at %', s.id, s.issued_by,
      to_char(s.issued_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI') using errcode = '23505';
  end if;
  if jsonb_typeof(issued) is distinct from 'array' then raise exception 'issued must be a list' using errcode = '22023'; end if;
  for it in select value from jsonb_array_elements(issued) loop
    n := (it->>'line')::int;
    req := s.payload->'items'->(n - 1);
    if req is null then raise exception 'Line % is not on bill %', n, s.id using errcode = '22023'; end if;
    if jsonb_typeof(it->'qty') is distinct from 'number' or (it->>'qty')::numeric < 0 or (it->>'qty')::numeric > 1000000 then
      raise exception 'Issued quantity for % is not valid', req->>'name' using errcode = '22023'; end if;
    q := (it->>'qty')::numeric;
    -- optional: what the storekeeper typed about the pack. Same limits as the Main Stores app, which checks them before its stock moves.
    trace := '{}'::jsonb;
    foreach f in array array['mfg','exp','batch','remarks'] loop
      if jsonb_typeof(it->f) is null or jsonb_typeof(it->f) = 'null' then continue; end if;
      if jsonb_typeof(it->f) <> 'string' then raise exception '% for % is not valid', f, req->>'name' using errcode = '22023'; end if;
      v := btrim(it->>f);
      if v = '' then continue; end if;
      if f in ('mfg','exp') then
        if v !~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$' or not pg_input_is_valid(v, 'date') then
          raise exception '% date for % is not valid', upper(f), req->>'name' using errcode = '22023'; end if;
      elsif char_length(v) > (case f when 'batch' then 80 else 200 end) then
        raise exception '% for % is too long', f, req->>'name' using errcode = '22023';
      end if;
      trace := trace || jsonb_build_object(f, v);
    end loop;
    if (trace->>'exp')::date < (trace->>'mfg')::date then raise exception 'EXP date for % is before its MFG date', req->>'name' using errcode = '22023'; end if;
    lines := lines || jsonb_build_array(jsonb_build_object('line', n, 'name', req->>'name', 'unit', req->>'unit',
               'requested', req->'qty', 'qty', q) || trace);
    if req->'qty' = 'null'::jsonb or q <> (req->>'qty')::numeric then
      diff := diff || '; ' || (req->>'name') || ' ' || coalesce(req->>'qty', 'as needed') || ' → ' || q::text || ' ' || (req->>'unit');
    end if;
  end loop;
  if jsonb_array_length(lines) = 0 then raise exception 'Nothing issued' using errcode = '22023'; end if;
  update snacks_private.store_requests set issued = lines, issued_by = left(btrim(storekeeper), 80), issued_at = now(), issue_key = snacks_store_bill_issue.issue_key,
         deleted_at = null   -- the goods did leave the store, so a bill deleted at the same moment counts again
   where id = s.id returning * into s;
  insert into snacks_private.change_log (actor, actor_name, kind, ref, summary, detail)
  values (null, 'Main Store: ' || s.issued_by, 'store', s.id,
          'Store request issued: ' || s.id || ' by ' || s.issued_by || case when diff = '' then ' (as requested)' else ' – differences' || diff end, lines);
  return snacks_private.store_bill_json(s);
end $function$;
revoke all on function public.snacks_store_bill_issue(text, text, jsonb, text, text) from public, authenticated;
grant execute on function public.snacks_store_bill_issue(text, text, jsonb, text, text) to anon;
