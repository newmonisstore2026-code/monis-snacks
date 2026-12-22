-- New Monis Snacks – Main Stores request bills + Admin change log (2026-12-22). Safe to run again.

-- ---------------------------------------------------------------- change log (written only by the server)
create table if not exists snacks_private.change_log (
  seq bigint generated always as identity primary key,
  at timestamptz not null default now(),
  actor uuid,
  actor_name text,
  kind text not null,
  ref text,
  summary text not null,
  detail jsonb
);
create index if not exists change_log_at on snacks_private.change_log (at desc);
revoke all on snacks_private.change_log from public, anon, authenticated;

create or replace function snacks_private.log_change(p_kind text, p_ref text, p_summary text, p_detail jsonb default null)
 returns void language sql security definer set search_path to '' as $$
  insert into snacks_private.change_log (actor, actor_name, kind, ref, summary, detail)
  values (auth.uid(),
          coalesce((select m.username from snacks_private.sync_members m where m.user_id = auth.uid()), 'system'),
          p_kind, left(p_ref, 200), left(p_summary, 1000), p_detail);
$$;
revoke all on function snacks_private.log_change(text, text, text, jsonb) from public, anon, authenticated;

-- one line per recipe ingredient that changed: "Pepper 30 g → 35 g", "+ Onion 20 g", "− Salt"
create or replace function snacks_private.recipe_diff(old_r jsonb, new_r jsonb) returns text
 language sql immutable set search_path to '' as $$
  with o as (select l->>'name' nm, coalesce(l->>'amount', 'to taste') a, l->>'unit' u, coalesce(l->>'source', '') s
               from jsonb_array_elements(coalesce(old_r->'lines', '[]'::jsonb)) l),
       n as (select l->>'name' nm, coalesce(l->>'amount', 'to taste') a, l->>'unit' u, coalesce(l->>'source', '') s
               from jsonb_array_elements(coalesce(new_r->'lines', '[]'::jsonb)) l)
  select concat_ws('; ',
    case when (old_r->>'base') is distinct from (new_r->>'base') then 'Base ' || coalesce(old_r->>'base', '?') || ' → ' || coalesce(new_r->>'base', '?') end,
    (select string_agg(case when o.nm is null then '+ ' || n.nm || ' ' || n.a || ' ' || n.u
                            when n.nm is null then '− ' || o.nm
                            else o.nm || ' ' || o.a || ' ' || o.u || ' → ' || n.a || ' ' || n.u ||
                                 case when o.s <> n.s then ' (' || coalesce(nullif(n.s, ''), '-') || ')' else '' end end, '; ')
       from o full join n on o.nm = n.nm
      where o.nm is null or n.nm is null or o.a is distinct from n.a or o.u is distinct from n.u or o.s is distinct from n.s));
$$;

create or replace function snacks_private.trg_recipe_log() returns trigger
 language plpgsql security definer set search_path to '' as $$
declare k text; o jsonb; n jsonb; d text;
begin
  for k in select key from jsonb_each(new.recipes) union select key from jsonb_each(old.recipes) loop
    o := nullif(old.recipes->k, 'null'::jsonb); n := nullif(new.recipes->k, 'null'::jsonb);
    if o is not distinct from n then continue; end if;
    if o is null then
      perform snacks_private.log_change('recipe', k, 'Recipe added: ' || k || ' (base ' || coalesce(n->>'base', '?') || ', ' ||
        jsonb_array_length(coalesce(n->'lines', '[]'::jsonb)) || ' ingredients)', jsonb_build_object('after', n));
    elsif n is null then
      perform snacks_private.log_change('recipe', k, 'Recipe deleted: ' || k, jsonb_build_object('before', o));
    else
      d := snacks_private.recipe_diff(o, n);
      perform snacks_private.log_change('recipe', k, 'Recipe changed: ' || k || coalesce(': ' || nullif(d, ''), ''),
        jsonb_build_object('before', o, 'after', n));
    end if;
  end loop;
  return new;
end $$;
drop trigger if exists recipe_log on snacks_private.recipe_catalog;
create trigger recipe_log after update on snacks_private.recipe_catalog
  for each row when (old.recipes is distinct from new.recipes) execute function snacks_private.trg_recipe_log();

create or replace function snacks_private.trg_event_log() returns trigger
 language plpgsql security definer set search_path to '' as $$
