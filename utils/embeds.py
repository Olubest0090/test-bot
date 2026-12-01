"""Simple embed helpers."""

from __future__ import annotations

import discord
from datetime import datetime, timezone


def success(title: str, description: str = "") -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=0x2ECC71, timestamp=datetime.now(timezone.utc))
    e.set_footer(text="Test Server Bot")
    return e


def error(title: str, description: str = "") -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=0xE74C3C, timestamp=datetime.now(timezone.utc))
    e.set_footer(text="Test Server Bot")
    return e


def info(title: str, description: str = "") -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=0x3498DB, timestamp=datetime.now(timezone.utc))
    e.set_footer(text="Test Server Bot")
    return e


def warning(title: str, description: str = "") -> discord.Embed:
    e = discord.Embed(title=title, description=description, color=0xF39C12, timestamp=datetime.now(timezone.utc))
    e.set_footer(text="Test Server Bot")
    return e
