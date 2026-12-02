# Test Bot — Complete Upgrade

Extract over `~/test-bot`. Nothing is deleted, no existing command is removed, the TEST API
endpoint and per-server API keys / alliance / roles / alert channels are untouched.

## Install (in this order)
1. **Supabase SQL Editor** → run `database/migrations/001_test_bot_upgrade.sql` (safe to re-run).
2. Termux:
```
cd ~/test-bot
unzip -o ~/storage/downloads/test-bot-complete-upgrade.zip -d .
python -m compileall -q .
python -m unittest discover -v
git status
git add .
git commit -m "Complete Test Bot upgrade"
git push origin main
```
3. Render redeploys. Logs should show `Loaded cog:` for all SIX cogs (incl. `cogs.counter`) and
   `Synced ... commands`. In Discord run `/setup check`, then `/alerts refresh`.

`python -m unittest discover` needs no Discord/Supabase/network. If `unittest` is unhappy in Termux
because discord.py is not installed there, that is fine: the tests do not import it.

## New / changed behaviour
| Area | What changed |
|---|---|
| Defensive alerts | Defensive channel, pings attacked member + MA role, includes attacker, enemy alliance, war ID, timeline link, war room link |
| Offensive alerts | Offensive channel: attacker, target, target alliance, war ID, timeline link |
| Duplicate prevention | `seen_wars` (per server + side), marked only AFTER a successful send (failed sends retry). First run per server silently marks already-active wars as seen (`war_alert_state`). If that table is missing, nothing is announced (fails closed) and `/alerts refresh` says so |
| Auto war rooms | One private room per ENEMY NATION (several members hit by the same enemy share it). @everyone denied; MA, GOV, EA, FA, IA roles, the bot, and the attacked member get access. Recorded in `war_rooms`. Survives restarts; recreated if the channel was deleted; never duplicated on Discord hiccups |
| `/warroom` | `create` (kept; now records to DB, reuses an existing room, grants all gov roles), `close` (kept; also cleans DB), new `auto` (on/off, default ON), `list`, `sync` (create rooms for CURRENT defensive wars) |
| `/advise` | Score-range check both ways, unit comparison, estimated odds per attack type (ported Evergreen model), blockers, notes, recommendations. Estimates only |
| `/counter enemy [preview] [force]` | MA/GOV/Admin only. Top 3 by score proximity → free slots → strength. DMs them, reports delivered / unlinked / DMs closed. Shows next-in-line and why others were excluded |
| `/who`, `/whois` | Same command. Target = ID, URL, name or `@mention` text; `member` picker for linked users; empty = your linked nation. Full profile incl. active wars. Real API errors are shown and logged |
| `/setup check` | New: reports missing Discord permissions / unmentionable MA role |
| `/alerts refresh` | New: poll now and show what happened |

### /counter eligibility (from API data only)
In range (target score 75%–250% of member score) · not applicant · not in vacation mode · free offensive slot
(5, 6 with Pirate Economy, 7 with Advanced) · active in last 72h · not already fighting the target.
The command refuses to DM (unless `force:true`) if the target is in vacation mode or appears to have 3/3 defensive slots.
Only members linked with `/link` can be DMed; others are listed as "not linked".

## Modified files
`bot.py` (adds `cogs.counter`), `cogs/alerts.py`, `cogs/link.py`, `cogs/setup.py` (fixes literal `\n` text, adds `/setup check`),
`cogs/warroom.py`, `cogs/waradvisor.py`, `utils/database.py` (all old functions kept; calls no longer block the bot),
`utils/pw_api.py`.
## New files
`cogs/counter.py`, `utils/nations.py`, `utils/counter_logic.py`, `utils/battle_sim.py`, `utils/advice.py`,
`utils/war_alerts.py`, `utils/war_rooms.py`, `tests/*`, `database/migrations/*`, this README.
`requirements.txt` is unchanged (no new dependencies).

## Test results
PASSED locally (65 tests, no network): syntax/compile of every file; imports; every `database.*` and
`pw_client.*` reference exists; every slash-command rule discord.py enforces at load (unique names,
`describe()` names real parameters, description length); `/who` input parsing (ID/URL/name); date parsing
(the "Last Active: unknown" bug); name lookups request full data; schema-mismatch fallback; war parsing;
first-run baseline; no repeat alerts across polls and restarts; failed-send retry; room failure still alerts;
one room per enemy under concurrency; room re-creation; `/counter` filtering, ranking, fewer-than-3; battle model maths.

NOT tested (need live services — I could not run them): real Discord cog loading and slash-command sync,
channel/role creation and permission overwrites, role pings, DM delivery, the TEST API's actual GraphQL schema
(fields could differ; the client falls back to a smaller query and logs a warning), Supabase writes with the
real client, Render deployment.

## Rollback
Code: `git revert HEAD && git push origin main` (or `git reset --hard <previous commit>` then `git push -f`).
Database: the migration only ADDS `war_alert_state` and three indexes; old code ignores them, so no rollback is
required. To remove anyway: `drop table if exists public.war_alert_state;`
`002_OPTIONAL_enable_rls.sql` is optional and NOT part of the install (read its header first).
