"""تحليل قوائم تشغيل HLS (m3u8) وتنزيل مقاطعها بالتوازي.

البنية المكتشفة على المنصة (بدون تشفير AES):
- قائمة رئيسية تذكر الجودات (EXT-X-STREAM-INF) ومسار صوتي (EXT-X-MEDIA:AUDIO)
  وترجمات (EXT-X-MEDIA:SUBTITLES).
- قائمة جودة: مقاطع .ts مدتها 8 ثوانٍ.
- قائمة ترجمة: ملف WebVTT واحد.
"""

import hashlib
import json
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
    codecs: str = ""  # من سمات CODECS — يحتاجه ffmpeg لدمج مسار الصوت محلياً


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
class Segment:
    """مقطع بث واحد: رابطه المطلق ومدته المعلنة (EXTINF)."""

    url: str
    duration: float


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
                    codecs=attrs.get("CODECS", ""),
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


def segment_file_name(prefix: str, index: int, url: str) -> str:
    """اسم ملف المقطع داخل مجلد الأجزاء — مصدر حقيقة موحد للتنزيل والدمج."""
    extension = os.path.splitext(url.split("?", 1)[0])[1] or ".ts"
    return f"{prefix}_{index:05d}{extension}"


def parse_media_playlist(text: str, base_url: str = "", require_end: bool = False) -> list:
    """يحلل قائمة وسائط ويعيد مقاطعها كعناصر Segment (روابط مطلقة).

    يرفض البث المشفّر برسالة واضحة، ومع require_end يرفض القوائم التي لا
    تنتهي بـ EXT-X-ENDLIST (علامة قائمة VOD مبتورة — استجابة شبكة مقطوعة).
    """
    if require_end and "#EXT-X-ENDLIST" not in text:
        raise HlsError(
            "قائمة الوسائط لا تنتهي بـ EXT-X-ENDLIST — يبدو أن الاستجابة مبتورة"
        )
    segments = []
    duration = 0.0
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-KEY"):
            raise HlsError(
                "هذا البث مشفّر (EXT-X-KEY) والأداة لا تدعم البث المشفّر."
            )
        if line.startswith("#EXTINF:"):
            try:
                duration = float(line.split(":", 1)[1].split(",", 1)[0])
            except ValueError:
                duration = 0.0
        elif line and not line.startswith("#"):
            segments.append(
                Segment(url=urljoin(base_url, line), duration=duration)
            )
            duration = 0.0
    return segments


def select_window(segments: list, start=None, end=None) -> tuple:
    """يختار المقاطع التي تغطي نافذة زمنية [start, end] بالثواني.

    يعيد (المقاطع المختارة، البدء الفعلي، النهاية الفعلية) —
    الحدود تنطق لأسفل/لأعلى عند حدود المقاطع (كل ~8 ثوانٍ على هذه المنصة)
    كي لا يضيع أي جزء من النطاق المطلوب.
    """
    total = sum(segment.duration for segment in segments)
    if start is None and end is None:
        return segments, 0.0, total
    start = max(0.0, float(start or 0.0))
    end = min(total, float(end)) if end is not None else total
    if start >= total or end <= start:
        raise HlsError(
            f"النطاق المطلوب خارج مدة البث (المتاح: 0 → {total:.0f} ثانية)"
        )
    chosen = []
    actual_start = None
    actual_end = 0.0
    cursor = 0.0
    for segment in segments:
        segment_end = cursor + segment.duration
        if segment_end > start and cursor < end:  # تغطية كاملة للنافذة
            chosen.append(segment)
            if actual_start is None:
                actual_start = cursor
            actual_end = segment_end
        cursor = segment_end
    return chosen, actual_start, actual_end


