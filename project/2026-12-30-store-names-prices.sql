-- New Monis Snacks – correct an ingredient name, and price an item that Main Stores does not have yet, on the Store Request bill
-- (2026-12-30, app 1.0.49). Safe to run again.
--   * snacks_private.store_names: a name corrected by the Admin on a bill. Every phone shows the corrected name in its recipes.
--     Recipes themselves are not rewritten, so a correction can always be corrected again.
--   * snacks_private.store_new_items: an item that Main Stores does not have yet, with its unit and price.
--     The price goes to the Admin, to the person who typed it and to Main Stores only. It is never kept on the bill.
--   * a bill line may bring was (the old name or names), newItem, priceUnit and price; all are optional
--   * the Admin can delete a Store Request bill that Main Stores has not issued (a trial or a mistake): its batch sheets can go on a
--     new bill, Main Stores cannot load it any more, and it stays in the database and the Change Log with who, when and why
-- No existing data is changed or deleted.
alter table snacks_private.store_requests add column if not exists deleted_at timestamptz;
alter table snacks_private.store_requests add column if not exists deleted_by uuid;
alter table snacks_private.store_requests add column if not exists delete_reason text;
create table if not exists snacks_private.store_names (
  from_key text primary key check (char_length(from_key) between 1 and 100),
  to_name text not null check (char_length(to_name) between 1 and 100),
  by_user uuid not null, at timestamptz not null default now());
create table if not exists snacks_private.store_new_items (
  key text primary key check (char_length(key) between 1 and 100),
  name text not null check (char_length(name) between 1 and 100),
  unit text not null check (unit in ('kg','g','L','ml','pcs','pack')),
  price numeric check (price > 0 and price <= 10000000),
  by_user uuid not null, at timestamptz not null default now());
alter table snacks_private.store_names enable row level security;
alter table snacks_private.store_new_items enable row level security;
revoke all on snacks_private.store_names, snacks_private.store_new_items from public, anon, authenticated;

create or replace function snacks_private.name_key(v text) returns text
 language sql immutable set search_path to '' as $$ select lower(normalize(regexp_replace(btrim(v), '\s+', ' ', 'g'), NFC)) $$;
revoke all on function snacks_private.name_key(text) from public, anon, authenticated;

-- One corrected name: old names that already pointed at the old name follow it, and a name never points at itself.
create or replace function snacks_private.store_rename(uid uuid, bill text, old_name text, new_name text) returns void
 language plpgsql security definer set search_path to '' as $$
declare a text := snacks_private.name_key(old_name); b text := snacks_private.name_key(new_name); hit int;
begin
  if a = b then return; end if;
  update snacks_private.store_names set to_name = new_name, by_user = uid, at = now()
   where snacks_private.name_key(to_name) = a and to_name <> new_name;
  insert into snacks_private.store_names as n (from_key, to_name, by_user) values (a, new_name, uid)
    on conflict (from_key) do update set to_name = excluded.to_name, by_user = excluded.by_user, at = now() where n.to_name <> excluded.to_name;
  get diagnostics hit = row_count;
  delete from snacks_private.store_names where from_key = b or from_key = snacks_private.name_key(to_name);
  if exists (select 1 from snacks_private.store_new_items where key = b) then delete from snacks_private.store_new_items where key = a;
  else update snacks_private.store_new_items set key = b, name = new_name where key = a; end if;
  if hit > 0 then perform snacks_private.log_change('store', bill, 'Ingredient name corrected in all recipes: ' || old_name || ' → ' || new_name,
    jsonb_build_object('from', old_name, 'to', new_name)); end if;
end $$;
revoke all on function snacks_private.store_rename(uuid, text, text, text) from public, anon, authenticated;

create or replace function snacks_private.store_price(uid uuid, bill text, item text, u text, amount numeric) returns void
 language plpgsql security definer set search_path to '' as $$
