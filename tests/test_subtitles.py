"""اختبار سريع لمسار الترجمات وحلقة كاملة (دون تنزيل الفيديو الكامل).

يشغَّل يدوياً:  python tests/test_subtitles.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.api import ForjaClient
from forja_downloader.core import DownloadItem, DownloadJob, JobConfig
from forja_downloader.hls import parse_master, parse_media_playlist
from forja_downloader.tokenizer import TokenManager

client = ForjaClient()
job = DownloadJob(JobConfig())

content, items = job.resolve("https://forja.ma/content/biyed-w-khel")
episode = items[0]
print("الحلقة:", episode.describe(), "| id:", episode.content_id)

# رابط البث عبر الـ API ثم القائمة الرئيسية
stream_url = client.get_stream_url(episode.content_id)
tokens = TokenManager()
import requests

headers = {"User-Agent": "Mozilla/5.0", "Referer": "https://forja.ma/"}
signed = stream_url + "?" + tokens.get_params_for(stream_url)
master_text = requests.get(signed, headers=headers, timeout=30).text
master = parse_master(master_text, stream_url)

print("الجودات:", [v.name for v in master.variants])
print("الترجمات:", [s.language for s in master.subtitles])
print("الصوت:", [a.name for a in master.audios])

# تنزيل ترجمة عربية وفرنسية فقط
out_dir = Path("test_output") / "ترجمات-تجريبية"
for track in master.subtitles:
    if track.language not in ("ar", "fr"):
        continue
    entries = job._segments(track.uri)
    vtt_url = entries[0].url
    out = out_dir / f"الحلقة1.{track.language}.vtt"
    job.fetcher.download_file(vtt_url, out)
    text = out.read_text(encoding="utf-8", errors="replace")
    print(f"{track.language}: نُزّلت {out} ({len(text)} حرفاً) — رأس الملف:")
    print("   " + text.splitlines()[0])
