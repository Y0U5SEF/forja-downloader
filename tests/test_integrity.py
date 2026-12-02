"""اختبار طبقات سلامة الناتج: فحص بايت المزامنة، تحقق العدد، تحقق المدة،
وإصلاح ترقيم المواسم من بيانات المنصة.

يشغَّل يدوياً:  python tests/test_integrity.py
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.hls import HlsError, Segment, SegmentFetcher, concat_ts_files
from forja_downloader.tokenizer import TokenManager

print("=== 1) فحص بايت مزامنة MPEG-TS (0x47) ===")
fetcher = SegmentFetcher(TokenManager())
work = Path("test_output") / "integrity_parts"
shutil.rmtree(work, ignore_errors=True)
work.mkdir(parents=True)

good = work / "good.ts"
good.write_bytes(b"\x47" + b"\x13" * 400)
fetcher._verify_ts_sync(good, "https://x/good.ts", good)
print("✓ ملف TS سليم يُقبل")

bad = work / "bad.ts"
bad.write_bytes(b"<html>403 Forbidden</html>")
try:
    fetcher._verify_ts_sync(bad, "https://x/bad.ts", bad)
    raise AssertionError("كان يجب رفض ملف HTML باسم .ts")
except HlsError as error:
    print(f"✓ ملف دخيل يُرفض برسالة واضحة: {str(error)[:60]}...")

non_ts = work / "sub.vtt"
non_ts.write_bytes(b"WEBVTT\n")
fetcher._verify_ts_sync(non_ts, "https://x/sub.vtt", non_ts)
print("✓ ملفات غير TS (مثل الترجمات) لا تخضع للفحص")

print("\n=== 2) تحقق عدد المقاطع عند الدمج ===")
segs = [Segment(url=f"https://x/s{i}.ts", duration=8.0) for i in range(5)]
for i in range(5):
    (work / f"video_{i:05d}.ts").write_bytes(b"\x47" + b"\x00" * 100)
concat_ts_files(work, "video", work / "video.ts", expected_count=5)
print("✓ العدد المطابق يمر")

(work / "video_00004.ts").unlink()
try:
    concat_ts_files(work, "video", work / "video2.ts", expected_count=5)
    raise AssertionError("كان يجب رفض نقص ملفات")
except HlsError as error:
    print(f"✓ النقص يُكتشف قبل إنتاج ملف تالف: {str(error)[:60]}...")

print("\n=== 3) ترقيم المواسم من بيانات المنصة (مساران) ===")
from forja_downloader.core import DownloadJob, JobConfig, JobEvents


class Events(JobEvents):
    def on_log(self, message):
        pass


job = DownloadJob(JobConfig(), Events())

# المسار أ: رابط الحلقة المباشر — بياناته تحمل رقم الحلقة دون موسم
# (وهذا ما تقدمه المنصة فعلاً لهذه الصفحة) فتكون التسمية بالعنوان
_, direct_items = job.resolve("une-heure-en-enfer-tobus-97")
target = direct_items[0]
print("مباشر:", target.describe())
assert target.episode == 4, f"رقم الحلقة مفقود: {target.episode!r}"
assert target.season is None, "الصفحة المباشرة لا تحمل موسماً أصلاً"
print("✓ الرابط المباشر: رقم الحلقة من بيانات المنصة (الموسم غائب كما هي)")

# المسار ب: شجرة المسلسل — الترقيم من البيانات المضمّنة فيها
content, series_items = job.resolve("urcnlrlyaunuvkpurdcpairblhclrjlsihmaetsf")
series_target = next(i for i in series_items if i.content_id == 14755)
print("من شجرة المسلسل:", series_target.describe())
assert series_target.season is not None, "بيانات الموسم المضمّنة ضائعة"
assert series_target.describe().startswith("S"), "التسمية لا تعكس الترقيم"
print("✓ من شجرة المسلسل: الترقيم من بيانات المنصة المضمّنة لا من ترتيب القائمة")

print("\n=== 4) قص دقيق حقيقي مع تحقق التزامن بين المسارين ===")
config = JobConfig(
    quality="180p",
    subtitle_langs=(),
    output_dir=Path("test_output"),
    time_start=1840.0,   # 30:40
    time_end=1847.0,     # 30:47
    precise_cut=True,
)
ranged_job = DownloadJob(config, Events())
_, items = ranged_job.resolve("https://forja.ma/content/une-heure-en-enfer-tobus-97")
ranged_ep = next(i for i in items if i.content_id == 14755)
out = ranged_job.download_item(ranged_ep)
print("الناتج:", out.name)

from forja_downloader.mux import mp4_duration

duration = mp4_duration(out)
print(f"المدة الفعلية: {duration:.2f} ثانية (المطلوب 7 ثوانٍ دقيقة)")
assert 6.0 <= duration <= 8.5, "مدة القص الدقيق خارج التوقع"


def first_pts(path: Path, selector: str, filter_args: list) -> float | None:
    """أول طابع زمني لمسار واحد داخل الملف (عبر showinfo/ashowinfo)."""
    proc = subprocess.run(
        [find_ffmpeg(), "-hide_banner", "-nostats", "-i", str(path),
         "-map", selector, *filter_args, "-f", "null", "-"],
        capture_output=True, text=True,
    )
    match = re.search(r"pts_time:(-?[\d.]+)", proc.stderr)
    return float(match.group(1)) if match else None


from forja_downloader.mux import find_ffmpeg

video_pts = first_pts(out, "0:v:0", ["-vf", "showinfo"])
audio_pts = first_pts(out, "0:a:0", ["-af", "ashowinfo"])
print(f"أول طابع للفيديو: {video_pts} | للصوت: {audio_pts}")
assert video_pts is not None and audio_pts is not None, "تعذر قراءة الطوابع"
offset = abs(video_pts - audio_pts)
print(f"الإزاحة بين المسارين: {offset:.3f} ثانية")
assert offset < 0.5, f"⚠ انزياح صوت/صورة {offset:.2f} ثانية — عطل التزامن!"

print("\nIntegrity OK: كل طبقات السلامة والتزامن تعمل")
