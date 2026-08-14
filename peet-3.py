# meta developer: @JavaScript_XD
# requires: pillow pet-pet-gif setuptools<82

import asyncio
import io
import os
import tempfile
import urllib.request

from PIL import Image, ImageDraw, ImageFont, ImageSequence
from petpetgif import petpet

from herokutl.tl.types import (
    Message,
    DocumentAttributeFilename,
    DocumentAttributeAnimated,
    MessageEntityCustomEmoji,
    InputDocumentFileLocation,
)
from herokutl.tl.functions.messages import GetCustomEmojiDocumentsRequest

from .. import loader, utils

OUTPUT_SIZE = 512
MAX_FILE_SIZE = 10 * 1024 * 1024

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/local/share/fonts/DejaVuSans-Bold.ttf",
]

FONT_CACHE_PATH = os.path.join(tempfile.gettempdir(), "petpet_cyrillic_font.ttf")
FONT_DOWNLOAD_URL = (
    "https://raw.githubusercontent.com/matplotlib/matplotlib/main/"
    "lib/matplotlib/mpl-data/fonts/ttf/DejaVuSans-Bold.ttf"
)

AVATAR_COLORS = [
    (255, 107, 107), (255, 159, 67), (255, 205, 86),
    (72, 219, 130), (46, 196, 182), (78, 168, 222),
    (149, 128, 255), (255, 121, 198),
]


class _PetPetError(Exception):
    pass


