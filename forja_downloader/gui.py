"""الواجهة الرسومية لـ Forja Downloader (Tkinter)."""

import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
from pathlib import Path

from .core import DownloadItem, DownloadJob, JobConfig, JobEvents
from .metadata import download_image

QUALITY_CHOICES = [
    ("الأفضل (أعلى جودة)", "best"),
    ("1080p", "1080p"),
    ("720p", "720p"),
    ("360p", "360p"),
    ("180p", "180p"),
]

SUBTITLE_LABELS = [
    ("العربية", "ar"),
    ("الفرنسية", "fr"),
    ("الإنجليزية", "en"),
    ("الإسبانية", "es"),
    ("الألمانية", "de"),
    ("الإيطالية", "it"),
    ("الهولندية", "nl"),
    ("الأمازيغية", "tzm"),
]


class GuiEvents(JobEvents):
    """يحوّل أحداث التنزيل إلى رسائل في طابور تستهلكه حلقة الواجهة."""

    def __init__(self, sink: queue.Queue):
        self.sink = sink

    def _put(self, kind, **payload):
        self.sink.put((kind, payload))

    def on_resolved(self, content, items):
        self._put("resolved", content=content, items=items)

    def on_item_start(self, item, index, total):
        self._put("item_start", item=item, index=index, total=total)

    def on_log(self, message):
        self._put("log", message=message)

    def on_progress(self, item, done, total):
        self._put("progress", item=item, done=done, total=total)

    def on_item_done(self, item, path):
        self._put("item_done", item=item, path=path)

    def on_item_error(self, item, error):
        self._put("item_error", item=item, error=error)

    def on_done(self, succeeded, failed, cancelled):
        self._put("done", succeeded=succeeded, failed=failed, cancelled=cancelled)


