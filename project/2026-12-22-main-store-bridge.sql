-- New Monis Snacks – Main Store link for Store Request bills (2026-12-22). Safe to run again.
-- The Main Store app (hosted separately) scans an SR bill barcode, reads the bill, and when the
-- storekeeper approves it records the issued quantities here. It uses the same bridge secret as
-- snacks_main_stores_batch (only its SHA-256 is stored in the database).

alter table snacks_private.store_requests add column if not exists issued jsonb;
alter table snacks_private.store_requests add column if not exists issued_by text;
alter table snacks_private.store_requests add column if not exists issued_at timestamptz;
alter table snacks_private.store_requests add column if not exists issue_key text;

create or replace function snacks_private.bridge_ok(bridge_secret text) returns boolean
 language sql stable security definer set search_path to '' as $$
  -- the original Snacks bridge key, or the Store Request key made on 2026-12-22 (only hashes are kept)
  select coalesce(length(bridge_secret) = 64 and
    encode(extensions.digest(bridge_secret, 'sha256'), 'hex') in
      ('03b8daa1ec3f0f9f6ccdb43481f33777b386f5e966648d61c409b27549282f70',
       '3095b9eca3a19d0c1d3da43c0388ce29f7b253c33c7a0cb6380c8548fb1fbb88'), false);
$$;
revoke all on function snacks_private.bridge_ok(text) from public, anon, authenticated;

create or replace function snacks_private.store_bill_json(s snacks_private.store_requests) returns jsonb
 language sql stable security definer set search_path to '' as $$
  select jsonb_build_object(
    'bill_no', s.id, 'day', s.day, 'note', s.payload->>'note', 'version', s.version,
    'made_by', (select m.username from snacks_private.sync_members m where m.user_id = s.created_by),
    'made_at', to_char(s.created_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'),
    'items', (select coalesce(jsonb_agg(jsonb_build_object('line', i.n, 'name', i.x->>'name', 'unit', i.x->>'unit',
                       'requested', i.x->'qty') order by i.n), '[]'::jsonb)
                from jsonb_array_elements(s.payload->'items') with ordinality as i(x, n)),
    'status', case when s.issued_at is null then 'WAITING' else 'ISSUED' end,
    'issued', s.issued, 'issued_by', s.issued_by,
    'issued_at', to_char(s.issued_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'));
$$;
revoke all on function snacks_private.store_bill_json(snacks_private.store_requests) from public, anon, authenticated;

-- Main Store app: read a bill by its barcode (SRyymmdd-XXXX)
create or replace function public.snacks_store_bill(bill_code text, bridge_secret text)
 returns jsonb language plpgsql stable security definer set search_path to '' as $function$
declare s snacks_private.store_requests;
begin
  if not snacks_private.bridge_ok(bridge_secret) then raise exception 'Bill lookup denied' using errcode = '42501'; end if;
  if not coalesce(upper(btrim(bill_code)) ~ '^SR[0-9]{6}-[A-Z0-9]{4}$', false) then
    raise exception 'Not a Store Request bill' using errcode = '22023'; end if;
  select * into s from snacks_private.store_requests where id = upper(btrim(bill_code));
  if s.id is null then raise exception 'Bill not found (not synced yet?)' using errcode = 'P0002'; end if;
  return snacks_private.store_bill_json(s);
end $function$;

-- Main Store app: storekeeper approves. issued = [{line, qty}] (qty 0 allowed = not given).
-- issue_key: a UUID made by the Main Store app for this approval, so sending it twice counts once.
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
  update snacks_private.store_requests set issued = lines, issued_by = left(btrim(storekeeper), 80), issued_at = now(), issue_key = snacks_store_bill_issue.issue_key
   where id = s.id returning * into s;
  insert into snacks_private.change_log (actor, actor_name, kind, ref, summary, detail)
  values (null, 'Main Store: ' || s.issued_by, 'store', s.id,
          'Store request issued: ' || s.id || ' by ' || s.issued_by || case when diff = '' then ' (as requested)' else ' – differences' || diff end, lines);
  return snacks_private.store_bill_json(s);
end $function$;

revoke all on function public.snacks_store_bill(text, text) from public;
revoke all on function public.snacks_store_bill_issue(text, text, jsonb, text, text) from public;
revoke all on function public.snacks_store_bill(text, text) from authenticated;
revoke all on function public.snacks_store_bill_issue(text, text, jsonb, text, text) from authenticated;
-- same as snacks_main_stores_batch: called by the Main Store server with the anon key + bridge secret
grant execute on function public.snacks_store_bill(text, text) to anon;
grant execute on function public.snacks_store_bill_issue(text, text, jsonb, text, text) to anon;

-- Snacks app: bills show the Main Store issue; an issued bill cannot be changed
alter table snacks_private.store_requests add column if not exists issued jsonb;
create or replace function public.snacks_store_requests(day date, outgoing jsonb)
 returns jsonb language plpgsql security definer set search_path to '' as $function$
declare uid uuid := auth.uid(); role_name text; b jsonb; it jsonb; old snacks_private.store_requests; clean jsonb; items jsonb; d text;
begin
  select app_role into role_name from snacks_private.sync_members where user_id = uid;
  if role_name is null then raise exception 'Membership required'; end if;
  if day is null then raise exception 'Day required'; end if;
  if jsonb_typeof(outgoing) is distinct from 'array' or jsonb_array_length(outgoing) > 20 then raise exception 'Invalid bills'; end if;
  for b in select value from jsonb_array_elements(outgoing) loop
    if not coalesce((b->>'id') ~ '^SR[0-9]{6}-[A-Z0-9]{4}$', false) then raise exception 'Invalid bill number'; end if;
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
      items := items || jsonb_build_array(jsonb_build_object('name', btrim(it->>'name'), 'unit', btrim(it->>'unit'),
                 'recipe', coalesce(it->'recipe', 'null'::jsonb), 'qty', it->'qty'));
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
    where s.day = snacks_store_requests.day), '[]'));
end $function$;
revoke all on function public.snacks_store_requests(date, jsonb) from public, anon;
grant execute on function public.snacks_store_requests(date, jsonb) to authenticated;
