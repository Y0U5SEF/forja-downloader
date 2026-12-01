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


# --------------------------------------------------------------------------- #
# أدوات النطاق الزمني
# --------------------------------------------------------------------------- #


def parse_time_str(text: str) -> float:
    """يحوّل نص وقت إلى ثوانٍ: '90' أو '10:30' أو '1:10:30'."""
    text = (text or "").strip()
    if not text:
        raise ValueError("أدخل وقتاً غير فارغ.")
    parts = text.split(":")
    if not 1 <= len(parts) <= 3:
        raise ValueError(f"صيغة وقت غير مفهومة: {text!r} — استعمل مم:ثث أو سا:مم:ثث")
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        raise ValueError(
            f"صيغة وقت غير مفهومة: {text!r} — استعمل مم:ثث أو سا:مم:ثث"
        ) from None
    if any(number < 0 for number in numbers):
        raise ValueError("لا يمكن أن يكون الوقت سالباً.")
    while len(numbers) < 3:
        numbers.insert(0, 0.0)
    hours, minutes, seconds = numbers
    return hours * 3600 + minutes * 60 + seconds


def format_hms(seconds: float) -> str:
    """ثوانٍ → 'سا:مم:ثث' مثل 01:10:30"""
    seconds = max(0.0, float(seconds))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = int(seconds % 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


# --------------------------------------------------------------------------- #
# قص ملفات الترجمة WebVTT
# --------------------------------------------------------------------------- #

_VTT_TIME_RE = re.compile(r"(?:(\d{1,3}):)?(\d{1,2}):(\d{2})[.,](\d{3})")


def _vtt_cue_seconds(match: tuple) -> float:
    hours, minutes, seconds, millis = match
    return (
        int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)
        + int(millis) / 1000
    )


def _seconds_to_vtt(seconds: float) -> str:
    millis = int(round(max(0.0, seconds) * 1000))
    hours, rest = divmod(millis, 3600000)
    minutes, rest = divmod(rest, 60000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def trim_vtt(text: str, start: float, end: float, shift: float) -> str:
    """يقص ملف WebVTT للجمل داخل [start, end] ويزحزح طوابعها بمقدار shift.

    هكذا تبقى الترجمة متزامنة مع ملف الفيديو المقتوص.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if not line.strip():
            if current:
                blocks.append(current)
                current = []
        else:
            current.append(line)
    if current:
        blocks.append(current)

    kept: list[list[str]] = []
    for block in blocks:
        time_index = next(
            (index for index, line in enumerate(block) if "-->" in line), None
        )
        if time_index is None:
            continue  # ترويسة أو ملاحظة — ليست جملة ترجمة
        stamps = _VTT_TIME_RE.findall(block[time_index])
        if len(stamps) < 2:
            continue
        cue_start = _vtt_cue_seconds(stamps[0])
        cue_end = _vtt_cue_seconds(stamps[1])
        if cue_end <= start or cue_start >= end:  # خارج النافذة كلياً
            continue
        new_block = list(block)
        replacements = iter(
            [
                _seconds_to_vtt(max(0.0, cue_start - shift)),
                _seconds_to_vtt(max(0.0, cue_end - shift)),
            ]
        )
        new_block[time_index] = _VTT_TIME_RE.sub(
            lambda _match: next(replacements), block[time_index], count=2
        )
        kept.append(new_block)

    body = "\n\n".join("\n".join(block) for block in kept)
    return "WEBVTT\n\n" + body + ("\n" if body else "")
