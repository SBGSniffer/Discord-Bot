import io
import logging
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

def webtoon_payload(title, episode_url, release_date=None):
    released_on = format_release_date(release_date)
    release_subtext = (
        f"-# Released on {released_on} • School Bus Graveyard • WEBTOON Official"
        if released_on
        else "-# School Bus Graveyard • WEBTOON Official"
    )
    header = format_template("webtoon", "header", title=title)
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
    return webtoon_payload(title, episode_url, release_date), attachments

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

def lore_embed(title, description):
    return discord.Embed(
        title=title,
        description=description,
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

