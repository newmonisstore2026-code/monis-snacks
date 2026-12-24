-- New Monis Snacks – Stock Adjustment tab, Admin only (2026-12-24). Safe to run again.
--  * Admin removes a quantity from a batch number, puts it back, or adds a batch that was never entered
--  * every adjustment is a new line with reason, who and server time; nothing is edited or deleted
--  * a batch can never go below 0; the same id sent twice is counted once
--  * Daily Production of every phone shows the adjusted quantity (read only)

create table if not exists snacks_private.stock_adjustments (
  seq bigint generated always as identity primary key,
  id text unique not null,
  day date not null,
  rkey text not null,                       -- request id # batch number, or ADJ-<id> for a batch added here
  product text not null,
  batch text not null,
  kind text not null check (kind in ('add', 'remove')),
  qty int not null check (qty between 1 and 100000),
  reason text not null,
  actor uuid not null,
  at timestamptz not null default now()
);
create index if not exists stock_adjustments_day on snacks_private.stock_adjustments (day, rkey);
create table if not exists snacks_private.archived_stock_adjustments (
  reset_at timestamptz not null, seq bigint, id text, day date, rkey text, product text, batch text,
  kind text, qty int, reason text, actor uuid, at timestamptz);
revoke all on snacks_private.stock_adjustments, snacks_private.archived_stock_adjustments from public, anon, authenticated;

