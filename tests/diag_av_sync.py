"""تشخيص مزامنة الصوت/الصورة: هل يبدأ الملفان بطوابع زمنية مختلفة؟

يشغَّل يدوياً:  python tests/diag_av_sync.py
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


def probe_start(path: Path) -> float | None:
    result = subprocess.run(
        [find_ffmpeg(), "-i", str(path)], capture_output=True, text=True
    )
    match = re.search(r"start: (-?[\d.]+)", result.stderr)
    return float(match.group(1)) if match else None


job = DownloadJob(JobConfig())
content, items = job.resolve("https://forja.ma/content/biyed-w-khel")
episode = items[0]

stream_url = job.client.get_stream_url(episode.content_id)
master = parse_master(job.fetcher.fetch_text(stream_url), stream_url)
variant = pick_variant(master, "360p")

video_segments = job._segments(variant.uri)[:6]
audio_segments = job._segments(master.audios[0].uri)[:6]

work = Path("diag_out")
shutil.rmtree(work, ignore_errors=True)
(work / "parts").mkdir(parents=True)

for index, segment in enumerate(video_segments):
    job.fetcher.download_file(segment.url, work / "parts" / f"v_{index:03d}.ts")
for index, segment in enumerate(audio_segments):
    job.fetcher.download_file(segment.url, work / "parts" / f"a_{index:03d}.ts")

with open(work / "video.ts", "wb") as out:
    for piece in sorted((work / "parts").glob("v_*.ts")):
        out.write(piece.read_bytes())
with open(work / "audio.ts", "wb") as out:
    for piece in sorted((work / "parts").glob("a_*.ts")):
        out.write(piece.read_bytes())

video_start = probe_start(work / "video.ts")
audio_start = probe_start(work / "audio.ts")
print(f"أول طابع زمني في video.ts : {video_start}")
print(f"أول طابع زمني في audio.ts : {audio_start}")
if video_start is not None and audio_start is not None:
    print(f"الفرق بينهما: {video_start - audio_start:+.3f} ثانية")
    if abs(video_start - audio_start) > 0.05:
        print("⚠ يوجد انزياح بين بدء المسارين — وهذا مصدر التفاوت المرصود")
    else:
        print("المساران متطابقان في البدء — مشكلة التزامن من مصدر آخر")
