"""تنسيق عملية التنزيل الكاملة: من رابط الصفحة إلى ملفات MP4 منظمة.

المسار الكامل لكل عنصر:
    رابط/معرّف → بيانات من الـ API → رابط البث m3u8 → توكن موقّع →
    تنزيل المقاطع بالتوازي → دمج الفيديو والصوت بـ ffmpeg → MP4 + بيانات وصفية.
"""

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .api import ForjaClient, extract_slug
from .config import DEFAULT_WORKERS, SITE_URL
from .hls import (
    DownloadCancelled,
    HlsError,
    MasterPlaylist,
    SegmentFetcher,
    parse_master,
    parse_media_playlist,
    pick_variant,
    select_window,
    total_duration,
)
from .metadata import (
    build_info,
    download_image,
    format_hms,
    sanitize_filename,
    save_info_json,
    trim_vtt,
)
from .mux import cut_precise, mp4_duration, mux_local_hls
from .tokenizer import TokenManager


# --------------------------------------------------------------------------- #
# الإعدادات والعناصر
# --------------------------------------------------------------------------- #


@dataclass
class JobConfig:
    """خيارات التنزيل التي يحددها المستخدم."""

    quality: str = "best"  # best أو 1080p أو 720p...
    subtitle_langs: tuple = ("ar",)
    output_dir: Path = Path.home() / "Downloads" / "Forja"
    workers: int = DEFAULT_WORKERS
    save_images: bool = True
    # النطاق الزمني بالثواني (None = تحميل كامل) — انظر select_window
    time_start: float | None = None
    time_end: float | None = None
    precise_cut: bool = False  # قص دقيق بإعادة ترميز (أبطأ) بدل حدود المقاطع


@dataclass
class DownloadItem:
    """عنصر واحد قابل للتنزيل: فيلم أو حلقة أو إعلان رسمي."""

    kind: str  # movie / episode / trailer
    content: dict
    parent: dict | None = None  # بيانات المسلسل الأم (للحلقات والإعلان)
    season: int | None = None
    episode: int | None = None

    # ------------------------------------------------------------------ #
    @property
    def title(self) -> str:
        content = self.content or {}
        return (
            content.get("name_short")
            or content.get("name_long")
            or content.get("name")
            or "بدون عنوان"
        )

    @property
    def parent_title(self) -> str:
        if self.parent:
            return (
                self.parent.get("name_short")
                or self.parent.get("name_long")
                or self.parent.get("name")
                or "بدون عنوان"
            )
        return self.title

    @property
    def content_id(self):
        return (self.content or {}).get("id")

    @property
    def page_url(self) -> str:
        slug = (self.content or {}).get("slug")
        return f"{SITE_URL}/content/{slug}" if slug else SITE_URL

    def describe(self) -> str:
        """عنوان مختصر للعرض في الواجهة وسطر الأوامر."""
        if self.season is not None and self.episode is not None:
            return f"S{self.season:02d}E{self.episode:02d} — {self.title}"
        if self.kind == "trailer":
            return f"الإعلان الرسمي — {self.parent_title}"
        return self.title


class JobEvents:
    """أحداث يستهلكها التطبيق (GUI/CLI). الافتراضي: تجاهل صامت."""

    def on_resolved(self, content: dict, items: list) -> None: ...

    def on_item_start(self, item: DownloadItem, index: int, total: int) -> None: ...

    def on_log(self, message: str) -> None: ...

    def on_progress(self, item: DownloadItem, done: int, total: int) -> None: ...

    def on_item_done(self, item: DownloadItem, path: Path) -> None: ...

    def on_item_error(self, item: DownloadItem, error: str) -> None: ...

    def on_done(self, succeeded: int, failed: int, cancelled: bool) -> None: ...


# --------------------------------------------------------------------------- #
# منطق الأعمال
# --------------------------------------------------------------------------- #


