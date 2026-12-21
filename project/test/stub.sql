-- Local stand-in for the Supabase parts the Snacks shared stock uses (tests only)
create schema if not exists auth; create schema if not exists snacks_private; create schema if not exists extensions;
create table if not exists auth.users (id uuid primary key default gen_random_uuid(), email text);
create or replace function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
create table if not exists snacks_private.sync_members (user_id uuid primary key references auth.users(id) on delete cascade,
  app_role text check (app_role in ('admin','staff')), username text unique);
create table if not exists snacks_private.events31 (seq bigint generated always as identity primary key, id text unique, actor uuid, body jsonb);
create table if not exists snacks_private.requests (request_id text primary key, payload jsonb, received_at timestamptz default now(), received_by uuid);