class ForjaGui:
    """النافذة الرئيسية."""

    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("Forja Downloader — أداة تحميل محتوى منصة فرجة")
        root.geometry("980x700")
        root.minsize(820, 560)

        self.events_queue: queue.Queue = queue.Queue()
        self.items: list[DownloadItem] = []
        self.content: dict | None = None
        self.stop_flag = threading.Event()
        self.job: DownloadJob | None = None
        self.worker: threading.Thread | None = None
        self.poster_photo = None  # إبقاء مرجع الصورة حياً

        self._build_ui()
        self.root.after(80, self._drain_queue)

    # ================================================================== #
    # بناء الواجهة
    # ================================================================== #

    def _build_ui(self):
        # بنية شبكية من خمسة صفوف، توزيع المساحة فيها محسوم:
        # 0 شريط علوي | 1 معلومات | 2 المحتوى (يتمدد) | 3 أزرار+تقدم | 4 السجل (يتمدد)
        outer = ttk.Frame(self.root, padding=(10, 8))
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(2, weight=3)
        # صف السجل: وزن للتوسع + حد أدنى مضمون كي لا يختفي مهما ضاقت النافذة
        outer.rowconfigure(4, weight=2, minsize=130)

        # --- الصف 0: شريط علوي واحد (عنوان + رابط + لصق + جلب) ------ #
        topbar = ttk.Frame(outer)
        topbar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        topbar.columnconfigure(1, weight=1)

        title = ttk.Label(topbar, text="🎬 فرجة", font=("Segoe UI", 15, "bold"))
        title.grid(row=0, column=0, sticky="e", padx=(0, 10))
        self.link_var = tk.StringVar()
        self.link_entry = ttk.Entry(topbar, textvariable=self.link_var)
        self.link_entry.grid(row=0, column=1, sticky="ew", ipady=4)
        self.link_entry.bind("<Return>", lambda _e: self.start_fetch())
        # لصق مضمون بكل الطرق: زر صريح + Ctrl+V + Shift+Insert + قائمة الزر الأيمن
        # (اللصق المباشر في Tkinter قد لا يستجيب مع بعض تخطيطات لوحة المفاتيح)
        self.paste_button = ttk.Button(
            topbar, text="📥 لصق", width=8, command=self._paste_from_clipboard
        )
        self.paste_button.grid(row=0, column=2, padx=(8, 0))
        self.fetch_button = ttk.Button(
            topbar, text="جلب المعلومات", command=self.start_fetch
        )
        self.fetch_button.grid(row=0, column=3, padx=(8, 0))
        for sequence in ("<Control-v>", "<Control-V>", "<Shift-Insert>"):
            self.link_entry.bind(sequence, self._paste_from_clipboard)
        self.link_entry.bind("<Button-3>", self._show_context_menu)
        # حتى لو كان التركيز خارج حقل الرابط، يبقى Ctrl+V يعمل
        self.root.bind_all("<Control-v>", self._paste_from_clipboard)
        self.root.bind_all("<Control-V>", self._paste_from_clipboard)
        # الحل الجذري لتخطيطات المفاتيح غير اللاتينية (العربية مثلاً):
        # نراقب كل ضغطات Ctrl ونتعرف على مفتاح V الفيزيائي عبر keycode
        # (86 = رمز المفتاح الافتراضي لVK_V على ويندوز — مستقل عن التخطيط)
        self.link_entry.bind("<Control-KeyPress>", self._on_ctrl_keypress)
        self.root.bind_all("<Control-KeyPress>", self._on_ctrl_keypress)

        # --- الصف 1: معلومات العمل (بوستر + عنوان + وصف بسطرين) ----- #
        info_frame = ttk.LabelFrame(outer, text="معلومات العمل", padding=8)
        info_frame.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        info_frame.columnconfigure(1, weight=1)
        self.poster_label = ttk.Label(
            info_frame, text="🖼\nالبوستر", anchor="center", justify="center"
        )
        self.poster_label.grid(row=0, column=0, rowspan=2, sticky="ns", padx=(0, 10))
        self.content_title = ttk.Label(
            info_frame, text="—", font=("Segoe UI", 13, "bold")
        )
        self.content_title.grid(row=0, column=1, sticky="ew")
        self.content_desc = ttk.Label(
            info_frame,
            text="الصق رابط عمل من forja.ma (مسلسل، فيلم، مسرحية، وثائقي...) ثم اضغط «جلب المعلومات».",
            foreground="#555",
            justify="right",
        )
        self.content_desc.grid(row=1, column=1, sticky="ew", pady=(3, 0))
        # التفاف نص العنوان والوصف حسب العرض الفعلي عند تغيير حجم النافذة
        for text_label in (self.content_title, self.content_desc):
            text_label.bind(
                "<Configure>",
                lambda event: event.widget.configure(
                    wraplength=max(200, event.width - 8)
                ),
            )

        # --- الصف 2: المحتوى — العناصر والخيارات جنباً إلى جنب ------- #
        content = ttk.Frame(outer)
        content.grid(row=2, column=0, sticky="nsew", pady=(0, 6))
        content.columnconfigure(0, weight=1)   # عمود الخيارات (يسار)
        content.columnconfigure(1, weight=3)   # عمود العناصر (يمين، أوسع)

        options = ttk.LabelFrame(content, text="الخيارات", padding=(10, 6))
        options.grid(row=0, column=0, sticky="nsew")
        options.columnconfigure(0, weight=1)

        # الجودة في صف واحد مضغوط
        quality_row = ttk.Frame(options)
        quality_row.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(quality_row, text="الجودة:").pack(side="right")
        self.quality_var = tk.StringVar(value="720p")
        quality_menu = ttk.Combobox(
            quality_row,
            textvariable=self.quality_var,
            state="readonly",
            values=[label for label, _ in QUALITY_CHOICES],
            width=14,
        )
        quality_menu.pack(side="right", padx=(6, 0))
        quality_menu.current(2)  # 720p

        # الترجمات: ثماني لغات في صفين مضغوطين
        ttk.Label(options, text="لغات الترجمة:").grid(row=1, column=0, sticky="e")
        self.subtitle_vars = {}
        subs_grid = ttk.Frame(options)
        subs_grid.grid(row=2, column=0, sticky="ew", pady=(2, 6))
        for column in range(4):
            subs_grid.columnconfigure(column, weight=1)
        for index, (label, code) in enumerate(SUBTITLE_LABELS):
            var = tk.BooleanVar(value=code in ("ar", "fr"))
            self.subtitle_vars[code] = var
            ttk.Checkbutton(subs_grid, text=label, variable=var).grid(
                row=index // 4, column=3 - (index % 4), sticky="e", padx=3, pady=1
            )

        # القص الزمني: عنوان + صف واحد يجمع من/إلى/دقيق
        ttk.Label(
            options, text="قص نطاق زمني — اتركه فارغاً للتحميل الكامل:"
        ).grid(row=3, column=0, sticky="e", pady=(2, 2))
        range_row = ttk.Frame(options)
        range_row.grid(row=4, column=0, sticky="ew", pady=(0, 4))
        ttk.Label(range_row, text="من (مم:ثث)").pack(side="right")
        self.range_from = ttk.Entry(range_row, width=7)
        self.range_from.pack(side="right", padx=(3, 8))
        ttk.Label(range_row, text="إلى").pack(side="right")
        self.range_to = ttk.Entry(range_row, width=7)
        self.range_to.pack(side="right", padx=(3, 8))
        self.precise_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            range_row, text="قص دقيق (إعادة ترميز)", variable=self.precise_var
        ).pack(side="right")

        # مجلد الحفظ
        ttk.Label(options, text="مجلد الحفظ:").grid(row=5, column=0, sticky="e")
        folder_row = ttk.Frame(options)
        folder_row.grid(row=6, column=0, sticky="ew", pady=(2, 0))
        folder_row.columnconfigure(0, weight=1)
        self.out_var = tk.StringVar(value=str(Path.home() / "Downloads" / "Forja"))
        ttk.Entry(folder_row, textvariable=self.out_var).grid(
            row=0, column=0, sticky="ew"
        )
        ttk.Button(
            folder_row, text="تصفح...", width=8, command=self.choose_folder
        ).grid(row=0, column=1, padx=(6, 0))

        # قائمة العناصر في العمود الأيمن الأوسع
        items_frame = ttk.LabelFrame(
            content, text="العناصر القابلة للتنزيل", padding=6
        )
        items_frame.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        items_frame.columnconfigure(0, weight=1)
        items_frame.rowconfigure(1, weight=1)

        toolbar = ttk.Frame(items_frame)
        toolbar.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Button(
            toolbar, text="تحديد الكل", width=10, command=self.select_all
        ).pack(side="right", padx=2)
        ttk.Button(
            toolbar, text="إلغاء التحديد", width=11, command=self.select_none
        ).pack(side="right", padx=2)
        self.trailer_var = tk.BooleanVar(value=False)
        self.trailer_check = ttk.Checkbutton(
            toolbar, text="تضمين الإعلان", variable=self.trailer_var
        )
        self.trailer_check.pack(side="left")

        self.items_list = tk.Listbox(
            items_frame, selectmode=tk.EXTENDED, height=6, font=("Segoe UI", 10)
        )
        self.items_list.grid(row=1, column=0, sticky="nsew")
        items_scroll = ttk.Scrollbar(items_frame, command=self.items_list.yview)
        items_scroll.grid(row=1, column=1, sticky="ns")
        self.items_list.configure(yscrollcommand=items_scroll.set)

        # --- الصف 3: أزرار التشغيل والتقدم في صف واحد --------------- #
        actions = ttk.Frame(outer)
        actions.grid(row=3, column=0, sticky="ew", pady=(0, 6))
        actions.columnconfigure(2, weight=1)
        self.download_button = ttk.Button(
            actions, text="▶ بدء التنزيل", command=self.start_download
        )
        self.download_button.grid(row=0, column=0, ipadx=10, ipady=2)
        self.stop_button = ttk.Button(
            actions, text="■ إيقاف", command=self.stop_download, state="disabled"
        )
        self.stop_button.grid(row=0, column=1, padx=6, ipadx=6, ipady=2)
        self.progress_bar = ttk.Progressbar(
            actions, mode="determinate", maximum=100
        )
        self.progress_bar.grid(row=0, column=2, sticky="ew", padx=8)
        self.progress_label = ttk.Label(actions, text="جاهز", width=36, anchor="e")
        self.progress_label.grid(row=0, column=3)

        # --- الصف 4: السجل — يتمدد ليملأ كل ما تبقى من النافذة ------- #
        log_frame = ttk.LabelFrame(outer, text="السجل", padding=4)
        log_frame.grid(row=4, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_box = scrolledtext.ScrolledText(
            log_frame, height=5, font=("Consolas", 9), wrap="word"
        )
        self.log_box.grid(row=0, column=0, sticky="nsew")
        self.log_box.configure(state="disabled")

        # ركّز حقل الرابط فور الفتح ليتمكن المستخدم من اللصق مباشرة
        self.link_entry.focus_set()

    # ================================================================== #
    # مساعدات واجهة
    # ================================================================== #

    def log(self, message: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", message.rstrip() + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    # ================================================================== #
    # اللصق في حقل الرابط
    # ================================================================== #

    def _paste_from_clipboard(self, event=None):
        """يلصق محتوى الحافظة في حقل الرابط (يستبدل الموجود ويحذف الفراغات)."""
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            if event is not None:  # ضغطة زر بلا نص في الحافظة — تجاهل صامت
                return "break"
            self.log("الحافظة فارغة أو لا تحتوي نصاً.")
            return "break"
        text = text.strip()
        if not text:
            return "break"
        self.link_var.set(text)
        # ركّز الحقل وضع المؤشر في النهاية ليتمكن المستخدم من الضغط على Enter مباشرة
        self.link_entry.focus_set()
        self.link_entry.icursor("end")
        return "break"

    def _show_context_menu(self, event):
        """قائمة صغيرة عند الزر الأيمن على حقل الرابط."""
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(
            label="📥 لصق الرابط", command=self._paste_from_clipboard
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _on_ctrl_keypress(self, event):
        """يلتقط Ctrl+<المفتاح الفيزيائي V> مهما كان تخطيط لوحة المفاتيح النشط.

        مع التخطيط العربي، ضغط Ctrl+V قد لا يولّد keysym المسمى "v"،
        فيفشل الربط الافتراضي. keycode يبقى 86 (VK_V على ويندوز) دائماً.
        """
        if getattr(event, "keycode", None) == 86:  # VK_V على ويندوز
            return self._paste_from_clipboard(event)
        return None  # اترك بقية الاختصارات (Ctrl+A...) تعمل كالمعتاد

    def choose_folder(self):
        chosen = filedialog.askdirectory(initialdir=self.out_var.get() or str(Path.home()))
        if chosen:
            self.out_var.set(chosen)

    def select_all(self):
        self.items_list.select_set(0, "end")

    def select_none(self):
        self.items_list.select_clear(0, "end")

    def _set_busy(self, busy: bool, downloading: bool = False):
        state = "disabled" if busy else "normal"
        self.fetch_button.configure(state=state)
        self.download_button.configure(state=state)
        self.link_entry.configure(state=state)
        self.paste_button.configure(state=state)
        self.stop_button.configure(
            state="normal" if downloading else "disabled"
        )

    # ================================================================== #
    # جلب معلومات العمل
    # ================================================================== #

    def start_fetch(self):
        url = self.link_var.get().strip()
        if not url:
            messagebox.showwarning("نقص معلومات", "الصق رابط المحتوى أولاً.")
            return
        self._set_busy(True)
        self.log(f"جلب معلومات: {url}")

        def work():
            events = GuiEvents(self.events_queue)
            job = DownloadJob(JobConfig(), events)
            try:
                job.resolve(url)
            except Exception as error:  # noqa: BLE001 - نبلغ المستخدم
                self.events_queue.put(("fetch_error", {"error": str(error)}))

        threading.Thread(target=work, daemon=True).start()

    def _on_resolved(self, content: dict, items: list):
        self.content = content
        self.items = items
        self.content_title.configure(
            text=f"{content.get('name_short') or content.get('slug')} "
                 f"({len(items)} عنصراً)"
        )
        description = (
            content.get("description_short")
            or content.get("description_long")
            or "لا يوجد وصف."
        )
        # وصف مضغوط في سطرين بحد أقصى — التفاصيل الكاملة تحفظ في info.json
        compact = " ".join(str(description).split())
        if len(compact) > 260:
            compact = compact[:260].rstrip() + "…"
        self.content_desc.configure(text=compact)

        self.items_list.delete(0, "end")
        for item in items:
            self.items_list.insert("end", item.describe())
        if items:
            self.items_list.select_set(0, "end")
        trailer_available = bool(content.get("trailer_stream_url"))
        self.trailer_check.configure(
            state="normal" if trailer_available else "disabled"
        )
        self._load_poster(content)
        self.log(f"تم جلب: {content.get('name_short')} — {len(items)} عنصراً")

    def _load_poster(self, content: dict):
        """ينزّل صورة العمل في خيط خلفي — ويُفك ترميزها في الخيط الرئيسي.

        ملاحظة مهمة: ImageTk.PhotoImage يجب إنشاؤه في الخيط الرئيسي،
        لذا الخيط الخلفي يمرر البايتات فقط عبر طابور الأحداث.
        """

        def work():
            url = content.get("tile_image") or content.get("poster_image")
            if not url:
                return
            try:
                import requests as _requests

                response = _requests.get(
                    url,
                    timeout=20,
                    headers={
                        "User-Agent": "Mozilla/5.0",
                        "Referer": "https://forja.ma/",
                    },
                )
                self.events_queue.put(("poster", {"data": response.content}))
            except Exception:  # noqa: BLE001 - الصورة اختيارية تماماً
                pass

        threading.Thread(target=work, daemon=True).start()

    # ================================================================== #
    # التنزيل
    # ================================================================== #

    def _current_selection(self) -> list:
        indexes = self.items_list.curselection()
        chosen = [self.items[i] for i in indexes]
        if self.trailer_var.get() and self.content:
            trailer = DownloadJob.trailer_item(self.content)
            if trailer and trailer not in chosen:
                chosen.append(trailer)
        return chosen

    def start_download(self):
        if not self.items:
            messagebox.showwarning("لا يوجد محتوى", "اجلب عملك أولاً بزر «جلب المعلومات».")
            return
        chosen = self._current_selection()
        if not chosen:
            messagebox.showwarning("لا تحديد", "حدد عنصراً واحداً على الأقل من القائمة.")
            return
        languages = tuple(
            code for code, var in self.subtitle_vars.items() if var.get()
        )

        # تحليل النطاق الزمني إن مُلئ
        from .metadata import parse_time_str

        time_start = time_end = None
        try:
            if self.range_from.get().strip():
                time_start = parse_time_str(self.range_from.get())
            if self.range_to.get().strip():
                time_end = parse_time_str(self.range_to.get())
        except ValueError as error:
            messagebox.showwarning("نطاق غير صالح", str(error))
            return
        if time_start is not None and time_end is not None and time_end <= time_start:
            messagebox.showwarning(
                "نطاق غير صالح", "نهاية النطاق يجب أن تكون بعد بدايته."
            )
            return

        config = JobConfig(
            quality=self._quality_value(),
            subtitle_langs=languages,
            output_dir=Path(self.out_var.get()),
            time_start=time_start,
            time_end=time_end,
            precise_cut=self.precise_var.get(),
        )
        self.stop_flag.clear()
        self._set_busy(True, downloading=True)
        self.progress_bar["value"] = 0
        self.progress_label.configure(text="بدء التنزيل...")
        self.log(f"بدء تنزيل {len(chosen)} عنصراً إلى: {config.output_dir}")

        events = GuiEvents(self.events_queue)
        self.job = DownloadJob(config, events)

        def work():
            try:
                self.job.run(chosen, stop=self.stop_flag)
            except Exception as error:  # noqa: BLE001
                self.events_queue.put(("fatal", {"error": str(error)}))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _quality_value(self) -> str:
        label = self.quality_var.get()
        for text, value in QUALITY_CHOICES:
            if text == label:
                return value
        return "best"

    def stop_download(self):
        self.stop_flag.set()
        self.progress_label.configure(text="جارٍ الإيقاف بعد المقاطع الحالية...")
        self.log("طلب المستخدم الإيقاف — سيتوقف عند أقرب نقطة آمنة.")

    # ================================================================== #
    # مضخة الأحداث (طابور → واجهة)
    # ================================================================== #

    def _drain_queue(self):
        try:
            while True:
                kind, payload = self.events_queue.get_nowait()
                handler = getattr(self, f"_handle_{kind}", None)
                if handler:
                    handler(**payload)
        except queue.Empty:
            pass
        self.root.after(80, self._drain_queue)

    def _handle_resolved(self, content, items):
        self._set_busy(False)
        self._on_resolved(content, items)

    def _handle_fetch_error(self, error):
        self._set_busy(False)
        self.log(f"✗ خطأ في الجلب: {error}")
        messagebox.showerror("فشل الجلب", error)

    def _handle_item_start(self, item, index, total):
        self.progress_label.configure(text=f"{item.describe()} ({index}/{total})")
        self.progress_bar["value"] = 0
        self.log(f"[{index}/{total}] {item.describe()}")

    def _handle_log(self, message):
        self.log(f"    {message}")

    def _handle_progress(self, item, done, total):
        if total > 0:
            percent = done * 100 / total
            self.progress_bar["value"] = percent
            self.progress_label.configure(
                text=f"{item.describe()} — {done}/{total} ({percent:.0f}%)"
            )

    def _handle_item_done(self, item, path):
        self.log(f"    ✓ اكتمل: {path}")

    def _handle_item_error(self, item, error):
        self.log(f"    ✗ خطأ: {error}")

    def _handle_done(self, succeeded, failed, cancelled):
        self._set_busy(False)
        state = "أُلغي" if cancelled else "اكتمل"
        self.progress_label.configure(
            text=f"{state} — نجح {succeeded} | فشل {failed}"
        )
        self.log(f"{state}: نجح {succeeded} | فشل {failed}")
        if not cancelled and failed == 0 and succeeded > 0:
            self.progress_bar["value"] = 100
            messagebox.showinfo(
                "اكتمل التنزيل", f"تم تنزيل {succeeded} عنصراً بنجاح 🎉"
            )
        elif failed > 0:
            messagebox.showwarning(
                "اكتمل مع أخطاء", f"نجح {succeeded} وفشل {failed} — راجع السجل."
            )

    def _handle_fatal(self, error):
        self._set_busy(False)
        self.log(f"✗ خطأ غير متوقع: {error}")
        messagebox.showerror("خطأ غير متوقع", error)

    def _handle_poster(self, data: bytes):
        """يفك ترميز صورة العمل ويعرضها — في الخيط الرئيسي كما يجب."""
        try:
            import io

            from PIL import Image, ImageTk

            image = Image.open(io.BytesIO(data))
            image.thumbnail((200, 112))
            self.poster_photo = ImageTk.PhotoImage(image)
            self.poster_label.configure(image=self.poster_photo, text="")
        except Exception:  # noqa: BLE001 - بلا Pillow أو صورة تالفة: تجاهل
            pass


def main() -> None:
    # طرفية التشغيل بترميز موحد إن فُتحت من كونسول (لا يمس الواجهة نفسها)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - قد لا تدعم بعض الطرفيات
            pass
    root = tk.Tk()
    try:  # مظهر أقرب لنظام التشغيل إن توفر
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass
    ForjaGui(root)
    root.mainloop()
