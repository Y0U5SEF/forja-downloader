"""تشخيص: هل event_generate يسلّم أحداث المفاتيح للعنصر المركّز؟"""

import tkinter as tk

root = tk.Tk()
entry = tk.Entry(root)
entry.pack(fill="x")
fired = []

def handler(_event):
    fired.append("called")
    return "break"

entry.bind("<Control-v>", handler)
root.update()
entry.focus_set()
root.update()
print("has focus:", root.focus_displayof() is entry)

entry.event_generate("<Control-v>")
root.update()
print("fired:", fired)

# جرّب أيضاً بالتسليم للنافذة الجذرية
root.bind_all("<Control-v>", handler)
fired.clear()
root.update()
root.event_generate("<Control-v>")
root.update()
print("fired on root:", fired)
root.destroy()
