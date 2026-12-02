"""قياس مدد مصادر كل حلقات «ساعة في الجحيم» لمطابقتها بملف المستخدم.

يشغَّل يدوياً:  python tests/diag_show_durations.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.core import DownloadJob, JobConfig, JobEvents
from forja_downloader.hls import parse_master, pick_variant

job = DownloadJob(JobConfig(), JobEvents())
content, items = job.resolve("urcnlrlyaunuvkpurdcpairblhclrjlsihmaetsf")

USER_FILE_DURATION = 2535.04  # ملف المستخدم: ساعة في الجحيم - S02E04.mp4

header = f"{'العنوان':<42} {'id':>6} {'مدة المصدر':>10}"
print(header)
matches = []
for item in items:
    stream_url = job.client.get_stream_url(item.content_id)
    master = parse_master(job.fetcher.fetch_text(stream_url), stream_url)
    segments = job._segments(pick_variant(master, "180p").uri)
    total = sum(segment.duration for segment in segments)
    marker = ""
    if abs(total - USER_FILE_DURATION) < 3:
        marker = "  <<<< مطابق لملف المستخدم"
        matches.append(item)
    print(f"{item.title[:40]:<42} {item.content_id:>6} {total:>8.1f}s{marker}")

print()
if matches:
    print("ملف المستخدم على الأرجح حلقة كاملة سليمة:", matches[0].title)
else:
    print("لا توجد حلقة مدتها 2535 ثانية → ملف المستخدم مبتور (~4 دقائق مفقودة)")
