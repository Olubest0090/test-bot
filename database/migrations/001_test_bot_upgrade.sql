-- Test Bot upgrade migration 001
-- Safe to run more than once. Creates/changes nothing destructive:
-- no DROP, no DELETE, no TRUNCATE; existing rows are untouched.
-- Run this in the Supabase SQL Editor BEFORE deploying the new code.

-- Tracks that a server's first-run "silent baseline" has been done, so wars
-- that were already active when the upgrade deployed are never announced and
-- bot restarts never re-baseline.
create table if not exists public.war_alert_state (
  guild_id     bigint primary key,
  baselined_at timestamptz not null default now()
);

-- Faster lookups (no-ops if they already exist).
create index if not exists seen_wars_guild_idx    on public.seen_wars (guild_id);
create index if not exists war_rooms_channel_idx  on public.war_rooms (channel_id);
create index if not exists nation_links_nation_idx on public.nation_links (nation_id);

-- Existing tables used as-is (already present in your project):
--   seen_wars(guild_id, war_id, alerted_defense, alerted_offensive)  -> once per server + side
--   war_rooms(guild_id, enemy_nation_id, channel_id, ...)            -> one room per enemy
--   war_room_participants(channel_id, discord_user_id)
--   warroom_settings(guild_id, enabled, war_category_prefix)
