-- New Monis Snacks – Upper Bakery / Spices Cupboard (2026-12-21). Safe to run again.
--  * every shared stock event gets the server time; replies carry the time (Asia/Colombo) and who entered it
--  * new unit "boxes"
--  * new entry kinds: "use" (taken for production – made automatically from the batch sheet,
--    may take the balance below zero so nothing is lost) and "count" (stock count – sets the balance)
--  * a refill ("in") or count may bring a below-zero balance back up; a manual "out" may not go below zero

alter table snacks_private.events31 add column if not exists at timestamptz not null default now();

create or replace function public.snacks_sync31(batch jsonb)
 returns jsonb
 language plpgsql
 security definer
 set search_path to ''
as $function$
declare uid uuid:=auth.uid(); role_name text; e jsonb; n bigint; bal numeric; amt numeric; kind text; nb numeric; r record;
begin
 select app_role into role_name from snacks_private.sync_members where user_id=uid;
 if role_name is null then raise exception 'Membership required'; end if;
 if jsonb_array_length(batch)>100 then raise exception 'Batch limit'; end if;
 perform pg_advisory_xact_lock(310731);
 for e in select value from jsonb_array_elements(batch) loop
  if not coalesce(length(e->>'id') between 1 and 128 and
    e->>'type' in ('staff','ingredient','movement') and
    length(e->>'key') between 1 and 512 and
    octet_length(e::text)<16384,false) then raise exception 'Invalid event'; end if;
  if exists(select from snacks_private.events31 where id=e->>'id' and body=e) then continue; end if;
  if jsonb_typeof(e->'key') is distinct from 'string' or jsonb_typeof(e->'id') is distinct from 'string'
    then raise exception 'Invalid key'; end if;
  if e->>'type'='staff' then
    if jsonb_typeof(e->'present') is distinct from 'boolean' then raise exception 'Invalid staff change'; end if;
  elsif e->>'type'='ingredient' then
    if not coalesce(jsonb_typeof(e#>'{item,name}')='string' and
       e#>>'{item,unit}' in ('g','kg','packs','pcs','ml','l','tin','boxes'),false)
       or exists(select from snacks_private.events31 where body->>'type'='ingredient'
         and body->>'key'=e->>'key' and body#>>'{item,unit}'<>e#>>'{item,unit}')
      then raise exception 'Ingredient conflict'; end if;
  else
    kind := e#>>'{entry,kind}';
    if not coalesce(kind in ('opening','in','out','use','count') and
      jsonb_typeof(e#>'{entry,amount}')='number' and e#>>'{entry,amount}' ~ '^[0-9]{1,16}$',false)
      or not exists(select from snacks_private.events31 where body->>'type'='ingredient'
        and body->>'key'=e->>'key') then raise exception 'Invalid movement'; end if;
    amt := (e#>>'{entry,amount}')::numeric;
    -- balance so far, replaying the same rules as the phones
    n := 0; bal := 0;
    for r in select body#>>'{entry,kind}' k, (body#>>'{entry,amount}')::numeric a from snacks_private.events31
              where body->>'type'='movement' and body->>'key'=e->>'key' order by seq loop
      n := n + 1;
      bal := case r.k when 'count' then r.a when 'out' then bal - r.a when 'use' then bal - r.a else bal + r.a end;
    end loop;
    if kind='opening' and n>0 then raise exception 'Stock conflict'; end if;
    nb := case kind when 'count' then amt when 'out' then bal-amt when 'use' then bal-amt else bal+amt end;
    if amt>9007199254740991 or abs(nb)>9007199254740991 or (kind='out' and nb<0)
      then raise exception 'Stock conflict'; end if;
  end if;
  insert into snacks_private.events31(id,actor,body) values(e->>'id',uid,e)
    on conflict(id) do nothing;
  if not exists(select from snacks_private.events31 where id=e->>'id' and body=e)
    then raise exception 'Event ID conflict'; end if;
 end loop;
 return jsonb_build_object('events',coalesce((select jsonb_agg(ev.body || jsonb_build_object(
     '_at', to_char(ev.at at time zone 'Asia/Colombo','YYYY-MM-DD HH24:MI'),
     '_by', coalesce(m.username,'')) order by ev.seq)
   from snacks_private.events31 ev left join snacks_private.sync_members m on m.user_id=ev.actor),'[]'),
 'history',coalesce((select jsonb_agg(payload order by received_at desc) from snacks_private.requests
 where role_name='admin' or received_by=uid),'[]'));
end $function$;
