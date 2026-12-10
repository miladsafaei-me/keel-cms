"""Post each published news story to the site's Telegram channel, once.

The host sets ``KEEL_CMS["telegram_channel"]`` (bot token, channel id, base URL); the
``cms_telegram_channel`` command, run on a timer, calls :func:`post_pending`. A story is
posted as its lead picture with an HTML caption: the title, the summary, a link to the
story and its topics as hashtags, plus a button under the post that opens the story (a
link inside a caption is easy to miss on some clients; the button never is). A story
without a picture, or whose picture Telegram refuses, goes out as a text message instead.

The picture is uploaded, not passed by URL: lead pictures are WebP, which Telegram does
not take as a photo, so a file under ``MEDIA_ROOT`` is re-encoded as JPEG first.

A :class:`~keel_cms.models.NewsChannelPost` row marks a story as sent to a channel; it is
written only after Telegram accepted the post. Standard library plus Pillow (optional).
"""
from __future__ import annotations

import html
import io
import json
import re
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from urllib.parse import unquote

from django.conf import settings
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from .config import cms_setting
from .models import NewsChannelPost, NewsPost

API = "https://api.telegram.org/bot{token}/{method}"
TIMEOUT_SECONDS = 30
CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096


@dataclass
class Channel:
    bot_token: str
    chat_id: str
    base_url: str
    read_more: str


def channel() -> Channel | None:
    """The configured channel, or None when the token or the channel id is missing."""
    conf = cms_setting("telegram_channel") or {}
    token = (conf.get("bot_token") or "").strip()
    chat_id = (conf.get("chat_id") or "").strip()
    if not (token and chat_id):
        return None
    return Channel(
        bot_token=token,
        chat_id=chat_id,
        base_url=(conf.get("base_url") or "").rstrip("/"),
        read_more=conf.get("read_more") or "Read the full story",
    )


def pending(chan: Channel, max_age_hours: int):
    """Published stories of the last ``max_age_hours`` not yet posted to ``chan``, oldest first."""
    now = timezone.now()
    return (
        NewsPost.objects.filter(
            status=NewsPost.Status.PUBLISHED,
            published_at__isnull=False,
            published_at__lte=now,
            published_at__gte=now - timedelta(hours=max_age_hours),
        )
        .exclude(channel_posts__chat_id=chan.chat_id)
        .select_related("category")
        .order_by("published_at")
    )


def story_url(chan: Channel, post: NewsPost) -> str:
    try:
        path = reverse("keel_cms:news_post_detail", kwargs={"slug": post.slug})
    except NoReverseMatch:
        path = f"/news/{post.slug}"
    return chan.base_url + path


def hashtags(post: NewsPost) -> str:
    names = [c.name for c in post.categories.all()] or ([post.category.name] if post.category else [])
    tags = []
    for name in names:
        tag = re.sub(r"[^0-9A-Za-z_]", "", name)
        if tag and f"#{tag}" not in tags:
            tags.append(f"#{tag}")
    return " ".join(tags)


def caption(chan: Channel, post: NewsPost, limit: int = CAPTION_LIMIT) -> str:
    """The HTML caption. The summary is shortened first when the whole would pass ``limit``."""
    title = f"<b>{html.escape(post.title)}</b>"
    link = f'<a href="{html.escape(story_url(chan, post), quote=True)}">{html.escape(chan.read_more)}</a>'
    tags = hashtags(post)
    summary = (post.excerpt or "").strip()
    tail = "\n\n" + link + (f"\n\n{tags}" if tags else "")
    room = limit - len(title) - len(tail) - 2
    if len(html.escape(summary)) > room:
        summary = summary[: max(room - 40, 0)].rsplit(" ", 1)[0].rstrip(" ,.;:") + "..."
    body = title + (f"\n\n{html.escape(summary)}" if summary else "") + tail
    return body


