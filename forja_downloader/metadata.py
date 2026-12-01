"""تنظيم البيانات الوصفية: ملف info.json + الصور + التسمية الآمنة."""

import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import requests

from .config import REQUEST_TIMEOUT
from .http import make_session

_INVALID_FS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str, max_length: int = 120) -> str:
    """ينظّف اسماً ليصلح مجلداً/ملفاً على ويندوز مع الحفاظ على العربية."""
    name = unicodedata.normalize("NFC", (name or "").strip())
    name = _INVALID_FS.sub(" ", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = "بدون-عنوان"
    return name[:max_length].rstrip(" .")


def _session():
    return make_session()


def download_image(url: str, dest: Path) -> bool:
    """تنزيل صورة (بوستر/بلاط) — فشلها لا يوقف العملية أبداً."""
    if not url:
        return False
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        response = _session().get(url, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        dest.write_bytes(response.content)
        return True
    except requests.RequestException:
        return False


def build_info(item, variant, stream_url: str) -> dict:
    """يبني قاموس البيانات الوصفية الذي يُحفظ مع كل تنزيل."""
    content = item.content
    info = {
        "العنوان": item.title,
        "النوع": item.kind,
        "معرّف_المنصة": content.get("id"),
        "slug": content.get("slug"),
        "الوصف": content.get("description_long") or content.get("description_short"),
        "المدة_بالثواني": content.get("duration"),
        "الجودة_المحمّلة": getattr(variant, "name", None),
        "نطاق_ترددي": getattr(variant, "bandwidth", None),
        "رابط_البث": stream_url,
        "صفحة_العمل": item.page_url,
        "تاريخ_التنزيل": datetime.now(timezone.utc).isoformat(),
        "التصنيفات": [
            cat.get("name") or cat.get("slug")
            for cat in (content.get("categories") or [])
            if isinstance(cat, dict)
        ],
    }
    metadata = content.get("metadata") or {}
    if item.season is not None:
        info["الموسم"] = item.season
    if item.episode is not None:
        info["الحلقة"] = item.episode
    if metadata.get("season_number"):
        info["موسم_المنصة"] = metadata.get("season_number")
    if metadata.get("episode_number"):
        info["حلقة_المنصة"] = metadata.get("episode_number")
    return info


def save_info_json(info: dict, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    with open(dest_dir / "info.json", "w", encoding="utf-8") as handle:
        json.dump(info, handle, ensure_ascii=False, indent=2)
