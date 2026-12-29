import io
import logging
import os
from contextlib import ExitStack

import discord
import requests

from utils.scrapers import (
    SERIES_LIST_URL,
    _cached_cover_jpeg,
    crop_thumbnail_variant,
    download_webtoon_image,
    format_release_date,
    get_chapter_preview,
)
from utils.templates import format_template, get_template, load_templates

DEFAULT_MOM_ROLE_ID = "1585770686763503748"
MOM_PROFILE_LINK = "[Mom](https://discord.com/users/1015860335971938344)"


def format_mom_reference(text):
    mom_role_id = os.getenv("MOM_ROLE_ID", DEFAULT_MOM_ROLE_ID).strip()
    if not mom_role_id.isdigit():
        logging.warning(
            "MOM_ROLE_ID is not numeric; using the default Mom role ID."
        )
        mom_role_id = DEFAULT_MOM_ROLE_ID
    return text.replace(MOM_PROFILE_LINK, f"Mom (<@&{mom_role_id}>)")


def webtoon_payload(title, episode_url, release_date=None, role_id=None):
    released_on = format_release_date(release_date)
    release_subtext = (
        f"-# Released on {released_on} • School Bus Graveyard • WEBTOON Official"
        if released_on
        else "-# School Bus Graveyard • WEBTOON Official"
    )
    role_id = str(role_id).strip() if role_id else ""
    valid_role_id = role_id if role_id.isdigit() else None
    if role_id and valid_role_id is None:
        logging.warning("ROLE_WEBTOON_ID is not numeric; omitting role mention.")
    role_mention = f"🔔 <@&{valid_role_id}> " if valid_role_id else ""
    header = (
        role_mention
        + format_template("webtoon", "header", title=title)
    )
    footer = format_template(
        "webtoon",
        "footer",
        release_subtext=release_subtext,
        release_date=released_on,
        title=title,
        episode_url=episode_url,
    )
    return {
        "username": "School Bus Graveyard",
        "flags": 32768,
        "allowed_mentions": {
            "parse": [],
            "roles": [valid_role_id] if valid_role_id else [],
        },
        "attachments": [
            {"id": 0, "filename": "thumb_1.jpg"},
            {"id": 1, "filename": "thumb_2.jpg"},
            {"id": 2, "filename": "cover.jpg"},
        ],
        "components": [
            {
                "type": 17,
                "accent_color": 14232363,
                "components": [
                    {
                        "type": 10,
                        "content": header,
                    },
                    {"type": 14, "divider": True, "spacing": 1},
                    {
                        "type": 10,
                        "content": (
                            "> Ashlyn is a loner in high school with no friends...."
                            f"\n\n{footer}"
                        ),
                    },
                    {
                        "type": 12,
                        "items": [
                            {"media": {"url": "attachment://thumb_1.jpg"}},
                            {"media": {"url": "attachment://thumb_2.jpg"}},
                            {"media": {"url": "attachment://cover.jpg"}},
                        ],
                    },
                    {
                        "type": 1,
                        "components": [
                            {
                                "type": 2,
                                "style": 5,
                                "label": "📖 Read Episode",
                                "url": episode_url,
                            },
                            {
                                "type": 2,
                                "style": 5,
                                "label": "📚 Series Page",
                                "url": SERIES_LIST_URL,
                            },
                        ],
                    },
                ],
            }
        ],
    }

def build_webtoon_announcement(
    title,
    episode_url,
    thumbnail_url,
    cover_url,
    preview2_url=None,
    release_date=None,
    role_id=None,
):
  with ExitStack() as stack:
    thumbnail1 = stack.enter_context(download_webtoon_image(thumbnail_url))
    chapter_img_url = get_chapter_preview(episode_url) or preview2_url
    if chapter_img_url and chapter_img_url != thumbnail_url:
      try:
        thumbnail2 = stack.enter_context(
            download_webtoon_image(chapter_img_url)
        )
      except requests.exceptions.RequestException as error:
        logging.warning(
            "Could not download chapter preview %s; using the episode "
            "thumbnail instead: %s",
            chapter_img_url,
            error,
        )
        thumbnail2 = stack.enter_context(
            io.BytesIO(thumbnail1.getvalue())
        )
    else:
      thumbnail2 = stack.enter_context(crop_thumbnail_variant(thumbnail1))
    cover = stack.enter_context(io.BytesIO(_cached_cover_jpeg(cover_url)))
    attachments = [
        ("thumb_1.jpg", io.BytesIO(thumbnail1.getvalue()), "image/jpeg"),
        ("thumb_2.jpg", io.BytesIO(thumbnail2.getvalue()), "image/jpeg"),
        ("cover.jpg", io.BytesIO(cover.getvalue()), "image/jpeg"),
    ]
    return (
        webtoon_payload(title, episode_url, release_date, role_id),
        attachments,
    )

