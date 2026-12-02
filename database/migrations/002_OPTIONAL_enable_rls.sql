-- OPTIONAL. Do NOT run unless SUPABASE_KEY on Render is the *service_role* key.
-- Supabase flags all 8 tables as "RLS disabled": anyone holding your project's
-- public (anon) key could read or edit them, including stored API keys.
-- Enabling RLS with no policies blocks the anon key; the service_role key
-- bypasses RLS, so the bot keeps working. If the bot uses the anon key,
-- running this will break the bot (rollback: ALTER TABLE ... DISABLE ROW LEVEL SECURITY).
alter table public.guild_config          enable row level security;
alter table public.guild_roles           enable row level security;
alter table public.alerts_config         enable row level security;
alter table public.nation_links          enable row level security;
alter table public.warroom_settings      enable row level security;
alter table public.war_rooms             enable row level security;
alter table public.war_room_participants enable row level security;
alter table public.seen_wars             enable row level security;
alter table public.war_alert_state       enable row level security;
