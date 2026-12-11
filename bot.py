"""
Test Server Bot — entry point.
Politics & War TEST server (https://test.politicsandwar.com/)
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys

import aiohttp
from aiohttp import web
import discord
from discord.ext import commands
from dotenv import load_dotenv

from utils import database
from utils.gladix_branding import install_footer_branding
from utils.pw_api_safe import ThrottledPWApiClient

load_dotenv()
sys.stdout.reconfigure(line_buffering=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
log = logging.getLogger("test-bot")

INTENTS = discord.Intents.default()
INTENTS.members = True
INTENTS.message_content = True

GUILD_ID = os.environ.get("GUILD_ID")
TEST_GUILD = discord.Object(id=int(GUILD_ID)) if GUILD_ID else None
PORT = int(os.environ.get("PORT", 8080))

INITIAL_COGS = (
    "cogs.setup",
    "cogs.link",
    "cogs.alerts",
    "cogs.warroom",
    "cogs.waradvisor",
    "cogs.counter",
    "cogs.statswar",
    "cogs.backfill",
    "cogs.find",
    "cogs.roomcleanup",
    "cogs.sponsor",
)


class TestBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=INTENTS)
        self.http_session: aiohttp.ClientSession | None = None
        self.pw_client: ThrottledPWApiClient | None = None

    async def setup_hook(self) -> None:
        if install_footer_branding():
            log.info("GLADIX sponsor footer enabled on all embeds")

        await database.init_client()
        self.http_session = aiohttp.ClientSession()
        self.pw_client = ThrottledPWApiClient(self.http_session)

        for cog in INITIAL_COGS:
            try:
                await self.load_extension(cog)
                log.info("Loaded cog: %s", cog)
            except Exception:
                log.exception("Failed to load cog: %s", cog)

        if TEST_GUILD:
            self.tree.copy_global_to(guild=TEST_GUILD)
            await self.tree.sync(guild=TEST_GUILD)
            self.tree.clear_commands(guild=None)
            await self.tree.sync()
            log.info("Synced guild-only commands to %s", GUILD_ID)
        else:
            await self.tree.sync()
            log.info("Synced commands globally")

        asyncio.create_task(self._start_webserver())

    async def _start_webserver(self) -> None:
        app = web.Application()
        app.router.add_get("/", self._health_check)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", PORT)
        await site.start()
        log.info("Keep-alive server on port %s", PORT)

    async def _health_check(self, request: web.Request) -> web.Response:
        status = "connected" if self.is_ready() else "starting"
        return web.Response(text=f"Test Server Bot: {status}")

    async def close(self) -> None:
        if self.http_session:
            await self.http_session.close()
        await database.close_client()
        await super().close()

    async def on_ready(self) -> None:
        log.info("Logged in as %s (ID: %s)", self.user, self.user.id)
        log.info("Serving %d guilds", len(self.guilds))


async def main():
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        log.error("DISCORD_TOKEN is not set")
        sys.exit(1)

    bot = TestBot()
    async with bot:
        await bot.start(token)


if __name__ == "__main__":
    asyncio.run(main())
