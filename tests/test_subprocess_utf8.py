"""اختبار انحدار لترميز مخرجات ffmpeg تحت أسماء ملفات عربية.

يجب تشغيله بلا -X utf8 عمداً:  python tests/test_subprocess_utf8.py
(يعيد بيئة المستخدم الحقيقية حيث يقرأ subprocess بترميز cp1252،
وهناك انفجر UnicodeDecodeError بعد اكتمال الفيديو وأظهر فشلاً كاذباً)

قبل الإصلاح: mp4_duration يفجر UnicodeDecodeError على أي اسم عربي.
بعد الإصلاح: كل استدعاءات ffmpeg تقرأ بترميز UTF-8 صريح.
"""

import locale
import shutil
import subprocess
import sys
from pathlib import Path

# طباعتنا نحن تتحمل أي طرفية — المُختبَر هو استدعاءات المكتبة
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.hls import Segment
from forja_downloader.mux import cut_precise, find_ffmpeg, mp4_duration, mux_local_hls

FFMPEG = find_ffmpeg()
print("ترميز الطرفية الافتراضي:", locale.getpreferredencoding(False))
print("ملاحظة: الاختبار صالح في أي بيئة، وهو حاسم عند cp1252")


def run_ffmpeg(*args):
    result = subprocess.run(
        [FFMPEG, *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, f"ffmpeg فشل: {result.stderr[:300]}"


work = Path("test_output") / "مجلد تجريبي بأسماء عربية"
shutil.rmtree(work, ignore_errors=True)
(work / "parts").mkdir(parents=True)

# 1) ملف MP4 باسم عربي ثم قياس مدته (هنا كان الانفجار)
arabic_mp4 = work / "فيديو تجريبي عربي.mp4"
run_ffmpeg(
    "-y", "-loglevel", "error",
    "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=1",
    "-c:v", "libx264", "-preset", "veryfast", str(arabic_mp4),
)
duration = mp4_duration(arabic_mp4)
print(f"مدة mp4_duration لملف عربي الاسم: {duration}")
assert duration is not None and abs(duration - 1.0) < 0.5
print("✓ mp4_duration يقرأ مخرجات ffmpeg بلا انفجار ترميز")

# 2) دمج قوائم محلية من مقاطع داخل مجلد عربي إلى مخرج عربي الاسم
segments = []
for index in range(2):
    segment_file = work / "parts" / f"video_{index:05d}.ts"
    run_ffmpeg(
        "-y", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=green:s=320x180:d=2",
        "-c:v", "libx264", "-preset", "veryfast",
        "-f", "mpegts", str(segment_file),
    )
    segments.append(Segment(url=f"https://example/segment{index}.ts", duration=2.0))

merged = work / "الناتج المدموج عربي.mp4"
mux_local_hls(work / "parts", segments, None, merged, variant=None)
duration = mp4_duration(merged)
print(f"مدة المدموج باسم عربي: {duration}")
assert duration is not None and abs(duration - 4.0) < 0.6
print("✓ mux_local_hls يعمل بمسارات عربية كاملة")

# 3) قص دقيق بمخرج عربي الاسم أيضاً
cut = work / "المقطع المقصوص عربي.mp4"
cut_precise(merged, cut, offset=1.0, duration=1.5)
duration = mp4_duration(cut)
print(f"مدة المقصوص باسم عربي: {duration}")
assert duration is not None and 1.0 <= duration <= 2.0
print("✓ cut_precise يعمل بمسارات عربية")

shutil.rmtree(work, ignore_errors=True)
print("\nSubprocessUTF8 OK: كل استدعاءات ffmpeg تحت الأسماء العربية سليمة")
