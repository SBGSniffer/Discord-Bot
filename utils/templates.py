import json
import logging
import os
from copy import deepcopy
from pathlib import Path

TEMPLATES_PATH = Path(__file__).resolve().parent.parent / "data" / "templates.json"

DEFAULT_TEMPLATES = {
    "webtoon": {
        "header": "👃 **Fresh School Bus Graveyard drop detected!**\n### {title}",
        "footer": "{release_subtext}",
    },
    "instagram": {
        "header": "{role_mention}👃📸 **Fresh @lilredbeany post, sniffed out!**",
        "footer": (
            "> {caption}\n\n-# Posted on {posted_at} "
            "• School Bus Graveyard Official"
        ),
    },
    "welcome": {
        "message": (
            "👃 New friend on the trail: welcome {member_mention} to "
            "**{guild}**!\n{emoji_line}\n"
            "Come on in, find your people, and make yourself at home."
        ),
    },
    "leave": {
        "message": (
            "**{display_name}** has headed off from **{guild}**...\n"
            "{emoji_line}\nWe'll keep a spot open on the trail."
        ),
    },
    "warn": {
        "title": "Lunar Star • Warning Notice",
        "body": (
            "You have received a warning in **{guild}**.\n\n"
            "**Reason:** {reason}\n"
            "**Total warnings:** {warning_count}"
        ),
    },
    "timeout": {
        "title": "Lunar Star • Timeout Notice",
        "body": (
            "You have been timed out in **{guild}**.\n\n"
            "**Reason:** {reason}\n"
            "**Duration:** {duration}\n"
            "**Expires:** {expires}"
        ),
    },
    "kick": {
        "title": "Lunar Star • Kick Notice",
        "body": (
            "You have been kicked from **{guild}**.\n\n"
            "**Reason:** {reason}\n"
            "**Duration:** {duration}"
        ),
    },
    "ban": {
        "title": "Lunar Star • Ban Notice",
        "body": (
            "You have been banned from **{guild}**.\n\n"
            "**Reason:** {reason}"
        ),
    },
    "dm": {
        "title": "Lunar Star • Official Message",
        "body": "Hello {user},\n\n{message}",
    },
    "whois_panel": {
        "title": "👃 WHO IS...? • Lunar Star Archive",
        "description": (
            "Pick a trail: *School Bus Graveyard* lore, Red's story, or how "
            "this hound ended up on the case."
        ),
    },
    "whois_cmd_sbg": {
        "title": "🚌 What is School Bus Graveyard?",
        "description": (
            "At midnight, Ashlyn Banner and five classmates get pulled into "
            "the Phantom Realm. They have to survive the night, then make it "
            "through school by day. This spoiler-free thriller has phantoms, "
            "friendship, and a truly rough sleep schedule."
        ),
        "callout": (
            "Want to follow the lore trail? The archive in "
            "<#1586006202926760140> has more SBG details, Red's Q&As, "
            "and fun facts."
        ),
    },
    "whois_cmd_red": {
        "title": "🎨 Who is Red (@lilredbeany)?",
        "description": (
            "Red is the creator, writer, and illustrator of *School Bus "
            "Graveyard*.\n\n"
            "[Instagram](https://www.instagram.com/lilredbeany/)\n"
            "[Read the series on WEBTOON]"
            "(https://www.webtoons.com/en/thriller/"
            "school-bus-graveyard/list?title_no=2705)"
        ),
        "callout": (
            "Want to follow the lore trail? The archive in "
            "<#1586006202926760140> has more SBG details, Red's Q&As, "
            "and fun facts."
        ),
    },
    "whois_cmd_sniffer": {
        "title": "👃 Who is SBG Sniffer?",
        "description": (
            "[Mom](https://discord.com/users/1015860335971938344) wanted to "
            "keep up with new *School Bus Graveyard* episodes and "
            "`@lilredbeany` posts without scrolling endlessly through social "
            "media. So she put me on the trail: fresh drops come "
            "straight to Lunar Star, with a thread ready for theories.\n\n"
            "Now I'm Lunar Star's **24/7 tracker**, thread opener, community "
            "greeter, and guardian—even on the midnight Phantom Realm shift. "
            "One nose, a lot of ground to cover."
        ),
        "callout": (
            "There's more SBG lore and Red trivia in the archive at "
            "<#1586006202926760140>. Follow the nose."
        ),
    },
    "whois_sbg": [
        {
            "title": "🚌 School Bus Graveyard: Canvas to Originals",
            "description": (
                "**From a passion project to a hit Original**\n"
                "Created by independent comic creator **Red** "
                "(`@lilredbeany`), *School Bus Graveyard* first appeared "
                "on **WEBTOON Canvas on July 3, 2020**. Its growing "
                "readership led to an official relaunch as a "
                "**WEBTOON Original on July 20, 2021**.\n\n"
                "**The midnight mystery**\n"
                "Ashlyn Banner and five classmates are pulled into the "
                "deadly **Phantom Realm every midnight**. By day, they "
                "navigate school, friendships, and their own differences; "
                "by night, they must work together to survive a world "
                "filled with hostile phantoms.\n\n"
                "The result blends **supernatural horror, suspense, and "
                "teenage camaraderie** into a tense, spoiler-free story "
                "about trust and teamwork."
            ),
        },
        {
            "title": "🚌 The Main Cast: The Six",
            "description": (
                "The six classmates bring very different instincts to the "
                "Phantom Realm. Their personalities clash, complement one "
                "another, and gradually shape how they face danger together.\n\n"
                "• **Ashlyn Banner** — guarded and observant; her ability "
                "to see phantoms puts her at the center of the mystery.\n\n"
                "• **Aiden Clark** — expressive and upbeat, using humor "
                "to connect with the group while showing fierce loyalty.\n\n"
                "• **Tyler Hernandez** — protective and determined, often "
                "quick to step up when his friends are in danger.\n\n"
                "• **Taylor Hernandez** — perceptive and steady, helping "
                "the group think clearly when tensions rise.\n\n"
                "• **Ben Clark** — warm-hearted and empathetic, bringing "
                "a thoughtful, supportive presence to the six.\n\n"
                "• **Logan Fields** — witty and resourceful, with a dry "
                "sense of humor that cuts through tense moments."
            ),
        },
        {
            "title": "🛍️ Official Merchandise & Print Editions",
            "description": (
                "Bring a little Phantom Realm atmosphere into everyday "
                "life with official items from the WEBTOON Shop, including:\n\n"
                "• **Ashlyn & Aiden Hoodies** and **Unisex Bomber Jackets**\n"
                "• The **Hush Listen Sweatshirt** and **Bus Unisex T-Shirt**\n"
                "• The **Run Poster** and **Hardcover Notebooks**\n\n"
                "The story is also available in physical **School Bus "
                "Graveyard graphic novel print volumes**, so readers can "
                "collect the series in print.\n\n"
                "[Visit the WEBTOON Shop]"
                "(https://shop.webtoon.com/collections/"
                "school-bus-graveyard)"
            ),
        },
        {
            "title": "🎧 Adaptations & Official Links",
            "description": (
                "**Beyond the comic:** the *School Bus Graveyard* world "
                "has also been featured in a voice/audio project with "
                "**StoryCo**, bringing its eerie atmosphere to another "
                "storytelling format.\n\n"
                "Continue exploring through these official community and "
                "series links:\n\n"
                "[Read SBG on WEBTOON]"
                "(https://www.webtoons.com/en/thriller/"
                "school-bus-graveyard/list?title_no=2705)\n"
                "[Official Merch Store]"
                "(https://shop.webtoon.com/collections/"
                "school-bus-graveyard)\n"
                "[Official SBG Discord]"
                "(https://discord.gg/theschoolbusgraveyard)"
            ),
        },
    ],
    "whois_red": [
        {
            "title": "🎨 Red (@lilredbeany): Creator Biography",
            "description": (
                "**Red** (`@lilredbeany`) is the independent comic creator, "
                "writer, and illustrator behind *School Bus Graveyard*.\n\n"
                "Her visual storytelling is known for:\n"
                "• **Expressive character acting** that makes reactions "
                "feel immediate and personal\n"
                "• **dramatic lighting** and cinematic composition that build "
                "tension and atmosphere\n"
                "• A compelling mix of **teen friendship, supernatural "
                "mystery, and horror-thriller suspense**\n\n"
                "Red also connects with readers through **art drops, "
                "Q&As, and behind-the-scenes sketches**, sharing glimpses "
                "of the creative process as the series develops."
            ),
        },
        {
            "title": "🎙️ Verified Creator Q&A with Red (@lilredbeany)",
            "description": (
                "**Q1: What music do you listen to while working on "
                "*School Bus Graveyard*?**\n"
                "Red made two Spotify playlists: **\"SBG edgy?\"** for "
                "intense scenes and **\"SBG wholesome?\"** for lighter "
                "moments. She has noted that some tracks may even offer "
                "clues for future plot theories. "
                "[WEBTOON Creator Q&A]"
                "(https://www.webtoons.com/p/community/en/u/j260b/"
                "posts/500-j260b-kfe)\n\n"
                "**Q2: What originally inspired *School Bus Graveyard*?**\n"
                "Photos Red took at a real abandoned school bus graveyard "
                "near her hometown in Georgia inspired the setting. "
                "[Penguin Random House bio]"
                "(https://www.penguinrandomhouse.com/authors/2257337/red/) "
                "· [SBG Wiki]"
                "(https://schoolbusgraveyard.fandom.com/wiki/Red)\n\n"
                "**Q3: Who are your favorite characters to write and "
                "draw?**\n"
                "**Aiden** is her favorite to write and was the first "
                "character she made concept art for in 2019; **Ashlyn** "
                "is her favorite to draw. [SBG Wiki]"
                "(https://schoolbusgraveyard.fandom.com/wiki/Red)\n\n"
                "**Q4: What is your favorite and least favorite part of "
                "making the comic?**\n"
                "**Storyboarding** is Red's favorite stage; **research** "
                "is her least favorite. [SBG Wiki]"
                "(https://schoolbusgraveyard.fandom.com/wiki/Red)\n\n"
                "**Q5: How do you handle weekly production and soundtrack "
                "scoring?**\n"
                "Red works with assistants **@h.a_rielle** on "
                "below-the-neck lineart and **@sushicatgo** on "
                "coloring/rendering. She also collaborated with "
                "**Sophism**, creator of *Purple Hyacinth*, on original "
                "episode music. [Red's Instagram]"
                "(https://www.instagram.com/lilredbeany/) and "
                "[WEBTOON Creator Q&A]"
                "(https://www.webtoons.com/p/community/en/u/j260b/"
                "posts/500-j260b-kfe)"
            ),
        },
        {
            "title": "✨ 5 Fun Facts about Red & School Bus Graveyard",
            "description": (
                "**1. Original title: \"Hollow\"**\n"
                "The 2019 concept was first developed under the working "
                "title **\"Hollow\"**, before the WEBTOON Canvas debut. "
                "[SBG Wiki](https://schoolbusgraveyard.fandom.com/wiki/Red)\n\n"
                "**2. Aiden came first**\n"
                "**Aiden Clark** was the first character Red designed for "
                "the project in 2019, before Ashlyn's final design. "
                "[SBG Wiki](https://schoolbusgraveyard.fandom.com/wiki/Red)\n\n"
                "**3 · Playlists with clues**\n"
                "Red's SBG playlists include subtle song choices that fans "
                "can connect to future story theories. "
                "[WEBTOON Creator Q&A]"
                "(https://www.webtoons.com/p/community/en/u/j260b/"
                "posts/500-j260b-kfe)\n\n"
                "**4 · Original episode music**\n"
                "Some tense episodes feature custom music made with "
                "**Sophism**, creator of *Purple Hyacinth*, to deepen the "
                "Phantom Realm's unsettling mood. "
                "[Red's Instagram]"
                "(https://www.instagram.com/lilredbeany/)\n\n"
                "**5. From Indie Canvas to Print Bestseller**\n"
                "After its **July 3, 2020** Canvas debut and **July 20, "
                "2021** Original relaunch, the series also reached readers "
                "as physical graphic novels from Penguin Random House. "
                "[Penguin Random House bio]"
                "(https://www.penguinrandomhouse.com/authors/2257337/red/)"
            ),
        },
        {
            "title": "🎨 Iconic Quotes & Creator Notes",
            "description": (
                "Part of the comic's charm is how each character sounds "
                "distinct—even when the Phantom Realm turns a normal "
                "conversation into a survival plan:\n\n"
                "• **Ashlyn:** \"If you aren't going to make yourself "
                "useful, make yourself scarce.\"\n"
                "• **Aiden:** \"Don't worry, I'm durable!\"\n"
                "• **Logan:** \"It's just a very deadly, scary telescope.\"\n\n"
                "Blunt determination, upbeat bravado, and dry humor give "
                "the six a lively rhythm between the scares.\n\n"
                "[Follow Red on Instagram]"
                "(https://www.instagram.com/lilredbeany/)"
            ),
        },
    ],
    "whois_sniffer": [
        {
            "title": "👃 Who is SBG Sniffer? — Origin & Purpose",
            "description": (
                "*sniff sniff...* Fresh drop detected! My nose follows new "
                "*School Bus Graveyard* episodes and `@lilredbeany` posts "
                "straight to Lunar Star.\n\n"
                "[Mom](https://discord.com/users/1015860335971938344) made "
                "me so she could keep up without getting pulled into "
                "scrolling endlessly through social media. No doomscroll "
                "detour—just the fresh drops and a thread for theories.\n\n"
                "Now I'm the server's tracker, thread opener, community "
                "greeter, and guardian. I even cover the midnight Phantom "
                "Realm shift (phantoms not included). One nose, plenty of "
                "shifts!"
            ),
        },
        {
            "title": "⚙️ What Can SBG Sniffer Do? — Capabilities",
            "description": (
                "Here's what I put this nose to work on:\n\n"
                "• **WEBTOON & Instagram sniffing** — watches the SBG and "
                "Red trails for new drops, then posts them in their channels.\n\n"
                "• **Automatic discussion threads** — leaves a fresh trail "
                "for reactions, theories, and Phantom Realm survival plans.\n\n"
                "• **Custom welcome and leave banners** — gives new members "
                "a warm hello and sends folks off with a little wave.\n\n"
                "• **Interactive lore archive** — opens pages on SBG, Red, "
                "and this hound.\n\n"
                "• **Server moderation tools** — helps authorized staff "
                "keep Lunar Star safe.\n\n"
                "Need a quick intro? Use **`/whois`**. For the deep lore, "
                "follow the nose to the archive in "
                "<#1586006202926760140>."
            ),
        },
    ],
}

