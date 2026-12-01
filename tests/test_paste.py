"""اختبار اللصق في حقل الرابط بكل الطرق.

ملاحظة منهجية: محاكاة ضغطات المفاتيح عبر event_generate لا تُسلَّم في بيئة
بلا تركيز نظام حقيقي (أثبتناه في tests/diag_event_generate.py)، لذا نختبر:
  1) المنطق نفسه باستدعاء مباشر بحدث مزيّف يحاكي التخطيط العربي
  2) تسجيل كل الروابط هيكلياً (bind/bind_all)

يشغَّل يدوياً:  python tests/test_paste.py
"""

import sys
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forja_downloader.gui import ForjaGui

root = tk.Tk()
app = ForjaGui(root)

URL = "https://forja.ma/content/biyed-w-khel"


class FakeEvent:
    """حدث مزيّف يحاكي ضغطة مفتاح: keycode=رمز المفتاح الفيزيائي على ويندوز."""

    def __init__(self, keycode, keysym):
        self.keycode = keycode
        self.keysym = keysym


# ضع رابطاً في الحافظة (كما لو نسخه المستخدم من المتصفح — مع فراغات محيطة)
root.clipboard_clear()
root.clipboard_append("  " + URL + "\n")

# 1) استدعاء مباشر — ما يفعله زر اللصق
app.link_var.set("")
app._paste_from_clipboard()
assert app.link_var.get() == URL, f"اللصق المباشر فشل: {app.link_var.get()!r}"
print("✓ الزر/الدالة المباشرة تلصق وتحذف الفراغات")

# 2) محاكاة تخطيط لوحة مفاتيح عربي: keysym عربي لكن المفتاح الفيزيائي V (86)
app.link_var.set("")
result = app._on_ctrl_keypress(FakeEvent(keycode=86, keysym="ي"))
root.update()
assert app.link_var.get() == URL, "اللصق عبر keycode=86 (تخطيط عربي) فشل"
assert result == "break", "المعالج لم يوقف انتشار الحدث"
print("✓ Ctrl+V يعمل مع التخطيط العربي (عبر keycode الفيزيائي)")

# 3) مفتاح آخر (A=65) يجب ألا يلتصق ولا يعطل بقية الاختصارات
app.link_var.set("النص-الموجود")
result = app._on_ctrl_keypress(FakeEvent(keycode=65, keysym="a"))
root.update()
assert app.link_var.get() == "النص-الموجود", "Ctrl+A عدّل النص خطأً"
assert result is None, "Ctrl+A يجب ألا يوقف انتشار الحدث"
print("✓ بقية اختصارات Ctrl (مثل A) تعمل كالمعتاد")

# 4) كل الروابط مسجلة هيكلياً
assert app.link_entry.bind("<Control-v>"), "ربط <Control-v> غير مسجل"
assert app.link_entry.bind("<Control-V>"), "ربط <Control-V> غير مسجل"
assert app.link_entry.bind("<Shift-Insert>"), "ربط <Shift-Insert> غير مسجل"
assert app.link_entry.bind("<Control-KeyPress>"), "ربط <Control-KeyPress> غير مسجل"
assert app.root.bind_all("<Control-v>"), "bind_all غير مسجل"
print("✓ كل الروابط مسجلة (v/V/Shift+Insert/Control-KeyPress + bind_all)")

# 5) زر الواجهة نفسه
app.link_var.set("")
app.paste_button.invoke()
root.update()
assert app.link_var.get() == URL, "زر اللصق فشل"
print("✓ زر 📥 لصق يعمل")

print("\nPaste OK: كل طرق اللصق مختبرة")
root.destroy()
