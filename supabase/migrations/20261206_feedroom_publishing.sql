-- Feedroom: Instagram scheduling + publishing (service-role only; no public access)
create table if not exists public.ig_accounts (
  ig_user_id text primary key,
  username text,
  token text not null,
  token_refreshed_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create table if not exists public.scheduled_posts (
  id uuid primary key default gen_random_uuid(),
  ig_user_id text not null references public.ig_accounts(ig_user_id) on delete cascade,
  kind text not null check (kind in ('IMAGE','CAROUSEL','REELS','STORIES')),
  media jsonb not null,            -- [{url, type:'IMAGE'|'VIDEO', path}]
  caption text not null default '',
  publish_at timestamptz not null,
  status text not null default 'scheduled' check (status in ('scheduled','publishing','published','failed','cancelled')),
  error text,
  ig_media_id text,
  permalink text,
  client_ref text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists scheduled_posts_due on public.scheduled_posts (status, publish_at);
alter table public.ig_accounts enable row level security;
alter table public.scheduled_posts enable row level security;
-- no policies: only the service role (edge functions) can read/write

-- public bucket for media Instagram must download when publishing
insert into storage.buckets (id, name, public, file_size_limit)
values ('ig-media', 'ig-media', true, 314572800)
on conflict (id) do nothing;

-- run the publisher every 2 minutes
create extension if not exists pg_cron;
create extension if not exists pg_net;
select cron.unschedule('feedroom-publish-due') where exists (select 1 from cron.job where jobname = 'feedroom-publish-due');
select cron.schedule('feedroom-publish-due', '*/2 * * * *', $$
  select net.http_post(
    url := 'https://krnfcnpqxokvdapaveca.supabase.co/functions/v1/ig-api?action=run_due',
    headers := '{"Content-Type":"application/json"}'::jsonb,
    body := '{}'::jsonb,
    timeout_milliseconds := 60000
  );
$$);

alter table public.scheduled_posts add column if not exists container_id text;
alter table public.scheduled_posts add column if not exists attempts int not null default 0;
