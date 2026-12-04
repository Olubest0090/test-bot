-- Live war-room attack feed: which attacks were already posted, per server.
-- Run once in the Supabase SQL editor. Safe to run again.
create table if not exists seen_attacks (
  guild_id  bigint      not null,
  attack_id bigint      not null,
  seen_at   timestamptz not null default now(),
  primary key (guild_id, attack_id)
);

-- Optional housekeeping (the feed only looks at attacks from the last 30 minutes):
-- delete from seen_attacks where seen_at < now() - interval '7 days';
