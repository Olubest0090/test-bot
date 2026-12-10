"""Reusable GLADIX Technologies sponsor branding.

Copy this file into any future Discord bot to get the same sponsor embed.
Nothing here touches the bot's own identity: the project stays credited to its
developer, and GLADIX is shown only as the technology sponsor.
"""

from __future__ import annotations

import discord

# --- Official GLADIX identity -------------------------------------------------
BRAND_NAME = "GLADIX Technologies"
TAGLINE = "Building Technology. Empowering Possibilities. Shaping the Future."
CONTACT_EMAIL = "gladixtechnologies@gmail.com"
CONTACT_PHONE = "+234 810 741 6870"
WEBSITE_URL = ""  # Set once the official GLADIX domain is available.

# Official palette (hex ints for discord.Color)
MIDNIGHT_NAVY = 0x07152E
ELECTRIC_BLUE = 0x006BFF
CYAN = 0x00B8F4
SILVER = 0xBFC7D5

# Square GLADIX icon used as the embed thumbnail. Add the file to the repo at
# assets/gladix-icon.png. If the image is missing Discord simply omits it.
LOGO_URL = "https://raw.githubusercontent.com/Olubest0090/test-bot/main/assets/gladix-icon.png"


def gladix_embed(
    project_name: str,
    developer: str = "Prosper Oluchukwu",
) -> discord.Embed:
    """Build the GLADIX sponsor information embed for a project."""
    embed = discord.Embed(
        title=BRAND_NAME,
        description=f"*{TAGLINE}*\n\n**{project_name}** is proudly supported by {BRAND_NAME}.",
        color=ELECTRIC_BLUE,
    )
    if LOGO_URL:
        embed.set_thumbnail(url=LOGO_URL)

    embed.add_field(name="Technology Sponsor", value=BRAND_NAME, inline=True)
    embed.add_field(name="Developed by", value=developer, inline=True)

    contact = f"{CONTACT_EMAIL}\n{CONTACT_PHONE}"
    if WEBSITE_URL:
        contact = f"[{WEBSITE_URL}]({WEBSITE_URL})\n{contact}"
    embed.add_field(name="Contact", value=contact, inline=False)

    embed.set_footer(
        text=f"{project_name} is independently developed and owned by {developer}. "
        f"{BRAND_NAME} is a sponsor and does not operate this project."
    )
    return embed