create or replace function snacks_private.adjustments_json(p_day date) returns jsonb
 language sql stable security definer set search_path to '' as $$
  select coalesce(jsonb_agg(jsonb_build_object('id', a.id, 'key', a.rkey, 'product', a.product, 'batch', a.batch,
      'kind', a.kind, 'qty', a.qty, 'reason', a.reason,
      '_at', to_char(a.at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'), '_by', coalesce(m.username, '')) order by a.seq), '[]'::jsonb)
    from snacks_private.stock_adjustments a left join snacks_private.sync_members m on m.user_id = a.actor
   where a.day = p_day;
$$;
revoke all on function snacks_private.adjustments_json(date) from public, anon, authenticated;

-- day: production date. change: null (only read) or {id, kind, key, product, batch, qty, reason}
--   key given = an existing batch of that day; key empty + kind add = a new batch
create or replace function public.snacks_stock_adjust(day date, change jsonb)
 returns jsonb language plpgsql security definer set search_path to '' as $function$
declare uid uuid := auth.uid(); k text; q int; r text; rk text; prod text; bat text; have bigint; old snacks_private.stock_adjustments;
begin
  if not exists (select from snacks_private.sync_members where user_id = uid and app_role = 'admin') then
    raise exception 'Admin required' using errcode = '42501';
  end if;
  if day is null then raise exception 'Day required'; end if;
  if change is not null and change <> 'null'::jsonb then
    if not coalesce(length(change->>'id') between 8 and 64 and octet_length(change::text) < 4000, false) then raise exception 'Invalid adjustment'; end if;
    perform pg_advisory_xact_lock(48024, 744);     -- same lock as Master Reset
    perform pg_advisory_xact_lock(310732);         -- one adjustment at a time
    select * into old from snacks_private.stock_adjustments where id = change->>'id';
    if old.id is null then
      k := change->>'kind';
      r := left(btrim(coalesce(change->>'reason', '')), 200);
      if k is null or k not in ('add', 'remove') then raise exception 'Invalid adjustment'; end if;
      if not coalesce(change->>'qty' ~ '^[0-9]{1,6}$', false) then raise exception 'Quantity must be 1 to 100000'; end if;
      q := (change->>'qty')::int;
      if q not between 1 and 100000 then raise exception 'Quantity must be 1 to 100000'; end if;
      if char_length(r) < 3 then raise exception 'Reason required'; end if;
      rk := nullif(change->>'key', '');
      if rk is not null then
        select p->>'name', p->>'batchNumber',
               coalesce((select (e.edit->>'quantity')::bigint from snacks_private.production_edits e where e.rkey = rk order by e.seq desc limit 1),
                        (p->>'quantity')::bigint)
          into prod, bat, have
          from snacks_private.requests rq cross join lateral jsonb_array_elements(rq.payload->'products') p
         where rq.payload->>'date' = day::text and rq.request_id || '#' || (p->>'batchNumber') = rk limit 1;
        if prod is null then
          select a.product, a.batch, 0 into prod, bat, have from snacks_private.stock_adjustments a
           where a.day = snacks_stock_adjust.day and a.rkey = rk and a.rkey = 'ADJ-' || a.id;
        end if;
        if prod is null then raise exception 'Batch not found for this day'; end if;
        have := have + coalesce((select sum(case a.kind when 'add' then a.qty else -a.qty end)
                                   from snacks_private.stock_adjustments a where a.rkey = rk), 0);
        if k = 'remove' and q > have then raise exception 'Only % left in this batch', greatest(have, 0); end if;
      else
        if k <> 'add' then raise exception 'Choose the batch to remove'; end if;
        prod := btrim(coalesce(change->>'product', ''));
        bat := upper(btrim(coalesce(change->>'batch', '')));
        if char_length(prod) not between 1 and 100 then raise exception 'Product required'; end if;
        if char_length(bat) not between 1 and 30 then raise exception 'Batch number required'; end if;
        if exists (select from snacks_private.stock_adjustments a where upper(a.batch) = bat)
           or exists (select from snacks_private.requests rq cross join lateral jsonb_array_elements(rq.payload->'products') p
                       where upper(btrim(p->>'batchNumber')) = bat) then
          raise exception 'Batch number already used'; end if;
        rk := 'ADJ-' || (change->>'id');
      end if;
      insert into snacks_private.stock_adjustments (id, day, rkey, product, batch, kind, qty, reason, actor)
      values (change->>'id', day, rk, prod, bat, k, q, r, uid);
      perform snacks_private.log_change('adjust', rk, 'Stock adjustment: ' || prod || ' · batch ' || bat || ' ' ||
        case k when 'add' then '+ ' else '− ' end || q || ' · ' || r || ' · production ' || day, change);
    end if;
  end if;
  return public.snacks_daily_production(day, '[]'::jsonb);
end $function$;
revoke all on function public.snacks_stock_adjust(date, jsonb) from public, anon;
grant execute on function public.snacks_stock_adjust(date, jsonb) to authenticated;

-- Daily Production reply now also carries the day's adjustments (everything else unchanged)
create or replace function public.snacks_daily_production(day date, changes jsonb)
 returns jsonb
 language plpgsql
 security definer
 set search_path to ''
as $function$
declare uid uuid := auth.uid(); role_name text; c jsonb; q int; m date; x date; s text; n text;
begin
  select app_role into role_name from snacks_private.sync_members where user_id = uid;
  if role_name is null then raise exception 'Membership required'; end if;
  if day is null then raise exception 'Day required'; end if;
  if jsonb_typeof(changes) is distinct from 'array' or jsonb_array_length(changes) > 100 then raise exception 'Invalid changes'; end if;
  for c in select value from jsonb_array_elements(changes) loop
    if not coalesce(length(c->>'id') between 8 and 64 and length(c->>'key') between 3 and 200
         and octet_length(c::text) < 4000, false) then raise exception 'Invalid change'; end if;
    if exists (select from snacks_private.production_edits where id = c->>'id') then continue; end if;
    begin
      q := (c->>'quantity')::int;
      m := nullif(c->>'mfd', '')::date;
      x := nullif(c->>'exp', '')::date;
    exception when others then raise exception 'Invalid quantity or date';
    end;
    if q is null or q < 0 or q > 100000 then raise exception 'Quantity must be 0 to 100000'; end if;
    if m is null then raise exception 'Manufacture date required'; end if;
    if x is not null and x < m then raise exception 'Expiry date is before the manufacture date'; end if;
    s := left(btrim(coalesce(c->>'staff', '')), 200);
    n := left(btrim(coalesce(c->>'note', '')), 200);
    insert into snacks_private.production_edits (id, rkey, edit, actor)
    values (c->>'id', c->>'key', jsonb_build_object('quantity', q, 'mfd', m, 'exp', x, 'staff', s, 'note', n), uid)
    on conflict (id) do nothing;
  end loop;
  return jsonb_build_object(
    'adjustments', snacks_private.adjustments_json(day),
    'requests', coalesce((select jsonb_agg(r.payload order by r.received_at)
                          from snacks_private.requests r where r.payload->>'date' = day::text), '[]'),
    'edits', coalesce((select jsonb_object_agg(e.rkey, e.edit || jsonb_build_object(
                             '_at', to_char(e.at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'),
                             '_by', coalesce(mb.username, '')))
                       from (select distinct on (rkey) * from snacks_private.production_edits order by rkey, seq desc) e
                       left join snacks_private.sync_members mb on mb.user_id = e.actor
                       where exists (select from snacks_private.requests r2 where r2.payload->>'date' = day::text
                                       and left(e.rkey, length(r2.request_id) + 1) = r2.request_id || '#')), '{}'));
end $function$;

-- a batch number used by an adjustment counts as taken
create or replace function public.snacks_batch_numbers_taken(batch_numbers text[])
 returns jsonb language plpgsql stable security definer set search_path to '' as $function$
begin
  if not exists (select 1 from snacks_private.sync_members where user_id = auth.uid()) then
    raise exception 'Snacks sync access denied' using errcode = '42501';
  end if;
  if batch_numbers is null or cardinality(batch_numbers) > 50 then
    raise exception 'Invalid batch numbers' using errcode = '22023';
  end if;
  return coalesce((
    select jsonb_agg(distinct t.b) from (
      select upper(btrim(p->>'batchNumber')) b
        from snacks_private.requests r
        cross join lateral jsonb_array_elements(case when jsonb_typeof(r.payload->'products')='array' then r.payload->'products' else '[]'::jsonb end) p
      union select upper(btrim(a.batch)) from snacks_private.stock_adjustments a) t
    where t.b in (select upper(btrim(x)) from unnest(batch_numbers) x)
  ), '[]'::jsonb);
end $function$;
revoke all on function public.snacks_batch_numbers_taken(text[]) from public, anon;
grant execute on function public.snacks_batch_numbers_taken(text[]) to authenticated;

-- Master Reset also archives and clears the adjustments (everything else unchanged)
create or replace function snacks_private.reset_requests(expected_count bigint, actor uuid)
 returns jsonb
 language plpgsql
 security definer
 set search_path to ''
as $function$
declare
  cutoff timestamptz;
  current_count bigint;
  moved_stock bigint;
  items bigint;
  admin_name text;
begin
  if not exists (select 1 from snacks_private.sync_members where user_id=actor and app_role='admin') then
    raise exception 'Admin required' using errcode='42501';
  end if;
  perform pg_advisory_xact_lock(48024, 744);
  perform pg_advisory_xact_lock(310731);          -- same lock as snacks_sync31: no stock entry slips in
  select count(*) into current_count from snacks_private.requests;
  if expected_count is distinct from current_count then
    return jsonb_build_object('status','conflict','request_count',current_count);
  end if;
  cutoff := date_trunc('milliseconds', clock_timestamp());
  insert into snacks_private.request_resets values (cutoff, actor, current_count);
  with removed as (delete from snacks_private.requests where request_id is not null
                   returning request_id,payload,received_at,received_by)
  insert into snacks_private.archived_requests select cutoff, request_id,payload,received_at,received_by from removed;

  -- cupboard: archive every stock entry, then a zero count for each item
  with removed as (delete from snacks_private.events31 ev where ev.body->>'type' = 'movement'
                   returning ev.seq, ev.id, ev.actor as who, ev.body, ev.at)
  insert into snacks_private.archived_events31 select cutoff, r.seq, r.id, r.who, r.body, r.at from removed r;
  get diagnostics moved_stock = row_count;
  select coalesce(m.username, '') into admin_name from snacks_private.sync_members m where m.user_id = reset_requests.actor;
  insert into snacks_private.events31 (id, actor, body)
  select 'reset-' || to_char(cutoff at time zone 'UTC', 'YYYYMMDDHH24MISSMS') || '-' || md5(k.key), reset_requests.actor,
         jsonb_build_object('id', 'reset-' || to_char(cutoff at time zone 'UTC', 'YYYYMMDDHH24MISSMS') || '-' || md5(k.key),
           'type', 'movement', 'key', k.key,
           'entry', jsonb_build_object('kind', 'count', 'amount', 0,
             'date', to_char(cutoff at time zone 'Asia/Colombo', 'YYYY-MM-DD'),
             'time', to_char(cutoff at time zone 'Asia/Colombo', 'HH24:MI'),
             'by', admin_name, 'note', 'Master reset'))
    from (select distinct body->>'key' as key from snacks_private.events31 where body->>'type' = 'ingredient') k;
  get diagnostics items = row_count;

  -- Daily Production corrections
  with removed as (delete from snacks_private.production_edits pe where pe.id is not null
                   returning pe.seq, pe.id, pe.rkey, pe.edit, pe.actor as who, pe.at)
  insert into snacks_private.archived_production_edits select cutoff, r.seq, r.id, r.rkey, r.edit, r.who, r.at from removed r;

  -- Stock adjustments
  with removed as (delete from snacks_private.stock_adjustments sa where sa.id is not null
                   returning sa.seq, sa.id, sa.day, sa.rkey, sa.product, sa.batch, sa.kind, sa.qty, sa.reason, sa.actor as who, sa.at)
  insert into snacks_private.archived_stock_adjustments
    select cutoff, r.seq, r.id, r.day, r.rkey, r.product, r.batch, r.kind, r.qty, r.reason, r.who, r.at from removed r;

  return jsonb_build_object('status','reset','request_count',current_count,
    'stock_entries', moved_stock, 'stock_items', items,
    'reset_before',to_char(cutoff at time zone 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'));
end
$function$;

-- the two new tables: RLS on (phones never read tables; the functions above run as the owner)
alter table snacks_private.stock_adjustments enable row level security;
alter table snacks_private.archived_stock_adjustments enable row level security;
