"""واجهة سطر الأوامر — مفيدة للاختبار السريع ولعرض المشروع.

أمثلة:
    python main.py download https://forja.ma/content/biyed-w-khel --list-only
    python main.py download https://forja.ma/content/Moul-Dactylo --quality 720p
    python main.py download https://forja.ma/content/biyed-w-khel --episodes 1,2
"""

import argparse
import sys
from pathlib import Path

from .core import DownloadItem, DownloadJob, JobConfig, JobEvents


class ConsoleEvents(JobEvents):
    """يطبع الأحداث مباشرة إلى الطرفية مع شريط تقدم نصي بسيط."""

    def __init__(self, verbose: bool = True):
        super().__init__()
        self.verbose = verbose
        self._current = ""
        self._last_percent = -1

    def on_resolved(self, content, items):
        print(f"\nالعمل: {content.get('name_short') or content.get('slug')}")
        kinds = {"episode": "حلقة", "movie": "عمل مفرد", "trailer": "إعلان"}
        print(f"النوع: {content.get('type')} | العناصر القابلة للتنزيل: {len(items)}")
        for item in items:
            print(f"  - [{kinds.get(item.kind, item.kind)}] {item.describe()}")
        trailer = DownloadJob.trailer_item(content)
        if trailer:
            print("  - [إعلان] متوفر أيضاً (استعمل --trailer لتنزيله)")

    def on_item_start(self, item, index, total):
        self._current = item.describe()
        self._last_percent = -1
        print(f"\n[{index}/{total}] {self._current}")

    def on_log(self, message):
        if self.verbose:
            print(f"    {message}")

    def on_progress(self, item, done, total):
        if total <= 0:
            return
        percent = int(done * 100 / total)
        if percent != self._last_percent:
            self._last_percent = percent
            filled = percent // 4
            bar = "█" * filled + "░" * (25 - filled)
            sys.stdout.write(f"\r    التقدم |{bar}| {percent:3d}%  ({done}/{total})")
            sys.stdout.flush()
            if percent == 100:
                sys.stdout.write("\n")

    def on_item_done(self, item, path):
        print(f"    ✓ اكتمل: {path}")

    def on_item_error(self, item, error):
        print(f"    ✗ خطأ: {error}")

    def on_done(self, succeeded, failed, cancelled):
        state = "أُلغي" if cancelled else "انتهى"
        print(f"\n{state}: نجح {succeeded} | فشل {failed}")


# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="forja",
        description="أداة تحميل المحتوى من منصة forja.ma (مشروع مدرسي)",
    )
    parser.add_argument("url", help="رابط المحتوى (forja.ma/content/...) أو slug")
    parser.add_argument("--quality", default="best", help="best أو 1080p أو 720p أو 360p أو 180p")
    parser.add_argument("--out", default=None, help="مجلد الحفظ (الافتراضي: Downloads/Forja)")
    parser.add_argument("--subs", default="ar", help="لغات الترجمة مفصولة بفواصل (ar,fr)")
    parser.add_argument("--workers", type=int, default=8, help="عدد التنزيلات المتوازية")
    parser.add_argument("--episodes", default="all", help="'all' أو أرقام حلقات مثل 1,2,5")
    parser.add_argument("--trailer", action="store_true", help="تنزيل الإعلان الرسمي فقط")
    parser.add_argument(
        "--from",
        dest="time_from",
        default=None,
        help="بداية نطاق القص (مم:ثث أو سا:مم:ثث) — بدونه يُحمّل العمل كاملاً",
    )
    parser.add_argument(
        "--to",
        dest="time_to",
        default=None,
        help="نهاية نطاق القص (مم:ثث أو سا:مم:ثث) — بدونه يُحمّل حتى النهاية",
    )
    parser.add_argument(
        "--precise",
        action="store_true",
        help="قص دقيق عند الحدود المطلوبة (إعادة ترميز، أبطأ)",
    )
    parser.add_argument("--list-only", action="store_true", help="عرض العناصر دون تنزيل")
    parser.add_argument("--quiet", action="store_true", help="طباعة أقل تفصيلاً")
    return parser


def main(argv: list | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001 - الطرفيات القديمة
        pass

    # تحليل أوقات القص إن وُجدت
    from .metadata import parse_time_str

    time_start = time_end = None
    try:
        if args.time_from:
            time_start = parse_time_str(args.time_from)
        if args.time_to:
            time_end = parse_time_str(args.time_to)
    except ValueError as error:
        print(f"خطأ في النطاق الزمني: {error}")
        return 2
    if time_start is not None and time_end is not None and time_end <= time_start:
        print("نهاية النطاق يجب أن تكون بعد بدايته.")
        return 2

    config = JobConfig(
        quality=args.quality,
        subtitle_langs=tuple(s.strip() for s in args.subs.split(",") if s.strip()),
        output_dir=Path(args.out) if args.out else None or JobConfig().output_dir,
        workers=args.workers,
        time_start=time_start,
        time_end=time_end,
        precise_cut=args.precise,
    )
    events = ConsoleEvents(verbose=not args.quiet)
    job = DownloadJob(config, events)

    content, items = job.resolve(args.url)

    if args.trailer:
        trailer = DownloadJob.trailer_item(content)
        if not trailer:
            print("لا يتوفر إعلان رسمي لهذا العمل.")
            return 1
        selected = [trailer]
    elif args.episodes.lower() == "all":
        selected = items
    else:
        wanted = set()
        for part in args.episodes.split(","):
            part = part.strip()
            if not part:
                continue
            try:
                wanted.add(int(part))
            except ValueError:
                print(f"رقم حلقة غير مفهوم: {part!r}")
                return 2
        selected = [i for i in items if i.kind == "episode" and i.episode in wanted]
        if not selected:
            print("لم تنطبق أرقام الحلقات المطلوبة على أي عنصر.")
            return 2

    if args.list_only:
        return 0

    job.run(selected)
    return 0
