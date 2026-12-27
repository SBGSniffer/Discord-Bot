"""Backward-compatible exports for the bot utility modules."""

import io
import json
import logging
import os
import time

import requests
from bs4 import BeautifulSoup
from PIL import Image

from utils import components_v2 as _components_v2
from utils import templates as _templates
from utils.scrapers import (
    COVER_BACKGROUND,
    SERIES_LIST_URL,
    WEBTOON_COOKIES,
    WEBTOON_HEADERS,
    _cached_cover_jpeg,
    crop_thumbnail_variant,
    download_webtoon_image,
    format_release_date,
    get_chapter_preview,
    get_og_image,
    get_rss_images,
)

DEFAULT_TEMPLATES = _templates.DEFAULT_TEMPLATES
TEMPLATES_PATH = _templates.TEMPLATES_PATH


def _sync_template_path():
    _templates.TEMPLATES_PATH = TEMPLATES_PATH


def load_templates():
    _sync_template_path()
    return _templates.load_templates()


def get_welcome_banner_path():
    _sync_template_path()
    return _templates.get_welcome_banner_path()


def save_welcome_banner_path(banner_path):
    _sync_template_path()
    return _templates.save_welcome_banner_path(banner_path)


def get_template(template_name, page=1):
    _sync_template_path()
    return _templates.get_template(template_name, page)


def save_template(template_name, page=1, **fields):
    _sync_template_path()
    return _templates.save_template(template_name, page, **fields)


def reset_template(template_name, page=1):
    _sync_template_path()
    return _templates.reset_template(template_name, page)


def format_template(template_name, field, fallback=None, **values):
    _sync_template_path()
    return _templates.format_template(
        template_name,
        field,
        fallback=fallback,
        **values,
    )


def webtoon_payload(title, episode_url, release_date=None):
    _sync_template_path()
    return _components_v2.webtoon_payload(title, episode_url, release_date)


def build_webtoon_announcement(
    title,
    episode_url,
    thumbnail_url,
    cover_url,
    preview2_url=None,
    release_date=None,
):
    _sync_template_path()
    return _components_v2.build_webtoon_announcement(
        title,
        episode_url,
        thumbnail_url,
        cover_url,
        preview2_url,
        release_date,
    )


def instagram_payload(
    shortcode,
    caption,
    image_urls,
    posted_at=None,
    role_id=None,
):
    _sync_template_path()
    return _components_v2.instagram_payload(
        shortcode,
        caption,
        image_urls,
        posted_at,
        role_id,
    )


def lore_embed(title, description):
    return _components_v2.lore_embed(title, description)


def whois_pages(topic):
    _sync_template_path()
    return _components_v2.whois_pages(topic)


def whois_panel_embed():
    _sync_template_path()
    return _components_v2.whois_panel_embed()
