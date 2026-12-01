-- =====================================================================
-- Test Bot (PnW Test Server) — Database Schema
-- =====================================================================
-- Designed for multi-tenant use on the Politics & War TEST server.
-- Each Discord guild can link its own alliance + API key.
-- =====================================================================

-- ---- Guild / Alliance configuration ---------------------------------
create table if not exists public.guild_config (
  guild_id          bigint primary key,
  alliance_id       bigint,
  alliance_name     text,
  api_key           text,                       -- per-guild / per-alliance API key
  created_at        timestamptz default now(),
  updated_at        timestamptz default now()
);

-- ---- Government roles (MA / EA / FA / IA) ---------------------------
create table if not exists public.guild_roles (
  guild_id  bigint not null,
  role_type text   not null,                    -- 'MA' | 'EA' | 'FA' | 'IA' | 'GOV'
  role_id   bigint not null,
  primary key (guild_id, role_type)
);

-- ---- Alert channels -------------------------------------------------
create table if not exists public.alerts_config (
  guild_id                 bigint  primary key,
  defense_channel_id       bigint,
  offensive_channel_id     bigint,
  espionage_channel_id     bigint,
  ma_notify_channel_id     bigint,
  include_allied_alliances boolean not null default false,
  auto_counter_enabled     boolean not null default true,
  auto_counter_inactive_hours integer default 48
);

-- ---- Discord user <-> P&W nation ------------------------------------
create table if not exists public.nation_links (
  discord_user_id bigint primary key,
  nation_id       bigint not null,
  guild_id        bigint not null,
  linked_at       timestamptz default now()
);

-- ---- War room settings ----------------------------------------------
create table if not exists public.warroom_settings (
  guild_id            bigint  primary key,
  enabled             boolean not null default false,
  war_category_prefix text    not null default 'WAR'
);

create table if not exists public.war_rooms (
  guild_id          bigint not null,
  enemy_nation_id   bigint not null,
  channel_id        bigint not null,
  category_id       bigint,
  pin_message_id    bigint,
  objective         text,
  last_orders       text,
  delete_at         timestamptz,
  created_at        timestamptz default now(),
  primary key (guild_id, enemy_nation_id)
);

create table if not exists public.war_room_participants (
  channel_id      bigint not null,
  discord_user_id bigint not null,
  primary key (channel_id, discord_user_id)
);

-- ---- Seen wars (to avoid duplicate alerts) --------------------------
create table if not exists public.seen_wars (
  guild_id          bigint not null,
  war_id            bigint not null,
  alerted_defense   boolean default false,
  alerted_offensive boolean default false,
  primary key (guild_id, war_id)
);

-- ---- Indexes --------------------------------------------------------
create index if not exists idx_nation_links_nation on public.nation_links (nation_id);
create index if not exists idx_nation_links_guild  on public.nation_links (guild_id);
create index if not exists idx_war_rooms_guild     on public.war_rooms (guild_id);