@loader.tds
class PetPetMod(loader.Module):
    """Гладит фото/видео/гиф/стикеры/премиум-эмодзи из ответа, аватар или картинку по ссылке. Порт exteraGram-плагина PetPet."""

    strings = {
        "name": "PetPet",
        "processing": "<emoji document_id=5384259040505241476>🍫</emoji> Глажу...",
        "no_reply": "<emoji document_id=5384259040505241476>🍫</emoji> Ответь на сообщение с медиа или укажи ссылку на картинку.",
        "error": "<emoji document_id=5384259040505241476>🍫</emoji> Ошибка: {}",
    }

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "frames",
                10,
                lambda: "Количество кадров в анимации",
                validator=loader.validators.Integer(minimum=5, maximum=30),
            ),
            loader.ConfigValue(
                "duration",
                20,
                lambda: "Длительность каждого кадра (мс)",
                validator=loader.validators.Integer(minimum=10, maximum=100),
            ),
            loader.ConfigValue(
                "resolution",
                256,
                lambda: "Размер выходной гифки (px)",
                validator=loader.validators.Integer(minimum=64, maximum=512),
            ),
            loader.ConfigValue(
                "use_avatar_fallback",
                True,
                lambda: "Использовать цветной аватар с инициалами, если нет фото",
                validator=loader.validators.Boolean(),
            ),
        )

    async def client_ready(self, client, db):
        self._client = client
        self._db = db

    @loader.command()
    async def pet(self, message: Message):
        """Сделать pet-pet анимацию из реплая или ссылки"""
        reply = await message.get_reply_message()
        args = utils.get_args_raw(message)

        if not reply and not args:
            await utils.answer(message, self.strings["no_reply"])
            return

        processing = await utils.answer(message, self.strings["processing"])

        try:
            image_data = await self._get_image(reply, args)
            gif_bytes = await self._make_pet_gif(image_data)

            await self._client.send_file(
                message.peer_id,
                gif_bytes,
                reply_to=reply.id if reply else None,
                attributes=[
                    DocumentAttributeFilename("petpet.gif"),
                    DocumentAttributeAnimated(),
                ],
            )
            await processing.delete()

        except _PetPetError as e:
            await utils.answer(processing, self.strings["error"].format(str(e)))
        except Exception as e:
            await utils.answer(processing, self.strings["error"].format(type(e).__name__))

    async def _get_image(self, reply: Message | None, url: str) -> bytes:
        """Получить изображение из реплая или URL"""
        if url:
            return await self._download_from_url(url)

        if not reply:
            raise _PetPetError("Нет реплая")

        # Пробуем получить премиум-эмодзи
        if reply.sticker and reply.sticker.mime_type == "application/x-tgsticker":
            return await self._extract_premium_emoji(reply)

        # Обычные стикеры / фото / документы
        if reply.photo or reply.sticker or reply.video or reply.gif:
            media = reply.photo or reply.sticker or reply.video or reply.gif
            return await self._client.download_media(media, bytes)

        # Аватар пользователя
        sender = await reply.get_sender()
        if sender and getattr(sender, "photo", None):
            photo = await self._client.download_profile_photo(sender, bytes)
            if photo:
                return photo

        if self.config["use_avatar_fallback"]:
            return self._generate_avatar_placeholder(sender)

        raise _PetPetError("Не удалось найти изображение")

    async def _download_from_url(self, url: str) -> bytes:
        loop = asyncio.get_event_loop()
        try:
            data = await loop.run_in_executor(None, lambda: urllib.request.urlopen(url, timeout=10).read())
        except Exception as e:
            raise _PetPetError(f"Ошибка загрузки: {e}")

        if len(data) > MAX_FILE_SIZE:
            raise _PetPetError("Файл слишком большой")
        return data

    async def _extract_premium_emoji(self, message: Message) -> bytes:
        """Извлечь премиум-эмодзи как изображение"""
        entities = message.entities or []
        custom_emojis = [e for e in entities if isinstance(e, MessageEntityCustomEmoji)]

        if not custom_emojis:
            raise _PetPetError("Не найден премиум-эмодзи")

        emoji_id = custom_emojis[0].document_id
        result = await self._client(
            GetCustomEmojiDocumentsRequest(document_id=[emoji_id])
        )

        if not result:
            raise _PetPetError("Эмодзи не найден")

        doc = result[0]
        location = InputDocumentFileLocation(
            id=doc.id,
            access_hash=doc.access_hash,
            file_reference=doc.file_reference,
            thumb_size="",
        )

        data = b""
        async for chunk in self._client.iter_download(location):
            data += chunk

        return data

    def _generate_avatar_placeholder(self, entity) -> bytes:
        """Генерирует цветной квадрат с инициалами"""
        size = OUTPUT_SIZE
        color = AVATAR_COLORS[hash(str(entity)) % len(AVATAR_COLORS)]
        name = self._display_name(entity)
        initials = "".join(w[0] for w in name.split()[:2]).upper() or "?"

        img = Image.new("RGBA", (size, size), color + (255,))
        draw = ImageDraw.Draw(img)

        font_size = size // 3
        font = self._load_font(font_size)
        bbox = draw.textbbox((0, 0), initials, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        x = (size - tw) / 2 - bbox[0]
        y = (size - th) / 2 - bbox[1]
        draw.text((x, y), initials, fill=(255, 255, 255, 255), font=font)

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    async def _make_pet_gif(self, image_data: bytes) -> io.BytesIO:
        """Создать pet-pet GIF через petpetgif"""
        loop = asyncio.get_event_loop()

        input_buf = io.BytesIO(image_data)
        output_buf = io.BytesIO()

        try:
            await loop.run_in_executor(
                None,
                lambda: petpet.make_petpet(
                    input_buf,
                    output_buf,
                    resolution=self.config["resolution"],
                    num_frames=self.config["frames"],
                    duration=self.config["duration"],
                ),
            )
        except Exception as e:
            raise _PetPetError(f"petpetgif error: {e}")

        output_buf.seek(0)
        return output_buf

    @classmethod
    def _load_font(cls, px: int):
        for path in FONT_PATHS:
            if os.path.isfile(path):
                try:
                    return ImageFont.truetype(path, px)
                except Exception:
                    continue

        if not getattr(cls, "_font_download_failed", False):
            try:
                if not os.path.isfile(FONT_CACHE_PATH):
                    urllib.request.urlretrieve(FONT_DOWNLOAD_URL, FONT_CACHE_PATH)
                return ImageFont.truetype(FONT_CACHE_PATH, px)
            except Exception:
                cls._font_download_failed = True

        try:
            return ImageFont.load_default(size=px)
        except Exception:
            return ImageFont.load_default()

    @staticmethod
    def _display_name(entity) -> str:
        if entity is None:
            return "?"
        title = getattr(entity, "title", None)
        if title:
            return title
        first = getattr(entity, "first_name", None) or ""
        last = getattr(entity, "last_name", None) or ""
        name = (first + " " + last).strip()
        if name:
            return name
        username = getattr(entity, "username", None)
        return username or "?"
