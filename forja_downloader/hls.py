"""تحليل قوائم تشغيل HLS (m3u8) وتنزيل مقاطعها بالتوازي.

البنية المكتشفة على المنصة (بدون تشفير AES):
- قائمة رئيسية تذكر الجودات (EXT-X-STREAM-INF) ومسار صوتي (EXT-X-MEDIA:AUDIO)
  وترجمات (EXT-X-MEDIA:SUBTITLES).
- قائمة جودة: مقاطع .ts مدتها 8 ثوانٍ.
- قائمة ترجمة: ملف WebVTT واحد.
"""

import os
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin

import requests

from .config import (
    DEFAULT_WORKERS,
    REQUEST_TIMEOUT,
    SEGMENT_RETRIES,
)
from .http import make_session
from .tokenizer import TokenManager


class HlsError(RuntimeError):
    """خطأ في تحليل أو تنزيل بث HLS."""


class DownloadCancelled(InterruptedError):
    """أُلغي التنزيل بناءً على طلب المستخدم."""


# --------------------------------------------------------------------------- #
# نموذج بيانات القوائم
# --------------------------------------------------------------------------- #


@dataclass
class Variant:
    """جودة فيديو من القائمة الرئيسية."""

    name: str  # مثل 1080p
    width: int
    height: int
    bandwidth: int
    uri: str


@dataclass
class AudioTrack:
    name: str
    language: str
    uri: str


@dataclass
class SubtitleTrack:
    language: str
    name: str
    uri: str


@dataclass
class MasterPlaylist:
    variants: list = field(default_factory=list)
    audios: list = field(default_factory=list)
    subtitles: list = field(default_factory=list)


_ATTR_RE = re.compile(r"([A-Z0-9\-]+)=(\"[^\"]*\"|[^,]*)")


def _parse_attributes(chunk: str) -> dict:
    return {key: value.strip('"') for key, value in _ATTR_RE.findall(chunk)}


def parse_master(text: str, base_url: str) -> MasterPlaylist:
    """يحلل القائمة الرئيسية ويعيد جوداتها ومساراتها الصوتية والترجمات."""
    master = MasterPlaylist()
    lines = text.splitlines()
    for index, line in enumerate(lines):
        line = line.strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            attrs = _parse_attributes(line[len("#EXT-X-STREAM-INF:") :])
            next_line = lines[index + 1].strip() if index + 1 < len(lines) else ""
            if not next_line or next_line.startswith("#"):
                continue
            try:
                width, height = (
                    int(x) for x in attrs.get("RESOLUTION", "0x0").split("x", 1)
                )
            except ValueError:
                width = height = 0
            master.variants.append(
                Variant(
                    name=f"{height}p" if height else "؟",
                    width=width,
                    height=height,
                    bandwidth=int(attrs.get("BANDWIDTH", 0) or 0),
                    uri=urljoin(base_url, next_line),
                )
            )
        elif line.startswith("#EXT-X-MEDIA:"):
            attrs = _parse_attributes(line[len("#EXT-X-MEDIA:") :])
            uri = attrs.get("URI")
            if not uri:
                continue
            kind = attrs.get("TYPE", "").upper()
            if kind == "AUDIO":
                master.audios.append(
                    AudioTrack(
                        name=attrs.get("NAME", "audio"),
                        language=attrs.get("LANGUAGE", ""),
                        uri=urljoin(base_url, uri),
                    )
                )
            elif kind == "SUBTITLES":
                master.subtitles.append(
                    SubtitleTrack(
                        language=attrs.get("LANGUAGE", ""),
                        name=attrs.get("NAME", ""),
                        uri=urljoin(base_url, uri),
                    )
                )
    master.variants.sort(key=lambda v: v.bandwidth, reverse=True)
    if not master.variants:
        raise HlsError("لا تحتوي قائمة التشغيل على أي جودة فيديو.")
    return master


def parse_media_playlist(text: str) -> list:
    """يعيد أسماء/روابط المقاطع من قائمة وسائط (ترفض البث المشفّر بوضوح)."""
    segments = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-KEY"):
            raise HlsError(
                "هذا البث مشفّر (EXT-X-KEY) والأداة لا تدعم البث المشفّر."
            )
        if line and not line.startswith("#"):
            segments.append(line)
    return segments


def pick_variant(master: MasterPlaylist, quality: str | None) -> Variant:
    """يختار الجودة المطلوبة، ويرجع للأفضل عند غيابها."""
    if not master.variants:
        raise HlsError("لا توجد جودات متاحة.")
    if quality in (None, "", "best"):
        return master.variants[0]
    for variant in master.variants:
        if variant.name == quality:
            return variant
    for variant in master.variants:  # تسامح مع "1080" مقابل "1080p"
        if variant.name.startswith(str(quality)):
            return variant
    return master.variants[0]