def instagram_payload(
    shortcode, caption, image_urls, posted_at=None, role_id=None
):
    caption = caption.strip() or "(No caption)"
    if len(caption) > 300:
        caption = caption[:297].rstrip() + "..."
    if hasattr(posted_at, "strftime"):
        posted_at = posted_at.strftime("%Y-%m-%d")
    posted_at = posted_at or "Unknown date"
    role_id = str(role_id).strip() if role_id else ""
    valid_role_id = role_id if role_id.isdigit() else None
    role_mention = (
        f"🔔 <@&{valid_role_id}> "
        if valid_role_id
        else ""
    )
    header = format_template(
        "instagram",
        "header",
        role_mention=role_mention,
        role_id=valid_role_id or "",
        role=f"<@&{valid_role_id}>" if valid_role_id else "",
    )
    footer = format_template(
        "instagram",
        "footer",
        caption=caption,
        posted_at=posted_at,
        shortcode=shortcode,
    )
    return {
        "username": "Red :D (@lilredbeany)",
        "flags": 32768,
        "allowed_mentions": {
            "parse": [],
            "roles": [valid_role_id] if valid_role_id else [],
        },
        "components": [
            {
                "type": 17,
                "accent_color": 14232363,
                "components": [
                    {
                        "type": 10,
                        "content": header,
                    },
                    {"type": 14, "divider": True, "spacing": 1},
                    {
                        "type": 10,
                        "content": footer,
                    },
                    {
                        "type": 12,
                        "items": [
                            {"media": {"url": url}} for url in image_urls[:3]
                        ],
                    },
                    {
                        "type": 1,
                        "components": [
                            {
                                "type": 2,
                                "style": 5,
                                "label": "📸 View Post",
                                "url": f"https://www.instagram.com/p/{shortcode}/",
                            },
                            {
                                "type": 2,
                                "style": 5,
                                "label": "👤 Red's Profile",
                                "url": "https://www.instagram.com/lilredbeany/",
                            },
                        ],
                    },
                ],
            }
        ],
    }


def build_top_comments_cards(comments, source_url):
    if not isinstance(comments, (list, tuple)):
        return []
    if not isinstance(source_url, str) or not source_url:
        return []

    entries = []
    for comment in comments[:30]:
        if not isinstance(comment, dict):
            continue
        author = " ".join(str(comment.get("author", "")).split())
        body = " ".join(str(comment.get("body", "")).split())
        if not author or not body:
            continue
        author = author[:50]
        if len(body) > 150:
            body = body[:147].rstrip() + "..."
        try:
            likes = max(0, int(comment.get("likes", 0) or 0))
        except (TypeError, ValueError, OverflowError):
            likes = 0
        index = len(entries) + 1
        entries.append(
            (
                index,
                f'**{index}. @{author}** • ❤️ `{str(likes)[:12]}`\n'
                f'*"{body}"*',
            )
        )

    if not entries:
        return []

    chunks = []
    current = []
    for entry in entries:
        candidate = current + [entry]
        start_number = candidate[0][0]
        end_number = candidate[-1][0]
        heading = f"💬 **Top Comments #{start_number}–#{end_number}**"
        content = "\n\n".join(item[1] for item in candidate)
        if current and (
            len(candidate) > 15
            or len(heading) + len(content) + len("View All Comments") >= 3900
        ):
            chunks.append(current)
            current = [entry]
        else:
            current = candidate
    if current:
        chunks.append(current)

    cards = []
    for chunk_index, chunk in enumerate(chunks):
        start_number = chunk[0][0]
        end_number = chunk[-1][0]
        heading = f"💬 **Top Comments #{start_number}–#{end_number}**"
        components = [
            {"type": 10, "content": heading},
            {"type": 14, "divider": True, "spacing": 1},
            {
                "type": 10,
                "content": "\n\n".join(item[1] for item in chunk),
            },
        ]
        if chunk_index == len(chunks) - 1:
            components.append(
                {
                    "type": 1,
                    "components": [
                        {
                            "type": 2,
                            "style": 5,
                            "label": "View All Comments",
                            "url": source_url,
                        }
                    ],
                }
            )
        cards.append(
            {
                "flags": 32768,
                "allowed_mentions": {"parse": []},
                "components": [
                    {
                        "type": 17,
                        "accent_color": 14232363,
                        "components": components,
                    }
                ],
            }
        )
    return cards


def build_ping_card(gateway_value, api_value, avatar_url):
    columns = (
        "```text\n"
        f"{'Gateway':<16}Discord API\n"
        f"{gateway_value:<16}{api_value}\n"
        "```"
    )
    section = discord.ui.Section(
        discord.ui.TextDisplay("### 👃 SBG Sniffer Ping"),
        discord.ui.TextDisplay(columns),
        accessory=discord.ui.Thumbnail(
            media=avatar_url,
            description="SBG Sniffer avatar",
        ),
    )
    layout = discord.ui.LayoutView(timeout=None)
    layout.add_item(
        discord.ui.Container(
            section,
            discord.ui.Separator(),
            discord.ui.TextDisplay(
                "👃 Wide awake on the midnight Phantom Realm shift "
                "and sniffing for fresh drops."
            ),
            accent_color=discord.Color(0xD92B2B),
        )
    )
    return layout


def build_admin_alert_card(title, description):
    layout = discord.ui.LayoutView(timeout=None)
    layout.add_item(
        discord.ui.Container(
            discord.ui.TextDisplay(f"### ⚠️ {title}"),
            discord.ui.Separator(),
            discord.ui.TextDisplay(description),
            accent_color=discord.Color(0xD92B2B),
        )
    )
    return layout


def lore_embed(title, description):
    return discord.Embed(
        title=title,
        description=format_mom_reference(description),
        color=discord.Color(0xD92B2B),
    )

def whois_pages(topic):
    template_name = {
        "sbg": "whois_sbg",
        "red": "whois_red",
        "sniffer": "whois_sniffer",
    }[topic]
    return [
        lore_embed(page["title"], page["description"])
        for page in load_templates()[template_name]
    ]

def whois_panel_embed():
    template = get_template("whois_panel")
    return discord.Embed(
        title=template["title"],
        description=template["description"],
        color=discord.Color(0xD92B2B),
    )

