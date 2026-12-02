from pathlib import Path
import sys

alerts = Path("cogs/alerts.py")
database = Path("utils/database.py")
if not alerts.exists() or not database.exists():
    sys.exit("Run this script from the ~/test-bot repository root.")

db_text = database.read_text()
if "async def is_war_alerted(" not in db_text:
    addition = '''

# Persistent per-guild/per-war alert deduplication.
async def is_war_alerted(guild_id: int, war_id: int, alert_field: str) -> bool:
    allowed = {"alerted_defense", "alerted_offensive"}
    if alert_field not in allowed:
        raise ValueError(f"Unsupported war alert field: {alert_field}")
    key = f"{guild_id}:{war_id}"
    if _use_memory():
        row = _memory["seen_wars"].get(key, {})
        return bool(row.get(alert_field, False))
    res = (
        _client.table("seen_wars")
        .select(alert_field)
        .eq("guild_id", guild_id)
        .eq("war_id", war_id)
        .limit(1)
        .execute()
    )
    return bool(res.data and res.data[0].get(alert_field))


async def mark_war_alerted(guild_id: int, war_id: int, alert_field: str) -> None:
    allowed = {"alerted_defense", "alerted_offensive"}
    if alert_field not in allowed:
        raise ValueError(f"Unsupported war alert field: {alert_field}")
    key = f"{guild_id}:{war_id}"
    if _use_memory():
        row = _memory["seen_wars"].setdefault(
            key, {"guild_id": guild_id, "war_id": war_id}
        )
        row[alert_field] = True
        return
    _client.table("seen_wars").upsert({
        "guild_id": guild_id,
        "war_id": war_id,
        alert_field: True,
    }, on_conflict="guild_id,war_id").execute()
'''
    database.write_text(db_text.rstrip() + "\n" + addition)

text = alerts.read_text()
old = '            # TODO: proper seen_wars tracking once DB helpers are expanded\n            defense_ch_id = alerts.get("defense_channel_id")'
new = '''            # Do not announce the same active war every polling cycle.
            if await database.is_war_alerted(guild.id, int(war_id), "alerted_defense"):
                continue

            defense_ch_id = alerts.get("defense_channel_id")'''
if old in text:
    text = text.replace(old, new, 1)
elif "database.is_war_alerted(" not in text:
    sys.exit("Expected alert TODO not found; no alert file changed.")

old_send = '''            try:
                await channel.send(embed=embed)
            except Exception:
                pass'''
new_send = '''            try:
                await channel.send(embed=embed)
                await database.mark_war_alerted(
                    guild.id, int(war_id), "alerted_defense"
                )
            except Exception:
                # Failed sends are not marked, so the next poll can retry.
                import logging
                logging.getLogger("test-bot.alerts").exception(
                    "Failed to send/record war alert %s", war_id
                )'''
if old_send in text:
    text = text.replace(old_send, new_send, 1)
elif "database.mark_war_alerted(" not in text:
    sys.exit("Expected Discord send block not found; no alert file changed.")

alerts.write_text(text)
print("Patch applied to cogs/alerts.py and utils/database.py")
