"""قياس دقيق لمزامنة الصوت/الصورة — النسخة المصححة.

يأخذ سطر التقدم الأخير (لا الأول) ويقارن مع مجاميع EXTINF للمصدر.

يشغَّل يدوياً:  python tests/measure_av2.py <mp4>
"""

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.core import DownloadJob, JobConfig
from forja_downloader.hls import parse_master, pick_variant
from forja_downloader.mux import find_ffmpeg

FFMPEG = find_ffmpeg()


def decoded_end(path: Path, selector: str) -> float | None:
    """نهاية الوقت المفكوك فعليا لمسار واحد (آخر سطر تقدم)."""
    result = subprocess.run(
        [FFMPEG, "-hide_banner", "-nostats", "-i", str(path),
         "-map", selector, "-f", "null", "-"],
        capture_output=True, text=True,
    )
    matches = re.findall(r"time=(\d+):(\d+):(\d+\.\d+)", result.stderr)
    if not matches:
        return None
    h, m, s = matches[-1]
    return int(h) * 3600 + int(m) * 60 + float(s)


def playlist_stats(segments) -> tuple[int, float]:
    return len(segments), sum(seg.duration for seg in segments)


target = Path(sys.argv[1])
print(f"=== {target.name} ===")

container = subprocess.run(
    [FFMPEG, "-hide_banner", "-i", str(target)], capture_output=True, text=True
)
match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", container.stderr)
if match:
    total = int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))
    print(f"مدة الحاوية: {total:.2f} ثانية")

video_end = decoded_end(target, "0:v:0")
audio_end = decoded_end(target, "0:a:0")
print(f"نهاية فك الفيديو الفعلية: {video_end}")
print(f"نهاية فك الصوت الفعلية : {audio_end}")
if video_end and audio_end:
    print(f"فرق المسارين: {video_end - audio_end:+.2f} ثانية")

# المدد المعلنة في المصدر لنفس الحلقة (id=14755 من info.json)
job = DownloadJob(JobConfig())
stream_url = job.client.get_stream_url(14755)
master = parse_master(job.fetcher.fetch_text(stream_url), stream_url)
variant = pick_variant(master, "360p")
v_count, v_total = playlist_stats(job._segments(variant.uri))
a_count, a_total = playlist_stats(job._segments(master.audios[0].uri))
print(f"\nالمصدر: فيديو {v_count} مقطعا مجموعها {v_total:.1f} ثانية")
print(f"المصدر: صوت  {a_count} مقطعا مجموعها {a_total:.1f} ثانية")
print(f"فرق المجاميع المصدرية: {v_total - a_total:+.1f} ثانية")