declare k text := snacks_private.name_key(item); old snacks_private.store_new_items;
begin
  select * into old from snacks_private.store_new_items where key = k for update;
  if old.key is not null and old.unit = u and (amount is null or amount is not distinct from old.price) then return; end if;
  insert into snacks_private.store_new_items as n (key, name, unit, price, by_user) values (k, item, u, amount, uid)
    on conflict (key) do update set name = excluded.name, unit = excluded.unit,
      price = coalesce(excluded.price, case when n.unit = excluded.unit then n.price end), by_user = excluded.by_user, at = now();
  perform snacks_private.log_change('store', bill, case when old.key is null then 'New item for Main Stores: ' else 'New item changed: ' end || item,
    jsonb_build_object('name', item, 'unit', u, 'before', old.price, 'price', amount));
end $$;
revoke all on function snacks_private.store_price(uuid, text, text, text, numeric) from public, anon, authenticated;

create or replace function public.snacks_store_items()
 returns jsonb language plpgsql stable security definer set search_path to '' as $function$
declare uid uuid := auth.uid(); role_name text;
begin
  select app_role into role_name from snacks_private.sync_members where user_id = uid;
  if role_name is null then raise exception 'Membership required'; end if;
  return jsonb_build_object(
    'items', coalesce((select jsonb_agg(jsonb_build_object('id', s.item_id, 'en', s.en, 'si', s.si, 'u', s.unit) order by s.item_id)
                         from recipe_private.store_items s where s.active), '[]'::jsonb),
    'names', coalesce((select jsonb_object_agg(n.from_key, n.to_name) from snacks_private.store_names n), '{}'::jsonb),
    'newItems', coalesce((select jsonb_object_agg(n.key, jsonb_build_object('unit', n.unit, 'priced', n.price is not null)
                            || case when role_name = 'admin' or n.by_user = uid then jsonb_build_object('price', n.price) else '{}'::jsonb end)
                            from snacks_private.store_new_items n), '{}'::jsonb),
    'sacks', coalesce((select jsonb_object_agg(x.sid, x.size) from (
        select distinct on (i->>'sid') i->>'sid' sid, i->'packSize' size
          from snacks_private.store_requests r, jsonb_array_elements(r.payload->'items') i
         where i ? 'sid' and i ? 'packSize' order by i->>'sid', coalesce(r.updated_at, r.created_at) desc) x), '{}'::jsonb),
    'links', coalesce((select jsonb_object_agg(x.name, x.sid) from (
        select distinct on (lower(i->>'name')) lower(i->>'name') as name, i->>'sid' sid
          from snacks_private.store_requests r, jsonb_array_elements(r.payload->'items') i
         where i ? 'sid' order by lower(i->>'name'), coalesce(r.updated_at, r.created_at) desc) x), '{}'::jsonb));
end $function$;
revoke all on function public.snacks_store_items() from public, anon;
grant execute on function public.snacks_store_items() to authenticated;

create or replace function public.snacks_store_requests(day date, outgoing jsonb)
 returns jsonb language plpgsql security definer set search_path to '' as $function$
