"""The Google News sitemap: the news stories of the last two days.

Google News reads a separate sitemap that lists only recent stories, each with a
``<news:news>`` block naming the publication, its language and the story's
publication date and title. Google's rules, which this view follows:

* only stories published in the last 48 hours (``window_hours``),
* at most 1000 entries (``max_items``),
* ``news:publication_date`` in W3C format, ``news:title`` the story's headline,
* the publication name exactly as the site names itself, the language as an
  ISO 639 code.

Each entry also carries the story's lead picture as an ``<image:image>`` block,
when the host gives a way to make it absolute.

Wiring (host ``urls.py``), the name and language from the host's own values::

    from keel_cms.news_sitemap import news_sitemap_view

    path("news-sitemap.xml", news_sitemap_view(publication="CryptoTech", language="en"),
         name="news_sitemap")

The view lists only published, undeleted ``NewsPost`` rows whose detail route
``keel_cms:news_post_detail`` is registered, so it never names a page that
answers 404. ``queryset`` narrows it further for a host with its own publication
rule (for example a per-story noindex flag). Like the content sitemaps, every
request reads the database, so a story appears on the next fetch.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Callable, Optional

from django.http import HttpResponse
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

WINDOW_HOURS = 48
MAX_ITEMS = 1000


def recent_news(window_hours: int = WINDOW_HOURS, max_items: int = MAX_ITEMS, queryset=None) -> list:
    """Published news stories of the last ``window_hours``, newest first, at most ``max_items``."""
    from .models import NewsPost

    qs = queryset if queryset is not None else NewsPost.objects.all()
    since = timezone.now() - timedelta(hours=window_hours)
    return list(
        qs.filter(status=NewsPost.Status.PUBLISHED, published_at__gte=since, published_at__lte=timezone.now())
        .order_by("-published_at")[:max_items]
    )


def news_sitemap_view(
    *,
    publication: str,
    language: str,
    base_url: str = "",
    image_url: Optional[Callable] = None,
    queryset: Optional[Callable] = None,
    window_hours: int = WINDOW_HOURS,
    max_items: int = MAX_ITEMS,
):
    """A view serving the News sitemap.

    ``base_url`` makes every ``<loc>`` absolute (``https://example.com``); left
    empty, the request's own scheme and host are used. ``image_url(story)``
    returns the absolute URL of a story's lead picture, or "" for none.
    ``queryset()`` returns the ``NewsPost`` queryset to start from.
    """

    def view(request):
        try:
            reverse("keel_cms:news_post_detail", kwargs={"slug": "_probe"})
        except NoReverseMatch:
            return HttpResponse(status=404)
        root = base_url.rstrip("/") or f"{request.scheme}://{request.get_host()}"
        entries = []
        for story in recent_news(window_hours, max_items, queryset() if queryset else None):
            entries.append({
                "loc": root + reverse("keel_cms:news_post_detail", kwargs={"slug": story.slug}),
                "title": story.title,
                "published": story.published_at.isoformat(timespec="seconds"),
                "image": image_url(story) if image_url else "",
            })
        body = render_to_string("keel_cms/news_sitemap.xml", {
            "entries": entries, "publication": publication, "language": language,
        })
        return HttpResponse(body, content_type="application/xml; charset=utf-8")

    return view
