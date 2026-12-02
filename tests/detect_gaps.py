"""كاشف الفجوات الزمنية داخل MP4: أين تقفز الطوابع وما مقدار كل قفزة؟

يشغَّل يدوياً:  python tests/detect_gaps.py <mp4>
"""

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.mux import find_ffmpeg

FFMPEG = find_ffmpeg()

path = Path(sys.argv[1])

# showinfo يطبع Pts لكل إطار فيديو (timebase 1/90000)
process = subprocess.Popen(
    [FFMPEG, "-hide_banner", "-nostats",
     "-i", str(path), "-map", "0:v:0",
     "-vf", "showinfo", "-f", "null", "-"],
    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
)
pts_re = re.compile(r"pts:([\d]+)\s+pts_time:([\d.]+)")
prev = None
gaps = []
count = 0
for line in process.stderr:
    match = pts_re.search(line)
    if not match:
        continue
    count += 1
    pts_time = float(match.group(2))
    if prev is not None:
        jump = pts_time - prev
        if jump > 1.5:  # إطار كل 40ms عادة — أي قفزة أكبر من 1.5 ثانية فجوة
            gaps.append((prev, pts_time, jump))
    prev = pts_time
process.wait()

print(f"إطارات الفيديو المفحوصة: {count}")
print(f"عدد الفجوات: {len(gaps)} | مجموعها: {sum(g[2] for g in gaps):.2f} ثانية")
for start, end, jump in gaps:
    print(f"  فجوة من {start:.2f}s إلى {end:.2f}s (مقدارها {jump:.2f}s)")
