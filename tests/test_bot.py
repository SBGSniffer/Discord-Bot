import asyncio
import datetime
import io
import json
import os
import tempfile
import time
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, PropertyMock, call, patch
from zoneinfo import ZoneInfo

import bot
import discord_utils
from utils import components_v2
from bot import DISCORD_API_URL, discord_request, post_announcement
from discord import app_commands


class TrackerCycleResilienceTests(unittest.TestCase):
    def test_invalid_tracker_state_skips_the_cycle_with_an_error_log(self):
        with patch.object(
            bot,
            "load_state",
            side_effect=ValueError("invalid state"),
        ), patch.object(bot, "_run_webtoon_check_locked") as webtoon_check, patch.object(
            bot,
            "_run_instagram_check_locked",
        ) as instagram_check:
            with self.assertLogs(level="ERROR"):
                bot._run_checks_locked()

        webtoon_check.assert_not_called()
        instagram_check.assert_not_called()

    def test_missing_channel_configuration_is_logged_not_raised(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(
            bot,
            "check_webtoon",
        ) as check:
            with self.assertLogs(level="ERROR"):
                bot._run_webtoon_check_locked({})

        check.assert_not_called()


class PostAnnouncementTests(unittest.TestCase):
    @patch.dict(os.environ, {"DISCORD_BOT_TOKEN": "test-token"})
    @patch("bot.requests.post")
    def test_uploads_attachments_with_bot_authorization(self, post):
        response = Mock(status_code=200)
        post.return_value = response
        attachment = io.BytesIO(b"image-data")

        discord_request(
            f"{DISCORD_API_URL}/channels/67890/messages",
            {"flags": 32768},
            [("thumb.jpg", attachment, "image/jpeg")],
        )

        arguments = post.call_args.kwargs
        self.assertEqual(
            arguments["headers"]["Authorization"], "Bot test-token"
        )
        self.assertEqual(
            json.loads(arguments["data"]["payload_json"]), {"flags": 32768}
        )
        self.assertEqual(arguments["files"][0][0], "files[0]")
        self.assertEqual(arguments["files"][0][1][0], "thumb.jpg")

    @patch("bot.discord_request")
    def test_posts_message_then_creates_seven_day_thread(self, request):
        message_response = Mock()
        message_response.json.return_value = {"id": "12345"}
        thread_response = Mock()
        thread_response.json.return_value = {"id": "67890"}
        request.side_effect = [message_response, thread_response, Mock()]
        payload = {"username": "webhook name", "flags": 32768}

        result = post_announcement(
            "67890",
            payload,
            None,
            "  Episode\n  97    ",
        )

        self.assertIs(result, message_response.json.return_value)
        request.assert_any_call(
            f"{DISCORD_API_URL}/channels/67890/messages",
            {"flags": 32768},
            None,
        )
        request.assert_any_call(
            f"{DISCORD_API_URL}/channels/67890/messages/12345/threads",
            {
                "name": "💬 Discussion: Episode 97",
                "auto_archive_duration": 10080,
            },
        )
        request.assert_any_call(
            f"{DISCORD_API_URL}/channels/67890/messages",
            {
                "content": (
                    "👃 *Fresh drop detected!* The trail's warm—bring "
                    "your theories, phantom survival plans, and favorite "
                    "panel reactions below. 🚌"
                )
            },
        )
        self.assertEqual(request.call_count, 3)

    @patch("bot.discord_request")
    def test_thread_title_is_limited_and_empty_titles_use_fallback(self, request):
        message_response = Mock()
        message_response.json.return_value = {"id": "12345"}
        thread_response = Mock()
        thread_response.json.return_value = {"id": "67890"}
        request.side_effect = [message_response, thread_response, Mock()]

        post_announcement("67890", {}, None, " \n\t ")

        thread_payload = request.call_args_list[1].args[1]
        self.assertEqual(thread_payload["name"], "💬 Discussion: Update")
        self.assertLessEqual(len(thread_payload["name"]), 90)

        long_title = "Episode " + ("97 " * 100)
        request.reset_mock()
        request.side_effect = [message_response, thread_response, Mock()]
        post_announcement("67890", {}, None, long_title)

        thread_payload = request.call_args_list[1].args[1]
        self.assertLessEqual(len(thread_payload["name"]), 90)
        self.assertTrue(thread_payload["name"].startswith("💬 Discussion: "))

    @patch("bot.discord_request")
    def test_thread_failure_logs_warning_without_failing_announcement(
        self,
        request,
    ):
        message_response = Mock()
        message_response.json.return_value = {"id": "12345"}
        request.side_effect = [
            message_response,
            bot.requests.RequestException("thread API unavailable"),
        ]

        with self.assertLogs(level="WARNING") as log:
            result = post_announcement("67890", {}, None, "Episode 97")

        self.assertIs(result, message_response.json.return_value)
        self.assertIn("could not be fully created", log.output[0])

    @patch("bot.discord_request")
    def test_can_post_preview_without_creating_a_thread(self, request):
        message_response = Mock()
        message_response.json.return_value = {"id": "12345"}
        request.return_value = message_response

        bot.post_announcement(
            "67890",
            {"flags": 32768},
            None,
            "Preview",
            create_thread=False,
        )

        request.assert_called_once()


class TemplateStorageTests(unittest.TestCase):
    def test_default_templates_are_created_and_edits_survive_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                templates = discord_utils.load_templates()
                self.assertTrue(template_path.is_file())
                self.assertEqual(len(templates["whois_sbg"]), 4)
                self.assertEqual(len(templates["whois_red"]), 4)
                self.assertEqual(len(templates["whois_sniffer"]), 2)
                self.assertEqual(
                    templates["whois_cmd_sbg"],
                    discord_utils.DEFAULT_TEMPLATES["whois_cmd_sbg"],
                )
                self.assertEqual(
                    templates["whois_cmd_red"],
                    discord_utils.DEFAULT_TEMPLATES["whois_cmd_red"],
                )
                self.assertIn(
                    "without scrolling endlessly",
                    templates["whois_cmd_sniffer"]["description"],
                )

                discord_utils.save_template(
                    "whois_red",
                    2,
                    title="Edited Q&A",
                    description="Updated details.",
                )
                reloaded = discord_utils.load_templates()
                self.assertEqual(
                    reloaded["whois_red"][1],
                    {
                        "title": "Edited Q&A",
                        "description": "Updated details.",
                    },
                )
                discord_utils.reset_template("whois_red", 2)
                self.assertEqual(
                    discord_utils.load_templates()["whois_red"][1],
                    discord_utils.DEFAULT_TEMPLATES["whois_red"][1],
                )

    def test_announcement_payloads_use_saved_headers_and_footers(self):
        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                discord_utils.save_template(
                    "webtoon",
                    header="New chapter: {title}",
                    footer="Released: {release_date}",
                )
                webtoon = discord_utils.webtoon_payload(
                    "Episode 100",
                    "https://example.com/episode",
                    "2025-04-02",
                )
                components = webtoon["components"][0]["components"]
                self.assertEqual(
                    components[0]["content"],
                    "New chapter: Episode 100",
                )
                self.assertIn("Released: Apr 2, 2025", components[2]["content"])

                discord_utils.save_template(
                    "instagram",
                    header="Custom {role_mention}header",
                    footer="Caption: {caption} ({posted_at})",
                )
                instagram = discord_utils.instagram_payload(
                    "abc123",
                    "A new post",
                    [],
                    posted_at="2025-04-03",
                    role_id="12345",
                )
                ig_components = instagram["components"][0]["components"]
                self.assertEqual(
                    ig_components[0]["content"],
                    "Custom 🔔 <@&12345> header",
                )
                self.assertEqual(
                    ig_components[2]["content"],
                    "Caption: A new post (2025-04-03)",
                )

    def test_moderation_and_button_lore_use_saved_template_text(self):
        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                discord_utils.save_template(
                    "warn",
                    title="Notice for {user}",
                    body="{guild}: {reason}; {duration}",
                )
                guild = SimpleNamespace(
                    name="Test Server",
                    icon=SimpleNamespace(url="https://example.com/icon.png"),
                )
                embed = bot.moderation_embed(
                    guild,
                    template_name="warn",
                    user="<@123>",
                    guild="Test Server",
                    reason="Spam",
                    duration="one hour",
                )
                self.assertEqual(embed.author.name, "Notice for <@123>")
                self.assertEqual(
                    embed.description,
                    "Test Server: Spam; one hour",
                )

                discord_utils.save_template(
                    "whois_sbg",
                    1,
                    title="Custom SBG title",
                    description="Custom SBG history.",
                )
                pages = bot.whois_pages("sbg")
                self.assertEqual(pages[0].title, "Custom SBG title")
                self.assertEqual(pages[0].description, "Custom SBG history.")


class MessageEditingTests(unittest.IsolatedAsyncioTestCase):
    async def test_edits_embed_description_without_replacing_other_fields(self):
        original_embed = bot.discord.Embed(
            title="Keep this title",
            description="Old body",
            color=bot.discord.Color.blue(),
        )
        message = SimpleNamespace(
            flags=SimpleNamespace(value=0),
            embeds=[original_embed],
            content="",
            edit=AsyncMock(),
        )

        await bot.edit_bot_message_text(message, "Updated body")

        edited_embed = message.edit.await_args.kwargs["embeds"][0]
        self.assertEqual(edited_embed.title, "Keep this title")
        self.assertEqual(edited_embed.description, "Updated body")
        self.assertEqual(edited_embed.color, original_embed.color)

    async def test_editing_announcement_renames_its_attached_thread(self):
        thread = SimpleNamespace(
            id=456,
            name="💬 Discussion: Old episode",
            edit=AsyncMock(),
        )
        message = SimpleNamespace(
            id=123,
            flags=SimpleNamespace(value=0),
            embeds=[],
            content="Old announcement",
            thread=thread,
            edit=AsyncMock(),
        )

        await bot.edit_bot_message_text(
            message,
            "**Fresh drop detected!**\n### Episode 101: New Trail",
        )

        message.edit.assert_awaited_once_with(
            content="**Fresh drop detected!**\n### Episode 101: New Trail"
        )
        thread.edit.assert_awaited_once_with(
            name="💬 Discussion: Episode 101: New Trail"
        )

    async def test_thread_lookup_fallback_and_name_limit(self):
        thread = SimpleNamespace(
            id=456,
            name="Discussion: Old episode",
            edit=AsyncMock(),
        )
        guild = SimpleNamespace(
            get_thread=Mock(return_value=None),
            fetch_channel=AsyncMock(return_value=thread),
        )
        message = SimpleNamespace(
            id=123,
            guild=guild,
            flags=SimpleNamespace(value=0),
            embeds=[],
            content="Old announcement",
            thread=None,
            edit=AsyncMock(),
        )
        title = "A" * 120

        await bot.edit_bot_message_text(message, f"## {title}")

        guild.get_thread.assert_called_once_with(message.id)
        guild.fetch_channel.assert_awaited_once_with(message.id)
        new_name = thread.edit.await_args.kwargs["name"]
        self.assertTrue(new_name.startswith("Discussion: "))
        self.assertEqual(len(new_name), 100)

    async def test_context_menu_modal_renames_attached_thread(self):
        thread = SimpleNamespace(
            id=456,
            name="Discussion: Old episode",
            edit=AsyncMock(),
        )
        message = SimpleNamespace(
            id=123,
            flags=SimpleNamespace(value=0),
            embeds=[],
            content="Old announcement",
            thread=thread,
            edit=AsyncMock(),
        )
        modal = bot.BotMessageEditModal(message, "Old announcement")
        modal.new_text._value = "### Updated from context menu"
        interaction = Mock()
        interaction.user.roles = [SimpleNamespace(id=456)]
        interaction.response.send_message = AsyncMock()

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            await modal.on_submit(interaction)

        thread.edit.assert_awaited_once_with(
            name="Discussion: Updated from context menu"
        )
        interaction.response.send_message.assert_awaited_once_with(
            "✅ Edited the bot message.",
            ephemeral=True,
        )

    async def test_edits_components_v2_text_display(self):
        message = bot.discord.Message(
            state=bot.client._connection,
            channel=SimpleNamespace(id=123, guild=None),
            data={
                "id": "456",
                "type": 0,
                "content": "",
                "flags": 1 << 15,
                "components": [
                    {
                        "type": 17,
                        "components": [
                            {"type": 10, "content": "Old component text"},
                            {
                                "type": 12,
                                "items": [
                                    {
                                        "media": {
                                            "url": "attachment://image.png"
                                        }
                                    },
                                    {
                                        "media": {
                                            "url": "https://example.com/hosted.png"
                                        }
                                    },
                                ],
                            },
                            {
                                "type": 1,
                                "components": [
                                    {
                                        "type": 2,
                                        "style": 1,
                                        "label": "Read",
                                        "custom_id": "read_button",
                                    }
                                ],
                            },
                        ],
                    }
                ],
                "attachments": [
                    {
                        "id": "1234",
                        "filename": "image.png",
                        "size": 11,
                        "url": "https://cdn.discordapp.com/attachments/"
                        "123/456/image.png",
                        "proxy_url": "https://media.discordapp.net/attachments/"
                        "123/456/image.png",
                        "content_type": "image/png",
                    }
                ],
                "author": {
                    "id": "789",
                    "username": "Lunar Star",
                    "discriminator": "0",
                    "avatar": None,
                    "global_name": "Lunar Star",
                    "public_flags": 0,
                    "flags": 0,
                    "bot": True,
                },
            },
        )

        with patch.object(
            bot.discord.Message,
            "edit",
            new_callable=AsyncMock,
        ) as edit, patch.object(
            bot.discord.Attachment,
            "read",
            new_callable=AsyncMock,
            return_value=b"image-data",
        ) as read_attachment:
            await bot.edit_bot_message_text(message, "Updated component text")

        view = edit.await_args.kwargs["view"]
        text_display = next(
            child
            for child in view.walk_children()
            if isinstance(child, bot.discord.ui.TextDisplay)
        )
        self.assertEqual(text_display.content, "Updated component text")
        components = view.to_components()[0]["components"]
        self.assertEqual(
            [component["type"] for component in components],
            [10, 12, 1],
        )
        gallery_items = components[1]["items"]
        self.assertEqual(
            [item["media"]["url"] for item in gallery_items],
            [
                "attachment://image.png",
                "https://example.com/hosted.png",
            ],
        )
        self.assertEqual(
            components[2]["components"][0]["custom_id"],
            "read_button",
        )
        attachments = edit.await_args.kwargs["attachments"]
        self.assertEqual(len(attachments), 1)
        self.assertIsInstance(attachments[0], bot.discord.File)
        self.assertEqual(attachments[0].filename, "image.png")
        self.assertTrue(attachments[0].fp.closed)
        read_attachment.assert_awaited_once_with()

        message.attachments = []
        with self.assertRaisesRegex(ValueError, "attachments are missing"):
            await bot.edit_bot_message_text(message, "Another edit")
        edit.assert_awaited_once()

    async def test_reply_command_edits_bot_message_and_deletes_invocation(self):
        thread = SimpleNamespace(
            id=456,
            name="Discussion: Old text",
            edit=AsyncMock(),
        )
        target = SimpleNamespace(
            id=123,
            author=SimpleNamespace(id=789),
            flags=SimpleNamespace(value=0),
            embeds=[],
            content="Old text",
            thread=thread,
            edit=AsyncMock(),
        )
        command_message = SimpleNamespace(
            reference=SimpleNamespace(resolved=target),
            delete=AsyncMock(),
        )
        context = SimpleNamespace(
            author=SimpleNamespace(roles=[SimpleNamespace(id=456)]),
            message=command_message,
            channel=SimpleNamespace(),
            reply=AsyncMock(),
        )
        cog = bot.AdminCog(bot.client)
        edit_command = next(
            command
            for command in cog.get_commands()
            if command.name == "edit"
        )

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            with patch.object(
                bot.discord.Client,
                "user",
                new_callable=PropertyMock,
                return_value=SimpleNamespace(id=789),
            ):
                await edit_command.callback(
                    cog,
                    context,
                    new_text="Updated text",
                )

        target.edit.assert_awaited_once_with(content="Updated text")
        thread.edit.assert_awaited_once_with(name="Discussion: Updated text")
        command_message.delete.assert_awaited_once_with()
        context.reply.assert_not_awaited()


class DmCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self, administrator=True):
        interaction = Mock()
        interaction.user.guild_permissions.administrator = administrator
        interaction.guild = SimpleNamespace(
            name="Test Server",
            icon=SimpleNamespace(url="https://example.com/server.png"),
        )
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        return interaction

    def make_member(self, bot=False):
        return SimpleNamespace(
            bot=bot,
            mention="<@123>",
            send=AsyncMock(),
        )

    async def test_rejects_non_administrators_before_deferring(self):
        interaction = self.make_interaction(administrator=False)

        await bot.dm.callback(interaction, self.make_member(), "Hello")

        interaction.response.send_message.assert_awaited_once_with(
            "❌ Only server administrators can use this command.",
            ephemeral=True,
        )
        interaction.response.defer.assert_not_awaited()

    async def test_rejects_bot_targets_after_deferring(self):
        interaction = self.make_interaction()

        await bot.dm.callback(interaction, self.make_member(bot=True), "Hello")

        interaction.response.defer.assert_awaited_once_with(ephemeral=True)
        interaction.followup.send.assert_awaited_once_with(
            "⚠️ Cannot send a DM to a bot.",
            ephemeral=True,
        )

    async def test_sends_formatted_plain_dm_when_requested(self):
        interaction = self.make_interaction()
        member = self.make_member()

        await bot.dm.callback(interaction, member, "Hello", False)

        member.send.assert_awaited_once_with(
            "📨 **Message from Lunar Star:**\n\nHello"
        )
        interaction.followup.send.assert_awaited_once_with(
            "👃 *Sniffed a delivery route!* DM sent to <@123>!",
            ephemeral=True,
        )

    async def test_sends_lunar_star_embed_by_default(self):
        interaction = self.make_interaction()
        member = self.make_member()

        with patch.object(
            bot.discord.Client,
            "user",
            new_callable=PropertyMock,
        ) as client_user:
            client_user.return_value = SimpleNamespace(
                display_avatar=SimpleNamespace(url="https://example.com/bot.png")
            )
            await bot.dm.callback(interaction, member, "Hello")

        embed = member.send.await_args.kwargs["embed"]
        self.assertEqual(embed.description, "Hello <@123>,\n\nHello")
        self.assertEqual(embed.color.value, 0xD92B2B)
        self.assertEqual(embed.author.name, "Lunar Star • Official Message")
        self.assertEqual(
            embed.author.icon_url,
            "https://example.com/server.png",
        )
        self.assertEqual(
            embed.footer.text,
            "Sent from Test Server • Automated Staff Notice",
        )
        self.assertEqual(
            embed.footer.icon_url,
            "https://example.com/bot.png",
        )
        self.assertIsNotNone(embed.timestamp)

    async def test_reports_forbidden_dm(self):
        interaction = self.make_interaction()
        member = self.make_member()
        member.send.side_effect = bot.discord.Forbidden(
            Mock(status=403, reason="Forbidden"), "forbidden"
        )

        await bot.dm.callback(interaction, member, "Hello", False)

        interaction.followup.send.assert_awaited_once_with(
            "❌ Could not send DM (the user may have server DMs disabled).",
            ephemeral=True,
        )


class WhoisCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self):
        interaction = Mock()
        interaction.response.send_message = AsyncMock()
        return interaction

    async def test_whois_is_public_and_exposes_three_topics(self):
        self.assertIsNone(bot.whois.default_permissions)
        topic_parameter = next(
            parameter for parameter in bot.whois.parameters
            if parameter.name == "topic"
        )
        self.assertEqual(
            [(choice.name, choice.value) for choice in topic_parameter.choices],
            [
                ("SBG Sniffer (This Bot)", "bot"),
                ("Red (@lilredbeany)", "red"),
                ("School Bus Graveyard (SBG)", "sbg"),
            ],
        )

    async def test_bot_topic_has_thumbnail_and_public_command(self):
        interaction = self.make_interaction()
        with patch.object(
            bot.discord.Client,
            "user",
            new_callable=PropertyMock,
        ) as client_user:
            client_user.return_value = SimpleNamespace(
                display_avatar=SimpleNamespace(
                    url="https://example.com/avatar.png"
                )
            )
            await bot.whois.callback(
                interaction,
                app_commands.Choice(
                    name="SBG Sniffer (This Bot)",
                    value="bot",
                ),
            )

        embed = interaction.response.send_message.await_args.kwargs["embed"]
        self.assertEqual(embed.title, "👃 Who is SBG Sniffer?")
        self.assertEqual(embed.color.value, 0xD92B2B)
        self.assertEqual(
            embed.thumbnail.url,
            "https://example.com/avatar.png",
        )
        self.assertEqual(embed.fields[0].value, "`/whois`")
        self.assertIn("24/7 tracker", embed.description)
        self.assertIn(
            "<#1586006202926760140>",
            embed.fields[-1].value,
        )
        self.assertTrue(
            interaction.response.send_message.await_args.kwargs["ephemeral"]
        )

    async def test_red_and_sbg_topics_include_links_and_details(self):
        red_interaction = self.make_interaction()
        await bot.whois.callback(
            red_interaction,
            app_commands.Choice(name="Red (@lilredbeany)", value="red"),
        )
        red_embed = red_interaction.response.send_message.await_args.kwargs[
            "embed"
        ]
        self.assertTrue(
            red_interaction.response.send_message.await_args.kwargs["ephemeral"]
        )
        self.assertIn(
            "https://www.instagram.com/lilredbeany/",
            red_embed.description,
        )
        self.assertIn(bot.SERIES_LIST_URL, red_embed.description)
        self.assertEqual(
            red_embed.thumbnail.url,
            "attachment://red_instagram_avatar.jpg",
        )
        red_file = red_interaction.response.send_message.await_args.kwargs[
            "file"
        ]
        self.assertEqual(red_file.filename, "red_instagram_avatar.jpg")
        self.assertIn("<#1586006202926760140>", red_embed.fields[-1].value)

        sbg_interaction = self.make_interaction()
        await bot.whois.callback(
            sbg_interaction,
            app_commands.Choice(
                name="School Bus Graveyard (SBG)",
                value="sbg",
            ),
        )
        sbg_embed = sbg_interaction.response.send_message.await_args.kwargs[
            "embed"
        ]
        self.assertTrue(
            sbg_interaction.response.send_message.await_args.kwargs["ephemeral"]
        )
        self.assertEqual(sbg_embed.title, "🚌 What is School Bus Graveyard?")
        self.assertIn("Phantom Realm", sbg_embed.description)
        self.assertEqual(
            [field.name for field in sbg_embed.fields],
            [
                "Genre",
                "Platform",
                "Read",
                "📚 Full interactive archive",
            ],
        )
        self.assertIn(bot.SERIES_LIST_URL, sbg_embed.fields[2].value)
        self.assertIn("<#1586006202926760140>", sbg_embed.fields[-1].value)
        self.assertEqual(
            sbg_embed.thumbnail.url,
            "attachment://school_bus_graveyard_cover.jpg",
        )
        sbg_file = sbg_interaction.response.send_message.await_args.kwargs[
            "file"
        ]
        self.assertEqual(sbg_file.filename, "school_bus_graveyard_cover.jpg")

    async def test_whois_summaries_are_template_backed_and_link_to_configured_archive(self):
        summaries = {
            "whois_cmd_sbg": {
                "title": "Custom SBG title",
                "description": "Custom SBG description",
                "callout": "Custom SBG archive invitation <#456789>.",
            },
            "whois_cmd_red": {
                "title": "Custom Red title",
                "description": "Custom Red description",
                "callout": "Custom Red archive invitation <#456789>.",
            },
            "whois_cmd_sniffer": {
                "title": "Custom Sniffer title",
                "description": "Custom Sniffer origin",
                "callout": "Custom Sniffer archive invitation <#456789>.",
            },
        }
        topics = (
            ("sbg", "whois_cmd_sbg"),
            ("red", "whois_cmd_red"),
            ("bot", "whois_cmd_sniffer"),
        )
        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                for name, values in summaries.items():
                    discord_utils.save_template(name, **values)

                with patch.dict(os.environ, {"WHOIS_CHANNEL_ID": "456789"}):
                    with patch.object(
                        bot.discord.Client,
                        "user",
                        new_callable=PropertyMock,
                        return_value=SimpleNamespace(
                            display_avatar=SimpleNamespace(
                                url="https://example.com/avatar.png"
                            )
                        ),
                    ):
                        for topic, template_name in topics:
                            with self.subTest(topic=topic):
                                interaction = self.make_interaction()
                                await bot.whois.callback(
                                    interaction,
                                    app_commands.Choice(
                                        name=topic,
                                        value=topic,
                                    ),
                                )

                                embed = (
                                    interaction.response.send_message
                                    .await_args.kwargs["embed"]
                                )
                                self.assertEqual(
                                    embed.title,
                                    summaries[template_name]["title"],
                                )
                                self.assertEqual(
                                    embed.description,
                                    summaries[template_name]["description"],
                                )
                                self.assertEqual(
                                    embed.fields[-1].value,
                                    summaries[template_name]["callout"],
                                )

    async def test_whois_uses_default_template_callout(self):
        interaction = self.make_interaction()
        with patch.dict(os.environ, {"WHOIS_CHANNEL_ID": "not-a-channel"}):
            with patch.object(
                bot.discord.Client,
                "user",
                new_callable=PropertyMock,
                return_value=SimpleNamespace(
                    display_avatar=SimpleNamespace(
                        url="https://example.com/avatar.png"
                    )
                ),
            ):
                await bot.whois.callback(
                    interaction,
                    app_commands.Choice(
                        name="SBG Sniffer (This Bot)",
                        value="bot",
                    ),
                )

        embed = interaction.response.send_message.await_args.kwargs["embed"]
        self.assertIn("Mom (<@&1585770686763503748>)", embed.description)
        self.assertEqual(
            embed.fields[-1].value,
            discord_utils.DEFAULT_TEMPLATES["whois_cmd_sniffer"]["callout"],
        )


class WhoisPanelTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self):
        interaction = Mock()
        interaction.user.id = 777
        interaction.response.send_message = AsyncMock()
        interaction.response.edit_message = AsyncMock()
        return interaction

    async def test_view_has_persistent_buttons_and_configured_emojis(self):
        emoji_ids = {
            "EMOJI_SBG_ID": "1586017421360103474",
            "EMOJI_RED_ID": "1585673331343101962",
            "EMOJI_SNIFFER_ID": "1586017167026028625",
        }
        with patch.dict(os.environ, emoji_ids, clear=False):
            with patch.object(bot.client, "get_emoji", return_value=None):
                view = bot.WhoIsView()

        buttons = {button.custom_id: button for button in view.children}
        self.assertIsNone(view.timeout)
        self.assertEqual(
            {
                custom_id: (
                    button.label,
                    button.style,
                    button.emoji.id,
                )
                for custom_id, button in buttons.items()
            },
            {
                "whois_sbg": (
                    "School Bus Graveyard",
                    bot.discord.ButtonStyle.success,
                    1586017421360103474,
                ),
                "whois_red": (
                    "Red (@lilredbeany)",
                    bot.discord.ButtonStyle.danger,
                    1585673331343101962,
                ),
                "whois_sniffer": (
                    "SBG Sniffer",
                    bot.discord.ButtonStyle.primary,
                    1586017167026028625,
                ),
            },
        )

    async def test_buttons_send_detailed_ephemeral_lore(self):
        with patch.dict(
            os.environ,
            {
                "EMOJI_SBG_ID": "",
                "EMOJI_RED_ID": "",
                "EMOJI_SNIFFER_ID": "",
            },
        ):
            view = bot.WhoIsView()
        panel_view = view

        expected = {
            "whois_sbg": (
                "🚌 School Bus Graveyard: Canvas to Originals",
                4,
                (
                    "July 3, 2020",
                    "July 20, 2021",
                    "Ashlyn Banner",
                    "Phantom Realm",
                    "Taylor Hernandez",
                    "Logan Fields",
                    "Ashlyn & Aiden Hoodies",
                    "Hardcover Notebooks",
                    "graphic novel print volumes",
                    "StoryCo",
                    "https://www.webtoons.com/en/thriller/"
                    "school-bus-graveyard/list?title_no=2705",
                    "https://shop.webtoon.com/collections/"
                    "school-bus-graveyard",
                    "https://discord.gg/theschoolbusgraveyard",
                ),
            ),
            "whois_red": (
                "🎨 Red (@lilredbeany)",
                4,
                (
                    "dramatic lighting",
                    "Q&As",
                    "🎙️ Red's Creator Q&A",
                    "Q1: What music do you listen to",
                    "SBG edgy?",
                    "SBG wholesome?",
                    "Q2: What originally inspired",
                    "abandoned school bus graveyard near her hometown",
                    "Q3: Who are your favorite characters",
                    "Q4: What is your favorite and least favorite",
                    "Q5: How do you handle weekly production",
                    "j260b/posts/500-j260b-kfe",
                    "penguinrandomhouse.com/authors/2257337/red/",
                    "schoolbusgraveyard.fandom.com/wiki/Red",
                    "h.a_rielle",
                    "sushicatgo",
                    "Sophism",
                    "✨ A Few SBG Facts",
                    "Original title: \"Hollow\"",
                    "Aiden came first",
                    "From Canvas to print",
                    "🎨 Lines Fans Remember",
                    "https://www.instagram.com/lilredbeany/",
                ),
            ),
            "whois_sniffer": (
                "👃 SBG Sniffer: Why I Made It",
                2,
                (
                    "*sniff sniff",
                    "Mom (<@&1585770686763503748>)",
                    "scrolling endlessly",
                    "greeter",
                    "guardian",
                    "⚙️ What SBG Sniffer Does",
                    "WEBTOON & Instagram sniffing",
                    "Automatic discussion threads",
                    "Custom welcome and leave banners",
                    "Interactive lore archive",
                    "Server moderation tools",
                    "`/whois`",
                ),
            ),
        }

        for custom_id, (title, page_count, snippets) in expected.items():
            with self.subTest(custom_id=custom_id):
                interaction = self.make_interaction()
                button = next(
                    child
                    for child in panel_view.children
                    if child.custom_id == custom_id
                )
                await button.callback(interaction)

                response = interaction.response.send_message.await_args
                self.assertTrue(response.kwargs["ephemeral"])
                embed = response.kwargs["embed"]
                self.assertEqual(embed.title, title)
                self.assertEqual(embed.color.value, 0xD92B2B)
                lore_view = response.kwargs.get("view")
                if page_count == 1:
                    self.assertIsNone(lore_view)
                    lore_text = embed.description
                else:
                    self.assertIsInstance(lore_view, bot.PaginatedLoreView)
                    self.assertEqual(len(lore_view.pages), page_count)
                    self.assertTrue(
                        all(
                            len(page.description or "") <= 4096
                            for page in lore_view.pages
                        )
                    )
                    lore_text = "\n".join(
                        f"{page.title}\n{page.description}"
                        for page in lore_view.pages
                    )
                for snippet in snippets:
                    self.assertIn(snippet, lore_text)

    async def test_pagination_updates_pages_and_disables_end_buttons(self):
        pages = [
            bot.discord.Embed(title=f"Page {index}")
            for index in range(1, 4)
        ]
        view = bot.PaginatedLoreView(pages, author_id=777)
        buttons = {button.custom_id: button for button in view.children}

        self.assertEqual(view.timeout, 180)
        self.assertTrue(buttons["lore_prev"].disabled)
        self.assertEqual(buttons["lore_page"].label, "Page 1/3")
        self.assertTrue(buttons["lore_page"].disabled)
        self.assertFalse(buttons["lore_next"].disabled)

        interaction = self.make_interaction()
        await buttons["lore_next"].callback(interaction)
        self.assertEqual(view.current_page, 1)
        interaction.response.edit_message.assert_awaited_with(
            embed=pages[1],
            view=view,
        )
        self.assertFalse(buttons["lore_prev"].disabled)
        self.assertEqual(buttons["lore_page"].label, "Page 2/3")

        interaction = self.make_interaction()
        await buttons["lore_next"].callback(interaction)
        self.assertEqual(view.current_page, 2)
        self.assertTrue(buttons["lore_next"].disabled)
        self.assertEqual(buttons["lore_page"].label, "Page 3/3")

        interaction = self.make_interaction()
        await buttons["lore_prev"].callback(interaction)
        self.assertEqual(view.current_page, 1)
        self.assertFalse(buttons["lore_next"].disabled)

        interaction = self.make_interaction()
        await buttons["lore_prev"].callback(interaction)
        self.assertEqual(view.current_page, 0)
        self.assertTrue(buttons["lore_prev"].disabled)
        self.assertEqual(buttons["lore_page"].label, "Page 1/3")

    async def test_pagination_is_limited_to_the_requesting_user(self):
        view = bot.PaginatedLoreView(
            [bot.discord.Embed(title="A"), bot.discord.Embed(title="B")],
            author_id=777,
        )
        interaction = self.make_interaction()
        interaction.user.id = 888

        allowed = await view.interaction_check(interaction)

        self.assertFalse(allowed)
        interaction.response.send_message.assert_awaited_once_with(
            "❌ Only the person who opened this archive can turn its pages.",
            ephemeral=True,
        )

    async def test_panel_updates_existing_message_without_resending(self):
        message = SimpleNamespace(edit=AsyncMock())
        channel = SimpleNamespace(
            fetch_message=AsyncMock(return_value=message),
            send=AsyncMock(),
        )
        saved_state = {
            "last_webtoon_id": "96",
            "whois_message_id": 321,
        }
        with patch.dict(os.environ, {"WHOIS_CHANNEL_ID": "123"}):
            with patch.object(bot.client, "get_channel", return_value=channel):
                with patch.object(bot, "load_state", return_value=saved_state):
                    with patch.object(bot, "save_state") as save_state:
                        await bot.update_whois_panel()

        message.edit.assert_awaited_once()
        self.assertEqual(
            message.edit.await_args.kwargs["embed"].title,
            "👃 WHO IS...? • Lunar Star Archive",
        )
        self.assertIsNone(message.edit.await_args.kwargs["view"].timeout)
        channel.send.assert_not_awaited()
        save_state.assert_not_called()

    async def test_panel_recreates_deleted_message_and_preserves_other_state(self):
        deleted = bot.discord.NotFound(
            Mock(status=404, reason="Not Found"),
            {"message": "Unknown Message"},
        )
        message = SimpleNamespace(id=654)
        channel = SimpleNamespace(
            fetch_message=AsyncMock(side_effect=deleted),
            send=AsyncMock(return_value=message),
        )
        saved_state = {
            "last_webtoon_id": "96",
            "target_voice_channel_id": 456,
            "whois_message_id": 321,
        }
        with patch.dict(os.environ, {"WHOIS_CHANNEL_ID": "123"}):
            with patch.object(bot.client, "get_channel", return_value=channel):
                with patch.object(bot, "load_state", return_value=saved_state):
                    with patch.object(bot, "save_state") as save_state:
                        await bot.update_whois_panel()

        channel.send.assert_awaited_once()
        save_state.assert_called_once_with(
            {
                "last_webtoon_id": "96",
                "target_voice_channel_id": 456,
                "whois_message_id": 654,
            }
        )


class RestartCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self, role_ids):
        interaction = Mock()
        interaction.user.roles = [
            SimpleNamespace(id=role_id) for role_id in role_ids
        ]
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        return interaction

    async def test_rejects_users_without_an_owner_role(self):
        interaction = self.make_interaction([123])

        with patch.object(
            bot,
            "OWNER_ROLE_IDS",
            {1581197485555195916, 946124465337696256},
        ):
            with patch.object(
                bot.client, "close", new_callable=AsyncMock
            ) as close:
                with patch.object(bot.os, "execv") as execv:
                    await bot.admin.restart.callback(interaction)

        interaction.response.send_message.assert_awaited_once_with(
            "❌ You don't have permission to run this command.",
            ephemeral=True,
        )
        close.assert_not_awaited()
        execv.assert_not_called()

    async def test_hot_reload_keeps_gateway_and_presence_active(self):
        interaction = self.make_interaction([1581197485555195916])
        cog = SimpleNamespace(
            admin=bot.app_commands.Group(
                name="admin",
                description="SBG Sniffer owner & server maintenance commands",
            ),
            register_persistent_view=Mock(),
            update_whois_panel=AsyncMock(),
        )
        with patch.object(
            bot,
            "OWNER_ROLE_IDS",
            {1581197485555195916, 946124465337696256},
        ):
            with patch.object(
                    bot.client,
                    "reload_extension",
                    new_callable=AsyncMock,
            ) as reload_extension:
                    with patch.object(
                        bot.client,
                        "get_cog",
                        return_value=cog,
                    ):
                        with patch.object(bot.client, "add_view") as add_view:
                            with patch.object(
                                bot.tree,
                                "sync",
                                new_callable=AsyncMock,
                            ) as sync:
                                with patch.object(
                                    bot.client,
                                    "close",
                                    new_callable=AsyncMock,
                                ) as close:
                                    with patch.object(
                                        bot.client,
                                        "change_presence",
                                        new_callable=AsyncMock,
                                    ) as change_presence:
                                        with patch.object(
                                            bot,
                                            "load_dotenv",
                                        ) as load_dotenv:
                                            await bot.admin.restart.callback(interaction)

        interaction.response.defer.assert_awaited_once_with(ephemeral=True)
        interaction.edit_original_response.assert_awaited_once_with(
            content=(
                    "👃 *Sniffed!* Hot reload complete—same connection, same "
                    "nose, no missed trail. The activity shift stayed covered! 🟢"
            )
        )
        load_dotenv.assert_called_once_with(override=True)
        self.assertEqual(
            [call.args[0] for call in reload_extension.await_args_list],
            [
                "cogs.sniffer_cog",
                "cogs.moderation_cog",
                "cogs.admin_cog",
            ],
        )
        add_view.assert_called_once()
        cog.register_persistent_view.assert_called_once_with(add_view.call_args.args[0])
        cog.update_whois_panel.assert_awaited_once_with()
        sync.assert_awaited_once_with()
        close.assert_not_awaited()
        change_presence.assert_not_awaited()

    async def test_accepts_the_other_configured_owner_role(self):
        interaction = self.make_interaction([946124465337696256])
        cog = SimpleNamespace(
            admin=bot.app_commands.Group(
                name="admin",
                description="SBG Sniffer owner & server maintenance commands",
            ),
            register_persistent_view=Mock(),
            update_whois_panel=AsyncMock(),
        )
        with patch.object(
            bot,
            "OWNER_ROLE_IDS",
            {1581197485555195916, 946124465337696256},
        ):
            with patch.object(
                    bot.client,
                    "reload_extension",
                    new_callable=AsyncMock,
            ):
                    with patch.object(
                        bot.client,
                        "get_cog",
                        return_value=cog,
                    ):
                        with patch.object(bot.client, "add_view"):
                            with patch.object(
                                bot.tree,
                                "sync",
                                new_callable=AsyncMock,
                            ):
                                await bot.admin.restart.callback(interaction)

        interaction.edit_original_response.assert_awaited_once()


class HardRestartCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self):
        interaction = Mock()
        interaction.user.roles = [SimpleNamespace(id=1581197485555195916)]
        interaction.user.id = 789
        interaction.application_id = 101
        interaction.token = "interaction-token"
        interaction.response.send_message = AsyncMock()
        return interaction

    async def test_saves_wakeup_context_then_replaces_process(self):
        interaction = self.make_interaction()
        with tempfile.TemporaryDirectory() as directory:
            notify_path = Path(directory) / ".restart_notify.json"
            with patch.object(bot, "RESTART_NOTIFY_PATH", notify_path):
                    with patch.object(
                        bot,
                        "OWNER_ROLE_IDS",
                        {1581197485555195916},
                    ):
                        with patch.object(
                            bot.client,
                            "close",
                            new_callable=AsyncMock,
                        ) as close:
                            with patch.object(bot.os, "execv") as execv:
                                await bot.admin.hard_restart.callback(interaction)

            interaction.response.send_message.assert_awaited_once_with(
                    "🔄 Restarting bot...",
                    ephemeral=True,
            )
            close.assert_awaited_once_with()
            execv.assert_called_once_with(
                    bot.sys.executable,
                    [bot.sys.executable] + bot.sys.argv,
            )
            self.assertEqual(
                    json.loads(notify_path.read_text(encoding="utf-8")),
                    {
                        "user_id": 789,
                        "application_id": 101,
                        "interaction_token": "interaction-token",
                    },
            )


