from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError

from .agent import TaskAgent
from .config import Config

LOG = logging.getLogger(__name__)


class TelegramGateway:
    def __init__(
        self, client: TelegramClient, bot: Any, group: Any, workspace: Path, *, test_mode: bool = False
    ):
        self.client = client
        self.bot = bot
        self.group = group
        self.workspace = workspace
        self.test_mode = test_mode
        self.incoming: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    def entity(self, destination: str) -> Any:
        entities = {"bot": self.bot, "group": self.group, "saved": "me"}
        entity = entities[destination]
        return "me" if self.test_mode else entity

    async def _call(self, operation: Any) -> Any:
        for attempt in range(3):
            try:
                return await operation()
            except FloodWaitError as exc:
                LOG.warning("Telegram flood wait; sleeping %s seconds", exc.seconds)
                await asyncio.sleep(exc.seconds + 1)
            except (OSError, asyncio.TimeoutError):
                if attempt == 2:
                    raise
                LOG.warning("Telegram network request failed; retrying (attempt %d/3)", attempt + 1)
                await asyncio.sleep(0.5 * (2**attempt))
        raise RuntimeError("Telegram retry limit reached")

    async def send(
        self,
        destination: str,
        text: str,
        file_path: Path | None = None,
        caption: str = "",
        reply_to: int | None = None,
    ) -> Any:
        entity = self.entity(destination)
        if file_path is not None:
            return await self._call(
                lambda: self.client.send_file(
                    entity, str(file_path), caption=caption or None, reply_to=reply_to
                )
            )
        return await self._call(lambda: self.client.send_message(entity, text, reply_to=reply_to))

    async def read(self, destination: str, limit: int) -> str:
        messages = await self._call(lambda: self.client.get_messages(self.entity(destination), limit=limit))
        return "\n".join(f"[{m.id}] {m.message or '[media]'}" for m in reversed(messages))[:10_000]

    async def click(self, destination: str, message_id: int, row: int, column: int) -> str:
        message = await self._call(lambda: self.client.get_messages(self.entity(destination), ids=message_id))
        if not message or not message.buttons or row < 0 or column < 0:
            raise ValueError("No matching inline button")
        if row >= len(message.buttons) or column >= len(message.buttons[row]):
            raise ValueError("Button coordinates out of range")
        await self._call(lambda: message.click(i=row, j=column))
        return "Button clicked."

    async def view_image(self, destination: str, message_id: int, workspace: Path) -> str:
        message = await self._call(lambda: self.client.get_messages(self.entity(destination), ids=message_id))
        if not message:
            return "No image attachment on that message."
        file = message.file
        mime_type = getattr(file, "mime_type", "") or "image/jpeg"
        is_image = bool(message.photo) or (
            bool(message.document) and mime_type.startswith("image/")
        )
        if not is_image:
            return "No image attachment on that message."
        if getattr(file, "size", 0) > 8_000_000:
            raise ValueError("Image exceeds the 8 MB inspection limit")
        extension = { "image/png": ".png", "image/webp": ".webp" }.get(mime_type, ".jpg")
        path = await self._call(lambda: message.download_media(file=workspace / f"image-{message_id}{extension}"))
        return str(path) if path else "Image download returned no file."

    async def wait_for_event(self, seconds: int) -> str:
        try:
            return str(await asyncio.wait_for(self.incoming.get(), timeout=seconds))
        except TimeoutError:
            return "Timed out waiting for messages."


def create_client(config: Config) -> TelegramClient:
    config.session_path.parent.mkdir(parents=True, exist_ok=True)
    return TelegramClient(
        str(config.session_path),
        config.api_id,
        config.api_hash,
        request_retries=5,
        connection_retries=5,
        auto_reconnect=True,
        catch_up=True,
        flood_sleep_threshold=60,
    )


async def run_service(config: Config, agent: TaskAgent, gateway: TelegramGateway) -> None:
    client = gateway.client
    bot = await gateway._call(lambda: client.get_entity(config.bot_username))
    if getattr(bot, "username", "").lower() != config.bot_username.lower():
        raise RuntimeError("Configured task source did not resolve to the expected bot")
    group = await gateway._call(lambda: client.get_entity(config.group_id))
    gateway.bot, gateway.group = bot, group

    async def received(event: Any) -> None:
        message = event.message
        sender = await event.get_sender()
        is_bot = getattr(sender, "username", "").lower() == config.bot_username.lower()
        source = "bot" if is_bot else "group"
        item = {"source": source, "message_id": message.id, "text": message.message or "", "reply_to": message.reply_to_msg_id}
        await gateway.incoming.put(item)
        await agent.handle_incoming(
            source, message.id, message.message or "", message.reply_to_msg_id, message.date.timestamp()
        )

    client.add_event_handler(received, events.NewMessage(chats=[bot, group], incoming=True))
    await agent.recover_interrupted()
    await agent.resume_pending()
    try:
        # Recover missed open bot tasks after downtime without treating group messages as tasks.
        recent = await client.get_messages(bot, limit=100)
        for message in reversed(recent):
            if message.message and message.date:
                await agent.handle_incoming(
                    "bot", message.id, message.message, message.reply_to_msg_id, message.date.timestamp()
                )
        await client.run_until_disconnected()
    finally:
        running = list(agent.active.values()) + list(agent.background)
        for task in running:
            task.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
        await client.disconnect()


async def sign_in(config: Config) -> None:
    client = create_client(config)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            phone = input("Telegram phone number: ")
            sent = await client.send_code_request(phone)
            import getpass

            code = getpass.getpass("Telegram sign-in code: ")
            try:
                await client.sign_in(phone, code, phone_code_hash=sent.phone_code_hash)
            except Exception as exc:
                if "password" not in str(exc).lower():
                    raise
                await client.sign_in(password=getpass.getpass("Telegram 2FA password: "))
        print("Telegram sign-in saved locally.")
    finally:
        await client.disconnect()


async def list_groups(config: Config) -> None:
    client = create_client(config)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError(
                "Telegram is not signed in; run `python -m tds_agent.cli sign-in` interactively first."
            )
        async for dialog in client.iter_dialogs():
            if dialog.is_group or dialog.is_channel:
                print(f"{dialog.id}\t{dialog.name}")
    finally:
        await client.disconnect()
