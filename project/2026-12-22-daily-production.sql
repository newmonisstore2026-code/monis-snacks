-- New Monis Snacks – Daily Production tab (2026-12-22). Safe to run again.
-- Every production batch sheet already holds product, quantity, batch number, expiry and staff.
-- This adds shared corrections (quantity, MFD, EXP, made by, note) that every phone sees,
-- with who made the change and the server time, and lets every Snacks member see one day's production.

create table if not exists snacks_private.production_edits (
  seq bigint generated always as identity primary key,
  id text unique not null,
  rkey text not null,
  edit jsonb not null,
  actor uuid not null,
  at timestamptz not null default now()
);
create index if not exists production_edits_rkey on snacks_private.production_edits (rkey, seq);
revoke all on snacks_private.production_edits from public, anon, authenticated;

-- day: production date (YYYY-MM-DD). changes: [{id, key, quantity, mfd, exp, staff, note}] (0–100)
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

revoke all on function public.snacks_daily_production(date, jsonb) from public, anon;
grant execute on function public.snacks_daily_production(date, jsonb) to authenticated;