class SnifferCogTests(unittest.IsolatedAsyncioTestCase):
    async def test_cogs_own_commands_and_startup_loads_all_extensions(self):
        cog = bot.SnifferCog(bot.client)
        admin_cog = bot.AdminCog(bot.client)
        moderation_cog = bot.ModerationCog(bot.client)
        command_names = {
            command.name for command in admin_cog.get_app_commands()
        }
        self.assertEqual(command_names, {"admin", "ping", "whois"})
        admin_group = next(
            command
            for command in admin_cog.get_app_commands()
            if command.name == "admin"
        )
        self.assertEqual(admin_group.default_permissions.value, 8)
        self.assertEqual(
            {command.name for command in admin_group.commands},
            {
                "activity",
                "backup",
                "edit_template",
                "hard_restart",
                "join",
                "leave",
                "logs",
                "pull_update",
                "reset_template",
                "restart",
                "run",
                "set_ig_session",
                "set_banner",
                "set_channel",
                "set_ping_role",
                "status",
            },
        )
        self.assertEqual(
            {
                command.name
                for command in moderation_cog.get_app_commands()
            },
            {
                "ban",
                "dm",
                "kick",
                "timeout",
                "unban",
                "warn",
            },
        )
        listener_names = {
            event_name for event_name, _ in bot.SnifferCog.__cog_listeners__
        }
        self.assertEqual(
            listener_names,
            {
                "on_member_join",
                "on_member_remove",
                "on_raw_message_delete",
            },
        )
        admin_listener_names = {
            event_name for event_name, _ in bot.AdminCog.__cog_listeners__
        }
        self.assertIn("on_voice_state_update", admin_listener_names)
        self.assertEqual(cog.instagram_updates_loop.hours, 1)
        self.assertEqual(
            cog.webtoon_updates_loop.time,
            [
                datetime.time(
                    hour=8,
                    minute=15,
                    tzinfo=ZoneInfo("Asia/Jakarta"),
                ),
                datetime.time(
                    hour=9,
                    minute=15,
                    tzinfo=ZoneInfo("Asia/Jakarta"),
                ),
            ],
        )
        self.assertIn(
            "edit",
            {command.name for command in admin_cog.get_commands()},
        )
        previous_view_state = bot.whois_view_registered
        startup_admin_cog = SimpleNamespace(
            register_persistent_view=Mock(),
        )
        try:
            with patch.object(
                bot.client,
                "load_extension",
                new_callable=AsyncMock,
            ) as load_extension:
                with patch.object(
                    bot.client,
                    "get_cog",
                    return_value=startup_admin_cog,
                ):
                    with patch.object(bot.client, "add_view") as add_view:
                        await bot.SnifferBot.setup_hook(bot.client)

            self.assertEqual(
                [call.args[0] for call in load_extension.await_args_list],
                [
                    "cogs.sniffer_cog",
                    "cogs.moderation_cog",
                    "cogs.admin_cog",
                ],
            )
            add_view.assert_called_once()
            startup_admin_cog.register_persistent_view.assert_called_once_with(
                add_view.call_args.args[0]
            )
        finally:
            bot.whois_view_registered = previous_view_state

    async def test_deleted_announcement_deletes_its_attached_thread(self):
        cog = bot.SnifferCog(bot.client)
        thread = Mock(spec=bot.discord.Thread)
        thread.id = 456
        thread.delete = AsyncMock()
        guild = Mock()
        guild.get_thread.return_value = thread
        payload = SimpleNamespace(guild_id=123, message_id=456)

        with patch.object(bot.client, "get_guild", return_value=guild):
            await cog.on_raw_message_delete(payload)

        guild.get_thread.assert_called_once_with(payload.message_id)
        guild.fetch_channel.assert_not_called()
        thread.delete.assert_awaited_once_with(
            reason="Parent message deleted",
        )

    async def test_deleted_message_fetches_thread_when_not_cached(self):
        cog = bot.SnifferCog(bot.client)
        thread = Mock(spec=bot.discord.Thread)
        thread.id = 456
        thread.delete = AsyncMock()
        guild = Mock()
        guild.get_thread.return_value = None
        guild.fetch_channel = AsyncMock(return_value=thread)
        payload = SimpleNamespace(guild_id=123, message_id=456)

        with patch.object(bot.client, "get_guild", return_value=guild):
            await cog.on_raw_message_delete(payload)

        guild.fetch_channel.assert_awaited_once_with(payload.message_id)
        thread.delete.assert_awaited_once_with(
            reason="Parent message deleted",
        )

    async def test_deleted_message_ignores_missing_thread(self):
        cog = bot.SnifferCog(bot.client)
        guild = Mock()
        guild.get_thread.return_value = None
        guild.fetch_channel = AsyncMock(
            side_effect=bot.discord.NotFound(
                Mock(status=404, reason="Not Found"),
                {"message": "Unknown Channel"},
            )
        )
        payload = SimpleNamespace(guild_id=123, message_id=456)

        with patch.object(bot.client, "get_guild", return_value=guild):
            await cog.on_raw_message_delete(payload)

        guild.fetch_channel.assert_awaited_once_with(payload.message_id)

    async def test_cog_load_starts_loop_and_unload_cancels_and_stops_views(self):
        cog = bot.SnifferCog(bot.client)
        admin_cog = bot.AdminCog(bot.client)
        persistent_view = Mock()
        panel_view = Mock()
        admin_cog.register_persistent_view(persistent_view)
        admin_cog.whois_views.append(panel_view)
        with patch.object(
            cog.webtoon_updates_loop,
            "start",
        ) as start_webtoon:
            with patch.object(
                cog.instagram_updates_loop,
                "start",
            ) as start_instagram:
                await cog.cog_load()
        start_webtoon.assert_called_once_with()
        start_instagram.assert_called_once_with()

        with patch.object(
            cog.webtoon_updates_loop,
            "cancel",
        ) as cancel_webtoon:
            with patch.object(
                cog.instagram_updates_loop,
                "cancel",
            ) as cancel_instagram:
                await cog.cog_unload()
        cancel_webtoon.assert_called_once_with()
        cancel_instagram.assert_called_once_with()
        await admin_cog.cog_unload()
        persistent_view.stop.assert_called_once_with()
        panel_view.stop.assert_called_once_with()


class TemplateCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self, role_ids):
        interaction = Mock()
        interaction.user.roles = [
            SimpleNamespace(id=role_id) for role_id in role_ids
        ]
        interaction.response.send_message = AsyncMock()
        interaction.response.send_modal = AsyncMock()
        return interaction

    async def test_template_editor_is_restricted_to_owner_roles(self):
        interaction = self.make_interaction([123])
        choice = app_commands.Choice(name="Warning DM", value="warn")

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            await bot.admin.edit_template.callback(interaction, choice)

        interaction.response.send_message.assert_awaited_once_with(
            "❌ Only bot owners can edit templates.",
            ephemeral=True,
        )
        interaction.response.send_modal.assert_not_awaited()

    async def test_template_commands_expose_all_choices_without_a_page_parameter(self):
        expected_choices = [
            ("Webtoon announcement", "webtoon"),
            ("Instagram announcement", "instagram"),
            ("Welcome message", "welcome"),
            ("Leave message", "leave"),
            ("Warning DM", "warn"),
            ("Timeout DM", "timeout"),
            ("Kick DM", "kick"),
            ("Ban DM", "ban"),
            ("Official DM", "dm"),
            ("Who Is panel", "whois_panel"),
            ("Who Is SBG — Page 1: Canvas to Originals", "whois_sbg:1"),
            ("Who Is SBG — Page 2: The Main Cast", "whois_sbg:2"),
            (
                "Who Is SBG — Page 3: Merchandise & Print Editions",
                "whois_sbg:3",
            ),
            (
                "Who Is SBG — Page 4: Adaptations & Official Links",
                "whois_sbg:4",
            ),
            (
                "Who Is Red — Page 1: Creator Biography",
                "whois_red:1",
            ),
            (
                "Who Is Red — Page 2: Verified Creator Q&A",
                "whois_red:2",
            ),
            ("Who Is Red — Page 3: 5 Fun Facts", "whois_red:3"),
            (
                "Who Is Red — Page 4: Iconic Quotes & Creator Notes",
                "whois_red:4",
            ),
            (
                "Who Is SBG Sniffer — Page 1: Origin & Purpose",
                "whois_sniffer:1",
            ),
            (
                "Who Is SBG Sniffer — Page 2: Capabilities",
                "whois_sniffer:2",
            ),
            (
                "/whois Command: School Bus Graveyard",
                "whois_cmd_sbg",
            ),
            (
                "/whois Command: Red (@lilredbeany)",
                "whois_cmd_red",
            ),
            (
                "/whois Command: SBG Sniffer",
                "whois_cmd_sniffer",
            ),
        ]
        self.assertEqual(len(expected_choices), 23)

        for command in (bot.admin.edit_template, bot.admin.reset_template):
            with self.subTest(command=command.name):
                self.assertEqual(
                    [parameter.name for parameter in command.parameters],
                    ["template"],
                )
                self.assertEqual(
                    [
                        (choice.name, choice.value)
                        for choice in command.parameters[0].choices
                    ],
                    expected_choices,
                )

    async def test_encoded_page_choice_selects_exact_page_for_edit_and_reset(self):
        edit_interaction = self.make_interaction([456])
        reset_interaction = self.make_interaction([456])
        edit_choice = app_commands.Choice(
            name="Who Is Red — Page 2: Verified Creator Q&A",
            value="whois_red:2",
        )
        reset_choice = app_commands.Choice(
            name="Who Is SBG — Page 3: Merchandise & Print Editions",
            value="whois_sbg:3",
        )

        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                discord_utils.save_template(
                    "whois_red",
                    2,
                    title="Customized Q&A",
                    description="Customized page.",
                )
                discord_utils.save_template(
                    "whois_sbg",
                    3,
                    title="Customized merch",
                    description="Customized merch page.",
                )
                with patch.object(bot, "OWNER_ROLE_IDS", {456}):
                    await bot.admin.edit_template.callback(edit_interaction, edit_choice)
                    modal = edit_interaction.response.send_modal.await_args.args[0]
                    self.assertEqual(modal.template_name, "whois_red")
                    self.assertEqual(modal.page, 2)
                    self.assertEqual(
                        modal.fields["title"].default,
                        "Customized Q&A",
                    )

                    await bot.admin.reset_template.callback(
                        reset_interaction,
                        reset_choice,
                    )

                self.assertEqual(
                    discord_utils.get_template("whois_red", 2)["title"],
                    "Customized Q&A",
                )
                self.assertEqual(
                    discord_utils.get_template("whois_sbg", 3),
                    discord_utils.DEFAULT_TEMPLATES["whois_sbg"][2],
                )

    async def test_owner_modal_prefills_and_saves_template_fields(self):
        interaction = self.make_interaction([456])
        modal_interaction = self.make_interaction([456])
        choice = app_commands.Choice(name="Warning DM", value="warn")

        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                discord_utils.save_template(
                    "warn",
                    title="Existing title",
                    body="Existing description",
                )
                with patch.object(bot, "OWNER_ROLE_IDS", {456}):
                    await bot.admin.edit_template.callback(interaction, choice)
                    modal = interaction.response.send_modal.await_args.args[0]
                    self.assertEqual(modal.fields["title"].default, "Existing title")
                    self.assertEqual(
                        modal.fields["body"].default,
                        "Existing description",
                    )

                    modal.fields["title"]._value = "Updated {user}"
                    modal.fields["body"]._value = "{guild}: {reason}"
                    await modal.on_submit(modal_interaction)

                saved = discord_utils.get_template("warn")
                self.assertEqual(saved["title"], "Updated {user}")
                self.assertEqual(saved["body"], "{guild}: {reason}")
                modal_interaction.response.send_message.assert_awaited_once_with(
                    "✅ Updated the Warning DM template (page 1).",
                    ephemeral=True,
                )

    async def test_whois_template_modal_edits_and_saves_callout(self):
        interaction = self.make_interaction([456])
        modal_interaction = self.make_interaction([456])
        choice = app_commands.Choice(
            name="/whois Command: School Bus Graveyard",
            value="whois_cmd_sbg",
        )

        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                with patch.object(bot, "OWNER_ROLE_IDS", {456}):
                    await bot.admin.edit_template.callback(interaction, choice)
                    modal = interaction.response.send_modal.await_args.args[0]

                    expected_default = (
                        "Want to follow the lore trail? The archive in "
                        "<#1586006202926760140> has more SBG details, "
                        "Red's Q&As, and fun facts."
                    )
                    self.assertEqual(modal.fields["callout"].default, expected_default)
                    self.assertEqual(modal.title, "Edit /whois SBG")
                    self.assertLessEqual(len(modal.title), 45)
                    self.assertEqual(len(modal.children), 3)

                    modal.fields["callout"]._value = (
                        "Read more lore in <#987654>!"
                    )
                    await modal.on_submit(modal_interaction)

                saved = discord_utils.get_template("whois_cmd_sbg")
                self.assertEqual(
                    saved["callout"],
                    "Read more lore in <#987654>!",
                )
                modal_interaction.response.send_message.assert_awaited_once_with(
                    "✅ Updated the /whois Command: School Bus Graveyard "
                    "template (page 1).",
                    ephemeral=True,
                )

    async def test_whois_panel_template_edit_refreshes_live_panel(self):
        interaction = self.make_interaction([456])
        cog = bot.AdminCog(bot.client)
        cog.update_whois_panel = AsyncMock(return_value=False)

        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                modal = bot.TemplateEditModal(
                    cog,
                    "whois_panel",
                    1,
                    discord_utils.get_template("whois_panel"),
                )
                modal.fields["title"]._value = "Updated archive"
                modal.fields["description"]._value = "Updated intro"
                with patch.object(bot, "OWNER_ROLE_IDS", {456}):
                    await modal.on_submit(interaction)

                self.assertEqual(
                    discord_utils.get_template("whois_panel")["title"],
                    "Updated archive",
                )
                cog.update_whois_panel.assert_awaited_once_with()
                self.assertIn(
                    "WHOIS_CHANNEL_ID",
                    interaction.response.send_message.await_args.args[0],
                )

    async def test_context_menu_is_registered_and_checks_owner_roles(self):
        context_menu = bot.tree.get_command(
            "Edit Bot Message",
            type=bot.discord.AppCommandType.message,
        )
        self.assertIsNotNone(context_menu)
        self.assertTrue(bot.intents.message_content)

        interaction = self.make_interaction([123])
        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            await context_menu.callback(interaction, SimpleNamespace())

        interaction.response.send_message.assert_awaited_once_with(
            "❌ Only bot owners can edit bot messages.",
            ephemeral=True,
        )

    async def test_owner_context_menu_opens_prefilled_message_modal(self):
        context_menu = bot.tree.get_command(
            "Edit Bot Message",
            type=bot.discord.AppCommandType.message,
        )
        interaction = self.make_interaction([456])
        message = SimpleNamespace(
            author=SimpleNamespace(id=789),
            flags=SimpleNamespace(value=0),
            embeds=[],
            content="Current bot text",
        )

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            with patch.object(
                bot.discord.Client,
                "user",
                new_callable=PropertyMock,
                return_value=SimpleNamespace(id=789),
            ):
                await context_menu.callback(interaction, message)

        modal = interaction.response.send_modal.await_args.args[0]
        self.assertEqual(modal.new_text.default, "Current bot text")


class RunCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self, role_ids):
        interaction = Mock()
        interaction.user.roles = [
            SimpleNamespace(id=role_id) for role_id in role_ids
        ]
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        return interaction

    def setUp(self):
        bot.ACTIVE_SCRIPT_RUNS.clear()

    def tearDown(self):
        bot.ACTIVE_SCRIPT_RUNS.clear()

    async def test_run_is_admin_hidden_and_has_the_safe_choices(self):
        self.assertEqual(bot.admin.run.default_permissions.value, 8)
        mode_parameter = next(
            parameter for parameter in bot.admin.run.parameters
            if parameter.name == "mode"
        )
        self.assertEqual(
            [(choice.name, choice.value) for choice in mode_parameter.choices],
            [
                ("WEBTOON — Latest Episode (Test)", "webtoon_latest"),
                ("WEBTOON — Sync New Episodes", "webtoon_sync"),
                ("Instagram — Latest Post (Test)", "instagram_latest"),
                ("Instagram — Sync New Posts", "instagram_sync"),
            ],
        )
        self.assertIn(
            "start_from",
            [parameter.name for parameter in bot.admin.run.parameters],
        )

    async def test_rejects_users_without_an_owner_role(self):
        interaction = self.make_interaction([123])

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            with patch.object(
                bot.asyncio,
                "create_subprocess_exec",
                new_callable=AsyncMock,
            ) as create_process:
                await bot.admin.run.callback(
                    interaction,
                    app_commands.Choice(
                        name="WEBTOON — Sync New Episodes",
                        value="webtoon_sync",
                    ),
                )

        interaction.response.send_message.assert_awaited_once_with(
            "❌ *Sniff sniff...* Only owner roles can run scripts!",
            ephemeral=True,
        )
        interaction.response.defer.assert_not_awaited()
        create_process.assert_not_awaited()

    async def test_rejects_start_from_for_instagram_modes(self):
        interaction = self.make_interaction([456])

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            await bot.admin.run.callback(
                interaction,
                app_commands.Choice(
                    name="Instagram — Sync New Posts",
                    value="instagram_sync",
                ),
                76,
            )

        interaction.response.send_message.assert_awaited_once()
        self.assertIn(
            "only available for WEBTOON",
            interaction.response.send_message.await_args.args[0],
        )

    async def test_runs_webtoon_sync_with_start_from_and_reports_output_tail(
        self,
    ):
        interaction = self.make_interaction([456])
        process = SimpleNamespace(
            returncode=7,
            communicate=AsyncMock(
                return_value=(
                    "\n".join(f"line {index}" for index in range(20)).encode(),
                    b"stderr one\nstderr two",
                )
            ),
        )

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            with patch.object(
                bot.asyncio,
                "create_subprocess_exec",
                new_callable=AsyncMock,
                return_value=process,
            ) as create_process:
                await bot.admin.run.callback(
                    interaction,
                    app_commands.Choice(
                        name="WEBTOON — Sync New Episodes",
                        value="webtoon_sync",
                    ),
                    76,
                )

        create_process.assert_awaited_once_with(
            bot.sys.executable,
            "scripts/arsip_webtoon.py",
            "--start-from",
            "76",
            stdout=bot.asyncio.subprocess.PIPE,
            stderr=bot.asyncio.subprocess.PIPE,
            cwd=bot.PROJECT_ROOT,
        )
        interaction.response.defer.assert_awaited_once_with(ephemeral=True)
        content = interaction.edit_original_response.await_args.kwargs["content"]
        self.assertIn("arsip_webtoon.py", content)
        self.assertIn("exit code 7", content)
        self.assertIn("line 7", content)
        self.assertNotIn("line 6", content)
        self.assertIn("stderr two", content)

    async def test_latest_modes_execute_the_matching_archive_with_latest_flag(
        self,
    ):
        modes = [
            (
                "WEBTOON — Latest Episode (Test)",
                "webtoon_latest",
                "scripts/arsip_webtoon.py",
            ),
            (
                "Instagram — Latest Post (Test)",
                "instagram_latest",
                "scripts/arsip_ig.py",
            ),
        ]

        for name, value, filename in modes:
            interaction = self.make_interaction([456])
            process = SimpleNamespace(
                returncode=0,
                communicate=AsyncMock(return_value=(b"done", b"")),
            )
            with patch.object(bot, "OWNER_ROLE_IDS", {456}), patch.object(
                bot.asyncio,
                "create_subprocess_exec",
                new_callable=AsyncMock,
                return_value=process,
            ) as create_process:
                await bot.admin.run.callback(
                    interaction,
                    app_commands.Choice(name=name, value=value),
                )

            self.assertEqual(
                create_process.await_args.args[:3],
                (bot.sys.executable, filename, "--latest"),
            )

    async def test_prevents_duplicate_script_runs(self):
        interaction = self.make_interaction([456])
        bot.ACTIVE_SCRIPT_RUNS.add("arsip_webtoon")

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            with patch.object(
                bot.asyncio,
                "create_subprocess_exec",
                new_callable=AsyncMock,
            ) as create_process:
                await bot.admin.run.callback(
                    interaction,
                    app_commands.Choice(
                        name="WEBTOON — Sync New Episodes",
                        value="webtoon_sync",
                    ),
                )

        interaction.followup.send.assert_awaited_once_with(
            "⚠️ *Sniff sniff...* That script is already running!",
            ephemeral=True,
        )
        create_process.assert_not_awaited()


class RemoteMaintenanceCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self, role_ids=()):
        interaction = Mock()
        interaction.user.roles = [
            SimpleNamespace(id=role_id) for role_id in role_ids
        ]
        interaction.user.guild_permissions = SimpleNamespace(
            administrator=False
        )
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        return interaction

    async def test_ping_reports_gateway_and_api_latency_ephemerally(self):
        interaction = self.make_interaction()
        fake_bot = SimpleNamespace(
            latency=0.042,
            http=SimpleNamespace(request=AsyncMock(return_value={})),
            user=SimpleNamespace(
                display_avatar=SimpleNamespace(
                    url="https://example.com/bot-avatar.png"
                )
            ),
        )

        with patch.object(bot._compatibility_admin_cog, "bot", fake_bot):
            await bot.ping.callback(interaction)

        fake_bot.http.request.assert_awaited_once()
        route = fake_bot.http.request.await_args.args[0]
        self.assertEqual(route.method, "GET")
        self.assertEqual(route.path, "/gateway")
        interaction.response.send_message.assert_awaited_once()
        response = interaction.response.send_message.await_args.kwargs
        self.assertTrue(response["ephemeral"])
        container = response["view"].to_components()[0]
        self.assertEqual(container["type"], 17)
        self.assertEqual(container["accent_color"], 0xD92B2B)
        components = container["components"]
        section = components[0]
        self.assertEqual(section["type"], 9)
        self.assertEqual(
            section["components"][0]["content"],
            "### 👃 SBG Sniffer Ping",
        )
        self.assertEqual(len(section["components"]), 2)
        self.assertEqual(
            section["accessory"]["media"]["url"],
            "https://example.com/bot-avatar.png",
        )
        columns = section["components"][1]["content"]
        self.assertIn("Gateway", columns)
        self.assertIn("Discord API", columns)
        self.assertIn("42 ms", columns)
        self.assertEqual(
            components[-1]["content"],
            "👃 Wide awake on the midnight Phantom Realm shift "
            "and sniffing for fresh drops.",
        )

    async def test_admin_status_reports_runtime_health_and_tracking_state(self):
        interaction = self.make_interaction([456])
        voice_client = Mock()
        voice_client.is_connected.return_value = True
        voice_client.channel = SimpleNamespace(id=789)
        fake_bot = SimpleNamespace(
            latency=0.025,
            voice_clients=[voice_client],
        )

        with patch.object(bot, "OWNER_ROLE_IDS", {456}), patch.object(
            bot._compatibility_admin_cog,
            "bot",
            fake_bot,
        ), patch.object(
            bot,
            "target_voice_channel_id",
            789,
        ), patch.object(
            bot,
            "load_state",
            return_value={
                "last_webtoon_id": "96",
                "last_ig_shortcode": "latest-post",
            },
        ), patch(
            "cogs.admin_cog._get_process_memory_mb",
            return_value=123.4,
        ), patch.object(
            bot,
            "BOT_STARTED_AT",
            time.monotonic() - 65,
        ), patch.dict(
            os.environ,
            {"IG_SESSIONID": "configured-cookie"},
        ):
            await bot.admin.status.callback(interaction)

        response = interaction.response.send_message.await_args.kwargs
        self.assertTrue(response["ephemeral"])
        embed = response["embed"]
        fields = {field.name: field.value for field in embed.fields}
        self.assertEqual(fields["Process memory"], "123.4 MB")
        self.assertEqual(fields["Gateway latency"], "25 ms")
        self.assertIn("Match", fields["Voice"])
        self.assertEqual(fields["Last WEBTOON episode"], "96")
        self.assertEqual(fields["Last Instagram shortcode"], "latest-post")
        self.assertEqual(fields["Instagram session"], "Configured")
        self.assertIn("1m", fields["Uptime"])

    async def test_set_ig_session_updates_env_without_echoing_cookie(self):
        interaction = self.make_interaction([456])
        encoded_session = "new%3Asession%3Avalue"
        decoded_session = "new:session:value"

        with tempfile.TemporaryDirectory() as directory:
            env_path = Path(directory) / ".env"
            env_path.write_text(
                "DISCORD_BOT_TOKEN=keep-this\n"
                "IG_SESSIONID=old-session\n"
                "CHANNEL_IG_ID=123\n",
                encoding="utf-8",
            )
            with patch.object(bot, "OWNER_ROLE_IDS", {456}), patch.object(
                bot,
                "PROJECT_ROOT",
                Path(directory),
            ), patch.dict(os.environ, {"IG_SESSIONID": "old-session"}):
                await bot.admin.set_ig_session.callback(
                    interaction,
                    encoded_session,
                )
                self.assertEqual(os.environ["IG_SESSIONID"], decoded_session)

            contents = env_path.read_text(encoding="utf-8")

        self.assertIn("DISCORD_BOT_TOKEN=keep-this", contents)
        self.assertIn("IG_SESSIONID=new:session:value", contents)
        self.assertIn("CHANNEL_IG_ID=123", contents)
        self.assertEqual(contents.count("IG_SESSIONID="), 1)
        response = interaction.response.send_message.await_args.args[0]
        self.assertNotIn(encoded_session, response)
        self.assertNotIn(decoded_session, response)
        self.assertTrue(
            interaction.response.send_message.await_args.kwargs["ephemeral"]
        )

    async def test_pull_update_restarts_only_after_new_commit_is_pulled(self):
        interaction = self.make_interaction([456])
        processes = []
        for return_code, stdout in (
            (0, b"old-revision\n"),
            (0, b"Updating old..new\nFast-forward\n"),
            (0, b"new-revision\n"),
        ):
            process = SimpleNamespace(
                returncode=return_code,
                communicate=AsyncMock(return_value=(stdout, b"")),
            )
            processes.append(process)

        with patch.object(bot, "OWNER_ROLE_IDS", {456}), patch.object(
            bot.asyncio,
            "create_subprocess_exec",
            new_callable=AsyncMock,
            side_effect=processes,
        ) as create_process, patch.object(
            bot.admin._cog,
            "_restart_process",
            new_callable=AsyncMock,
        ) as restart:
            await bot.admin.pull_update.callback(interaction)

        self.assertEqual(create_process.await_count, 3)
        self.assertEqual(
            create_process.await_args_list[1].args,
            ("git", "pull", "--ff-only", "origin", "main"),
        )
        interaction.response.defer.assert_awaited_once_with(ephemeral=True)
        response = interaction.edit_original_response.await_args.kwargs[
            "content"
        ]
        self.assertIn("Updates pulled", response)
        self.assertIn("Fast-forward", response)
        restart.assert_awaited_once_with(interaction)

    async def test_pull_update_does_not_restart_when_already_up_to_date(self):
        interaction = self.make_interaction([456])
        processes = []
        for stdout in (
            b"same-revision\n",
            b"Already up to date.\n",
            b"same-revision\n",
        ):
            process = SimpleNamespace(
                returncode=0,
                communicate=AsyncMock(return_value=(stdout, b"")),
            )
            processes.append(process)

        with patch.object(bot, "OWNER_ROLE_IDS", {456}), patch.object(
            bot.asyncio,
            "create_subprocess_exec",
            new_callable=AsyncMock,
            side_effect=processes,
        ), patch.object(
            bot.admin._cog,
            "_restart_process",
            new_callable=AsyncMock,
        ) as restart:
            await bot.admin.pull_update.callback(interaction)

        response = interaction.edit_original_response.await_args.kwargs[
            "content"
        ]
        self.assertIn("Already up to date", response)
        restart.assert_not_awaited()


class RemoteConfigurationCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self):
        interaction = Mock()
        interaction.user.roles = [SimpleNamespace(id=456)]
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        return interaction

    async def test_set_channel_updates_env_and_runtime_for_all_targets(self):
        targets = (
            ("webtoon", "CHANNEL_WEBTOON_ID"),
            ("instagram", "CHANNEL_IG_ID"),
            ("welcome", "WELCOME_CHANNEL_ID"),
            ("lore", "WHOIS_CHANNEL_ID"),
        )
        with tempfile.TemporaryDirectory() as directory:
            project_root = Path(directory)
            env_path = project_root / ".env"
            env_path.write_text("KEEP_ME=unchanged\n", encoding="utf-8")

            with patch.object(bot, "OWNER_ROLE_IDS", {456}), patch.object(
                bot,
                "PROJECT_ROOT",
                project_root,
            ), patch.object(
                bot,
                "WELCOME_CHANNEL_ID",
                "",
            ), patch.dict(
                os.environ,
                {},
                clear=True,
            ), patch.object(
                bot.admin._cog,
                "update_whois_panel",
                new_callable=AsyncMock,
                return_value=True,
            ) as update_panel:
                for index, (target, env_key) in enumerate(targets, start=1):
                    interaction = self.make_interaction()
                    channel = SimpleNamespace(
                        id=1000 + index,
                        mention=f"<#{1000 + index}>",
                    )
                    await bot.admin.set_channel.callback(
                        interaction,
                        app_commands.Choice(name=target, value=target),
                        channel,
                    )
                    self.assertEqual(
                        os.environ[env_key],
                        str(channel.id),
                    )
                    interaction.followup.send.assert_awaited_once()
                    self.assertTrue(
                        interaction.followup.send.await_args.kwargs["ephemeral"]
                    )

                self.assertEqual(bot.WELCOME_CHANNEL_ID, "1003")
                update_panel.assert_awaited_once_with()

            contents = env_path.read_text(encoding="utf-8")
            self.assertIn("KEEP_ME=unchanged", contents)
            for index, (_, env_key) in enumerate(targets, start=1):
                self.assertIn(f"{env_key}={1000 + index}", contents)

    async def test_set_ping_role_updates_and_clears_both_role_settings(self):
        interaction = self.make_interaction()
        role = SimpleNamespace(id=98765, name="Update Crew")

        with tempfile.TemporaryDirectory() as directory:
            project_root = Path(directory)
            env_path = project_root / ".env"
            env_path.write_text(
                "KEEP_ME=unchanged\nROLE_WEBTOON_ID=old\nROLE_IG_ID=old\n",
                encoding="utf-8",
            )

            with patch.object(bot, "OWNER_ROLE_IDS", {456}), patch.object(
                bot,
                "PROJECT_ROOT",
                project_root,
            ), patch.dict(
                os.environ,
                {},
                clear=True,
            ):
                await bot.admin.set_ping_role.callback(
                    interaction,
                    app_commands.Choice(
                        name="WEBTOON Ping Role",
                        value="webtoon",
                    ),
                    role,
                )
                self.assertEqual(os.environ["ROLE_WEBTOON_ID"], "98765")
                webtoon_payload = components_v2.webtoon_payload(
                    "Episode 100",
                    "https://example.com/episode",
                    role_id=os.environ["ROLE_WEBTOON_ID"],
                )
                self.assertIn(
                    "<@&98765>",
                    webtoon_payload["components"][0]["components"][0][
                        "content"
                    ],
                )
                self.assertEqual(
                    webtoon_payload["allowed_mentions"]["roles"],
                    ["98765"],
                )

                await bot.admin.set_ping_role.callback(
                    interaction,
                    app_commands.Choice(
                        name="Instagram Ping Role",
                        value="instagram",
                    ),
                    role,
                )
                self.assertEqual(os.environ["ROLE_IG_ID"], "98765")
                instagram_payload = components_v2.instagram_payload(
                    "shortcode",
                    "caption",
                    [],
                    role_id=os.environ["ROLE_IG_ID"],
                )
                self.assertIn(
                    "<@&98765>",
                    instagram_payload["components"][0]["components"][0][
                        "content"
                    ],
                )

                await bot.admin.set_ping_role.callback(
                    interaction,
                    app_commands.Choice(
                        name="Instagram Ping Role",
                        value="instagram",
                    ),
                    None,
                )
                self.assertEqual(os.environ["ROLE_IG_ID"], "")
                cleared_payload = components_v2.instagram_payload(
                    "shortcode",
                    "caption",
                    [],
                    role_id=os.environ["ROLE_IG_ID"],
                )
                self.assertNotIn(
                    "<@&",
                    cleared_payload["components"][0]["components"][0][
                        "content"
                    ],
                )

            contents = env_path.read_text(encoding="utf-8")
        self.assertIn("KEEP_ME=unchanged", contents)
        self.assertIn("ROLE_WEBTOON_ID=98765", contents)
        self.assertIn("ROLE_IG_ID=", contents)
        self.assertEqual(contents.count("ROLE_IG_ID="), 1)
        self.assertEqual(interaction.followup.send.await_count, 3)


class AdminLogsCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_logs_returns_clamped_recent_lines_ephemerally(self):
        interaction = Mock()
        interaction.user.roles = [SimpleNamespace(id=456)]
        interaction.response.send_message = AsyncMock()

        with tempfile.TemporaryDirectory() as directory:
            log_path = Path(directory) / "bot.log"
            log_path.write_text(
                "".join(f"entry-{index:02d}\n" for index in range(60)),
                encoding="utf-8",
            )
            with patch.object(bot, "OWNER_ROLE_IDS", {456}), patch.object(
                bot,
                "DATA_DIR",
                Path(directory),
            ):
                await bot.admin.logs.callback(interaction, 2)

        interaction.response.send_message.assert_awaited_once()
        response, = interaction.response.send_message.await_args.args
        self.assertTrue(response.startswith("```text\n"))
        self.assertTrue(response.endswith("\n```"))
        self.assertIn("entry-50", response)
        self.assertIn("entry-59", response)
        self.assertNotIn("entry-49", response)
        self.assertTrue(
            interaction.response.send_message.await_args.kwargs["ephemeral"]
        )

    async def test_backup_sends_only_data_json_in_an_ephemeral_zip(self):
        interaction = Mock()
        interaction.user.roles = [SimpleNamespace(id=456)]
        interaction.response.send_message = AsyncMock()

        with tempfile.TemporaryDirectory() as directory:
            data_dir = Path(directory)
            (data_dir / "state.json").write_text(
                '{"last_webtoon_id":"96"}',
                encoding="utf-8",
            )
            (data_dir / "warnings.json").write_text(
                '{"123":[]}',
                encoding="utf-8",
            )
            (data_dir / "bot.log").write_text(
                "private diagnostic log",
                encoding="utf-8",
            )
            with patch.object(bot, "OWNER_ROLE_IDS", {456}), patch.object(
                bot,
                "DATA_DIR",
                data_dir,
            ):
                await bot.admin.backup.callback(interaction)

        response = interaction.response.send_message.await_args.kwargs
        self.assertTrue(response["ephemeral"])
        self.assertEqual(
            response["content"],
            "📦 Your private SBG Sniffer JSON data backup is ready.",
        )
        upload = response["file"]
        with zipfile.ZipFile(upload.fp) as archive:
            self.assertEqual(
                sorted(archive.namelist()),
                ["state.json", "warnings.json"],
            )
            self.assertEqual(
                archive.read("state.json"),
                b'{"last_webtoon_id":"96"}',
            )
        upload.close()