def _photo_bytes(url: str) -> tuple[bytes, str] | None:
    """The lead picture as JPEG bytes, read from ``MEDIA_ROOT``; None when it is not a local media file."""
    media_url = settings.MEDIA_URL or "/media/"
    if not url or not url.startswith(media_url):
        return None
    path = Path(settings.MEDIA_ROOT) / unquote(url[len(media_url):])
    if not path.is_file():
        return None
    try:
        from PIL import Image

        with Image.open(path) as image:
            frame = image.convert("RGB")
        buffer = io.BytesIO()
        frame.save(buffer, "JPEG", quality=88, optimize=True)
        return buffer.getvalue(), path.stem + ".jpg"
    except Exception:
        if path.suffix.lower() in (".jpg", ".jpeg", ".png"):
            return path.read_bytes(), path.name
        return None


def _call(chan: Channel, method: str, body: bytes, content_type: str) -> tuple[bool, str, dict]:
    request = urllib.request.Request(
        API.format(token=chan.bot_token, method=method), data=body, method="POST",
        headers={"Content-Type": content_type},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return False, f"Telegram answered {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}", {}
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        return False, f"Telegram could not be reached: {exc}", {}
    if not payload.get("ok"):
        return False, f"Telegram refused: {str(payload)[:300]}", {}
    return True, "sent", payload.get("result") or {}


def button(chan: Channel, post: NewsPost) -> str:
    """The inline keyboard under a post: one button that opens the story, as JSON."""
    return json.dumps({"inline_keyboard": [[{"text": chan.read_more, "url": story_url(chan, post)}]]})


def _send_photo(chan: Channel, photo: bytes, filename: str, text: str, markup: str) -> tuple[bool, str, dict]:
    boundary = f"----keelcms{uuid.uuid4().hex}"
    body = b""
    fields = {"chat_id": chan.chat_id, "caption": text, "parse_mode": "HTML", "reply_markup": markup}
    for name, value in fields.items():
        body += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8")
    body += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="{filename}"\r\n'
        "Content-Type: image/jpeg\r\n\r\n"
    ).encode("utf-8") + photo + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return _call(chan, "sendPhoto", body, f"multipart/form-data; boundary={boundary}")


def _send_message(chan: Channel, text: str, markup: str) -> tuple[bool, str, dict]:
    body = json.dumps({
        "chat_id": chan.chat_id, "text": text, "parse_mode": "HTML", "reply_markup": json.loads(markup),
        "link_preview_options": {"is_disabled": False},
    }).encode("utf-8")
    return _call(chan, "sendMessage", body, "application/json")


def post_story(chan: Channel, post: NewsPost) -> tuple[bool, str]:
    """Post one story and mark it sent. ``(sent, detail)``; never raises on a Telegram failure."""
    photo = _photo_bytes(post.featured_image_url)
    markup = button(chan, post)
    ok, detail, result = False, "no picture", {}
    if photo:
        ok, detail, result = _send_photo(chan, photo[0], photo[1], caption(chan, post), markup)
    if not ok:
        ok, detail, result = _send_message(chan, caption(chan, post, MESSAGE_LIMIT), markup)
    if ok:
        NewsChannelPost.objects.get_or_create(
            news_post=post, chat_id=chan.chat_id, defaults={"message_id": result.get("message_id")},
        )
    return ok, detail


def add_button(chan: Channel, sent: NewsChannelPost) -> tuple[bool, str]:
    """Put the story button under a post sent before the button existed. ``(ok, detail)``; never raises."""
    if not sent.message_id:
        return False, "no message id recorded"
    body = json.dumps({
        "chat_id": chan.chat_id, "message_id": sent.message_id,
        "reply_markup": json.loads(button(chan, sent.news_post)),
    }).encode("utf-8")
    ok, detail, _ = _call(chan, "editMessageReplyMarkup", body, "application/json")
    if not ok and "message is not modified" in detail:
        return True, "already has the button"
    return ok, detail


def mark_sent(chan: Channel, post: NewsPost) -> None:
    """Record ``post`` as sent without posting it (a baseline for stories that should never go out)."""
    NewsChannelPost.objects.get_or_create(news_post=post, chat_id=chan.chat_id)
