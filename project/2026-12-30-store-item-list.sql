-- New Monis Snacks – Store Request bills use the real Main Stores item list (2026-12-30, app 1.0.47). Safe to run again.
--   * snacks_store_items: the item list Main Stores already sends to this project (id, names, unit only – never prices or stock),
--     the last sack size used for each item, and which Main Stores item was chosen last time for each recipe name
--   * a bill line can carry the exact Main Stores item (sid) and sacks (packs x packSize); both are optional
--   * Main Stores receives them when it reads the bill, so the right stock item is chosen by itself
-- No data is changed or deleted.
create or replace function public.snacks_store_items()
 returns jsonb language plpgsql stable security definer set search_path to '' as $function$
begin
  if not exists (select 1 from snacks_private.sync_members where user_id = auth.uid()) then raise exception 'Membership required'; end if;
  return jsonb_build_object(
    'items', coalesce((select jsonb_agg(jsonb_build_object('id', s.item_id, 'en', s.en, 'si', s.si, 'u', s.unit) order by s.item_id)
                         from recipe_private.store_items s where s.active), '[]'::jsonb),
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
declare uid uuid := auth.uid(); role_name text; b jsonb; it jsonb; old snacks_private.store_requests; clean jsonb; items jsonb; d text; extra jsonb;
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
    where s.day = snacks_store_requests.day), '[]'));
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
                       'requested', i.x->'qty', 'sid', i.x->'sid', 'packs', i.x->'packs', 'packSize', i.x->'packSize') order by i.n), '[]'::jsonb)
                from jsonb_array_elements(s.payload->'items') with ordinality as i(x, n)),
    'status', case when s.issued_at is null then 'WAITING' else 'ISSUED' end,
    'issued', s.issued, 'issued_by', s.issued_by,
    'issued_at', to_char(s.issued_at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'));
$$;
revoke all on function snacks_private.store_bill_json(snacks_private.store_requests) from public, anon, authenticated;
