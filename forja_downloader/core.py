"""تنسيق عملية التنزيل الكاملة: من رابط الصفحة إلى ملفات MP4 منظمة.

المسار الكامل لكل عنصر:
    رابط/معرّف → بيانات من الـ API → رابط البث m3u8 → توكن موقّع →
    تنزيل المقاطع بالتوازي → دمج الفيديو والصوت بـ ffmpeg → MP4 + بيانات وصفية.
"""

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin

from .api import ForjaClient, extract_slug
from .config import DEFAULT_WORKERS, SITE_URL
from .hls import (
    DownloadCancelled,
    HlsError,
    MasterPlaylist,
    SegmentFetcher,
    concat_ts_files,
    parse_master,
    parse_media_playlist,
    pick_variant,
)
from .metadata import build_info, download_image, sanitize_filename, save_info_json
from .mux import mux_to_mp4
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
        if self.kind == "episode" and self.season is not None:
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
            items.append(
                DownloadItem(kind="movie", content=root, parent=None)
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
                season = season_hint or self._int_metadata(child, "season_number") or 1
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
        final_mp4 = folder / f"{stem}.mp4"

        # ---- 1) قوائم الوسائط (المقاطع تُذكر بأسماء نسبية فنطلقها) --- #
        video_segments = self._segments(variant.uri)
        audio_segments = []
        if master.audios:
            audio_segments = self._segments(master.audios[0].uri)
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

        # ---- 2) تنزيل متوازٍ مع تقدم موحد --------------------------- #
        total = len(video_segments) + len(audio_segments) + len(wanted_subs)
        offset = {"value": 0}

        def report(done: int, batch_total: int) -> None:
            self.events.on_progress(item, offset["value"] + done, total)

        try:
            self.fetcher.download_batch(
                video_segments, parts_dir, "video", stop=stop, progress=report
            )
            offset["value"] += len(video_segments)
            if audio_segments:
                self.fetcher.download_batch(
                    audio_segments, parts_dir, "audio", stop=stop, progress=report
                )
                offset["value"] += len(audio_segments)
            for track in wanted_subs:
                if stop is not None and stop.is_set():
                    raise DownloadCancelled()
                self._download_subtitle(track, parts_dir, folder, stem)
                offset["value"] += 1
                self.events.on_progress(item, offset["value"], total)
        except DownloadCancelled:
            raise
        except HlsError:
            raise

        # ---- 3) الدمج والناتج النهائي -------------------------------- #
        video_ts = concat_ts_files(parts_dir, "video", parts_dir / "video.ts")
        audio_ts = None
        if audio_segments:
            audio_ts = concat_ts_files(parts_dir, "audio", parts_dir / "audio.ts")
        self.events.on_log("جارٍ الدمج في MP4 عبر ffmpeg...")
        mux_to_mp4(video_ts, audio_ts, final_mp4)

        # ---- 4) البيانات الوصفية والصور ------------------------------ #
        info = build_info(item, variant, stream_url)
        save_info_json(info, folder)
        if self.config.save_images:
            self._save_images(item, folder)

        # ---- 5) تنظيف ------------------------------------------------ #
        shutil.rmtree(parts_dir, ignore_errors=True)
        return final_mp4

    # ------------------------------------------------------------------ #
    def _segments(self, playlist_url: str) -> list:
        """يجلب قائمة وسائط ويعيد روابط مقاطعها المطلقة."""
        text = self.fetcher.fetch_text(playlist_url)
        return [urljoin(playlist_url, name) for name in parse_media_playlist(text)]

    def _download_subtitle(self, track, parts_dir: Path, folder: Path, stem: str) -> None:
        """ينزّل ملف ترجمة واحد (قائمة m3u8 تحوي ملف vtt)."""
        entries = self._segments(track.uri)
        if not entries:
            raise HlsError(f"قائمة الترجمة {track.language} فارغة.")
        vtt_url = entries[0]
        dest = folder / f"{stem}.{track.language}.vtt"
        self.fetcher.download_file(vtt_url, dest)

    def _target_paths(self, item: DownloadItem) -> tuple[Path, str]:
        """مجلد الحفظ واسم الملف النهائي بحسب نوع العنصر."""
        output = self.config.output_dir
        if item.kind == "episode":
            series = sanitize_filename(item.parent_title)
            folder = output / series
            stem = f"{series} - S{item.season:02d}E{item.episode:02d}"
        elif item.kind == "trailer":
            series = sanitize_filename(item.parent_title)
            folder = output / series
            stem = f"{series} - إعلان رسمي"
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
