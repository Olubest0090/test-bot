# Test Server Bot (Politics & War)

Discord bot for the **Politics & War TEST server**  
https://test.politicsandwar.com/

Built as a multi-tenant version of the Evergreen bot concepts.  
Developed by **Prosper Oluchukwu**.

## Features

| Command | Description |
|---------|-------------|
| `/setup apikey` | Register a PnW API key for this Discord server |
| `/setup alliance` | Link a P&W alliance to this server |
| `/setup role` | Register MA / EA / FA / IA / GOV roles |
| `/setup status` | Show current configuration |
| `/link` | Link a Discord user to a nation |
| `/unlink` | Remove a nation link |
| `/whois` | Show nation profile card |
| `/alerts channel` | Set defense / offense / spy alert channels |
| `/alerts list` | Show alert config |
| `/warroom create` | Manually create a war room |
| `/warroom close` | Delete a war room |
| `/advise` | Quick military comparison / advice |
| `/sponsor` | About the technology sponsor of this bot |

## Important Notes

- This bot talks to the **TEST** API: `https://api-test.politicsandwar.com/graphql`
- Each Discord server stores its **own API key** and **own alliance**. No hardcoded keys.
- Commands that need the API will refuse to work until `/setup apikey` has been run.

## Setup (Termux / VPS / Render)

1. Unzip the project
2. Create a virtual environment (recommended):
   ```bash
   python -m venv venv
   source venv/bin/activate   # Termux / Linux
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Copy `.env.example` → `.env` and fill in:
   ```
   DISCORD_TOKEN=...
   SUPABASE_URL=...          # optional but recommended
   SUPABASE_KEY=...          # service role key
   ```
5. (Optional) Run the SQL in `database/schema.sql` on your Supabase project.
6. Start the bot:
   ```bash
   python bot.py
   ```

## First-time configuration in Discord

1. Invite the bot with `applications.commands` + `bot` scopes.
2. In your server run:
   ```
   /setup apikey key:YOUR_TEST_API_KEY
   /setup alliance alliance:YOUR_ALLIANCE_ID_OR_NAME
   /setup role role_type:Military Affairs (MA) role:@YourMARole
   /alerts channel alert_type:Defensive Wars channel:#war-alerts
   ```

## Database

If you don't set Supabase variables the bot falls back to an **in-memory** store  
(everything is lost on restart). For real use, create a free Supabase project and  
run `database/schema.sql`.

## Deploying on Render

- Runtime: Python
- Build: `pip install -r requirements.txt`
- Start: `python bot.py`
- Add the same environment variables as in `.env`

## Sponsorship

Proudly supported by **GLADIX Technologies**  
*Building Technology. Empowering Possibilities. Shaping the Future.*

Contact: gladixtechnologies@gmail.com

This project is independently developed and owned by Prosper Oluchukwu. GLADIX Technologies is a technology sponsor and does not own, operate or guarantee this project.
