-- Local stand-in for the Supabase parts the Snacks shared stock uses (tests only)
create schema if not exists auth; create schema if not exists snacks_private; create schema if not exists extensions;
create extension if not exists pgcrypto schema extensions;
create table if not exists auth.users (id uuid primary key default gen_random_uuid(), email text);
create or replace function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
create table if not exists snacks_private.sync_members (user_id uuid primary key references auth.users(id) on delete cascade,
  app_role text check (app_role in ('admin','staff')), username text unique);
create table if not exists snacks_private.events31 (seq bigint generated always as identity primary key, id text unique, actor uuid, body jsonb);
create table if not exists snacks_private.requests (request_id text primary key, payload jsonb, received_at timestamptz default now(), received_by uuid);
create table if not exists snacks_private.request_resets (reset_at timestamptz, reset_by uuid, request_count bigint);
create table if not exists snacks_private.archived_requests (reset_at timestamptz, request_id text, payload jsonb, received_at timestamptz, received_by uuid);
create or replace function public.reset_snacks_requests(expected_count bigint, confirmation text) returns jsonb
language plpgsql security definer set search_path to '' as $$
begin
  if confirmation is distinct from 'RESET' then raise exception 'Reset confirmation required' using errcode='22023'; end if;
  return snacks_private.reset_requests(expected_count, auth.uid());
end $$;
create table if not exists snacks_private.recipe_catalog (singleton boolean primary key default true, revision int not null default 1, recipes jsonb not null default '{}');
insert into snacks_private.recipe_catalog values (true, 1, '{}') on conflict do nothing;

-- Main Stores item list as the Recipe link keeps it
create schema if not exists recipe_private;
create table if not exists recipe_private.store_items (item_id text primary key, en text, si text, unit text, price numeric, prev numeric, changed_on date, hist jsonb, active boolean default true, updated_at timestamptz default now());
