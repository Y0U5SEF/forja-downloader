"""عميل واجهة forja.ma البرمجية (API).

تعتمد المنصة على api.forja.ma وتعيد JSON مباشرة، فلا حاجة لتحليل HTML إطلاقاً.
انظر docs/findings.md لتفاصيل كيفية اكتشاف هذه النقاط.
"""

import re

import requests

from .config import (
    API_BASE,
    DEFAULT_LANG,
    REQUEST_TIMEOUT,
    SITE_URL,
)
from .http import make_session

_CONTENT_URL_RE = re.compile(r"forja\.ma(?:/fr)?/content/([^/?#]+)", re.IGNORECASE)


def extract_slug(text: str) -> str:
    """يستخرج معرّف المحتوى (slug) من رابط كامل أو من slug مجرد."""
    text = (text or "").strip()
    if not text:
        raise ValueError("أدخل رابط المحتوى أو معرّفه أولاً.")
    match = _CONTENT_URL_RE.search(text)
    if match:
        return match.group(1)
    # ربما ألصق المستخدم slug مباشرة
    candidate = text.split("?", 1)[0].split("#", 1)[0].strip("/")
    if "/" in candidate:
        raise ValueError(
            "رابط غير مفهوم. الصيغة الصحيحة: https://forja.ma/content/<المعرّف>"
        )
    return candidate


class ForjaClient:
    """عميل بسيط لنقاط نهاية api.forja.ma."""

    def __init__(self, lang: str = DEFAULT_LANG):
        self.lang = lang
        self.session = make_session(
            {"Accept": "application/json, text/plain, */*"}
        )

    # ------------------------------------------------------------------ #
    def _get(self, path: str, **params) -> requests.Response:
        url = f"{API_BASE}{path}"
        response = self.session.get(url, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        return response

    # ------------------------------------------------------------------ #
    def get_content(self, slug: str) -> dict:
        """بيانات العمل كاملة (فيلم واحد أو مسلسل بمواسمه وحلقاته)."""
        data = self._get(f"/pages/content/{slug}", lang=self.lang).json()
        data.setdefault("slug", slug)
        return data

    def get_stream_url(self, content_id) -> str:
        """رابط قائمة البث الرئيسية m3u8 الخاص بمحتوى معيّن."""
        response = self._get(
            f"/pages/proxy/content/{content_id}/stream_url",
            lang=self.lang,
            mode="link",
        )
        url = response.text.strip()
        if not url.startswith("http"):
            raise RuntimeError(f"رد غير متوقع من خدمة البث: {url[:120]!r}")
        return url

    def get_category(self, slug: str, limit: int = 50) -> dict:
        """بيانات تصنيف (مسلسلات/أفلام/مسرح...) مع أول عناصره."""
        return self._get(
            f"/pages/category/{slug}", lang=self.lang, limit=limit
        ).json()

    @staticmethod
    def content_page(content: dict) -> str:
        """رابط صفحة المحتوى على المنصة (للتوثيق في info.json)."""
        return f"{SITE_URL}/content/{content.get('slug', '')}"