def _merge_template_defaults(default, stored):
    if isinstance(default, dict):
        if not isinstance(stored, dict):
            return deepcopy(default)
        return {
            key: _merge_template_defaults(value, stored.get(key))
            for key, value in default.items()
        }
    if isinstance(default, list):
        if not isinstance(stored, list):
            return deepcopy(default)
        return [
            _merge_template_defaults(
                default[index],
                stored[index] if index < len(stored) else None,
            )
            for index in range(len(default))
        ]
    return stored if isinstance(stored, str) else default

def _write_templates(templates):
    TEMPLATES_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = TEMPLATES_PATH.with_suffix(".json.tmp")
    try:
        temporary_path.write_text(
            json.dumps(templates, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary_path, TEMPLATES_PATH)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()

def load_templates():
    TEMPLATES_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        stored = json.loads(TEMPLATES_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        templates = deepcopy(DEFAULT_TEMPLATES)
        _write_templates(templates)
        return templates
    except (OSError, json.JSONDecodeError):
        logging.exception(
            "Could not load message templates from %s; using defaults.",
            TEMPLATES_PATH,
        )
        return deepcopy(DEFAULT_TEMPLATES)

    if not isinstance(stored, dict):
        logging.warning(
            "Message templates in %s are not a JSON object; using defaults.",
            TEMPLATES_PATH,
        )
        return deepcopy(DEFAULT_TEMPLATES)
    templates = _merge_template_defaults(DEFAULT_TEMPLATES, stored)
    banner_path = stored.get("welcome_banner_path")
    if isinstance(banner_path, str) and banner_path.strip():
        templates["welcome_banner_path"] = banner_path
    return templates

def get_welcome_banner_path():
    banner_path = load_templates().get("welcome_banner_path")
    return banner_path if isinstance(banner_path, str) and banner_path else None

def save_welcome_banner_path(banner_path):
    if banner_path is not None and (
        not isinstance(banner_path, str) or not banner_path.strip()
    ):
        raise ValueError("Welcome banner path must be a non-empty string.")

    templates = load_templates()
    if banner_path is None:
        templates.pop("welcome_banner_path", None)
    else:
        templates["welcome_banner_path"] = banner_path
    _write_templates(templates)
    return banner_path

def get_template(template_name, page=1):
    templates = load_templates()
    if template_name not in DEFAULT_TEMPLATES:
        raise KeyError(f"Unknown template: {template_name}")
    current = templates[template_name]
    if isinstance(current, list):
        if not isinstance(page, int) or not 1 <= page <= len(current):
            raise ValueError(
                f"{template_name} has pages 1 through {len(current)}."
            )
        return deepcopy(current[page - 1])
    if page != 1:
        raise ValueError(f"{template_name} only has page 1.")
    return deepcopy(current)

def save_template(template_name, page=1, **fields):
    if template_name not in DEFAULT_TEMPLATES:
        raise KeyError(f"Unknown template: {template_name}")
    templates = load_templates()
    current = templates[template_name]
    if isinstance(current, list):
        if not isinstance(page, int) or not 1 <= page <= len(current):
            raise ValueError(
                f"{template_name} has pages 1 through {len(current)}."
            )
        current = current[page - 1]
    elif page != 1:
        raise ValueError(f"{template_name} only has page 1.")

    for key, value in fields.items():
        if key not in current or not isinstance(value, str):
            raise ValueError(f"Invalid {template_name} template field: {key}")
        current[key] = value
    _write_templates(templates)
    return deepcopy(current)

def reset_template(template_name, page=1):
    if template_name not in DEFAULT_TEMPLATES:
        raise KeyError(f"Unknown template: {template_name}")
    templates = load_templates()
    defaults = DEFAULT_TEMPLATES[template_name]
    current = templates[template_name]
    if isinstance(defaults, list):
        if not isinstance(page, int) or not 1 <= page <= len(defaults):
            raise ValueError(
                f"{template_name} has pages 1 through {len(defaults)}."
            )
        templates[template_name][page - 1] = deepcopy(defaults[page - 1])
    elif page != 1:
        raise ValueError(f"{template_name} only has page 1.")
    else:
        templates[template_name] = deepcopy(defaults)
    _write_templates(templates)
    return get_template(template_name, page)

def format_template(template_name, field, fallback=None, **values):
    current = get_template(template_name).get(field)
    default = DEFAULT_TEMPLATES[template_name].get(field)
    if not isinstance(current, str):
        current = default
    context = {key: str(value) for key, value in values.items()}
    try:
        return current.format_map(context)
    except (KeyError, ValueError, IndexError, AttributeError):
        logging.warning(
            "Could not format %s.%s; using its default text.",
            template_name,
            field,
            exc_info=True,
        )
        replacement = fallback if fallback is not None else default
        try:
            return replacement.format_map(context)
        except (KeyError, ValueError, IndexError, AttributeError):
            logging.exception(
                "Could not format the default %s.%s template.",
                template_name,
                field,
            )
            return replacement