declare b jsonb := new.body; e jsonb := new.body->'entry';
begin
  if b->>'type' = 'staff' then
    perform snacks_private.log_change('staff', b->>'key', case when (b->>'present')::boolean then 'Staff name added: ' else 'Staff name removed: ' end || (b->>'key'));
  elsif b->>'type' = 'ingredient' then
    perform snacks_private.log_change('cupboard', b->>'key', 'Cupboard item: ' || (b#>>'{item,name}') || ' (' || (b#>>'{item,unit}') || ')' ||
      coalesce(' · warn below ' || ((b#>>'{item,low}')::numeric / 1000)::text, ''), b->'item');
  elsif b->>'type' = 'movement' and e->>'kind' <> 'use' and new.id not like 'reset-%' then
    perform snacks_private.log_change('cupboard', b->>'key', 'Cupboard ' || (e->>'kind') || ': ' || (b->>'key') || ' ' ||
      case e->>'kind' when 'count' then '= ' when 'out' then '− ' else '+ ' end || ((e->>'amount')::numeric / 1000)::text ||
      coalesce(' · batch ' || nullif(e->>'batch', ''), '') || coalesce(' · ' || nullif(e->>'note', ''), ''), e);
  end if;
  return new;
end $$;
drop trigger if exists event_log on snacks_private.events31;
create trigger event_log after insert on snacks_private.events31 for each row execute function snacks_private.trg_event_log();

create or replace function snacks_private.trg_production_edit_log() returns trigger
 language plpgsql security definer set search_path to '' as $$
begin
  perform snacks_private.log_change('daily', new.rkey, 'Daily production edit: ' || new.rkey || ' → qty ' || (new.edit->>'quantity') ||
    ', MFD ' || (new.edit->>'mfd') || coalesce(', EXP ' || (new.edit->>'exp'), '') ||
    coalesce(', made by ' || nullif(new.edit->>'staff', ''), '') || coalesce(' · ' || nullif(new.edit->>'note', ''), ''), new.edit);
  return new;
end $$;
drop trigger if exists production_edit_log on snacks_private.production_edits;
create trigger production_edit_log after insert on snacks_private.production_edits for each row execute function snacks_private.trg_production_edit_log();

create or replace function snacks_private.trg_request_log() returns trigger
 language plpgsql security definer set search_path to '' as $$
begin
  perform snacks_private.log_change('batch', new.request_id, 'Batch sheet saved: ' ||
    coalesce((select string_agg((p->>'name') || ' × ' || (p->>'quantity') || coalesce(' (' || (p->>'batchNumber') || ')', ''), ', ')
              from jsonb_array_elements(new.payload->'products') p), ''), null);
  return new;
end $$;
drop trigger if exists request_log on snacks_private.requests;
create trigger request_log after insert on snacks_private.requests for each row execute function snacks_private.trg_request_log();

create or replace function snacks_private.trg_reset_log() returns trigger
 language plpgsql security definer set search_path to '' as $$
begin
  perform snacks_private.log_change('reset', null, 'Master reset: ' || new.request_count || ' batch sheets archived, cupboard set to 0, Daily Production edits cleared', null);
  return new;
end $$;
drop trigger if exists reset_log on snacks_private.request_resets;
create trigger reset_log after insert on snacks_private.request_resets for each row execute function snacks_private.trg_reset_log();

create or replace function snacks_private.trg_member_log() returns trigger
 language plpgsql security definer set search_path to '' as $$
begin
  if tg_op = 'INSERT' then
    perform snacks_private.log_change('user', new.username, 'User added: ' || coalesce(new.username, '?') || ' (' || new.app_role || ')');
  elsif tg_op = 'DELETE' then
    perform snacks_private.log_change('user', old.username, 'User removed: ' || coalesce(old.username, '?'));
    return old;
  else
    perform snacks_private.log_change('user', new.username, 'User changed: ' || coalesce(old.username, '?') ||
      case when old.username is distinct from new.username then ' → ' || coalesce(new.username, '?') else '' end ||
      case when old.app_role is distinct from new.app_role then ' · role ' || old.app_role || ' → ' || new.app_role else '' end);
  end if;
  return new;
end $$;
drop trigger if exists member_log on snacks_private.sync_members;
create trigger member_log after insert or update or delete on snacks_private.sync_members
  for each row execute function snacks_private.trg_member_log();

-- ---------------------------------------------------------------- Main Stores request bills
create table if not exists snacks_private.store_requests (
  id text primary key,
  day date not null,
  payload jsonb not null,
  version int not null default 1,
  created_by uuid not null,
  created_at timestamptz not null default now(),
  updated_by uuid,
  updated_at timestamptz
);
create index if not exists store_requests_day on snacks_private.store_requests (day);
revoke all on snacks_private.store_requests from public, anon, authenticated;

-- day: bill date. outgoing: [{id, items:[{name, unit, recipe, qty}], requestIds:[...], note}] (0–20)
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
      '_updatedBy', u.username) order by s.created_at)
    from snacks_private.store_requests s
    left join snacks_private.sync_members c on c.user_id = s.created_by
    left join snacks_private.sync_members u on u.user_id = s.updated_by
    where s.day = snacks_store_requests.day), '[]'));
end $function$;
revoke all on function public.snacks_store_requests(date, jsonb) from public, anon;
grant execute on function public.snacks_store_requests(date, jsonb) to authenticated;

-- Admin: change log between two dates (Sri Lanka days), newest first, at most 2000 lines
create or replace function public.snacks_change_log(from_day date, to_day date)
 returns jsonb language plpgsql security definer set search_path to '' as $function$
begin
  if not exists (select from snacks_private.sync_members where user_id = auth.uid() and app_role = 'admin') then
    raise exception 'Admin required' using errcode = '42501';
  end if;
  return coalesce((select jsonb_agg(jsonb_build_object(
      'at', to_char(l.at at time zone 'Asia/Colombo', 'YYYY-MM-DD HH24:MI'),
      'by', coalesce(l.actor_name, ''), 'kind', l.kind, 'ref', l.ref, 'summary', l.summary) order by l.seq desc)
    from (select * from snacks_private.change_log
           where (at at time zone 'Asia/Colombo')::date between from_day and to_day
           order by seq desc limit 2000) l), '[]');
end $function$;
revoke all on function public.snacks_change_log(date, date) from public, anon;
grant execute on function public.snacks_change_log(date, date) to authenticated;
