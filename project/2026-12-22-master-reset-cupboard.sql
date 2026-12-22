-- New Monis Snacks – Master Reset also sets the spices cupboard to zero (2026-12-22). Safe to run again.
-- Master Reset (Admin, type RESET) now:
--   * archives and clears all requests / batch sheets (as before)
--   * archives and clears every cupboard stock entry, then writes "Stock count = 0 · Master reset"
--     for every cupboard item (items and warning levels stay)
--   * archives and clears Daily Production corrections

create table if not exists snacks_private.archived_events31 (
  reset_at timestamptz not null, seq bigint, id text, actor uuid, body jsonb, at timestamptz);
create table if not exists snacks_private.archived_production_edits (
  reset_at timestamptz not null, seq bigint, id text, rkey text, edit jsonb, actor uuid, at timestamptz);
revoke all on snacks_private.archived_events31, snacks_private.archived_production_edits from public, anon, authenticated;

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

  return jsonb_build_object('status','reset','request_count',current_count,
    'stock_entries', moved_stock, 'stock_items', items,
    'reset_before',to_char(cutoff at time zone 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'));
end
$function$;
