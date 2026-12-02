"""فحص طوابع المقاطع لعمل على مضيف prod: هل يبدأ كل مقطع من الصفر؟

يشغَّل يدوياً:  python tests/diag_prod_segments.py
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.core import DownloadJob, JobConfig
from forja_downloader.hls import parse_master, pick_variant
from forja_downloader.mux import find_ffmpeg


def probe(path: Path) -> tuple[float | None, float | None]:
    result = subprocess.run(
        [find_ffmpeg(), "-hide_banner", "-i", str(path)],
        capture_output=True, text=True,
    )
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+), start: (-?[\d.]+)", result.stderr)
    if not match:
        return None, None
    duration = (
        int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))
    )
    return duration, float(match.group(4))


job = DownloadJob(JobConfig())
# الحلقة نفسها التي نزّلها المستخدم (id=14755 من info.json)
stream_url = job.client.get_stream_url(14755)
print("رابط البث:", stream_url)

master = parse_master(job.fetcher.fetch_text(stream_url), stream_url)
variant = pick_variant(master, "360p")
video_segments = job._segments(variant.uri)
audio_segments = job._segments(master.audios[0].uri)
print(f"عدد مقاطع الفيديو: {len(video_segments)} | الصوت: {len(audio_segments)}")

work = Path("diag_prod")
shutil.rmtree(work, ignore_errors=True)
work.mkdir()

for index in (0, 1, 2):
    job.fetcher.download_file(video_segments[index].url, work / f"v{index}.ts")
    job.fetcher.download_file(audio_segments[index].url, work / f"a{index}.ts")

print("\nمقطع فيديو | المدة | أول طابع زمني")
for index in (0, 1, 2):
    duration, start = probe(work / f"v{index}.ts")
    print(f"  v{index}.ts | {duration} | {start}")

print("\nمقطع صوت | المدة | أول طابع زمني")
for index in (0, 1, 2):
    duration, start = probe(work / f"a{index}.ts")
    print(f"  a{index}.ts | {duration} | {start}")

# ماذا يحدث عند الدمج الثنائي (طريقتنا الحالية)؟
with open(work / "video.ts", "wb") as out:
    for piece in sorted(work.glob("v*.ts")):
        out.write(piece.read_bytes())
duration, start = probe(work / "video.ts")
print(f"\nالملف المدمج ثنائياً video.ts: المدة={duration} البدء={start}")
if duration is not None and duration < 20:
    print("⚠⚠ الدمج الثنائي يهدم الطوابع: الملف المدمج يقفز للخلف عند كل مقطع!")