class DownloadJob:
    """ينسّق كل مراحل التنزيل لعناصر محددة من محتوى محدد."""

    def __init__(self, config: JobConfig, events: JobEvents | None = None):
        self.config = config
        self.events = events or JobEvents()
        self.client = ForjaClient()
        self.tokens = TokenManager()
        self.fetcher = SegmentFetcher(self.tokens, workers=config.workers)

    # ------------------------------------------------------------------ #
    # تحليل المحتوى وبناء قائمة العناصر
    # ------------------------------------------------------------------ #

    def resolve(self, url_or_slug: str) -> tuple[dict, list]:
        """يحوّل رابطاً/slug إلى بيانات العمل وقائمة عناصر قابلة للتنزيل."""
        slug = extract_slug(url_or_slug)
        content = self.client.get_content(slug)
        items = self._build_items(content)
        self.events.on_resolved(content, items)
        return content, items

    @staticmethod
    def _int_metadata(node: dict, key: str) -> int | None:
        try:
            value = (node.get("metadata") or {}).get(key)
            return int(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def _build_items(self, root: dict) -> list:
        items: list[DownloadItem] = []
        if root.get("type") == "playlist":
            self._collect_episodes(root, parent=root, season_hint=None, items=items)
        else:
            # عمل مفرد: لكن إن حمل بياناته ترقيم موسم/حلقة نستعمله في التسمية
            items.append(
                DownloadItem(
                    kind="movie",
                    content=root,
                    parent=None,
                    season=self._int_metadata(root, "season_number"),
                    episode=self._int_metadata(root, "episode_number"),
                )
            )
        return items

    def _collect_episodes(self, node: dict, parent: dict, season_hint, items) -> None:
        """يجمع الحلقات عبر طبقات المواسم (يتحمّل أي تداخل غير متوقع)."""
        position = 0
        for child in node.get("contents") or []:
            position += 1
            if child.get("type") == "playlist" and child.get("contents"):
                season_number = (
                    self._int_metadata(child, "season_number") or season_hint or position
                )
                self._collect_episodes(child, parent, season_number, items)
            elif child.get("type") == "video":
                # تسمية المواسم/الحلقات: نصدّق بيانات المنصة أولاً (كما تعرضها
                # هي نفسها)، ثم ترتيب الشجرة كاحتياط
                season = (
                    self._int_metadata(child, "season_number")
                    or season_hint
                    or 1
                )
                episode = (
                    self._int_metadata(child, "episode_number")
                    or position
                )
                items.append(
                    DownloadItem(
                        kind="episode",
                        content=child,
                        parent=parent,
                        season=season,
                        episode=episode,
                    )
                )

    @staticmethod
    def trailer_item(content: dict) -> DownloadItem | None:
        """يعدّ عنصر الإعلان الرسمي إن توفر للعمل."""
        if content.get("trailer_stream_url"):
            return DownloadItem(kind="trailer", content=content, parent=content)
        return None

    # ------------------------------------------------------------------ #
    # التنفيذ
    # ------------------------------------------------------------------ #

    def run(self, items: list, stop=None) -> None:
        """ينزّل قائمة العناصر مع التقاط الأخطاء عنصراً عنصراً."""
        succeeded = failed = 0
        cancelled = False
        for index, item in enumerate(items, start=1):
            if stop is not None and stop.is_set():
                cancelled = True
                break
            self.events.on_item_start(item, index, len(items))
            try:
                path = self.download_item(item, stop=stop)
                succeeded += 1
                self.events.on_item_done(item, path)
            except DownloadCancelled:
                cancelled = True
                self.events.on_log(f"أُلغي تنزيل: {item.describe()}")
                break
            except Exception as error:  # noqa: BLE001 - نعرض الخطأ ونكمل البقية
                failed += 1
                self.events.on_item_error(item, str(error))
        self.events.on_done(succeeded, failed, cancelled)

    # ------------------------------------------------------------------ #
    def download_item(self, item: DownloadItem, stop=None) -> Path:
        """ينزّل عنصراً واحداً بالكامل ويعيد مسار ملف MP4 الناتج."""
        if item.kind == "trailer":
            stream_url = item.content["trailer_stream_url"]
        else:
            stream_url = self.client.get_stream_url(item.content_id)

        self.events.on_log(f"رابط البث: {stream_url}")
        master = parse_master(self.fetcher.fetch_text(stream_url), stream_url)
        variant = pick_variant(master, self.config.quality)
        if self.config.quality not in (None, "", "best") and variant.name != self.config.quality:
            self.events.on_log(
                f"الجودة المطلوبة {self.config.quality} غير متاحة — استعملنا {variant.name}"
            )

        folder, stem = self._target_paths(item)
        parts_dir = folder / ".parts"
        if self._has_time_range():
            stem += self._range_suffix()
        final_mp4 = folder / f"{stem}.mp4"

        # ---- 1) قوائم الوسائط (+ تحقق اكتمالها) ثم نافذة القص ---- #
        require_end = not bool((item.content or {}).get("is_live"))
        fetch_error = None
        video_segments = []
        audio_segments = []
        for attempt in range(3):
            try:
                video_segments = self._segments(
                    variant.uri, require_end=require_end
                )
                audio_segments = []
                if master.audios:
                    audio_segments = self._segments(
                        master.audios[0].uri, require_end=require_end
                    )
                self._check_playlist_lengths(item, video_segments, audio_segments)
                fetch_error = None
                break
            except HlsError as error:
                fetch_error = error
                self.events.on_log(
                    f"تحذير: {error} (محاولة {attempt + 1}/3) — إعادة جلب القوائم..."
                )
        if fetch_error is not None:
            raise fetch_error

        # ---- 1.5) نافذة القص: مسار الصوت يتبع نافذة الفيديو نفسها -- #
        actual_start = 0.0
        actual_end = total_duration(video_segments)
        audio_start = 0.0
        audio_end = total_duration(audio_segments) if audio_segments else None
        if self._has_time_range():
            video_segments, actual_start, actual_end = select_window(
                video_segments, self.config.time_start, self.config.time_end
            )
            if audio_segments:
                # نافذة مطلقة واحدة للمسارين — سرّ المزامنة الصحيحة:
                # المحاذاة النهائية بالطوابع المطلقة لا بإعادة تموضع كل مسار
                audio_segments, audio_start, audio_end = select_window(
                    audio_segments, actual_start, actual_end
                )
            self.events.on_log(
                f"نطاق القص: من {format_hms(self.config.time_start or 0.0)}"
                + (
                    f" إلى {format_hms(self.config.time_end)}"
                    if self.config.time_end is not None
                    else " حتى النهاية"
                )
                + f" — النافذة الفعلية [{format_hms(actual_start)} → "
                f"{format_hms(actual_end)}] على شبكة المقاطع"
                + (" مع قص دقيق لاحقاً" if self.config.precise_cut else "")
            )
        clip_zero = min(
            value for value in (actual_start, audio_start) if value is not None
        )
        clip_end = max(
            value for value in (actual_end, audio_end) if value is not None
        )

        wanted_subs = [
            track
            for track in master.subtitles
            if track.language in self.config.subtitle_langs
        ]
        self.events.on_log(
            f"الجودة {variant.name} | مقاطع الفيديو: {len(video_segments)} | "
            f"مقاطع الصوت: {len(audio_segments)} | ترجمات: "
            f"{', '.join(t.language for t in wanted_subs) or 'لا شيء'}"
        )

        # نافذة الترجمة وإزاحتها بحسب وضع القص
        subtitle_window = None
        subtitle_shift = 0.0
        if self._has_time_range():
            # الترجمة تغطي المقطع كاملاً وتزحزح لبدايته (أو للحد الدقيق)
            subtitle_window = (clip_zero, clip_end)
            subtitle_shift = (
                (self.config.time_start or 0.0)
                if self.config.precise_cut
                else clip_zero
            )

        # ---- 2) تنزيل متوازٍ مع تقدم موحد --------------------------- #
        total = len(video_segments) + len(audio_segments) + len(wanted_subs)
        offset = {"value": 0}

        def report(done: int, batch_total: int) -> None:
            self.events.on_progress(item, offset["value"] + done, total)

        try:
            self.fetcher.download_batch(
                [segment.url for segment in video_segments],
                parts_dir,
                "video",
                stop=stop,
                progress=report,
            )
            offset["value"] += len(video_segments)
            if audio_segments:
                self.fetcher.download_batch(
                    [segment.url for segment in audio_segments],
                    parts_dir,
                    "audio",
                    stop=stop,
                    progress=report,
                )
                offset["value"] += len(audio_segments)
            for track in wanted_subs:
                if stop is not None and stop.is_set():
                    raise DownloadCancelled()
                self._download_subtitle(
                    track, folder, stem, subtitle_window, subtitle_shift
                )
                offset["value"] += 1
                self.events.on_progress(item, offset["value"], total)
        except DownloadCancelled:
            raise
        except HlsError:
            raise

        # ---- 3) الدمج عبر قوائم محلية — محاذاة بالطوابع المطلقة --- #
        audio_track = master.audios[0] if master.audios else None
        if self._has_time_range() and self.config.precise_cut:
            # ندمج أولاً في ملف مؤقت ثم نقص منه بدقة عبر إعادة الترميز
            temp_mp4 = parts_dir / "clip_full.mp4"
            self.events.on_log("الدمج الأولي في MP4 (سيُقص بدقة بعد ذلك)...")
            mux_local_hls(
                parts_dir, video_segments, audio_segments, temp_mp4,
                variant=variant, audio_track=audio_track,
            )
            req_start = self.config.time_start or 0.0
            req_end = (
                self.config.time_end
                if self.config.time_end is not None
                else clip_end
            )
            self.events.on_log(
                f"قص دقيق: {format_hms(req_start)} → {format_hms(req_end)} (إعادة ترميز)..."
            )
            cut_precise(
                temp_mp4,
                final_mp4,
                offset=req_start - clip_zero,
                duration=req_end - req_start,
            )
            expected_duration = req_end - req_start
        else:
            self.events.on_log("جارٍ الدمج في MP4 عبر ffmpeg...")
            mux_local_hls(
                parts_dir, video_segments, audio_segments, final_mp4,
                variant=variant, audio_track=audio_track,
            )
            if self._has_time_range():
                expected_duration = clip_end - clip_zero
            else:
                expected_duration = max(
                    total_duration(video_segments),
                    total_duration(audio_segments) if audio_segments else 0.0,
                )

        # ---- 3.5) خط الدفاع الأخير: تحقق المدة ---------------------- #
        self._verify_duration(final_mp4, expected_duration, item)

        # ---- 4) البيانات الوصفية والصور ------------------------------ #
        info = build_info(item, variant, stream_url)
        if self._has_time_range():
            info["نطاق_القص"] = {
                "من": format_hms(self.config.time_start or 0.0),
                "إلى": (
                    format_hms(self.config.time_end)
                    if self.config.time_end is not None
                    else "النهاية"
                ),
                "قص_دقيق": self.config.precise_cut,
                "البدء_الفعلي": format_hms(actual_start),
            }
        save_info_json(info, folder)
        if self.config.save_images:
            self._save_images(item, folder)

        # ---- 5) تنظيف ------------------------------------------------ #
        shutil.rmtree(parts_dir, ignore_errors=True)
        return final_mp4

    # ------------------------------------------------------------------ #
    def _verify_duration(self, final_mp4: Path, expected: float, item) -> None:
        """خط الدفاع الأخير: مدة الناتج يجب أن تطابق المصدر.

        أي تبتر أو فساد مهما كان سببه يُكتشف هنا: نحذف الملف التالف
        ونفشل بصوت عالٍ بدل تسليم المستخدم ملفاً مكسوراً.
        """
        if not expected or expected <= 0:
            return
        actual = mp4_duration(final_mp4)
        if actual is None:
            self.events.on_log("تعذر قياس مدة الناتج — جرّب لاحقاً التحقق يدوياً")
            return
        tolerance = max(6.0, expected * 0.01)
        if abs(actual - expected) > tolerance:
            final_mp4.unlink(missing_ok=True)
            raise HlsError(
                f"فشل تحقق السلامة لـ «{item.describe()}»: مدة الناتج "
                f"{format_hms(actual)} والمتوقع {format_hms(expected)} — "
                "حُذف الملف التالف. أعِد التنزيل (سيُستأنف ما نُزّل سابقاً)."
            )
        self.events.on_log(f"تحقق السلامة: المدة {format_hms(actual)} ✓")

    def _has_time_range(self) -> bool:
        return (
            self.config.time_start is not None or self.config.time_end is not None
        )

    def _range_suffix(self) -> str:
        """لواحقة اسم الملف تعبّر عن النطاق الزمني (النقط بدل النقاط المحظورة)."""
        start = format_hms(self.config.time_start or 0.0).replace(":", ".")
        if self.config.time_end is not None:
            end = format_hms(self.config.time_end).replace(":", ".")
            return f" - مقطع {start}-{end}"
        return f" - مقطع من {start}"

    # ------------------------------------------------------------------ #
    def _segments(self, playlist_url: str, require_end: bool = False) -> list:
        """يجلب قائمة وسائط ويعيد مقاطعها (روابط مطلقة + مدد معلنة)."""
        text = self.fetcher.fetch_text(playlist_url)
        return parse_media_playlist(text, playlist_url, require_end=require_end)

    def _check_playlist_lengths(self, item, video_segments, audio_segments) -> None:
        """يكشف القوائم المبتورة قبل تنزيل مئات المقاطع منها.

        استجابة شبكة مقطوعة قد تعطي قائمة ناقصة «تكتمل» بلا أخطاء، فينتج
        ملف مبتور بصمت. نقارن مجموع القائمة مع المدة المعلنة من المنصة،
        ومع قائمة الصوت الأخت، قبل إنفاق دقائق على التنزيل.
        """
        video_total = total_duration(video_segments)
        declared = (item.content or {}).get("duration")
        try:
            declared = float(declared) if declared is not None else None
        except (TypeError, ValueError):
            declared = None
        if declared and abs(video_total - declared) > max(30.0, declared * 0.02):
            raise HlsError(
                f"مجموع قائمة الفيديو {video_total:.0f} ث لا يطابق المدة "
                f"المعلنة {declared:.0f} ث — يبدو أن الاستجابة مبتورة"
            )
        if audio_segments:
            audio_total = total_duration(audio_segments)
            if abs(audio_total - video_total) > max(30.0, video_total * 0.02):
                raise HlsError(
                    f"مدة قائمة الصوت {audio_total:.0f} ث تخالف الفيديو "
                    f"{video_total:.0f} ث — يبدو أن الاستجابة مبتورة"
                )

    def _download_subtitle(
        self,
        track,
        folder: Path,
        stem: str,
        window=None,
        shift: float = 0.0,
    ) -> None:
        """ينزّل ترجمة؛ ومع نطاق زمني يقصّها ويزحزح طوابعها لتطابق المقطع."""
        entries = self._segments(track.uri)
        if not entries:
            raise HlsError(f"قائمة الترجمة {track.language} فارغة.")
        vtt_url = entries[0].url
        dest = folder / f"{stem}.{track.language}.vtt"
        if window is None:
            self.fetcher.download_file(vtt_url, dest)
            return
        text = self.fetcher.fetch_text(vtt_url)
        trimmed = trim_vtt(text, window[0], window[1], shift)
        dest.write_text(trimmed, encoding="utf-8")

    def _target_paths(self, item: DownloadItem) -> tuple[Path, str]:
        """مجلد الحفظ واسم الملف النهائي بحسب نوع العنصر."""
        output = self.config.output_dir
        if item.kind in ("episode", "trailer"):
            series = sanitize_filename(item.parent_title)
            folder = output / series
            if item.kind == "trailer":
                stem = f"{series} - إعلان رسمي"
            else:
                stem = f"{series} - S{item.season:02d}E{item.episode:02d}"
        elif item.season is not None and item.episode is not None:
            # حلقة فُتحت برابطها المباشر (عمل مفرد يحمل ترقيماً)
            title = sanitize_filename(item.title)
            folder = output / title
            stem = f"{title} - S{item.season:02d}E{item.episode:02d}"
        else:
            movie = sanitize_filename(item.title)
            folder = output / movie
            stem = movie
        folder.mkdir(parents=True, exist_ok=True)
        return folder, stem

    def _save_images(self, item: DownloadItem, folder: Path) -> None:
        """يحفظ بوستر وصورة بلاط العمل (أفضل جهد، بلا أخطاء قاتلة)."""
        source = item.parent if item.kind in ("episode", "trailer") else item.content
        pairs = (
            ("poster_image", "poster"),
            ("tile_image", "tile"),
            ("vertical_image", "vertical"),
        )
        for key, label in pairs:
            url = (source or {}).get(key)
            if not url:
                continue
            extension = ".jpg"
            for candidate in (".webp", ".png", ".jpeg", ".jpg"):
                if url.lower().split("?")[0].endswith(candidate):
                    extension = candidate
                    break
            target = folder / f"صورة-{label}{extension}"
            if not target.exists():
                if download_image(url, target):
                    self.events.on_log(f"حُفظت الصورة: {target.name}")