class ModerationCommandTests(unittest.IsolatedAsyncioTestCase):
    class Role:
        def __init__(self, position):
            self.position = position

        def __ge__(self, other):
            return self.position >= other.position

        def __lt__(self, other):
            return self.position < other.position

    def make_interaction(self, administrator=True):
        interaction = Mock()
        interaction.user.id = 10
        interaction.user.name = "Moderator"
        interaction.user.guild_permissions.administrator = administrator
        interaction.user.top_role = self.Role(10)
        interaction.guild = SimpleNamespace(
            id=100,
            name="Test Server",
            icon=SimpleNamespace(url="https://example.com/server.png"),
            me=SimpleNamespace(
                guild_permissions=SimpleNamespace(moderate_members=True),
                top_role=self.Role(20),
            ),
            unban=AsyncMock(),
        )
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        return interaction

    def make_member(self, user_id=20, top_role=1):
        return SimpleNamespace(
            id=user_id,
            mention=f"<@{user_id}>",
            top_role=self.Role(top_role),
            send=AsyncMock(),
            kick=AsyncMock(),
            timeout=AsyncMock(),
            ban=AsyncMock(),
        )

    async def test_all_moderation_commands_reject_non_administrators(self):
        member = self.make_member()
        invocations = (
            (bot.warn.callback, (member, "reason")),
            (bot.kick.callback, (member, "reason", "Until further notice")),
            (bot.timeout.callback, (member, 60, "reason")),
            (bot.ban.callback, (member, "reason", 0)),
            (bot.unban.callback, ("123456789", "reason")),
        )

        for callback, arguments in invocations:
            interaction = self.make_interaction(administrator=False)
            await callback(interaction, *arguments)
            interaction.response.send_message.assert_awaited_once_with(
                "❌ Only server administrators can use this command.",
                ephemeral=True,
            )

        member.send.assert_not_awaited()
        member.kick.assert_not_awaited()
        member.timeout.assert_not_awaited()
        member.ban.assert_not_awaited()

    async def test_commands_default_to_administrator_permissions(self):
        for command in (
            bot.warn,
            bot.kick,
            bot.timeout,
            bot.ban,
            bot.unban,
        ):
            self.assertEqual(command.default_permissions.value, 8)

        kick_duration = next(
            parameter for parameter in bot.kick.parameters
            if parameter.name == "duration"
        )
        self.assertEqual(kick_duration.default, "Until further notice")

        timeout_duration = next(
            parameter for parameter in bot.timeout.parameters
            if parameter.name == "duration_minutes"
        )
        self.assertEqual(timeout_duration.min_value, 1)
        self.assertEqual(timeout_duration.max_value, 40320)

        ban_parameters = {
            parameter.name: parameter for parameter in bot.ban.parameters
        }
        self.assertEqual(
            set(ban_parameters),
            {"user", "reason", "delete_message_days"},
        )
        self.assertEqual(ban_parameters["delete_message_days"].default, 0)
        self.assertEqual(ban_parameters["delete_message_days"].min_value, 0)
        self.assertEqual(ban_parameters["delete_message_days"].max_value, 7)
        self.assertEqual(
            {parameter.name for parameter in bot.unban.parameters},
            {"user", "reason"},
        )

    async def test_rejects_self_and_equal_or_higher_role_targets(self):
        targets = (
            self.make_member(user_id=10),
            self.make_member(user_id=99),
            self.make_member(user_id=30, top_role=10),
            self.make_member(user_id=31, top_role=11),
        )
        with patch.object(
            bot.discord.Client,
            "user",
            new_callable=PropertyMock,
        ) as client_user:
            client_user.return_value = SimpleNamespace(id=99)
            for target in targets:
                interaction = self.make_interaction()
                await bot.warn.callback(interaction, target, "reason")
                interaction.response.send_message.assert_awaited_once()
                self.assertIn(
                    "cannot moderate",
                    interaction.response.send_message.await_args.args[0],
                )
                target.send.assert_not_awaited()

    async def test_warn_persists_history_and_sends_styled_dm(self):
        interaction = self.make_interaction()
        second_interaction = self.make_interaction()
        member = self.make_member()
        with tempfile.TemporaryDirectory() as directory:
            warning_path = Path(directory) / "warnings.json"
            with patch.object(bot, "WARNINGS_PATH", warning_path):
                with patch.object(
                    bot.discord.Client,
                    "user",
                    new_callable=PropertyMock,
                ) as client_user:
                    client_user.return_value = SimpleNamespace(
                        id=99,
                        display_avatar=SimpleNamespace(
                            url="https://example.com/bot.png"
                        ),
                    )
                    await bot.warn.callback(interaction, member, "Be respectful")
                    await bot.warn.callback(
                        second_interaction,
                        member,
                        "Please follow the rules",
                    )

            warnings = json.loads(warning_path.read_text(encoding="utf-8"))

        self.assertEqual(len(warnings["20"]), 2)
        self.assertEqual(warnings["20"][0]["reason"], "Be respectful")
        self.assertEqual(warnings["20"][0]["moderator"]["id"], "10")
        self.assertTrue(warnings["20"][0]["timestamp"].endswith("+00:00"))
        embed = member.send.await_args_list[0].kwargs["embed"]
        self.assertEqual(embed.author.name, "Lunar Star • Warning Notice")
        self.assertEqual(embed.color.value, 0xD92B2B)
        self.assertIn("Be respectful", embed.description)
        self.assertIn("Total warnings:** 1", embed.description)
        second_embed = member.send.await_args_list[1].kwargs["embed"]
        self.assertIn("Total warnings:** 2", second_embed.description)
        self.assertEqual(
            embed.author.icon_url,
            "https://example.com/server.png",
        )
        interaction.followup.send.assert_awaited_once()
        second_interaction.followup.send.assert_awaited_once()

    async def test_timeout_sends_expiry_notice_then_applies_native_timeout(self):
        interaction = self.make_interaction()
        member = self.make_member()
        events = []
        member.send.side_effect = lambda **kwargs: events.append("dm")
        member.timeout.side_effect = lambda *args, **kwargs: events.append(
            "timeout"
        )
        now = datetime.datetime(
            2026,
            12,
            25,
            tzinfo=datetime.timezone.utc,
        )
        expected_expiry = int(
            (now + datetime.timedelta(minutes=90)).timestamp()
        )

        with patch(
            "bot.discord.utils.utcnow",
            return_value=now,
        ):
            with patch.object(
                bot.discord.Client,
                "user",
                new_callable=PropertyMock,
            ) as client_user:
                client_user.return_value = SimpleNamespace(
                    id=99,
                    display_avatar=SimpleNamespace(
                        url="https://example.com/bot.png"
                    ),
                )
                await bot.timeout.callback(
                    interaction,
                    member,
                    90,
                    "Repeated disruption",
                )

        self.assertEqual(events, ["timeout", "dm"])
        member.timeout.assert_awaited_once_with(
            datetime.timedelta(minutes=90),
            reason="Repeated disruption",
        )
        embed = member.send.await_args.kwargs["embed"]
        self.assertEqual(embed.author.name, "Lunar Star • Timeout Notice")
        self.assertEqual(embed.color.value, 0xD92B2B)
        self.assertIn("Repeated disruption", embed.description)
        self.assertIn("90 minutes", embed.description)
        self.assertIn(f"<t:{expected_expiry}:F>", embed.description)
        interaction.followup.send.assert_awaited_once()
        self.assertTrue(
            interaction.followup.send.await_args.args[0].startswith(
                "👃 *Sniff sniff...* Something smells sus here! "
            )
        )

    async def test_timeout_rejects_equal_or_higher_target_role(self):
        interaction = self.make_interaction()
        member = self.make_member(top_role=10)

        with patch.object(
            bot.discord.Client,
            "user",
            new_callable=PropertyMock,
        ) as client_user:
            client_user.return_value = SimpleNamespace(id=99)
            await bot.timeout.callback(
                interaction,
                member,
                60,
                "reason",
            )

        interaction.response.send_message.assert_awaited_once()
        member.timeout.assert_not_awaited()

    async def test_timeout_reports_missing_bot_permission(self):
        interaction = self.make_interaction()
        interaction.guild.me.guild_permissions.moderate_members = False
        member = self.make_member()

        await bot.timeout.callback(
            interaction,
            member,
            60,
            "reason",
        )

        interaction.response.send_message.assert_awaited_once_with(
            "❌ I need the Moderate Members permission to apply timeouts.",
            ephemeral=True,
        )
        member.timeout.assert_not_awaited()

    async def test_timeout_requires_bot_role_above_target(self):
        interaction = self.make_interaction()
        interaction.guild.me.top_role = self.Role(1)
        member = self.make_member(top_role=1)

        await bot.timeout.callback(
            interaction,
            member,
            60,
            "reason",
        )

        interaction.response.send_message.assert_awaited_once_with(
            "❌ My highest role must be above the target's highest role.",
            ephemeral=True,
        )
        member.timeout.assert_not_awaited()

    async def test_warn_confirms_when_member_dms_are_closed(self):
        interaction = self.make_interaction()
        member = self.make_member()
        member.send.side_effect = bot.discord.Forbidden(
            Mock(status=403, reason="Forbidden"),
            "forbidden",
        )

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(
                bot,
                "WARNINGS_PATH",
                Path(directory) / "warnings.json",
            ):
                with patch.object(
                    bot.discord.Client,
                    "user",
                    new_callable=PropertyMock,
                ) as client_user:
                    client_user.return_value = SimpleNamespace(
                        id=99,
                        display_avatar=SimpleNamespace(
                            url="https://example.com/bot.png"
                        ),
                    )
                    await bot.warn.callback(interaction, member, "Be respectful")

        response = interaction.followup.send.await_args.args[0]
        self.assertIn("DMs were closed", response)
        self.assertIn("warning was recorded", response)
        self.assertTrue(
            response.startswith(
                "👃 *Sniff sniff...* Something smells sus here! "
            )
        )

    async def test_kick_sends_duration_notice_before_kicking(self):
        events = []
        interaction = self.make_interaction()
        member = self.make_member()
        member.send.side_effect = lambda **kwargs: events.append("dm")
        member.kick.side_effect = lambda **kwargs: events.append("kick")

        with patch.object(
            bot.discord.Client,
            "user",
            new_callable=PropertyMock,
        ) as client_user:
            client_user.return_value = SimpleNamespace(
                id=99,
                display_avatar=SimpleNamespace(
                    url="https://example.com/bot.png"
                ),
            )
            await bot.kick.callback(
                interaction,
                member,
                "Temporary removal",
                "Seven days",
            )

        self.assertEqual(events, ["dm", "kick"])
        member.kick.assert_awaited_once_with(reason="Temporary removal")
        embed = member.send.await_args.kwargs["embed"]
        self.assertEqual(embed.author.name, "Lunar Star • Kick Notice")
        self.assertEqual(embed.color.value, 0xD92B2B)
        self.assertIn("Temporary removal", embed.description)
        self.assertIn("Seven days", embed.description)
        interaction.followup.send.assert_awaited_once()
        self.assertTrue(
            interaction.followup.send.await_args.args[0].startswith(
                "👃 *Sniff sniff...* Something smells sus here! "
            )
        )

    async def test_ban_sends_dm_before_banning_and_converts_days(self):
        events = []
        interaction = self.make_interaction()
        member = self.make_member()
        member.send.side_effect = lambda **kwargs: events.append("dm")
        member.ban.side_effect = lambda **kwargs: events.append("ban")

        with patch.object(
            bot.discord.Client,
            "user",
            new_callable=PropertyMock,
        ) as client_user:
            client_user.return_value = SimpleNamespace(
                id=99,
                display_avatar=SimpleNamespace(
                    url="https://example.com/bot.png"
                ),
            )
            await bot.ban.callback(interaction, member, "Severe violation", 2)

        self.assertEqual(events, ["dm", "ban"])
        member.ban.assert_awaited_once_with(
            reason="Severe violation",
            delete_message_seconds=172800,
        )
        self.assertEqual(
            member.send.await_args.kwargs["embed"].author.name,
            "Lunar Star • Ban Notice",
        )
        self.assertTrue(
            interaction.followup.send.await_args.args[0].startswith(
                "👃 *Sniff sniff...* Something smells sus here! "
            )
        )


class UnbanCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self, administrator=True):
        interaction = Mock()
        interaction.user.guild_permissions.administrator = administrator
        interaction.guild.unban = AsyncMock()
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        return interaction

    async def test_unbans_by_id_and_confirms_ephemerally(self):
        interaction = self.make_interaction()

        await bot.unban.callback(interaction, "123456789")

        banned_user = interaction.guild.unban.await_args.args[0]
        self.assertEqual(banned_user.id, 123456789)
        self.assertEqual(
            interaction.guild.unban.await_args.kwargs["reason"],
            "Unbanned by an administrator.",
        )
        interaction.followup.send.assert_awaited_once_with(
            "✅ Unbanned user ID `123456789`.",
            ephemeral=True,
        )

    async def test_rejects_non_admin_and_invalid_user_id(self):
        interaction = self.make_interaction(administrator=False)

        await bot.unban.callback(interaction, "123456789")

        interaction.response.send_message.assert_awaited_once_with(
            "❌ Only server administrators can use this command.",
            ephemeral=True,
        )
        interaction.guild.unban.assert_not_awaited()

        interaction = self.make_interaction()
        await bot.unban.callback(interaction, "not-an-id")
        interaction.response.send_message.assert_awaited_once_with(
            "❌ Enter a valid numeric Discord user ID.",
            ephemeral=True,
        )
        interaction.response.defer.assert_not_awaited()

    async def test_autocomplete_finds_banned_users_by_name_and_id(self):
        async def bans(limit):
            self.assertEqual(limit, 1000)
            for user in (
                SimpleNamespace(
                    id=123456789,
                    name="catooti",
                    global_name="Cat Ooti",
                ),
                SimpleNamespace(
                    id=987654321,
                    name="another-user",
                    global_name=None,
                ),
            ):
                yield SimpleNamespace(user=user)

        interaction = Mock()
        interaction.user.guild_permissions.administrator = True
        interaction.guild.bans = bans

        choices = await bot.unban_user_autocomplete(interaction, "cat")

        self.assertEqual(len(choices), 1)
        self.assertIn("Cat Ooti", choices[0].name)
        self.assertIn("catooti", choices[0].name)
        self.assertEqual(choices[0].value, "123456789")

    async def test_autocomplete_only_lists_bans_for_administrators(self):
        interaction = Mock()
        interaction.user.guild_permissions.administrator = False
        interaction.guild.bans = Mock(
            side_effect=AssertionError("ban list should not be requested")
        )

        choices = await bot.unban_user_autocomplete(interaction, "")

        self.assertEqual(choices, [])
        interaction.guild.bans.assert_not_called()

    async def test_autocomplete_caches_bans_for_fifteen_seconds(self):
        fetch_count = 0

        async def bans(limit):
            nonlocal fetch_count
            fetch_count += 1
            yield SimpleNamespace(
                user=SimpleNamespace(
                    id=123456789,
                    name="catooti",
                    global_name="Cat Ooti",
                )
            )

        guild = SimpleNamespace(id=100, bans=bans)
        interaction = Mock()
        interaction.user.guild_permissions.administrator = True
        interaction.guild = guild
        now = [100.0]

        with patch.dict(bot.unban_ban_cache, {}, clear=True):
            with patch("bot.time.monotonic", side_effect=lambda: now[0]):
                await bot.unban_user_autocomplete(interaction, "cat")
                now[0] = 114.0
                await bot.unban_user_autocomplete(interaction, "123")
                self.assertEqual(fetch_count, 1)

                now[0] = 116.0
                await bot.unban_user_autocomplete(interaction, "cat")
                self.assertEqual(fetch_count, 2)


class ActivityCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.update_loop_patches = ExitStack()
        for update_loop in (
            bot.check_webtoon_updates,
            bot.check_instagram_updates,
        ):
            self.update_loop_patches.enter_context(
                patch.object(
                    update_loop,
                    "is_running",
                    return_value=True,
                )
            )
        self.addCleanup(self.update_loop_patches.close)
        self.whois_channel_patch = patch.dict(
            os.environ,
            {
                "WHOIS_CHANNEL_ID": "",
                "BOT_ACTIVITY_IMAGE": "",
                "BOT_ACTIVITY_STREAM_URL": "",
            },
        )
        self.whois_channel_patch.start()
        self.addCleanup(self.whois_channel_patch.stop)
        previous_startup_state = bot.startup_was_instant_restart
        previous_voice_task = bot.voice_restore_task
        bot.startup_was_instant_restart = None
        bot.voice_restore_task = None
        self.addCleanup(
            setattr,
            bot,
            "startup_was_instant_restart",
            previous_startup_state,
        )
        self.addCleanup(
            setattr,
            bot,
            "voice_restore_task",
            previous_voice_task,
        )
        self.state = {}
        self.load_state_patcher = patch.object(
            bot,
            "load_state",
            return_value=self.state,
        )
        self.save_state_patcher = patch.object(bot, "save_state")
        self.load_state_patcher.start()
        self.save_state = self.save_state_patcher.start()
        self.addCleanup(self.load_state_patcher.stop)
        self.addCleanup(self.save_state_patcher.stop)

    def make_interaction(self, role_ids):
        interaction = Mock()
        interaction.user.roles = [
            SimpleNamespace(id=role_id) for role_id in role_ids
        ]
        interaction.response.send_message = AsyncMock()
        return interaction

    def assert_saved_activity(
        self,
        enabled,
        activity_type,
        text,
        image_asset=None,
        streaming_url=None,
    ):
        self.save_state.assert_called_once()
        saved_state = self.save_state.call_args.args[0]
        expected_config = {
            "enabled": enabled,
            "type": activity_type,
            "text": text,
        }
        if enabled and image_asset:
            expected_config["image_asset"] = image_asset
        if enabled and streaming_url:
            expected_config["streaming_url"] = streaming_url
        self.assertEqual(
            saved_state["activity_config"],
            expected_config,
        )
        if enabled:
            self.assertIsInstance(saved_state["activity_started_at"], int)
        else:
            self.assertNotIn("activity_started_at", saved_state)
        return saved_state

    async def test_ready_syncs_commands_without_setting_presence(self):
        previous_sync_state = bot.commands_synced
        previous_view_state = bot.whois_view_registered
        bot.commands_synced = False
        bot.whois_view_registered = False
        self.state["activity_config"] = {
            "enabled": False,
            "type": None,
            "text": None,
        }
        notify_path = Mock()
        notify_path.exists.return_value = False
        try:
            with patch.object(
                bot,
                "update_whois_panel",
                new_callable=AsyncMock,
            ) as update_panel:
                with patch.dict(os.environ, {"WHOIS_CHANNEL_ID": ""}):
                    with patch.object(bot, "RESTART_NOTIFY_PATH", notify_path):
                        with patch.object(
                            bot,
                            "get_welcome_background",
                            return_value=bot.Image.new("RGB", (900, 450)),
                        ):
                            with patch.object(
                                bot.check_updates,
                                "is_running",
                                return_value=True,
                            ):
                                with patch.object(
                                    bot.tree,
                                    "sync",
                                    new_callable=AsyncMock,
                                ) as sync:
                                    with patch.object(
                                        bot.client,
                                        "add_view",
                                    ) as add_view:
                                        with patch.object(
                                            bot.client,
                                            "change_presence",
                                            new_callable=AsyncMock,
                                        ) as change_presence:
                                            await bot.on_ready()

            update_panel.assert_awaited_once_with()
            sync.assert_awaited_once_with()
            add_view.assert_called_once()
            self.assertIsNone(add_view.call_args.args[0].timeout)
            change_presence.assert_not_awaited()
        finally:
            bot.commands_synced = previous_sync_state
            bot.whois_view_registered = previous_view_state

    async def test_ready_sends_and_consumes_restart_notification(self):
        previous_sync_state = bot.commands_synced
        bot.commands_synced = True
        self.state["activity_config"] = {
            "enabled": True,
            "type": "watching",
            "text": "Trapped In Phantom Realm",
        }
        self.state["activity_started_at"] = 1700000000123
        webhook = SimpleNamespace(edit_message=AsyncMock())
        with tempfile.TemporaryDirectory() as directory:
            notify_path = Path(directory) / ".restart_notify.json"
            notify_path.write_text(
                json.dumps(
                    {
                        "user_id": 789,
                        "application_id": 101,
                        "interaction_token": "interaction-token",
                    }
                ),
                encoding="utf-8",
            )
            try:
                with patch.object(bot, "RESTART_NOTIFY_PATH", notify_path):
                    with patch.object(
                        bot,
                        "get_welcome_background",
                        return_value=bot.Image.new("RGB", (900, 450)),
                    ):
                        with patch.object(
                            bot.check_updates,
                            "is_running",
                            return_value=True,
                        ):
                            with patch.object(
                                bot.discord.Webhook,
                                "partial",
                                return_value=webhook,
                            ) as make_webhook:
                                with patch.object(
                                    bot.client,
                                    "change_presence",
                                    new_callable=AsyncMock,
                                ) as change_presence:
                                    await bot.on_ready()
                                    await bot.on_ready()

                make_webhook.assert_called_once_with(
                    id=101,
                    token="interaction-token",
                    client=bot.client,
                )
                webhook.edit_message.assert_awaited_once_with(
                    "@original",
                    content=(
                        "👃 *Sniff sniff...* <@789>, I'm back on the trail! "
                        "Made it through the midnight Phantom Realm shift; "
                        "the nose is calibrated and sniffing fresh drops "
                        "again. 🚌🟢"
                    ),
                )
                self.assertFalse(notify_path.exists())
                change_presence.assert_awaited_once()
                restored = change_presence.await_args.kwargs["activity"]
                self.assertEqual(
                    restored.type,
                    bot.discord.ActivityType.watching,
                )
                self.assertEqual(restored.name, "Trapped In Phantom Realm")
                self.assertEqual(
                    restored.timestamps,
                    {"start": 1700000000123},
                )
            finally:
                bot.commands_synced = previous_sync_state

    async def test_ready_restores_saved_voice_connection(self):
        previous_sync_state = bot.commands_synced
        previous_target = bot.target_voice_channel_id
        previous_watchdog_task = bot.voice_watchdog_task
        bot.commands_synced = True
        bot.voice_watchdog_task = None
        guild = SimpleNamespace(voice_client=None)
        voice_connect_started = asyncio.Event()
        release_voice_connect = asyncio.Event()

        connected_voice_client = SimpleNamespace(
            is_connected=Mock(return_value=False),
            send_audio_packet=Mock(),
        )

        async def wait_to_connect(self_deaf, reconnect):
            voice_connect_started.set()
            await release_voice_connect.wait()
            return connected_voice_client

        channel = SimpleNamespace(
            id=456,
            guild=guild,
            connect=AsyncMock(side_effect=wait_to_connect),
        )
        notify_path = Mock()
        notify_path.exists.return_value = False
        try:
            with patch.object(bot, "target_voice_channel_id", None):
                with patch.object(bot, "RESTART_NOTIFY_PATH", notify_path):
                    with patch.object(
                        bot,
                        "load_state",
                        return_value={
                            "target_voice_channel_id": "456",
                            "activity_config": {
                                "enabled": False,
                                "type": None,
                                "text": None,
                            },
                        },
                    ):
                        with patch.object(
                            bot,
                            "get_welcome_background",
                            return_value=bot.Image.new("RGB", (900, 450)),
                        ):
                            with patch.object(
                                bot.check_updates,
                                "is_running",
                                return_value=True,
                            ):
                                with patch.object(
                                    bot.client,
                                    "get_channel",
                                    return_value=channel,
                                ) as get_channel:
                                    with patch.object(
                                        bot.client,
                                        "change_presence",
                                        new_callable=AsyncMock,
                                    ) as change_presence:
                                        await bot.on_ready()
                                        await asyncio.wait_for(
                                            voice_connect_started.wait(),
                                            timeout=1,
                                        )
                                        voice_task = bot.voice_restore_task
                                        watchdog_task = bot.voice_watchdog_task
                                        voice_task_was_backgrounded = (
                                            voice_task is not None
                                            and not voice_task.done()
                                        )
                                        watchdog_task_was_started = (
                                            watchdog_task is not None
                                            and not watchdog_task.done()
                                        )
                                        release_voice_connect.set()
                                        if voice_task is not None:
                                            await voice_task

                self.assertTrue(voice_task_was_backgrounded)
                self.assertTrue(watchdog_task_was_started)
                get_channel.assert_called_once_with(456)
                channel.connect.assert_awaited_once_with(
                    self_deaf=True,
                    reconnect=False,
                )
                change_presence.assert_not_awaited()
                self.assertEqual(bot.target_voice_channel_id, 456)
        finally:
            watchdog_task = bot.voice_watchdog_task
            if watchdog_task is not None and not watchdog_task.done():
                watchdog_task.cancel()
                await asyncio.gather(
                    watchdog_task,
                    return_exceptions=True,
                )
            bot.voice_watchdog_task = previous_watchdog_task
            bot.commands_synced = previous_sync_state
            bot.target_voice_channel_id = previous_target

    async def test_cold_start_restores_saved_activity_once(self):
        previous_sync_state = bot.commands_synced
        previous_view_state = bot.whois_view_registered
        bot.commands_synced = True
        bot.whois_view_registered = True
        self.state["activity_config"] = {
            "enabled": True,
            "type": "watching",
            "text": "Trapped In Phantom Realm",
        }
        self.state["activity_started_at"] = 1700000000123
        notify_path = Mock()
        notify_path.exists.return_value = False
        try:
            with patch.object(bot, "RESTART_NOTIFY_PATH", notify_path):
                with patch.object(
                    bot,
                    "get_welcome_background",
                    return_value=bot.Image.new("RGB", (900, 450)),
                ):
                    with patch.object(
                        bot.check_updates,
                        "is_running",
                        return_value=True,
                    ):
                        with patch.object(
                            bot,
                            "update_whois_panel",
                            new_callable=AsyncMock,
                        ):
                            with patch.object(
                                bot.client,
                                "change_presence",
                                new_callable=AsyncMock,
                            ) as change_presence:
                                await bot.on_ready()
                                await bot.on_ready()

            change_presence.assert_awaited_once()
            restored = change_presence.await_args.kwargs["activity"]
            self.assertEqual(restored.type, bot.discord.ActivityType.watching)
            self.assertEqual(restored.name, "Trapped In Phantom Realm")
            self.assertEqual(
                restored.timestamps,
                {"start": 1700000000123},
            )
        finally:
            bot.commands_synced = previous_sync_state
            bot.whois_view_registered = previous_view_state

    async def test_hard_restart_restores_activity_saved_by_admin_command(self):
        previous_sync_state = bot.commands_synced
        previous_view_state = bot.whois_view_registered
        bot.commands_synced = True
        bot.whois_view_registered = True
        interaction = self.make_interaction([123])
        mode = app_commands.Choice(name="Default", value="default")
        activity_type = app_commands.Choice(
            name="Streaming",
            value="streaming",
        )
        saved_text = "Live from the Phantom Realm"
        image_asset = "phantom-realm"
        streaming_url = "https://example.com/live"
        webhook = SimpleNamespace(edit_message=AsyncMock())

        try:
            with patch.dict(
                os.environ,
                {
                    "ALLOWED_ROLE_IDS": "123",
                    "BOT_ACTIVITY_TYPE": "watching",
                    "BOT_ACTIVITY_TEXT": "Fallback activity",
                },
            ):
                with patch.object(
                    bot,
                    "ALLOWED_ROLE_IDS",
                    {123},
                ):
                    with patch.object(
                        bot.client,
                        "change_presence",
                        new_callable=AsyncMock,
                    ) as change_presence:
                        await bot.admin.activity.callback(
                            interaction,
                            mode,
                            saved_text,
                            activity_type,
                            image_asset,
                            streaming_url,
                        )
                        saved_start = self.state["activity_started_at"]
                        change_presence.reset_mock()

                        with tempfile.TemporaryDirectory() as directory:
                            notify_path = Path(directory) / ".restart_notify.json"
                            notify_path.write_text(
                                json.dumps(
                                    {
                                        "user_id": 123,
                                        "application_id": 456,
                                        "interaction_token": "restart-token",
                                    }
                                ),
                                encoding="utf-8",
                            )
                            with patch.object(
                                bot,
                                "RESTART_NOTIFY_PATH",
                                notify_path,
                            ):
                                with patch.object(
                                    bot,
                                    "get_welcome_background",
                                    return_value=bot.Image.new(
                                        "RGB",
                                        (900, 450),
                                    ),
                                ):
                                    with patch.object(
                                        bot,
                                        "update_whois_panel",
                                        new_callable=AsyncMock,
                                    ):
                                        with patch.object(
                                            bot.discord.Webhook,
                                            "partial",
                                            return_value=webhook,
                                        ):
                                            await bot.on_ready()

                        if bot.voice_restore_task is not None:
                            await bot.voice_restore_task

            change_presence.assert_awaited_once()
            restored = change_presence.await_args.kwargs["activity"]
            self.assertEqual(
                restored.type,
                bot.discord.ActivityType.streaming,
            )
            self.assertEqual(restored.name, saved_text)
            self.assertEqual(restored.url, streaming_url)
            self.assertEqual(
                restored.assets,
                {"large_image": image_asset},
            )
            self.assertEqual(restored.timestamps, {"start": saved_start})
        finally:
            bot.commands_synced = previous_sync_state
            bot.whois_view_registered = previous_view_state

    async def test_cold_start_uses_environment_without_saved_activity(self):
        previous_sync_state = bot.commands_synced
        previous_view_state = bot.whois_view_registered
        bot.commands_synced = True
        bot.whois_view_registered = True
        notify_path = Mock()
        notify_path.exists.return_value = False
        try:
            with patch.dict(
                os.environ,
                {
                    "BOT_ACTIVITY_TYPE": "listening",
                    "BOT_ACTIVITY_TEXT": "Following SBG",
                },
            ):
                with patch.object(bot, "RESTART_NOTIFY_PATH", notify_path):
                    with patch.object(
                        bot,
                        "get_welcome_background",
                        return_value=bot.Image.new("RGB", (900, 450)),
                    ):
                        with patch.object(
                            bot.check_updates,
                            "is_running",
                            return_value=True,
                        ):
                            with patch.object(
                                bot,
                                "update_whois_panel",
                                new_callable=AsyncMock,
                            ):
                                with patch.object(
                                    bot.client,
                                    "change_presence",
                                    new_callable=AsyncMock,
                                ) as change_presence:
                                    await bot.on_ready()

            change_presence.assert_awaited_once()
            restored = change_presence.await_args.kwargs["activity"]
            self.assertEqual(restored.type, bot.discord.ActivityType.listening)
            self.assertEqual(restored.name, "Following SBG")
            self.assertIsInstance(restored.timestamps["start"], int)
        finally:
            bot.commands_synced = previous_sync_state
            bot.whois_view_registered = previous_view_state

    async def test_cold_start_falls_back_for_invalid_saved_activity(self):
        self.state["activity_config"] = {
            "enabled": True,
            "type": "unsupported",
            "text": "Invalid Status",
        }

        with patch.object(
            bot.client,
            "change_presence",
            new_callable=AsyncMock,
        ) as change_presence:
            with self.assertLogs(level="WARNING"):
                await bot.restore_saved_activity()

        activity = change_presence.await_args.kwargs["activity"]
        self.assertEqual(activity.type, bot.discord.ActivityType.watching)
        self.assertEqual(activity.name, "Trapped in the Phantom Realm")
        self.assertIsInstance(activity.timestamps["start"], int)

    async def test_restores_legacy_saved_activity_config(self):
        self.state.update(
            {
                "last_webtoon_id": "96",
                "bot_activity": {
                    "type": "playing",
                    "text": "Legacy Status",
                },
            }
        )

        with patch.object(
            bot.client,
            "change_presence",
            new_callable=AsyncMock,
        ) as change_presence:
            await bot.restore_saved_activity()

        self.assertEqual(
            self.state["activity_config"],
            {
                "enabled": True,
                "type": "playing",
                "text": "Legacy Status",
            },
        )
        self.assertNotIn("bot_activity", self.state)
        saved_state = self.save_state.call_args.args[0]
        self.assertEqual(saved_state["last_webtoon_id"], "96")
        self.assertEqual(
            saved_state["activity_config"],
            {
                "enabled": True,
                "type": "playing",
                "text": "Legacy Status",
            },
        )
        self.assertIsInstance(saved_state["activity_started_at"], int)
        self.assertEqual(
            change_presence.await_args.kwargs["activity"].name,
            "Legacy Status",
        )

    async def test_ready_uses_private_dm_for_legacy_restart_context(self):
        previous_sync_state = bot.commands_synced
        bot.commands_synced = True
        user = SimpleNamespace(send=AsyncMock())
        with tempfile.TemporaryDirectory() as directory:
            notify_path = Path(directory) / ".restart_notify.json"
            notify_path.write_text(
                json.dumps({"user_id": 789}),
                encoding="utf-8",
            )
            try:
                with patch.object(bot, "RESTART_NOTIFY_PATH", notify_path):
                    with patch.object(
                        bot,
                        "get_welcome_background",
                        return_value=bot.Image.new("RGB", (900, 450)),
                    ):
                        with patch.object(
                            bot.check_updates,
                            "is_running",
                            return_value=True,
                        ):
                            with patch.object(
                                bot.client,
                                "get_user",
                                return_value=user,
                            ) as get_user:
                                with patch.object(
                                    bot.client,
                                    "change_presence",
                                    new_callable=AsyncMock,
                                ) as change_presence:
                                    with self.assertLogs(
                                        level="WARNING"
                                    ) as log:
                                        await bot.on_ready()

                get_user.assert_called_once_with(789)
                user.send.assert_awaited_once_with(
                    "👃 *Sniff sniff...* <@789>, I'm back on the trail! "
                    "Made it through the midnight Phantom Realm shift; "
                    "the nose is calibrated and sniffing fresh drops "
                    "again. 🚌🟢"
                )
                self.assertIn("private DM", log.output[0])
                self.assertFalse(notify_path.exists())
            finally:
                bot.commands_synced = previous_sync_state

    async def test_requires_configured_role(self):
        interaction = self.make_interaction([321])
        mode = app_commands.Choice(name="Default", value="default")

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(
                bot.client, "change_presence", new_callable=AsyncMock
            ) as change_presence:
                await bot.admin.activity.callback(interaction, mode, None)

        interaction.response.send_message.assert_awaited_once_with(
            "❌ You don't have permission to use this command.",
            ephemeral=True,
        )
        change_presence.assert_not_awaited()

    async def test_turns_activity_off_ephemerally(self):
        interaction = self.make_interaction([123])
        mode = app_commands.Choice(name="Off", value="off")
        self.state.update(
            {
                "bot_activity": {"type": "playing", "text": "Old status"},
                "target_voice_channel_id": 456,
                "activity_started_at": 1700000000000,
            }
        )

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(
                bot.client, "change_presence", new_callable=AsyncMock
            ) as change_presence:
                await bot.admin.activity.callback(interaction, mode, None)

        change_presence.assert_awaited_once_with(activity=None)
        saved_state = self.assert_saved_activity(False, None, None)
        self.assertEqual(saved_state["target_voice_channel_id"], 456)
        self.assertNotIn("bot_activity", saved_state)
        interaction.response.send_message.assert_awaited_once_with(
            "👃 *Sniffing new vibes...* Activity updated!",
            ephemeral=True,
        )

    async def test_default_activity_uses_school_bus_graveyard(self):
        interaction = self.make_interaction([123])
        mode = app_commands.Choice(name="Default", value="default")

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(
                bot.client, "change_presence", new_callable=AsyncMock
            ) as change_presence:
                await bot.admin.activity.callback(interaction, mode, None)

        activity = change_presence.await_args.kwargs["activity"]
        self.assertEqual(activity.name, "School Bus Graveyard")
        self.assertEqual(activity.type, bot.discord.ActivityType.playing)
        self.assertIsInstance(activity.timestamps["start"], int)
        saved_state = self.assert_saved_activity(
            True,
            "playing",
            "School Bus Graveyard",
        )
        self.assertEqual(
            saved_state["activity_started_at"],
            activity.timestamps["start"],
        )

    async def test_activity_sets_image_asset_and_streaming_url(self):
        interaction = self.make_interaction([123])
        mode = app_commands.Choice(name="Default", value="default")
        streaming_type = app_commands.Choice(
            name="Streaming",
            value="streaming",
        )
        image_asset = "twitch:channel-logo"
        streaming_url = "https://twitch.tv/example"

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(
                bot.client,
                "change_presence",
                new_callable=AsyncMock,
            ) as change_presence:
                await bot.admin.activity.callback(
                    interaction,
                    mode,
                    "Live now",
                    streaming_type,
                    image_asset,
                    streaming_url,
                )

        activity = change_presence.await_args.kwargs["activity"]
        self.assertEqual(activity.type, bot.discord.ActivityType.streaming)
        self.assertEqual(activity.url, streaming_url)
        self.assertEqual(activity.assets, {"large_image": image_asset})
        self.assertIsInstance(activity.timestamps["start"], int)
        self.assert_saved_activity(
            True,
            "streaming",
            "Live now",
            image_asset=image_asset,
            streaming_url=streaming_url,
        )

    async def test_startup_activity_uses_environment_image_asset(self):
        with patch.dict(os.environ, {"BOT_ACTIVITY_IMAGE": "twitch:logo"}):
            with patch.object(
                bot.client,
                "change_presence",
                new_callable=AsyncMock,
            ) as change_presence:
                await bot.restore_saved_activity()

        activity = change_presence.await_args.kwargs["activity"]
        self.assertEqual(
            activity.assets,
            {"large_image": "twitch:logo"},
        )
        self.assertEqual(
            self.state["activity_config"]["image_asset"],
            "twitch:logo",
        )

    async def test_streaming_activity_requires_a_valid_url(self):
        interaction = self.make_interaction([123])
        mode = app_commands.Choice(name="Default", value="default")
        streaming_type = app_commands.Choice(
            name="Streaming",
            value="streaming",
        )

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(
                bot.client,
                "change_presence",
                new_callable=AsyncMock,
            ) as change_presence:
                await bot.admin.activity.callback(
                    interaction,
                    mode,
                    "Live now",
                    streaming_type,
                )

        change_presence.assert_not_awaited()
        self.save_state.assert_not_called()
        interaction.response.send_message.assert_awaited_once_with(
            "❌ Streaming activity requires a valid HTTP or HTTPS URL.",
            ephemeral=True,
        )

    async def test_activity_asset_autocomplete_fetches_caches_and_falls_back(self):
        asset_names = ["knife", "redfavorite"] + [
            f"asset-{index}" for index in range(30)
        ]
        response = Mock()
        response.raise_for_status = Mock()
        response.json = AsyncMock(
            return_value=[{"name": name} for name in asset_names]
        )

        class ResponseContext:
            async def __aenter__(self):
                return response

            async def __aexit__(self, exc_type, exc, traceback):
                return False

        session = SimpleNamespace(
            get=Mock(return_value=ResponseContext()),
        )
        http = SimpleNamespace(
            token="test-token",
            _HTTPClient__session=session,
        )
        cog = bot.AdminCog(
            SimpleNamespace(application_id=12345, http=http)
        )
        interaction = self.make_interaction([123])
        autocomplete = bot.admin.activity._command._params["image_asset"].autocomplete

        choices = await autocomplete(cog, interaction, "RED")

        self.assertEqual(
            [(choice.name, choice.value) for choice in choices],
            [("redfavorite", "redfavorite")],
        )
        session.get.assert_called_once_with(
            "https://discord.com/api/v10/oauth2/applications/12345/assets",
            headers={"Authorization": "Bot test-token"},
        )
        all_choices = await autocomplete(cog, interaction, "")
        self.assertEqual(len(all_choices), 25)
        session.get.assert_called_once()

        cog._application_assets_cache_at -= 301
        session.get.side_effect = asyncio.TimeoutError
        with self.assertLogs(level="WARNING"):
            failed_choices = await autocomplete(cog, interaction, "knife")
        self.assertEqual(failed_choices, [])

    async def test_customizes_activity_ephemerally(self):
        interaction = self.make_interaction([123])
        mode = app_commands.Choice(name="Default", value="default")

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(
                bot.client, "change_presence", new_callable=AsyncMock
            ) as change_presence:
                await bot.admin.activity.callback(
                    interaction,
                    mode,
                    "Drawing",
                )

        activity = change_presence.await_args.kwargs["activity"]
        self.assertEqual(activity.name, "Drawing")
        self.assertIsInstance(activity.timestamps["start"], int)
        saved_state = self.assert_saved_activity(True, "playing", "Drawing")
        self.assertEqual(
            saved_state["activity_started_at"],
            activity.timestamps["start"],
        )
        interaction.response.send_message.assert_awaited_once_with(
            "👃 *Sniffing new vibes...* Activity updated!",
            ephemeral=True,
        )

    async def test_activity_parameters_exclude_fake_hours(self):
        self.assertEqual(
            {parameter.name for parameter in bot.admin.activity.parameters},
            {
                "mode",
                "custom_text",
                "activity_type",
                "image_asset",
                "streaming_url",
            },
        )

    async def test_activity_type_choices_include_custom_and_standard_types(self):
        activity_type_parameter = next(
            parameter for parameter in bot.admin.activity.parameters
            if parameter.name == "activity_type"
        )
        self.assertEqual(
            [(choice.name, choice.value) for choice in activity_type_parameter.choices],
            [
                ("Custom (No Prefix)", "custom"),
                ("Playing", "playing"),
                ("Watching", "watching"),
                ("Listening", "listening"),
                ("Streaming", "streaming"),
            ],
        )
        self.assertFalse(activity_type_parameter.required)

    async def test_custom_activity_has_no_prefix(self):
        interaction = self.make_interaction([123])
        mode = app_commands.Choice(name="Default", value="default")
        custom_type = app_commands.Choice(
            name="Custom (No Prefix)",
            value="custom",
        )

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(
                bot.client,
                "change_presence",
                new_callable=AsyncMock,
            ) as change_presence:
                await bot.admin.activity.callback(
                    interaction,
                    mode,
                    "📍 Located at: Phantom Realm",
                    custom_type,
                )

        activity = change_presence.await_args.kwargs["activity"]
        self.assertIsInstance(activity, bot.discord.CustomActivity)
        self.assertEqual(activity.name, "📍 Located at: Phantom Realm")
        self.assertEqual(activity.type, bot.discord.ActivityType.custom)
        saved_state = self.assert_saved_activity(
            True,
            "custom",
            "📍 Located at: Phantom Realm",
        )

    async def test_watching_activity_uses_selected_type(self):
        interaction = self.make_interaction([123])
        mode = app_commands.Choice(name="Default", value="default")
        watching_type = app_commands.Choice(name="Watching", value="watching")

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(
                bot.client,
                "change_presence",
                new_callable=AsyncMock,
            ) as change_presence:
                await bot.admin.activity.callback(
                    interaction,
                    mode,
                    "School Bus Graveyard",
                    watching_type,
                )

        activity = change_presence.await_args.kwargs["activity"]
        self.assertEqual(activity.type, bot.discord.ActivityType.watching)
        self.assertIsInstance(activity.timestamps["start"], int)
        saved_state = self.assert_saved_activity(
            True,
            "watching",
            "School Bus Graveyard",
        )
        self.assertEqual(
            saved_state["activity_started_at"],
            activity.timestamps["start"],
        )

    async def test_accepts_any_role_from_configured_set(self):
        interaction = self.make_interaction([456])
        mode = app_commands.Choice(name="Default", value="default")

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123, 456}):
            with patch.object(
                bot.client, "change_presence", new_callable=AsyncMock
            ):
                await bot.admin.activity.callback(interaction, mode, None)

        interaction.response.send_message.assert_awaited_once()
        self.assertNotEqual(
            interaction.response.send_message.await_args.args[0],
            "❌ You don't have permission to use this command.",
        )

    async def test_parses_multiple_numeric_role_ids(self):
        environment = {
            "DISCORD_BOT_TOKEN": "test-token",
            "CHANNEL_WEBTOON_ID": "111",
            "CHANNEL_IG_ID": "222",
            "WELCOME_CHANNEL_ID": "333",
            "WELCOME_BANNER_PATH": "assets/welcome_banner.jpg",
            "ADMIN_ROLE_IDS": "123, 456, invalid,",
            "OWNER_ROLE_ID": "1581197485555195916,946124465337696256",
        }
        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(
                discord_utils,
                "TEMPLATES_PATH",
                template_path,
            ):
                with patch.dict(os.environ, environment, clear=True):
                    with patch("bot.load_dotenv") as load_dotenv:
                        with patch.object(bot.client, "run") as run:
                            bot.main()

        self.assertEqual(bot.ALLOWED_ROLE_IDS, {123, 456})
        self.assertEqual(
            bot.OWNER_ROLE_IDS,
            {
                1581197485555195916,
                946124465337696256,
            },
        )
        self.assertEqual(bot.WELCOME_CHANNEL_ID, "333")
        self.assertEqual(
            bot.WELCOME_BANNER_PATH,
            "assets/welcome_banner.jpg",
        )
        load_dotenv.assert_called_once_with(override=True)
        run.assert_called_once_with("test-token")

    async def test_main_allows_missing_welcome_configuration(self):
        environment = {
            "DISCORD_BOT_TOKEN": "test-token",
            "CHANNEL_WEBTOON_ID": "111",
            "CHANNEL_IG_ID": "222",
            "ADMIN_ROLE_ID": "123",
            "OWNER_ROLE_ID": "",
        }
        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(
                discord_utils,
                "TEMPLATES_PATH",
                template_path,
            ):
                with patch.dict(os.environ, environment, clear=True):
                    with patch("bot.load_dotenv"):
                        with patch.object(bot.client, "run"):
                            bot.main()

        self.assertEqual(bot.WELCOME_CHANNEL_ID, "")
        self.assertEqual(bot.WELCOME_BANNER_PATH, "")
        self.assertEqual(bot.ALLOWED_ROLE_IDS, {123})
        self.assertEqual(bot.OWNER_ROLE_IDS, set())


class WelcomeEventTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.auto_role_patch = patch.dict(
            os.environ,
            {"AUTO_ROLE_ID": ""},
        )
        self.auto_role_patch.start()
        self.addCleanup(self.auto_role_patch.stop)

    def make_member(self, is_bot=False):
        avatar_image = bot.Image.new("RGB", (256, 256), (180, 30, 30))
        avatar_data = io.BytesIO()
        avatar_image.save(avatar_data, format="PNG")
        avatar_data.seek(0)

        class Avatar:
            def with_size(self, size):
                if size != 256:
                    raise AssertionError("Expected a 256px avatar request.")
                return self

            async def read(self):
                avatar_data.seek(0)
                return avatar_data.read()

        guild = SimpleNamespace(
            id=100,
            name="Test Server",
            member_count=42,
        )
        return SimpleNamespace(
            id=123,
            bot=is_bot,
            display_name="Sample Member",
            mention="<@123>",
            guild=guild,
            display_avatar=Avatar(),
        )

    def make_banner_interaction(self):
        interaction = Mock()
        interaction.user.roles = [SimpleNamespace(id=456)]
        interaction.response.defer = AsyncMock()
        interaction.response.send_message = AsyncMock()
        interaction.followup.send = AsyncMock()
        return interaction

    def make_banner_image(self, size, color=(50, 80, 120)):
        image_data = io.BytesIO()
        bot.Image.new("RGB", size, color).save(image_data, format="PNG")
        return image_data.getvalue()

    def make_banner_attachment(
        self,
        filename,
        image_data,
        width,
        height,
        reported_size=None,
    ):
        return SimpleNamespace(
            filename=filename,
            size=len(image_data) if reported_size is None else reported_size,
            width=width,
            height=height,
            read=AsyncMock(return_value=image_data),
        )

    async def test_set_banner_is_restricted_to_owner_roles(self):
        interaction = self.make_banner_interaction()
        interaction.user.roles = [SimpleNamespace(id=123)]

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            await bot.admin.set_banner.callback(interaction, reset=True)

        interaction.response.send_message.assert_awaited_once_with(
            "❌ Only bot owners can change the welcome banner.",
            ephemeral=True,
        )
        interaction.response.defer.assert_not_awaited()

    async def test_join_assigns_configured_role_and_sends_welcome(self):
        member = self.make_member()
        role = SimpleNamespace(id=654, name="New Members")
        member.guild.get_role = Mock(return_value=role)
        member.add_roles = AsyncMock()

        class FakeTextChannel:
            def __init__(self):
                self.id = 456
                self.guild = member.guild
                self.send = AsyncMock()

        channel = FakeTextChannel()
        with patch.dict(os.environ, {"AUTO_ROLE_ID": "654"}):
            with patch.object(bot.discord, "TextChannel", FakeTextChannel):
                with patch.object(bot, "WELCOME_CHANNEL_ID", "456"):
                    with patch.object(
                        bot.client,
                        "get_channel",
                        return_value=channel,
                    ):
                        with patch.object(
                            bot.client,
                            "get_emoji",
                            return_value=None,
                        ):
                            with patch.object(
                                bot,
                                "generate_member_card",
                                new_callable=AsyncMock,
                                return_value=io.BytesIO(),
                            ):
                                await bot.on_member_join(member)

        member.guild.get_role.assert_called_once_with(654)
        member.add_roles.assert_awaited_once_with(
            role,
            reason="Auto-role on join",
        )
        channel.send.assert_awaited_once()

    async def test_role_assignment_forbidden_does_not_block_welcome(self):
        member = self.make_member()
        role = SimpleNamespace(id=654, name="Staff")
        member.guild.get_role = Mock(return_value=role)
        member.add_roles = AsyncMock(
            side_effect=bot.discord.Forbidden(
                Mock(status=403, reason="Forbidden"),
                "Role hierarchy",
            )
        )

        class FakeTextChannel:
            def __init__(self):
                self.id = 456
                self.guild = member.guild
                self.send = AsyncMock()

        channel = FakeTextChannel()
        with patch.dict(os.environ, {"AUTO_ROLE_ID": "654"}):
            with patch.object(bot.discord, "TextChannel", FakeTextChannel):
                with patch.object(bot, "WELCOME_CHANNEL_ID", "456"):
                    with patch.object(
                        bot.client,
                        "get_channel",
                        return_value=channel,
                    ):
                        with patch.object(
                            bot.client,
                            "get_emoji",
                            return_value=None,
                        ):
                            with patch.object(
                                bot,
                                "generate_member_card",
                                new_callable=AsyncMock,
                                return_value=io.BytesIO(),
                            ):
                                with self.assertLogs(level="WARNING") as log:
                                    await bot.on_member_join(member)

        member.add_roles.assert_awaited_once()
        channel.send.assert_awaited_once()
        self.assertIn("role hierarchy", log.output[0].lower())

    async def test_background_url_uses_browser_user_agent(self):
        background_data = io.BytesIO()
        bot.Image.new("RGB", (20, 10), (20, 40, 60)).save(
            background_data,
            format="PNG",
        )
        response = Mock(content=background_data.getvalue())

        with patch.object(bot, "WELCOME_BACKGROUND", None):
            with patch.object(
                bot,
                "WELCOME_BANNER_PATH",
                "https://example.com/banner.png",
            ):
                with patch.dict(
                    os.environ,
                    {"WELCOME_BANNER_PATH": "https://example.com/banner.png"},
                ):
                    with patch(
                        "bot.requests.get",
                        return_value=response,
                    ) as request:
                        background = bot.get_welcome_background()

        request.assert_called_once_with(
            "https://example.com/banner.png",
            headers={"User-Agent": bot.WEBTOON_HEADERS["User-Agent"]},
            timeout=bot.REQUEST_TIMEOUT,
        )
        self.assertEqual(background.size, (20, 10))

    async def test_background_loads_local_file_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            banner_path = Path(directory) / "banner.png"
            bot.Image.new("RGB", (24, 12), (12, 24, 36)).save(banner_path)
            with patch.object(bot, "WELCOME_BACKGROUND", None):
                with patch.object(
                    bot,
                    "WELCOME_BANNER_PATH",
                    str(banner_path),
                ):
                    with patch.dict(
                        os.environ,
                        {"WELCOME_BANNER_PATH": str(banner_path)},
                    ):
                        with patch("bot.requests.get") as request:
                            background = bot.get_welcome_background()

        request.assert_not_called()
        self.assertEqual(background.size, (24, 12))
        self.assertEqual(background.getpixel((0, 0)), (12, 24, 36))

    async def test_set_banner_saves_upload_and_reset_clears_persisted_path(self):
        image_data = self.make_banner_image((800, 300))
        attachment = self.make_banner_attachment(
            "banner.png",
            image_data,
            800,
            300,
        )
        interaction = self.make_banner_interaction()
        reset_interaction = self.make_banner_interaction()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            template_path = root / "data" / "templates.json"
            asset_path = root / "assets" / "custom_welcome_banner.png"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                with patch.object(bot, "PROJECT_ROOT", root):
                    with patch.dict(
                        os.environ,
                        {"WELCOME_BANNER_PATH": ""},
                    ):
                        with patch.object(bot, "WELCOME_BANNER_PATH", ""):
                            with patch.object(
                                bot,
                                "WELCOME_BACKGROUND",
                                None,
                            ):
                                with patch.object(
                                    bot,
                                    "WELCOME_BANNER_DATA",
                                    None,
                                ):
                                    with patch.object(
                                        bot,
                                        "OWNER_ROLE_IDS",
                                        {456},
                                    ):
                                        await bot.admin.set_banner.callback(
                                            interaction,
                                            image=attachment,
                                        )

                                        self.assertTrue(asset_path.is_file())
                                        self.assertEqual(
                                            asset_path.read_bytes(),
                                            image_data,
                                        )
                                        self.assertEqual(
                                            discord_utils.get_welcome_banner_path(),
                                            "assets/custom_welcome_banner.png",
                                        )
                                        self.assertEqual(
                                            bot.WELCOME_BANNER_PATH,
                                            "assets/custom_welcome_banner.png",
                                        )
                                        interaction.followup.send.assert_awaited_once()
                                        self.assertIn(
                                            "800×300 px",
                                            interaction.followup.send.await_args.args[0],
                                        )
                                        self.assertNotIn(
                                            "⚠️",
                                            interaction.followup.send.await_args.args[0],
                                        )

                                        await bot.admin.set_banner.callback(
                                            reset_interaction,
                                            reset=True,
                                        )

                                        self.assertIsNone(
                                            discord_utils.get_welcome_banner_path()
                                        )
                                        self.assertEqual(
                                            bot.WELCOME_BANNER_PATH,
                                            "",
                                        )
                                        reset_interaction.followup.send.assert_awaited_once()

    async def test_set_banner_updates_live_sniffer_welcome_card(self):
        member = self.make_member()
        image_data = self.make_banner_image((800, 300), (20, 200, 40))
        attachment = self.make_banner_attachment(
            "banner.png",
            image_data,
            800,
            300,
        )
        interaction = self.make_banner_interaction()
        sniffer_cog = bot.SnifferCog(bot.client)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(
                discord_utils,
                "TEMPLATES_PATH",
                root / "data" / "templates.json",
            ):
                with patch.object(bot, "PROJECT_ROOT", root):
                    with patch.object(bot, "OWNER_ROLE_IDS", {456}):
                        with patch.object(bot, "WELCOME_BANNER_PATH", ""):
                            with patch.object(
                                bot,
                                "WELCOME_BACKGROUND",
                                None,
                            ):
                                with patch.object(
                                    bot,
                                    "WELCOME_BANNER_DATA",
                                    None,
                                ):
                                    with patch.object(
                                        bot.client,
                                        "get_cog",
                                        return_value=sniffer_cog,
                                    ):
                                        with patch.dict(
                                            os.environ,
                                            {"WELCOME_BANNER_PATH": ""},
                                        ):
                                            await bot.admin.set_banner.callback(
                                                interaction,
                                                image=attachment,
                                            )
                                            self.assertEqual(
                                                sniffer_cog.welcome_banner_path,
                                                "assets/custom_welcome_banner.png",
                                            )

                                            card = await bot.generate_member_card(
                                                member,
                                                is_welcome=True,
                                            )

        with bot.Image.open(card) as welcome_card:
            self.assertEqual(welcome_card.format, "PNG")
            self.assertGreater(
                welcome_card.convert("RGB").getpixel((10, 10))[1],
                welcome_card.convert("RGB").getpixel((10, 10))[0] * 3,
            )

    async def test_set_banner_rejects_file_over_eight_megabytes(self):
        image_data = self.make_banner_image((800, 300))
        attachment = self.make_banner_attachment(
            "banner.png",
            image_data,
            800,
            300,
            reported_size=bot.MAX_WELCOME_BANNER_BYTES + 1,
        )
        interaction = self.make_banner_interaction()

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            await bot.admin.set_banner.callback(interaction, image=attachment)

        attachment.read.assert_not_awaited()
        rejection = interaction.followup.send.await_args.args[0]
        self.assertIn("8 MB file-size limit", rejection)
        self.assertIn("8,388,609 bytes", rejection)
        self.assertIn("800×300 px", rejection)
        self.assertIn("1080×576 px", rejection)

    async def test_set_banner_rejects_actual_resolution_over_maximum(self):
        image_data = self.make_banner_image((1081, 576))
        attachment = self.make_banner_attachment(
            "banner.png",
            image_data,
            800,
            300,
        )
        interaction = self.make_banner_interaction()

        with patch.object(bot, "OWNER_ROLE_IDS", {456}):
            await bot.admin.set_banner.callback(interaction, image=attachment)

        rejection = interaction.followup.send.await_args.args[0]
        self.assertIn("1081×576 px", rejection)
        self.assertIn("1080×576 px", rejection)
        attachment.read.assert_awaited_once()

    async def test_set_banner_accepts_low_resolution_with_recommendation(self):
        image_data = self.make_banner_image((500, 200))
        attachment = self.make_banner_attachment(
            "banner.png",
            image_data,
            500,
            200,
        )
        interaction = self.make_banner_interaction()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(
                discord_utils,
                "TEMPLATES_PATH",
                root / "data" / "templates.json",
            ):
                with patch.object(bot, "PROJECT_ROOT", root):
                    with patch.object(bot, "OWNER_ROLE_IDS", {456}):
                        await bot.admin.set_banner.callback(
                            interaction,
                            image=attachment,
                        )

        confirmation = interaction.followup.send.await_args.args[0]
        self.assertIn("Welcome banner updated", confirmation)
        self.assertIn("⚠️", confirmation)
        self.assertIn("800×300–960×360 px (8:3)", confirmation)

    async def test_gif_banner_generates_animated_welcome_card(self):
        member = self.make_member()
        durations = [120, 240, 360]
        with tempfile.TemporaryDirectory() as directory:
            banner_path = Path(directory) / "welcome_banner.GIF"
            frames = [
                bot.Image.new("RGB", (90, 45), color)
                for color in (
                    (180, 20, 20),
                    (20, 180, 20),
                    (20, 20, 180),
                )
            ]
            frames[0].save(
                banner_path,
                format="GIF",
                save_all=True,
                append_images=frames[1:],
                duration=durations,
                loop=2,
            )

            with patch.object(bot, "WELCOME_BACKGROUND", None):
                with patch.object(bot, "WELCOME_BANNER_DATA", None):
                    with patch.object(
                        bot,
                        "WELCOME_BANNER_PATH",
                        str(banner_path),
                    ):
                        with patch.dict(
                            os.environ,
                            {"WELCOME_BANNER_PATH": str(banner_path)},
                        ):
                            card = await bot.generate_member_card(
                                member,
                                is_welcome=True,
                            )

        self.assertEqual(
            bot.get_member_card_filename(card, is_welcome=True),
            "welcome.gif",
        )
        with bot.Image.open(card) as animated_card:
            self.assertEqual(animated_card.format, "GIF")
            self.assertEqual(animated_card.n_frames, 3)
            self.assertEqual(animated_card.info.get("loop"), 0)
            output_durations = []
            avatar_center_pixels = []
            background_pixels = []
            for frame_index in range(animated_card.n_frames):
                animated_card.seek(frame_index)
                output_durations.append(
                    animated_card.info.get("duration")
                )
                avatar_center_pixels.append(
                    animated_card.convert("RGB").getpixel((450, 130))
                )
                background_pixels.append(
                    animated_card.convert("RGB").getpixel((50, 50))
                )
        self.assertEqual(output_durations, durations)
        self.assertEqual(len(set(avatar_center_pixels)), 1)
        self.assertEqual(len(set(background_pixels)), 3)

    async def test_missing_or_empty_background_uses_crimson_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            missing_path = str(Path(directory) / "missing.jpg")
            for banner_path in ("", missing_path):
                with self.subTest(banner_path=banner_path):
                    with patch.object(bot, "WELCOME_BACKGROUND", None):
                        with patch.object(
                            bot,
                            "WELCOME_BANNER_PATH",
                            banner_path,
                        ):
                            with patch.dict(
                                os.environ,
                                {"WELCOME_BANNER_PATH": banner_path},
                            ):
                                with patch("bot.logging.warning") as warning:
                                    background = bot.get_welcome_background()

                    warning.assert_called_once()
                    self.assertEqual(background.size, (900, 450))
                    self.assertEqual(
                        background.getpixel((0, 0)),
                        (43, 9, 9),
                    )

    async def test_card_generator_returns_900_by_450_png(self):
        member = self.make_member()
        background = bot.Image.new("RGB", (640, 360), (20, 40, 60))

        with patch.object(
            bot,
            "get_welcome_background",
            return_value=background,
        ):
            card = await bot.generate_member_card(member, is_welcome=True)

        card.seek(0)
        with bot.Image.open(card) as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (900, 450))

    async def test_member_events_send_join_and_leave_cards(self):
        member = self.make_member()

        class FakeTextChannel:
            def __init__(self):
                self.id = 456
                self.guild = member.guild
                self.send = AsyncMock()

        channel = FakeTextChannel()
        with patch.object(bot.discord, "TextChannel", FakeTextChannel):
            with patch.object(bot, "WELCOME_CHANNEL_ID", "456"):
                with patch.object(
                    bot.client,
                    "get_channel",
                    return_value=channel,
                ):
                    with patch.object(
                        bot.client,
                        "get_emoji",
                        return_value=None,
                    ):
                        with patch.object(
                            bot,
                            "generate_member_card",
                            new_callable=AsyncMock,
                            side_effect=[io.BytesIO(), io.BytesIO()],
                        ) as generate_card:
                            await bot.on_member_join(member)
                            await bot.on_member_remove(member)

        self.assertEqual(channel.send.await_count, 2)
        join_call, leave_call = channel.send.await_args_list
        self.assertEqual(
            join_call.kwargs["content"],
            (
                "👃 New friend on the trail: welcome <@123> to "
                "**Test Server**!\n"
                + " ".join(
                    f"<:e:{emoji_id}>" for emoji_id in bot.EMOJI_IDS
                )
                + "\nCome on in, find your people, and make yourself at home."
            ),
        )
        self.assertEqual(
            leave_call.kwargs["content"],
            (
                "**Sample Member** has headed off from **Test Server**...\n"
                + " ".join(
                    f"<:e:{emoji_id}>" for emoji_id in bot.EMOJI_IDS[:3]
                )
                + "\nWe'll keep a spot open on the trail."
            ),
        )
        self.assertEqual(
            join_call.kwargs["file"].filename,
            "welcome_card.png",
        )
        self.assertEqual(
            leave_call.kwargs["file"].filename,
            "goodbye_card.png",
        )
        generate_card.assert_has_awaits(
            [
                call(member, is_welcome=True),
                call(member, is_welcome=False),
            ]
        )

    async def test_join_event_uses_saved_welcome_message(self):
        member = self.make_member()

        class FakeTextChannel:
            def __init__(self):
                self.id = 456
                self.guild = member.guild
                self.send = AsyncMock()

        channel = FakeTextChannel()
        with tempfile.TemporaryDirectory() as directory:
            template_path = Path(directory) / "templates.json"
            with patch.object(discord_utils, "TEMPLATES_PATH", template_path):
                discord_utils.save_template(
                    "welcome",
                    message="Welcome {user} to {guild}!",
                )
                with patch.object(
                    bot.discord,
                    "TextChannel",
                    FakeTextChannel,
                ):
                    with patch.object(bot, "WELCOME_CHANNEL_ID", "456"):
                        with patch.object(
                            bot.client,
                            "get_channel",
                            return_value=channel,
                        ):
                            with patch.object(
                                bot.client,
                                "get_emoji",
                                return_value=None,
                            ):
                                with patch.object(
                                    bot,
                                    "generate_member_card",
                                    new_callable=AsyncMock,
                                    return_value=io.BytesIO(),
                                ):
                                    await bot.on_member_join(member)

        channel.send.assert_awaited_once()
        self.assertEqual(
            channel.send.await_args.kwargs["content"],
            "Welcome Sample Member to Test Server!",
        )

    async def test_member_events_ignore_bots(self):
        member = self.make_member(is_bot=True)

        with patch.object(bot.client, "get_channel") as get_channel:
            with patch.object(
                bot,
                "generate_member_card",
                new_callable=AsyncMock,
            ) as generate_card:
                await bot.on_member_join(member)
                await bot.on_member_remove(member)

        get_channel.assert_not_called()
        generate_card.assert_not_awaited()
        self.assertTrue(bot.client.intents.members)

    async def test_join_sends_text_when_card_generation_fails(self):
        member = self.make_member()

        class FakeTextChannel:
            def __init__(self):
                self.guild = member.guild
                self.send = AsyncMock()

        channel = FakeTextChannel()
        with patch.object(bot.discord, "TextChannel", FakeTextChannel):
            with patch.object(bot, "WELCOME_CHANNEL_ID", "456"):
                with patch.object(
                    bot.client,
                    "get_channel",
                    return_value=channel,
                ):
                    with patch.object(
                        bot.client,
                        "get_emoji",
                        return_value=None,
                    ):
                        with patch.object(
                            bot,
                            "generate_member_card",
                            new_callable=AsyncMock,
                            side_effect=OSError("banner unavailable"),
                        ):
                            with patch("bot.logging.exception") as log_exception:
                                await bot.on_member_join(member)

        channel.send.assert_awaited_once()
        self.assertNotIn("file", channel.send.await_args.kwargs)
        self.assertIn(
            "👃 New friend on the trail: welcome <@123>",
            channel.send.await_args.kwargs["content"],
        )
        log_exception.assert_called_once()

    async def test_member_events_skip_when_channel_id_is_empty(self):
        member = self.make_member()

        with patch.object(bot, "WELCOME_CHANNEL_ID", ""):
            with patch.object(bot.client, "get_channel") as get_channel:
                with patch.object(
                    bot,
                    "generate_member_card",
                    new_callable=AsyncMock,
                ) as generate_card:
                    await bot.on_member_join(member)
                    await bot.on_member_remove(member)

        get_channel.assert_not_called()
        generate_card.assert_not_awaited()

class VoiceCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_interaction(self, role_ids, channel=None, voice_client=None):
        interaction = Mock()
        interaction.user.roles = [
            SimpleNamespace(id=role_id) for role_id in role_ids
        ]
        interaction.user.voice = (
            SimpleNamespace(channel=channel) if channel else None
        )
        if channel is not None and not hasattr(channel, "mention"):
            channel.mention = f"<#{channel.id}>"
        interaction.guild = SimpleNamespace(
            voice_client=voice_client,
            me=SimpleNamespace(edit=AsyncMock()),
        )
        interaction.response.send_message = AsyncMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        return interaction

    async def test_join_connects_without_changing_voice_mute_state(self):
        connected_voice_client = SimpleNamespace(
            is_connected=Mock(return_value=False),
            send_audio_packet=Mock(),
        )
        channel = SimpleNamespace(
            id=456,
            name="Lounge",
            connect=AsyncMock(return_value=connected_voice_client),
        )
        interaction = self.make_interaction([123], channel=channel)
        saved_state = {
            "last_webtoon_id": "96",
            "last_ig_shortcode": "shortcode",
        }

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(bot, "target_voice_channel_id", None):
                with patch.object(
                    bot,
                    "load_state",
                    return_value=saved_state,
                ), patch.object(bot, "save_state") as save:
                    with patch(
                        "bot.asyncio.sleep",
                        new_callable=AsyncMock,
                    ) as sleep:
                        await bot.admin.join.callback(interaction)
                self.assertEqual(bot.target_voice_channel_id, 456)

        save.assert_called_once_with(
            {
                "last_webtoon_id": "96",
                "last_ig_shortcode": "shortcode",
                "target_voice_channel_id": 456,
            }
        )
        channel.connect.assert_awaited_once_with(
            self_deaf=True,
            reconnect=False,
        )
        interaction.guild.me.edit.assert_not_awaited()
        interaction.response.send_message.assert_awaited_once_with(
            "👃 *Sniff sniff...* sniffing yo aroma first...",
            ephemeral=True,
        )
        interaction.edit_original_response.assert_awaited_once_with(
            content=(
                "👃 *Sniffed!* Smells valid—alright bet, joining <#456>!"
            )
        )
        sleep.assert_awaited_once_with(0.8)

    async def test_join_requires_voice_channel_and_allowed_role(self):
        interaction = self.make_interaction([999])

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            await bot.admin.join.callback(interaction)

        interaction.response.send_message.assert_awaited_once_with(
            "❌ You don't have permission to use this command.",
            ephemeral=True,
        )

        interaction = self.make_interaction([123])
        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            await bot.admin.join.callback(interaction)

        interaction.response.send_message.assert_awaited_once_with(
            "⚠️ Join a voice channel first!",
            ephemeral=True,
        )

    async def test_join_reports_voice_runtime_error_cleanly(self):
        channel = SimpleNamespace(
            id=456,
            name="Lounge",
            connect=AsyncMock(
                side_effect=RuntimeError("voice dependency unavailable")
            ),
        )
        interaction = self.make_interaction([123], channel=channel)

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(bot, "target_voice_channel_id", None):
                with patch.object(
                    bot,
                    "load_state",
                    return_value={"target_voice_channel_id": 123},
                ), patch.object(bot, "save_state") as save:
                    with patch("bot.logging.exception") as log_exception:
                        with patch(
                            "bot.asyncio.sleep",
                            new_callable=AsyncMock,
                        ):
                            await bot.admin.join.callback(interaction)
                self.assertIsNone(bot.target_voice_channel_id)
                log_exception.assert_called_once()

        save.assert_called_once_with({})
        interaction.followup.send.assert_awaited_once_with(
            "⚠️ I couldn't join that voice channel. Please try again.",
            ephemeral=True,
        )

    async def test_leave_clears_target_before_disconnect(self):
        async def disconnect(force):
            self.assertIsNone(bot.target_voice_channel_id)

        voice_client = SimpleNamespace(
            disconnect=AsyncMock(side_effect=disconnect)
        )
        interaction = self.make_interaction(
            [123], voice_client=voice_client
        )
        state = {"target_voice_channel_id": 456, "last_webtoon_id": "96"}

        with patch.object(bot, "ALLOWED_ROLE_IDS", {123}):
            with patch.object(bot, "target_voice_channel_id", 456):
                with patch.object(bot, "load_state", return_value=state):
                    with patch.object(bot, "save_state") as save:
                        await bot.admin.leave.callback(interaction)
                self.assertIsNone(bot.target_voice_channel_id)

        save.assert_called_once_with({"last_webtoon_id": "96"})
        voice_client.disconnect.assert_awaited_once_with(force=True)
        interaction.followup.send.assert_awaited_once_with(
            "👃 *Sniffed out!* Catch ya later, dipping from the VC.",
            ephemeral=True,
        )

    async def test_auto_rejoins_after_unexpected_disconnect(self):
        guild = SimpleNamespace(voice_client=None)
        channel = SimpleNamespace(id=456, guild=guild, connect=AsyncMock())
        channel.connect.return_value = SimpleNamespace(
            is_connected=Mock(return_value=False),
            send_audio_packet=Mock(),
        )
        member = SimpleNamespace(
            id=1,
            guild=guild,
        )
        before = SimpleNamespace(channel=channel)
        after = SimpleNamespace(channel=None)

        with patch.object(bot, "target_voice_channel_id", 456):
            with patch.object(
                bot.discord.Client,
                "user",
                new_callable=PropertyMock,
            ) as client_user:
                client_user.return_value = SimpleNamespace(id=1)
                with patch.object(
                    bot.client, "get_channel", return_value=channel
                ):
                    with patch("bot.asyncio.sleep", new_callable=AsyncMock) as sleep:
                        await bot.on_voice_state_update(member, before, after)

        sleep.assert_awaited_once_with(0.2)
        channel.connect.assert_awaited_once_with(
            self_deaf=True,
            reconnect=False,
        )

    async def test_auto_rejoins_using_uncached_channel_fetch(self):
        guild = SimpleNamespace(voice_client=None)
        channel = SimpleNamespace(id=456, guild=guild, connect=AsyncMock())
        channel.connect.return_value = SimpleNamespace(
            is_connected=Mock(return_value=False),
            send_audio_packet=Mock(),
        )
        member = SimpleNamespace(
            id=1,
            guild=guild,
        )
        before = SimpleNamespace(channel=channel)
        after = SimpleNamespace(channel=None)

        with patch.object(bot, "target_voice_channel_id", 456):
            with patch.object(
                bot.discord.Client,
                "user",
                new_callable=PropertyMock,
            ) as client_user:
                client_user.return_value = SimpleNamespace(id=1)
                with patch.object(
                    bot.client,
                    "get_channel",
                    return_value=None,
                ) as get_channel:
                    with patch.object(
                        bot.client,
                        "fetch_channel",
                        new_callable=AsyncMock,
                        return_value=channel,
                    ) as fetch_channel:
                        with patch(
                            "bot.asyncio.sleep",
                            new_callable=AsyncMock,
                        ):
                            await bot.on_voice_state_update(
                                member,
                                before,
                                after,
                            )

        get_channel.assert_called_once_with(456)
        fetch_channel.assert_awaited_once_with(456)
        channel.connect.assert_awaited_once_with(
            self_deaf=True,
            reconnect=False,
        )

    async def test_voice_keepalive_sends_opus_silence_every_15_seconds(self):
        voice_client = SimpleNamespace(
            is_connected=Mock(side_effect=[True, True, False]),
            send_audio_packet=Mock(),
        )

        with patch("bot.asyncio.sleep", new_callable=AsyncMock) as sleep:
            await bot.admin_cog_module._voice_keepalive_loop(voice_client)

        sleep.assert_awaited_once_with(15)
        voice_client.send_audio_packet.assert_called_once_with(
            b"\xf8\xff\xfe",
            encode=False,
        )

    async def test_voice_reconnect_is_single_flight_with_200ms_delay(self):
        yield_to_loop = asyncio.sleep
        connect_started = asyncio.Event()
        release_connect = asyncio.Event()
        guild = SimpleNamespace(voice_client=None)
        voice_client = SimpleNamespace(
            is_connected=Mock(return_value=False),
            send_audio_packet=Mock(),
        )

        async def connect(**kwargs):
            connect_started.set()
            await release_connect.wait()
            return voice_client

        channel = SimpleNamespace(
            id=456,
            guild=guild,
            connect=AsyncMock(side_effect=connect),
        )
        member = SimpleNamespace(id=1, guild=guild)
        before = SimpleNamespace(channel=channel)
        after = SimpleNamespace(channel=None)

        with patch.object(bot, "target_voice_channel_id", 456):
            with patch.object(
                bot.discord.Client,
                "user",
                new_callable=PropertyMock,
            ) as client_user:
                client_user.return_value = SimpleNamespace(id=1)
                with patch.object(
                    bot.client,
                    "get_channel",
                    return_value=channel,
                ):
                    with patch(
                        "bot.asyncio.sleep",
                        new_callable=AsyncMock,
                    ) as sleep:
                        first = asyncio.create_task(
                            bot.on_voice_state_update(member, before, after)
                        )
                        await connect_started.wait()
                        second = asyncio.create_task(
                            bot.on_voice_state_update(member, before, after)
                        )
                        await yield_to_loop(0)
                        release_connect.set()
                        await asyncio.gather(first, second)

        sleep.assert_awaited_once_with(0.2)
        channel.connect.assert_awaited_once_with(
            self_deaf=True,
            reconnect=False,
        )

    async def test_voice_reconnect_rotates_region_after_three_failures(self):
        connection_attempts = []
        voice_client = SimpleNamespace(
            is_connected=Mock(return_value=False),
            send_audio_packet=Mock(),
        )
        guild = SimpleNamespace(voice_client=None)

        async def connect(**kwargs):
            connection_attempts.append("connect")
            if connection_attempts.count("connect") <= 3:
                raise RuntimeError("voice handshake failed")
            return voice_client

        async def edit(**kwargs):
            connection_attempts.append(("edit", kwargs))

        channel = SimpleNamespace(
            id=456,
            guild=guild,
            rtc_region="japan",
            connect=AsyncMock(side_effect=connect),
            edit=AsyncMock(side_effect=edit),
        )

        with patch.object(bot, "target_voice_channel_id", 456):
            with patch.object(bot.client, "get_channel", return_value=channel):
                with patch("bot.asyncio.sleep", new_callable=AsyncMock) as sleep:
                    await bot._compatibility_admin_cog._reconnect_voice_channel(
                        456
                    )

        self.assertEqual(
            connection_attempts,
            [
                "connect",
                "connect",
                "connect",
                ("edit", {"rtc_region": "hongkong"}),
                "connect",
            ],
        )
        self.assertEqual(channel.connect.await_count, 4)
        channel.edit.assert_awaited_once_with(rtc_region="hongkong")
        self.assertEqual(
            [call.args for call in sleep.await_args_list],
            [(0.2,), (0.2,), (0.4,)],
        )
        if bot.voice_admin_alert_task is not None:
            await bot.voice_admin_alert_task

    async def test_voice_watchdog_restores_when_no_voice_client_is_connected(
        self,
    ):
        admin_cog = SimpleNamespace(
            restore_saved_voice_connection=AsyncMock()
        )

        with patch.object(
            bot,
            "load_state",
            return_value={"target_voice_channel_id": 456},
        ):
            with patch.object(
                bot.SnifferBot,
                "voice_clients",
                new_callable=PropertyMock,
                return_value=[],
            ):
                with patch.object(
                    bot.client,
                    "get_cog",
                    return_value=admin_cog,
                ):
                    with patch.object(bot, "voice_restore_task", None):
                        await bot.restore_voice_connection_if_needed()
                        restore_task = bot.voice_restore_task
                        await restore_task

        admin_cog.restore_saved_voice_connection.assert_awaited_once_with()

    async def test_voice_watchdog_skips_an_active_voice_connection(self):
        admin_cog = SimpleNamespace(
            restore_saved_voice_connection=AsyncMock()
        )
        voice_client = SimpleNamespace(
            is_connected=Mock(return_value=True)
        )

        with patch.object(
            bot,
            "load_state",
            return_value={"target_voice_channel_id": 456},
        ):
            with patch.object(
                bot.SnifferBot,
                "voice_clients",
                new_callable=PropertyMock,
                return_value=[voice_client],
            ):
                with patch.object(
                    bot.client,
                    "get_cog",
                    return_value=admin_cog,
                ):
                    with patch.object(bot, "voice_restore_task", None):
                        await bot.restore_voice_connection_if_needed()

        admin_cog.restore_saved_voice_connection.assert_not_awaited()


class AdminAlertTests(unittest.IsolatedAsyncioTestCase):
    def assert_alert_text(self, view, *expected_text):
        text = "\n".join(
            child.content
            for child in view.walk_children()
            if isinstance(child, bot.discord.ui.TextDisplay)
        )
        for expected in expected_text:
            self.assertIn(expected, text)
        return text

    async def test_downtime_recovery_alert_reaches_log_and_owner_dms(self):
        owner_role = SimpleNamespace(id=501)
        owners = [
            SimpleNamespace(
                id=101,
                bot=False,
                roles=[owner_role],
                send=AsyncMock(),
            ),
            SimpleNamespace(
                id=102,
                bot=False,
                roles=[owner_role],
                send=AsyncMock(),
            ),
        ]
        bot_member = SimpleNamespace(
            id=103,
            bot=True,
            roles=[owner_role],
            send=AsyncMock(),
        )
        guild = SimpleNamespace(members=[*owners, bot_member])
        channel = SimpleNamespace(send=AsyncMock(), guild=guild)
        last_seen = datetime.datetime.now(
            datetime.timezone.utc
        ) - datetime.timedelta(minutes=5)

        with patch.object(bot, "LOG_CHANNEL_ID", 500):
            with patch.object(bot, "OWNER_ROLE_IDS", {501}):
                with patch.object(bot, "ALLOWED_ROLE_IDS", {502}):
                    with patch.object(
                        bot.client,
                        "get_channel",
                        return_value=channel,
                    ):
                        with patch.object(
                            bot,
                            "load_state",
                            return_value={
                                "last_heartbeat_ts": last_seen.isoformat()
                            },
                        ):
                            with patch.object(
                                bot,
                                "read_recent_log_tail",
                                return_value="```text\nrecent log\n```",
                            ):
                                await bot.send_downtime_recovery_alert()

        channel.send.assert_awaited_once()
        for owner in owners:
            owner.send.assert_awaited_once()
        bot_member.send.assert_not_awaited()
        view = channel.send.await_args.kwargs["view"]
        alert_text = self.assert_alert_text(
            view,
            "Last Seen Alive (WIB)",
            "Estimated Downtime Duration",
            "recent log",
        )
        self.assertLessEqual(len(alert_text), 2000)
        for owner in owners:
            self.assertIs(owner.send.await_args.kwargs["view"], view)

    async def test_voice_channel_reset_alert_reaches_log_and_admin_dm(self):
        member = SimpleNamespace(id=201)
        channel = SimpleNamespace(id=456, members=[member])
        admin_role = SimpleNamespace(id=502)
        admin = SimpleNamespace(
            id=202,
            bot=False,
            roles=[admin_role],
            send=AsyncMock(),
        )
        guild = SimpleNamespace(members=[admin])
        log_channel = SimpleNamespace(send=AsyncMock(), guild=guild)

        with patch.object(bot, "target_voice_channel_id", 456):
            with patch.object(bot, "voice_channel_was_occupied", True):
                with patch.object(bot, "voice_admin_alert_last_sent_at", None):
                    with patch.object(bot, "LOG_CHANNEL_ID", 500):
                        with patch.object(bot, "OWNER_ROLE_IDS", set()):
                            with patch.object(bot, "ALLOWED_ROLE_IDS", {502}):
                                with patch.object(
                                    bot.client,
                                    "get_channel",
                                    return_value=log_channel,
                                ):
                                    with patch.object(
                                        bot,
                                        "read_recent_log_tail",
                                        return_value=(
                                            "```text\nvoice log\n```"
                                        ),
                                    ):
                                        before = SimpleNamespace(
                                            channel=channel
                                        )
                                        after = SimpleNamespace(
                                            channel=None
                                        )
                                        await (
                                            bot._compatibility_admin_cog
                                            .on_voice_state_update(
                                                member,
                                                before,
                                                after,
                                            )
                                        )
                                        await bot.voice_admin_alert_task

        log_channel.send.assert_awaited_once()
        admin.send.assert_awaited_once()
        view = log_channel.send.await_args.kwargs["view"]
        alert_text = self.assert_alert_text(
            view,
            "Voice channel reset",
            "voice log",
        )
        self.assertLessEqual(len(alert_text), 2000)
        self.assertIs(admin.send.await_args.kwargs["view"], view)

    async def test_forbidden_admin_dm_does_not_block_log_delivery(self):
        log_channel = SimpleNamespace(send=AsyncMock())
        owner_role = SimpleNamespace(id=503)
        closed_dm = SimpleNamespace(
            id=101,
            bot=False,
            roles=[owner_role],
            send=AsyncMock(
                side_effect=bot.discord.Forbidden(
                    Mock(status=403, reason="Forbidden"),
                    "DMs are closed",
                )
            )
        )
        guild = SimpleNamespace(members=[closed_dm])
        log_channel.guild = guild
        with patch.object(bot, "LOG_CHANNEL_ID", 500):
            with patch.object(bot, "OWNER_ROLE_IDS", {503}):
                with patch.object(bot, "ALLOWED_ROLE_IDS", set()):
                    with patch.object(
                        bot.client,
                        "get_channel",
                        return_value=log_channel,
                    ):
                        with self.assertLogs(level="WARNING"):
                            await bot.send_admin_alert(
                                bot.client,
                                components_v2.build_admin_alert_card(
                                    "Test alert",
                                    "Alert details",
                                ),
                            )

        log_channel.send.assert_awaited_once()
        closed_dm.send.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
