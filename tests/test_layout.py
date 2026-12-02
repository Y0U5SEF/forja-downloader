"""اختبار التخطيط: السجل وشريط التقدم يظهران دائماً بأحجام معقولة.

يضمن ألا تتكرر مشكلة «المساحة لا تكفي للسجل والتقدم» مهما تضافت أقسام.

يشغَّل يدوياً:  python tests/test_layout.py
"""

import sys
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.gui import ForjaGui

root = tk.Tk()
app = ForjaGui(root)

CASES = [
    # (هندسة، أدنى مقبول للسجل، أدنى مقبول للقائمة)
    ("980x700", 150, 140),
    ("820x560", 100, 110),
]

for geometry, min_log, min_list in CASES:
    root.geometry(geometry)
    root.update_idletasks()
    root.update()

    log_height = app.log_box.winfo_height()
    list_height = app.items_list.winfo_height()
    bar_height = app.progress_bar.winfo_height()
    bar_width = app.progress_bar.winfo_width()
    print(
        f"{geometry}: السجل {log_height}px | القائمة {list_height}px | "
        f"شريط التقدم {bar_width}x{bar_height}px"
    )

    assert log_height >= min_log, (
        f"السجل مختصر جداً ({log_height}px < {min_log}px) عند {geometry}"
    )
    assert list_height >= min_list, (
        f"قائمة العناصر مختصرة جداً ({list_height}px) عند {geometry}"
    )
    assert bar_height >= 12 and bar_width >= 120, (
        f"شريط التقدم غير مرئي ({bar_width}x{bar_height}) عند {geometry}"
    )

print("\nLayout OK: السجل والتقدم مرئيان في كل الأحجام")
root.destroy()
