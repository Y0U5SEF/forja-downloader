"""اختبار ميزة النطاق الزمني: حساب النوافذ + قص الترجمات + تنزيل حقيقي.

يشغَّل يدوياً:  python tests/test_time_range.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.hls import HlsError, Segment, parse_media_playlist, select_window
from forja_downloader.metadata import (
    format_hms,
    parse_time_str,
    trim_vtt,
)
from forja_downloader.core import DownloadJob, JobConfig, JobEvents

print("=== 1) حساب نافذة القص على مقاطع تركيبية ===")
# 10 مقاطع كل واحد 8 ثوانٍ → المجموع 80 ثانية
segments = [Segment(url=f"https://x/s{i:03d}.ts", duration=8.0) for i in range(10)]

# نافذة [30, 50] → المقاطع 3..6 (تغطي 24-56)
chosen, actual_start, actual_end = select_window(segments, 30, 50)
assert [s.url[-7:-3] for s in chosen] == ["s003", "s004", "s005", "s006"], chosen
assert actual_start == 24.0 and actual_end == 56.0
print(f"✓ [30,50] → مقاطع {len(chosen)} تغطي [{format_hms(actual_start)}, {format_hms(actual_end)}]")

# من 30 حتى النهاية
chosen, a, b = select_window(segments, 30, None)
assert len(chosen) == 7 and a == 24.0 and b == 80.0
print("✓ [30, النهاية] → 7 مقاطع")

# نطاق خارج المدة → خطأ واضح
try:
    select_window(segments, 100, 120)
    raise AssertionError("كان يجب أن يرفض نطاقاً خارج المدة")
except HlsError as error:
    print(f"✓ رفض نطاق خارج المدة برسالة واضحة: {error}")

print("\n=== 2) تحليل صيغ الوقت ===")
assert parse_time_str("90") == 90
assert parse_time_str("10:30") == 630
assert parse_time_str("1:10:30") == 4230
assert format_hms(4230) == "01:10:30"
try:
    parse_time_str("abc")
    raise AssertionError("كان يجب رفض صيغة غير رقمية")
except ValueError:
    print("✓ parse_time_str يقبل 90 / مم:ثث / سا:مم:ثث ويرفض غير الصالح")

print("\n=== 3) قص ملف ترجمة WebVTT ===")
sample_vtt = (
    "WEBVTT\n\n"
    "00:00:10.000 --> 00:00:14.000\n"
    "جملة داخل النافذة\n\n"
    "00:00:20.000 --> 00:00:24.000\n"
    "جملة عند حافة النافذة\n\n"
    "01:00:00.000 --> 01:00:05.000\n"
    "جملة بعيدة تماماً\n\n"
)
# نافذة [60, 90] ثانية وإزاحة 56 (وضع حدود المقاطع)
# كل الجمل في العينة (10s و20s و1h) خارج هذه النافذة → تُحذف جميعها
trimmed = trim_vtt(sample_vtt, 60, 90, 56)
assert "جملة داخل النافذة" not in trimmed
assert "جملة عند حافة النافذة" not in trimmed
assert "جملة بعيدة تماماً" not in trimmed
print("✓ trim_vtt يحذف الجمل خارج النافذة")

# نافذة تحتوي الجملة الثانية مع إزاحة
trimmed2 = trim_vtt(sample_vtt, 18, 26, 16)
assert "جملة عند حافة النافذة" in trimmed2
assert "00:00:04.000 --> 00:00:08.000" in trimmed2  # 20-16=4 و24-16=8
print("✓ trim_vtt يزحزح الطوابع لتزامن المقطع")

print("\n=== 4) تنزيل حقيقي: مقطع من الحلقة 1 [00:30 → 01:30] ===")


class QuietEvents(JobEvents):
    def on_log(self, message):
        print(f"    {message}")


config = JobConfig(
    quality="360p",
    subtitle_langs=("ar",),
    output_dir=Path("test_output"),
    time_start=30.0,
    time_end=90.0,
)
job = DownloadJob(config, QuietEvents())
content, items = job.resolve("https://forja.ma/content/biyed-w-khel")
episode = items[0]
final_path = job.download_item(episode)
assert final_path.exists()
print("الناتج:", final_path.name)

import re
import subprocess

from forja_downloader.mux import find_ffmpeg

probe = subprocess.run(
    [find_ffmpeg(), "-i", str(final_path)],
    capture_output=True,
    text=True,
)
match = re.search(r"Duration: (\d+):(\d+):(\d+)", probe.stderr)
duration = int(match.group(1)) * 3600 + int(match.group(2)) * 60 + int(match.group(3))
print(f"مدة المقطع الناتج: {duration} ثانية (المطلوب [30,90] على شبكة 8 ثوانٍ)")
# النافذة الفعلية [24, 96] → 72 ثانية
assert 56 <= duration <= 80, "مدة الناتج خارج التوقع"

vtt = final_path.parent / (
    final_path.stem + ".ar.vtt"
)
assert vtt.exists(), "الترجمة المقصوصة غير موجودة"
vtt_text = vtt.read_text(encoding="utf-8")
assert vtt_text.startswith("WEBVTT")
print("✓ التنزيل الجزئي الحقيقي يعمل: فيديو بمدة صحيحة + ترجمة مقصوصة متزامنة")

print("\nTimeRange OK: كل اختبارات النطاق الزمني نجحت")