declare uid uuid := auth.uid(); role_name text; b jsonb; it jsonb; old snacks_private.store_requests; clean jsonb; items jsonb; d text; extra jsonb; w text;
begin
  select app_role into role_name from snacks_private.sync_members where user_id = uid;
  if role_name is null then raise exception 'Membership required'; end if;
  if day is null then raise exception 'Day required'; end if;
  if jsonb_typeof(outgoing) is distinct from 'array' or jsonb_array_length(outgoing) > 20 then raise exception 'Invalid bills'; end if;
  for b in select value from jsonb_array_elements(outgoing) loop
    if not coalesce((b->>'id') ~ '^SR[0-9]{6}-[A-Z0-9]{4}$', false) then raise exception 'Invalid bill number'; end if;
    -- a change that another phone made before the Admin deleted the bill does not bring it back
    continue when exists (select 1 from snacks_private.store_requests x where x.id = b->>'id' and x.deleted_at is not null);
    if jsonb_typeof(b->'items') is distinct from 'array' or jsonb_array_length(b->'items') not between 1 and 150 then
      raise exception 'A bill needs 1 to 150 items'; end if;
    items := '[]'::jsonb;
    for it in select value from jsonb_array_elements(b->'items') loop
      if not coalesce(char_length(btrim(it->>'name')) between 1 and 100 and char_length(btrim(it->>'unit')) between 1 and 25, false)
        then raise exception 'Invalid item'; end if;
      if not (it->'qty' = 'null'::jsonb or (jsonb_typeof(it->'qty') = 'number' and (it->>'qty')::numeric > 0 and (it->>'qty')::numeric <= 1000000))
        then raise exception 'Quantity for % must be more than 0', it->>'name'; end if;
      if not (it->'recipe' is null or it->'recipe' = 'null'::jsonb or (jsonb_typeof(it->'recipe') = 'number' and (it->>'recipe')::numeric >= 0))
        then raise exception 'Invalid recipe amount'; end if;
      -- optional: the exact Main Stores item (sid) and sacks (packs x packSize = qty). Older app versions do not send them.
      extra := '{}'::jsonb;
      if coalesce(it->>'sid', '') <> '' then
        if it->>'sid' !~ '^[A-Za-z0-9_-]{1,100}$' then raise exception 'Invalid Main Stores item'; end if;
        extra := extra || jsonb_build_object('sid', it->>'sid');
      end if;
      if jsonb_typeof(it->'packs') = 'number' and jsonb_typeof(it->'packSize') = 'number' and jsonb_typeof(it->'qty') = 'number' then
        if (it->>'packs')::numeric <= 0 or (it->>'packSize')::numeric <= 0
           or abs((it->>'packs')::numeric * (it->>'packSize')::numeric - (it->>'qty')::numeric) > 0.01 then
          raise exception 'Sacks for % do not match the quantity', it->>'name'; end if;
        extra := extra || jsonb_build_object('packs', it->'packs', 'packSize', it->'packSize');
      end if;
      -- optional: a name corrected on this bill (Admin: in every recipe; others: on this bill only) and a new item with its price
      if jsonb_typeof(it->'was') = 'array' and role_name = 'admin' then
        if jsonb_array_length(it->'was') > 20 then raise exception 'Invalid old name'; end if;
        for w in select btrim(value) from jsonb_array_elements_text(it->'was') loop
          if not coalesce(char_length(w) between 1 and 100, false) then raise exception 'Invalid old name'; end if;
          perform snacks_private.store_rename(uid, b->>'id', w, btrim(it->>'name'));
        end loop;
      end if;
      if it->'newItem' = 'true'::jsonb and not extra ? 'sid' then
        if not coalesce(it->>'priceUnit' in ('kg','g','L','ml','pcs','pack'), false) then raise exception 'Choose the unit for the price of %', it->>'name'; end if;
        if not (it->'price' is null or it->'price' = 'null'::jsonb or (jsonb_typeof(it->'price') = 'number' and (it->>'price')::numeric > 0 and (it->>'price')::numeric <= 10000000))
          then raise exception 'Price for % must be more than 0', it->>'name'; end if;
        perform snacks_private.store_price(uid, b->>'id', btrim(it->>'name'), it->>'priceUnit', nullif(it->'price', 'null'::jsonb)::numeric);
      end if;
      items := items || jsonb_build_array(jsonb_build_object('name', btrim(it->>'name'), 'unit', btrim(it->>'unit'),
                 'recipe', coalesce(it->'recipe', 'null'::jsonb), 'qty', it->'qty') || extra);
    end loop;
    clean := jsonb_build_object('id', b->>'id', 'day', day, 'items', items,
               'requestIds', case when jsonb_typeof(b->'requestIds') = 'array' then b->'requestIds' else '[]'::jsonb end,
               'note', left(btrim(coalesce(b->>'note', '')), 300));
    select * into old from snacks_private.store_requests where id = b->>'id' for update;
    if old.id is null then
      insert into snacks_private.store_requests (id, day, payload, created_by) values (b->>'id', day, clean, uid);
      perform snacks_private.log_change('store', b->>'id', 'Store request created: ' || (b->>'id') || ' · ' ||
        jsonb_array_length(items) || ' items' || coalesce(' · ' || nullif(clean->>'note', ''), ''), clean);
    elsif old.payload is distinct from clean then
      if old.issued_at is not null then
        raise exception 'Bill % was already issued by Main Store (%) – it cannot be changed', old.id, old.issued_by;
      end if;
      select string_agg(case when o.nm is null then '+ ' || n.nm || ' ' || coalesce(n.q, 'as needed') || ' ' || n.u
                             when n.nm is null then '− ' || o.nm
                             else o.nm || ' ' || coalesce(o.q, 'as needed') || ' → ' || coalesce(n.q, 'as needed') || ' ' || n.u end, '; ')
        into d
        from (select x->>'name' nm, x->>'qty' q, x->>'unit' u from jsonb_array_elements(old.payload->'items') x) o
        full join (select x->>'name' nm, x->>'qty' q, x->>'unit' u from jsonb_array_elements(items) x) n on o.nm = n.nm
       where o.nm is null or n.nm is null or o.q is distinct from n.q or o.u is distinct from n.u;
      update snacks_private.store_requests set payload = clean, version = version + 1, updated_by = uid, updated_at = now()
       where id = old.id;
      perform snacks_private.log_change('store', b->>'id', 'Store request changed: ' || (b->>'id') || coalesce(': ' || d, ''),
        jsonb_build_object('before', old.payload, 'after', clean));
    end if;
  end loop;
  return jsonb_build_object('bills', coalesce((select jsonb_agg(s.payload || jsonb_build_object(
      'version', s.version,
      '_at', to_char(s.created_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'),
      '_by', coalesce(c.username, ''),
      '_updated', case when s.updated_at is null then null else to_char(s.updated_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI') end,
      '_updatedBy', u.username,
      '_issued', s.issued, '_issuedBy', s.issued_by,
      '_issuedAt', case when s.issued_at is null then null else to_char(s.issued_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI') end) order by s.created_at)
    from snacks_private.store_requests s
    left join snacks_private.sync_members c on c.user_id = s.created_by
    left join snacks_private.sync_members u on u.user_id = s.updated_by
    where s.day = snacks_store_requests.day and s.deleted_at is null), '[]'));
end $function$;
revoke all on function public.snacks_store_requests(date, jsonb) from public, anon;
grant execute on function public.snacks_store_requests(date, jsonb) to authenticated;

create or replace function snacks_private.store_bill_json(s snacks_private.store_requests) returns jsonb
 language sql stable security definer set search_path to '' as $$
  select jsonb_build_object(
    'bill_no', s.id, 'day', s.day, 'note', s.payload->>'note', 'version', s.version,
    'made_by', (select m.username from snacks_private.sync_members m where m.user_id = s.created_by),
    'made_at', to_char(s.created_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'),
    'items', (select coalesce(jsonb_agg(jsonb_build_object('line', i.n, 'name', i.x->>'name', 'unit', i.x->>'unit',
                       'requested', i.x->'qty', 'sid', i.x->'sid', 'packs', i.x->'packs', 'packSize', i.x->'packSize',
                       'fixed', exists (select 1 from snacks_private.store_names f where f.to_name = i.x->>'name'),
                       'newItem', (select jsonb_build_object('unit', w.unit, 'price', w.price) from snacks_private.store_new_items w
                                    where not i.x ? 'sid' and w.key = snacks_private.name_key(i.x->>'name'))) order by i.n), '[]'::jsonb)
                from jsonb_array_elements(s.payload->'items') with ordinality as i(x, n)),
    'status', case when s.issued_at is null then 'WAITING' else 'ISSUED' end,
    'issued', s.issued, 'issued_by', s.issued_by,
    'issued_at', to_char(s.issued_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'));
$$;
revoke all on function snacks_private.store_bill_json(snacks_private.store_requests) from public, anon, authenticated;

-- Admin: delete a bill that Main Stores has not issued yet
create or replace function public.snacks_store_delete(bill text, reason text)
 returns jsonb language plpgsql security definer set search_path to '' as $function$
declare uid uuid := auth.uid(); s snacks_private.store_requests; why text := left(btrim(coalesce(reason, '')), 200);
begin
  if not exists (select 1 from snacks_private.sync_members where user_id = uid and app_role = 'admin') then
    raise exception 'Admin required' using errcode = '42501'; end if;
  select * into s from snacks_private.store_requests where id = bill for update;
  if s.id is null then raise exception 'Bill not found'; end if;
  if s.deleted_at is not null then return jsonb_build_object('status', 'deleted', 'duplicate', true); end if;
  if s.issued_at is not null then raise exception 'Bill % was already issued by Main Store (%), so it cannot be deleted', s.id, s.issued_by; end if;
  if why = '' then raise exception 'Reason required'; end if;
  update snacks_private.store_requests set deleted_at = now(), deleted_by = uid, delete_reason = why where id = s.id;
  perform snacks_private.log_change('store', s.id, 'Store request deleted: ' || s.id || ' · ' || jsonb_array_length(s.payload->'items') || ' items · ' || why, s.payload);
  return jsonb_build_object('status', 'deleted');
end $function$;
revoke all on function public.snacks_store_delete(text, text) from public, anon;
grant execute on function public.snacks_store_delete(text, text) to authenticated;

-- Main Store app: a deleted bill cannot be loaded (same access as before)
create or replace function public.snacks_store_bill(bill_code text, bridge_secret text)
 returns jsonb language plpgsql stable security definer set search_path to '' as $function$
declare s snacks_private.store_requests;
begin
  if not snacks_private.bridge_ok(bridge_secret) then raise exception 'Bill lookup denied' using errcode = '42501'; end if;
  if not coalesce(upper(btrim(bill_code)) ~ '^SR[0-9]{6}-[A-Z0-9]{4}$', false) then
    raise exception 'Not a Store Request bill' using errcode = '22023'; end if;
  select * into s from snacks_private.store_requests where id = upper(btrim(bill_code));
  if s.deleted_at is not null then raise exception 'Bill not found (deleted by the Snacks Admin)' using errcode = 'P0002'; end if;
  if s.id is null then raise exception 'Bill not found (not synced yet?)' using errcode = 'P0002'; end if;
  return snacks_private.store_bill_json(s);
end $function$;

create or replace function public.snacks_store_bill_issue(bill_code text, bridge_secret text, issued jsonb,
                                                          storekeeper text, issue_key text)
 returns jsonb language plpgsql security definer set search_path to '' as $function$
declare s snacks_private.store_requests; it jsonb; lines jsonb := '[]'::jsonb; n int; q numeric; req jsonb; diff text := '';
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
    if jsonb_typeof(it->'qty') <> 'number' or (it->>'qty')::numeric < 0 or (it->>'qty')::numeric > 1000000 then
      raise exception 'Issued quantity for % is not valid', req->>'name' using errcode = '22023'; end if;
    q := (it->>'qty')::numeric;
    lines := lines || jsonb_build_array(jsonb_build_object('line', n, 'name', req->>'name', 'unit', req->>'unit',
               'requested', req->'qty', 'qty', q));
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

revoke all on function public.snacks_store_bill(text, text) from public, authenticated;
revoke all on function public.snacks_store_bill_issue(text, text, jsonb, text, text) from public, authenticated;
grant execute on function public.snacks_store_bill(text, text) to anon;
grant execute on function public.snacks_store_bill_issue(text, text, jsonb, text, text) to anon;