# --------------------------------------------------------------------------- #
# التنزيل الفعلي
# --------------------------------------------------------------------------- #


class SegmentFetcher:
    """تنزيل ملفات البث بالتوازي مع إعادة المحاولة والاستئناف."""

    def __init__(self, tokens: TokenManager, workers: int = DEFAULT_WORKERS):
        self.tokens = tokens
        self.workers = max(1, workers)
        self.session = make_session()

    # ------------------------------------------------------------------ #
    def _signed(self, url: str) -> str:
        """يلحق معاملات التوكن بالرابط (مع تجنب تكرار علامة الاستفهام)."""
        separator = "&" if "?" in url else "?"
        return url + separator + self.tokens.get_params_for(url)

    def fetch_text(self, url: str) -> str:
        response = self.session.get(self._signed(url), timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        return response.text

    # ------------------------------------------------------------------ #
    def download_file(self, url: str, dest: Path, stop=None) -> bool:
        """ينزّل ملفاً واحداً. يعيد True إن نُزّل الآن وFalse إن كان موجوداً.

        الكتابة تتم في ملف .part ثم يُ renamed — فلا تفسد الاستعادةُ جزءاً سابقاً.
        """
        if dest.exists() and dest.stat().st_size > 0:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        partial = dest.with_name(dest.name + ".part")
        last_error = None
        for attempt in range(SEGMENT_RETRIES):
            if stop is not None and stop.is_set():
                raise DownloadCancelled()
            try:
                with self.session.get(
                    self._signed(url), stream=True, timeout=REQUEST_TIMEOUT
                ) as response:
                    response.raise_for_status()
                    with open(partial, "wb") as handle:
                        for chunk in response.iter_content(chunk_size=256 * 1024):
                            if stop is not None and stop.is_set():
                                raise DownloadCancelled()
                            handle.write(chunk)
                os.replace(partial, dest)
                return True
            except DownloadCancelled:
                raise
            except requests.RequestException as error:
                last_error = error
                time.sleep(0.8 * (attempt + 1))
        raise HlsError(f"فشل تنزيل المقطع بعد {SEGMENT_RETRIES} محاولات: {url} ({last_error})")

    # ------------------------------------------------------------------ #
    def download_batch(
        self, urls: list, dest_dir: Path, prefix: str, stop=None, progress=None
    ) -> int:
        """ينزّل مجموعة روابط متوازياً بأسماء مرتبة: <prefix>_00000.ext

        progress: دالة تُستدعى بعد كل اكتمال بالشكل progress(done, total).
        يعيد عدد الملفات المنزّلة فعلياً (الباقي كان موجوداً من جلسة سابقة).
        """
        if not urls:
            return 0
        dest_dir.mkdir(parents=True, exist_ok=True)
        jobs = []
        for index, url in enumerate(urls):
            extension = os.path.splitext(url.split("?", 1)[0])[1] or ".ts"
            jobs.append((url, dest_dir / f"{prefix}_{index:05d}{extension}"))

        total = len(jobs)
        errors: list[str] = []
        downloaded = 0
        lock_free_counter = {"done": 0}

        def run_one(job):
            url, dest = job
            self.download_file(url, dest, stop=stop)

        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = [pool.submit(run_one, job) for job in jobs]
            for future in as_completed(futures):
                try:
                    future.result()
                except DownloadCancelled:
                    errors.append("أُلغي التنزيل.")
                    for pending in futures:  # أسرع إيقاف لبقية العمال
                        pending.cancel()
                    break
                except Exception as error:  # noqa: BLE001 - نجمع الأخطاء للعرض
                    errors.append(str(error))
                finally:
                    lock_free_counter["done"] += 1
                    if progress:
                        progress(lock_free_counter["done"], total)

        if stop is not None and stop.is_set():
            raise DownloadCancelled()
        if errors:
            raise HlsError(
                f"فشل {len(errors)} ملف أثناء التنزيل — أول خطأ: {errors[0]}"
            )
        downloaded = sum(1 for _, dest in jobs if dest.exists() and dest.stat().st_size > 0)
        return downloaded


# --------------------------------------------------------------------------- #
# أدوات مساعدة
# --------------------------------------------------------------------------- #


def concat_ts_files(dest_dir: Path, prefix: str, out_file: Path) -> Path:
    """يدمج مقاطع MPEG-TS المرتبة في ملف واحد (الدمج الثنائي ممكن لنفس البث)."""
    files = sorted(dest_dir.glob(f"{prefix}_*.ts"))
    if not files:
        raise HlsError(f"لم يُعثر على مقاطع مدمجة للبادئة {prefix!r} في {dest_dir}")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "wb") as out:
        for piece in files:
            with open(piece, "rb") as handle:
                shutil.copyfileobj(handle, out)
    return out_file
