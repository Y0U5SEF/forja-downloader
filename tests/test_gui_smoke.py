"""اختبار دخاني للواجهة الرسومية: البناء + ضخ أحداث وهمية + معالجتها.

يشغَّل يدوياً:  python tests/test_gui_smoke.py
"""

import queue
import sys
import tkinter as tk
import tkinter.messagebox as messagebox_stub
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# نضخ حدث done ناجحاً فيفتح التطبيق messagebox احتفالياً —
# في بيئة اختبار بلا مستخدم نضغطها، نعطّل النوافذ الحوارية كلياً
messagebox_stub.showinfo = lambda *a, **k: None
messagebox_stub.showwarning = lambda *a, **k: None
messagebox_stub.showerror = lambda *a, **k: None

from forja_downloader import gui as gui_module  # بعد التعطيل

# messagebox مستورد داخل gui.py بالاسم — نعطّله في مرجعه الفعلي أيضاً
gui_module.messagebox = messagebox_stub

from forja_downloader.gui import ForjaGui

root = tk.Tk()
app = ForjaGui(root)

# نستبدل طابور الأحداث بطابور محلي نضخ فيه أحداثاً وهمية
q = queue.Queue()
app.events_queue = q


class FakeItem:
    kind = "episode"

    def describe(self):
        return "S01E01 — تجربة"


fake_content = {
    "name_short": "بيض وكحل",
    "slug": "biyed-w-khel",
    "description_short": "مسلسل مغربي",
    "trailer_stream_url": "https://example/y.m3u8",
    "tile_image": None,
}

q.put(("resolved", {"content": fake_content, "items": [FakeItem()]}))
q.put(("item_start", {"item": FakeItem(), "index": 1, "total": 2}))
q.put(("progress", {"item": FakeItem(), "done": 5, "total": 10}))
q.put(("log", {"message": "رسالة تجريبية"}))
q.put(("item_done", {"item": FakeItem(), "path": Path("out.mp4")}))
q.put(("done", {"succeeded": 1, "failed": 0, "cancelled": False}))

for _ in range(15):
    root.update()

assert "S01E01" in app.items_list.get(0), "ملء القائمة فشل"
assert app.progress_bar["value"] == 100, "شريط التقدم فشل"
assert "اكتمل" in app.progress_label["text"], "نص الحالة فشل"

print("GUI OK: البناء + معالجة الأحداث + القائمة + التقدم — تعمل جميعاً")
root.destroy()
