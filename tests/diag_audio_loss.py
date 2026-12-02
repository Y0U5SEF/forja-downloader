"""عزل الخطوة التي يضيع فيها الصوت: الدمج المحلي أم القص الدقيق؟

يشغَّل يدوياً:  python tests/diag_audio_loss.py
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.core import DownloadJob, JobConfig, JobEvents
from forja_downloader.hls import parse_master, pick_variant
from forja_downloader.mux import cut_precise, find_ffmpeg, mux_local_hls
from forja_downloader.hls import segment_file_name


class Events(JobEvents):
    def on_log(self, message):
        print(f"    {message}")


def probe_streams(path: Path):
    result = subprocess.run(
        [find_ffmpeg(), "-hide_banner", "-i", str(path)],
        capture_output=True, text=True,
    )
    return [
        line.strip() for line in result.stderr.splitlines()
        if "Stream #" in line
    ]


job = DownloadJob(JobConfig(), Events())
stream_url = job.client.get_stream_url(14755)
master = parse_master(job.fetcher.fetch_text(stream_url), stream_url)
variant = pick_variant(master, "180p")
video_segments = job._segments(variant.uri)[:2]
audio_segments = job._segments(master.audios[0].uri)[:2]

parts = Path("diag_audio_parts")
shutil.rmtree(parts, ignore_errors=True)
parts.mkdir()
for index, segment in enumerate(video_segments):
    job.fetcher.download_file(segment.url, parts / segment_file_name("video", index, segment.url))
for index, segment in enumerate(audio_segments):
    job.fetcher.download_file(segment.url, parts / segment_file_name("audio", index, segment.url))
print("downloaded:", [p.name for p in sorted(parts.glob("*.ts"))])

# الخطوة 1: الدمج المحلي
merged = parts / "merged.mp4"
mux_local_hls(parts, video_segments, audio_segments, merged)
print("\n--- مجرى ملف الدمج merged.mp4 ---")
for line in probe_streams(merged):
    print("   ", line)

# الخطوة 2: القص الدقيق
cut = parts / "cut.mp4"
cut_precise(merged, cut, offset=2.0, duration=5.0)
print("\n--- مجرى ملف القص cut.mp4 ---")
for line in probe_streams(cut):
    print("   ", line)
