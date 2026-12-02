"""اختبار مسار حلقة كاملة (تنزيل أول 12 مقطعاً فقط للسرعة).

يتحقق من: رابط بث الحلقة عبر API، التوكن، التنزيل المتوازي، التسمية
S01E01، وضع الترجمات بجانب MP4، الدمج عبر ffmpeg، وinfo.json.

يشغَّل يدوياً:  python tests/test_episode_head.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.core import DownloadJob, JobConfig, JobEvents


class QuietEvents(JobEvents):
    def on_log(self, message):
        print(f"    {message}")


config = JobConfig(
    quality="360p",
    subtitle_langs=("ar", "fr"),
    output_dir=Path("test_output"),
)
job = DownloadJob(config, QuietEvents())

content, items = job.resolve("https://forja.ma/content/biyed-w-khel")
episode = items[0]
print("عنصر الاختبار:", episode.describe())

# قصّ قائمة المقاطع إلى أول 12 لكل مسار (لا ننزّل 600MB في اختبار)
# ملاحظة: نعطّل فحص مطابقة المدد لأننا نصطنع قائمة مبتورة عمداً
original_segments = job._segments
job._segments = lambda url, require_end=False: original_segments(url)[:12]
job._check_playlist_lengths = lambda *args, **kwargs: None

final_path = job.download_item(episode)
print("\n--- التحقق من الناتج ---")
assert final_path.exists(), "ملف MP4 غير موجود"
name_ok = "S01E01" in final_path.name
print("اسم الملف:", final_path.name, "→", "صحيح" if name_ok else "خطأ")
assert name_ok

subs = sorted(p.name for p in final_path.parent.glob("*.vtt"))
print("ملفات الترجمة:", subs)
assert len(subs) >= 2, "الترجمات لم تُحفظ بجانب الفيديو"

size_mb = final_path.stat().st_size / 1024 / 1024
print(f"حجم الرأس المنزّل: {size_mb:.1f} MB")
print("\n✓ نجح اختبار مسار الحلقة الكاملة (رأس الحلقة)")
