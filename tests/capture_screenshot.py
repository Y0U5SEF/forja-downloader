"""التقاط لقطة شاشة حقيقية للواجهة لصفحة GitHub.

يشغَّل يدوياً:  python tests/capture_screenshot.py
تفتح النافذة، تجلب عملاً حقيقياً، ثم تحفظ لقطة في docs/screenshot.png
"""

import ctypes
import sys
import time
from pathlib import Path

# إدراك DPI أولاً (قبل إنشاء أي نافذة) كي تتطابق إحداثيات Tk مع بكسلات الشاشة
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import tkinter as tk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.core import DownloadJob, JobConfig
from forja_downloader.gui import ForjaGui

root = tk.Tk()
app = ForjaGui(root)

# اجلب عملاً حقيقياً واملأ الواجهة به كما يفعل المستخدم
app.link_var.set("https://forja.ma/content/biyed-w-khel")
job = DownloadJob(JobConfig())
content, items = job.resolve("https://forja.ma/content/biyed-w-khel")
app._on_resolved(content, items)

# اضخ الأحداث حتى تكتمل صورة البوستر (مهلة 10 ثوانٍ)
deadline = time.time() + 10
while app.poster_photo is None and time.time() < deadline:
    root.update()
    time.sleep(0.05)
for _ in range(20):  # استقرار أخير
    root.update()
    time.sleep(0.03)
print("poster loaded:", app.poster_photo is not None)
root.attributes("-topmost", True)
root.update()

x, y = root.winfo_rootx(), root.winfo_rooty()
width, height = root.winfo_width(), root.winfo_height()
print(f"window at ({x},{y}) size {width}x{height}")

from PIL import ImageGrab

shot = ImageGrab.grab(bbox=(x, y, x + width, y + height))
out = Path(__file__).resolve().parents[1] / "docs" / "screenshot.png"
shot.save(out)
print("saved:", out, f"({out.stat().st_size // 1024} KB, {shot.width}x{shot.height})")
root.destroy()
