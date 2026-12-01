"""التعامل مع خدمة التوكن token.forja.ma.

خوادم الوسائط ترفض أي طلب مباشر (403). المشغّل الرسمي يوقّع كل رابط عبر:
    GET https://token.forja.ma/prod?url=<الرابط مرمّزاً>
    → token=...&token_path=<المسار>&expires=<طابع زمني>
ثم يلحق النتيجة كمعاملات استعلام بكل الطلبات تحت ذلك المسار.
"""

import time
from urllib.parse import urlsplit

import requests

from .config import (
    REQUEST_TIMEOUT,
    TOKEN_REFRESH_MARGIN,
    TOKENIZER_URL,
)
from .http import make_session


class TokenManager:
    """يجلب التوكنات الموقّعة ويخزّنها مؤقتاً مع مراعاة صلاحيتها الزمنية."""

    def __init__(self):
        self.session = make_session()
        self._cache = {}  # مسار الملف → (سلسلة المعاملات، موعد الانتهاء)

    # ------------------------------------------------------------------ #
    def _fetch(self, url: str) -> tuple:
        response = self.session.get(
            TOKENIZER_URL, params={"url": url}, timeout=REQUEST_TIMEOUT
        )
        response.raise_for_status()
        query = response.text.strip()
        if "token=" not in query:
            raise RuntimeError(
                f"لم تصدر خدمة التوكن توقيعاً صالحاً: {query[:120]!r}"
            )
        expires = 0
        for part in query.split("&"):
            if part.startswith("expires="):
                try:
                    expires = int(part.split("=", 1)[1])
                except ValueError:
                    pass
        # احتياطاً: إن غاب الطابع الزمني نفترض صلاحية 50 دقيقة
        if expires <= 0:
            expires = int(time.time()) + 3000
        return query, expires

    # ------------------------------------------------------------------ #
    def get_params_for(self, url: str) -> str:
        """سلسلة معاملات جاهزة للإلحاق بأي رابط تحت نفس المسار الموقّع."""
        path = urlsplit(url).path
        cached = self._cache.get(path)
        if cached and cached[1] - time.time() > TOKEN_REFRESH_MARGIN:
            return cached[0]
        query, expires = self._fetch(url)
        self._cache[path] = (query, expires)
        return query
