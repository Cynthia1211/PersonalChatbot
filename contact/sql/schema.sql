-- Run in the Supabase SQL Editor. Visitor messages are separate from the knowledge base.
create table if not exists public.contact_messages (
  id uuid primary key,
  name text not null check (length(btrim(name)) between 1 and 100),
  contact_info text check (contact_info is null or length(contact_info) <= 200),
  message text not null check (length(btrim(message)) between 1 and 2000),
  notification_status text not null default 'pending' check (notification_status in ('pending','accepted','failed','not_configured')),
  created_at timestamptz not null default now()
);
-- Existing installations retain earlier messages; their added name may remain null.
alter table public.contact_messages add column if not exists name text;
alter table public.contact_messages add column if not exists contact_info text;
alter table public.contact_messages enable row level security;
revoke all on public.contact_messages from public, anon, authenticated;
grant select, insert, update on public.contact_messages to service_role;
