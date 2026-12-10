"""``manage.py cms_telegram_channel`` posts the newly published news stories to the site's Telegram channel.

Run it on a timer. Each run posts, oldest first, the published stories of the last
``--max-age-hours`` that the channel has not had yet, at most ``--limit`` of them, so a
large import reaches the channel over a few runs instead of as one flood.

    cms_telegram_channel                       post what is waiting
    cms_telegram_channel --dry-run             print the captions, send nothing
    cms_telegram_channel --slug <slug>         post one story, whatever its age (still only once)
    cms_telegram_channel --mark-sent           mark everything waiting as sent without posting it
    cms_telegram_channel --add-buttons         put the story button under every post already sent

The channel is ``KEEL_CMS["telegram_channel"]``; unset, the command says so and exits 0.
"""
from __future__ import annotations

import time

from django.core.management.base import BaseCommand, CommandError

from keel_cms import telegram_channel as tg
from keel_cms.models import NewsChannelPost, NewsPost


class Command(BaseCommand):
    help = "Post newly published news stories to the site's Telegram channel, each once."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=5, help="At most this many posts per run (default 5).")
        parser.add_argument("--max-age-hours", type=int, default=48, help="Skip stories older than this (default 48).")
        parser.add_argument("--slug", help="Post this one story, whatever its age.")
        parser.add_argument("--dry-run", action="store_true", help="Print the captions, send nothing.")
        parser.add_argument("--mark-sent", action="store_true", help="Mark the waiting stories as sent, post nothing.")
        parser.add_argument("--add-buttons", action="store_true", help="Add the story button to posts already sent.")

    def handle(self, *args, **opts):
        chan = tg.channel()
        if chan is None:
            self.stdout.write("[telegram] not configured: KEEL_CMS['telegram_channel'] needs bot_token and chat_id")
            return
        if opts["add_buttons"]:
            self._add_buttons(chan)
            return
        if opts["slug"]:
            post = NewsPost.objects.filter(slug=opts["slug"], status=NewsPost.Status.PUBLISHED).first()
            if post is None:
                raise CommandError(f"no published story with slug {opts['slug']}")
            if post.channel_posts.filter(chat_id=chan.chat_id).exists():
                self.stdout.write(f"[telegram] {post.slug} was already posted to {chan.chat_id}")
                return
            stories = [post]
        else:
            waiting = tg.pending(chan, opts["max_age_hours"])
            stories = list(waiting if opts["mark_sent"] else waiting[: opts["limit"]])
        if not stories:
            self.stdout.write(f"[telegram] nothing waiting for {chan.chat_id}")
            return

        failed = 0
        for index, post in enumerate(stories):
            if opts["dry_run"]:
                self.stdout.write(f"--- {post.slug}\n{tg.caption(chan, post)}\n")
                continue
            if opts["mark_sent"]:
                tg.mark_sent(chan, post)
                self.stdout.write(f"[telegram] marked {post.slug} as sent")
                continue
            if index:
                time.sleep(3)
            ok, detail = tg.post_story(chan, post)
            self.stdout.write(f"[telegram] {post.slug}: {detail}")
            failed += 0 if ok else 1
        if failed:
            raise CommandError(f"{failed} of {len(stories)} stories were not posted to {chan.chat_id}")

    def _add_buttons(self, chan):
        failed = 0
        sent_posts = NewsChannelPost.objects.filter(chat_id=chan.chat_id).select_related("news_post").order_by("sent_at")
        for index, sent in enumerate(sent_posts):
            if index:
                time.sleep(1)
            ok, detail = tg.add_button(chan, sent)
            self.stdout.write(f"[telegram] button {sent.news_post.slug}: {detail}")
            failed += 0 if ok else 1
        if failed:
            raise CommandError(f"{failed} posts in {chan.chat_id} did not get the button")