def total_duration(segments: list) -> float:
    return sum(segment.duration for segment in segments)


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

        الكتابة تتم في ملف .part ثم يُنقل ذرياً — فلا تفسد الانقطاعاتُ جزءاً.
        للمقاطع TS: يُتحقق أن الملف يبدأ ببايت المزامنة 0x47، فأي ملف دخيل
        (صفحة خطأ خُزنت برمز 200 مثلاً) يُرفض فوراً بدل إفساد الدمج.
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
                self._verify_ts_sync(partial, url, dest)
                os.replace(partial, dest)
                return True
            except DownloadCancelled:
                raise
            except HlsError:
                raise  # فساد محتوى — لا معنى لإعادة المحاولة على نفس الاستجابة
            except requests.RequestException as error:
                last_error = error
                time.sleep(0.8 * (attempt + 1))
        raise HlsError(f"فشل تنزيل المقطع بعد {SEGMENT_RETRIES} محاولات: {url} ({last_error})")

    @staticmethod
    def _verify_ts_sync(partial: Path, url: str, dest: Path) -> None:
        """بايت المزامنة لكل حزمة MPEG-TS هو 0x47 ('G') — شرط صلاحية قاطع."""
        if partial.suffix != ".ts" and dest.suffix != ".ts":
            return
        with open(partial, "rb") as handle:
            head = handle.read(1)
        if head != b"\x47":
            raise HlsError(
                f"المقطع ليس بث MPEG-TS صالحاً (يبدأ بـ {head!r} بدل 0x47): {url}"
            )

    # ------------------------------------------------------------------ #
    def download_batch(
        self, urls: list, dest_dir: Path, prefix: str, stop=None, progress=None
    ) -> int:
        """ينزّل مجموعة روابط متوازياً بأسماء مرتبة: <prefix>_00000.ext

        progress: دالة تُستدعى بعد كل اكتمال بالشكل progress(done, total).
        يعيد عدد الملفات الموجودة النهائية (المُنزّلة الآن + المستأنفة).

        حماية الاستئناف: تُحفظ بصمة لقائمة الروابط (manifest)؛ إن تغيّرت
        القائمة (نطاق زمني أو جودة مختلفان) تُمسح الملفات القديمة لتفادي
        خلط مقاطع من دفعة سابقة باسم ملف مطابق.
        """
        if not urls:
            return 0
        dest_dir.mkdir(parents=True, exist_ok=True)

        fingerprint = hashlib.md5("\n".join(urls).encode("utf-8")).hexdigest()
        manifest = dest_dir / f"manifest_{prefix}.json"
        try:
            stored = (
                json.loads(manifest.read_text(encoding="utf-8"))
                if manifest.exists()
                else {}
            )
        except (OSError, ValueError):
            stored = {}
        if stored.get("fingerprint") != fingerprint:
            for stale in dest_dir.glob(f"{prefix}_*"):
                if stale.is_file():
                    stale.unlink()
        manifest.write_text(
            json.dumps({"fingerprint": fingerprint}), encoding="utf-8"
        )

        jobs = []
        for index, url in enumerate(urls):
            jobs.append((url, dest_dir / segment_file_name(prefix, index, url)))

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


def concat_ts_files(dest_dir: Path, prefix: str, out_file: Path, expected_count: int | None = None) -> Path:
    """يدمج مقاطع MPEG-TS المرتبة في ملف واحد (الدمج الثنائي ممكن لنفس البث).

    مع expected_count: يتحقق أن عدد الملفات يطابق عدد مقاطع القائمة بالضبط —
    أي نقص أو زيادة يعني فساداً في الحالة المحلية يُوقف قبل إنتاج ملف تالف.
    """
    files = sorted(dest_dir.glob(f"{prefix}_*.ts"))
    if not files:
        raise HlsError(f"لم يُعثر على مقاطع مدمجة للبادئة {prefix!r} في {dest_dir}")
    if expected_count is not None and len(files) != expected_count:
        raise HlsError(
            f"تحقق العدد فشل للبادئة {prefix!r}: الملفات {len(files)} "
            f"والمتوقع {expected_count} — الحالة المحلية غير متسقة"
        )
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "wb") as out:
        for piece in files:
            with open(piece, "rb") as handle:
                shutil.copyfileobj(handle, out)
    return out_file
