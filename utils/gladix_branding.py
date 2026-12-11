"""Reusable GLADIX Technologies sponsor branding.

Copy this file into any future Discord bot to get the same sponsor embed and the
"Proudly sponsored by GLADIX Technologies" footer on every embed the bot sends.
Nothing here touches the bot's own identity: the project stays credited to its
developer, and GLADIX is shown only as the technology sponsor.

Settings (all optional, via environment variables):
    GLADIX_FOOTER_BRANDING=0   turn the footer branding off without a code change
    GLADIX_LOGO_URL=...        override the public image URL used for the logo
"""

from __future__ import annotations

import os

try:  # discord.py is always present in the bot; the guard lets tests run without it
    import discord
except ImportError:  # pragma: no cover
    discord = None

# --- Official GLADIX identity -------------------------------------------------
BRAND_NAME = "GLADIX Technologies"
TAGLINE = "Building Technology. Empowering Possibilities. Shaping the Future."
CONTACT_EMAIL = "gladixtechnologies@gmail.com"
CONTACT_PHONE = "+2347050881984"
WEBSITE_URL = ""  # Set once the official GLADIX domain is available.
SPONSOR_LINE = f"Proudly sponsored by {BRAND_NAME}"

# Official palette (hex ints for discord.Color)
MIDNIGHT_NAVY = 0x07152E
ELECTRIC_BLUE = 0x006BFF
CYAN = 0x00B8F4
SILVER = 0xBFC7D5

# Discord can only show images from a public https URL. The square GLADIX icon
# lives in this repo at assets/gladix-icon.png and is served by GitHub's raw host
# (the repository must stay public). If the file is missing Discord simply omits
# the image; messages still send normally.
DEFAULT_LOGO_URL = "https://raw.githubusercontent.com/Olubest0090/test-bot/main/assets/gladix-icon.png"
LOGO_URL = os.environ.get("GLADIX_LOGO_URL", DEFAULT_LOGO_URL).strip()

FOOTER_BRANDING_ENABLED = os.environ.get("GLADIX_FOOTER_BRANDING", "1").strip().lower() not in {
    "0", "false", "no", "off",
}

# Discord limits
MAX_FOOTER_CHARS = 2048
MAX_EMBED_CHARS = 6000


def gladix_embed(
    project_name: str,
    developer: str = "Prosper Oluchukwu",
) -> "discord.Embed":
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

    embed.add_field(
        name="Ownership",
        value=(
            f"{project_name} is independently developed and owned by {developer}. "
            f"{BRAND_NAME} is a sponsor and does not own, operate or guarantee this project."
        ),
        inline=False,
    )

    embed.set_footer(text=SPONSOR_LINE, icon_url=LOGO_URL or None)
    return embed


# --- Footer branding for every embed -----------------------------------------

def _embed_size(data: dict) -> int:
    """Approximate Discord's 6000-character embed limit for an embed dict."""
    total = len(data.get("title") or "") + len(data.get("description") or "")
    total += len((data.get("footer") or {}).get("text") or "")
    total += len((data.get("author") or {}).get("name") or "")
    for field in data.get("fields") or []:
        total += len(field.get("name") or "") + len(field.get("value") or "")
    return total


def brand_embed_dict(data: dict) -> dict:
    """Return the embed dict with the GLADIX sponsor footer and logo added.

    The footer's existing text is kept and the sponsor line is appended. Branding
    is skipped, never forced, if it would push the embed past Discord's limits, so
    a branded message can never fail to send because of it. Never raises.
    """
    try:
        footer = dict(data.get("footer") or {})
        text = footer.get("text") or ""
        if BRAND_NAME.lower() in text.lower():
            return data  # already branded (e.g. the /sponsor embed)

        new_text = f"{text} · {SPONSOR_LINE}" if text else SPONSOR_LINE
        if len(new_text) > MAX_FOOTER_CHARS:
            keep = MAX_FOOTER_CHARS - len(SPONSOR_LINE) - 4
            if keep <= 0:
                return data
            new_text = f"{text[:keep].rstrip()}… · {SPONSOR_LINE}"
        if _embed_size(data) + (len(new_text) - len(text)) > MAX_EMBED_CHARS:
            return data

        footer["text"] = new_text
        if LOGO_URL and not footer.get("icon_url"):
            footer["icon_url"] = LOGO_URL
        branded = dict(data)
        branded["footer"] = footer
        return branded
    except Exception:
        return data


_installed = False


def install_footer_branding() -> bool:
    """Brand every embed the bot sends. Call once at startup. Returns True if installed.

    Wraps discord.Embed.to_dict (the step discord.py runs when an embed is sent), so
    each embed gets the sponsor footer without editing individual commands. The embed
    objects themselves are not modified.
    """
    global _installed
    if _installed or discord is None or not FOOTER_BRANDING_ENABLED:
        return False
    original = discord.Embed.to_dict

    def to_dict(self):
        return brand_embed_dict(original(self))

    discord.Embed.to_dict = to_dict
    _installed = True
    return True
