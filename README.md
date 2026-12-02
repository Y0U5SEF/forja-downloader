# 🎬 Forja Downloader

<div dir="rtl">

أداة سطح مكتب لتحميل المحتوى (الفيديو + الترجمات + البيانات الوصفية) من منصة
**[فرجة](https://forja.ma)** — منصة الـ VOD المغربية التابعة للـ SNRT.

> **مشروع مدرسي** — مبني بتكليف رسمي من المؤسسة على موقع تابع لها.
> استعملوا الأداة في إطار هذا التكليف واحترموا شروط استخدام المنصة.

</div>

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows)
![GUI](https://img.shields.io/badge/الواجهة-Tkinter-38B2AC)

---

## 📸 نظرة على الواجهة

![واجهة Forja Downloader](docs/screenshot.png)

<div dir="rtl">

---

## لماذا هذا المشروع تعليمياً قيّماً؟

المشروع يغطي سلسلة مهارات حقيقية في هندسة الويب:

1. **الهندسة العكسية (Reverse Engineering)** — اكتشافنا نقاط الـ API المخفية
   عبر تحليل حمولة `__NUXT__` ومراقبة طلبات الشبكة وتنقيب حزم JavaScript.
2. **بروتوكولات البث** — فهم بروتوكول HLS وقوائم m3u8 والمقاطع MPEG-TS
   وفصل الفيديو عن الصوت.
3. **آليات الحماية** — خدمة توكن موقّعة بمسار وصلاحية زمنية على مستوى CDN.
4. **هندسة برمجيات** — برمجة متوازية، استئناف التنزيل، إعادة المحاولات،
   فصل الطبقات (API / منطق / واجهة).

انظر [`docs/findings.md`](docs/findings.md) للتوثيق الكامل لكل ما اكتشفناه وكيف اكتشفناه.

---

## التثبيت

يتطلب **Python 3.10+**

```powershell
pip install -r requirements.txt
```

> ملاحظة: حزمة `imageio-ffmpeg` توفر ffmpeg تلقائياً للدمج — لا حاجة
> لتثبيت أي شيء يدوياً. (وإن كان ffmpeg مثبتاً عندك فسيُستعمل مباشرة.)

## التشغيل

### الواجهة الرسومية

```powershell
python main.py
```

1. الصق رابط أي عمل: `https://forja.ma/content/biyed-w-khel`
   (بأي طريقة: `Ctrl+V` — يدعم تخطيط لوحة المفاتيح العربية — أو `Shift+Insert`
   أو زر **📥 لصق** أو الزر الأيمن داخل الحقل)
2. اضغط **جلب المعلومات** → تظهر التفاصيل والحلقات
3. اختر الجودة ولغات الترجمات ومجلد الحفظ
4. *(اختياري)* في إطار **«نطاق زمني»** أدخل من/إلى (مثل `10:30` إلى `12:00`)
   لتحميل مقطع محدد فقط بدل العمل كاملاً — وشاور **«قص دقيق»** إن أردت
   الحدود بالثانية لا عند حدود مقاطع البث (~8 ثوانٍ)
5. حدد الحلقات (أو الكل) → **بدء التنزيل**

### سطر الأوامر

```powershell
# عرض محتويات عمل دون تنزيل
python main.py download https://forja.ma/content/biyed-w-khel --list-only

# تنزيل فيلم بجودة 720p
python main.py download https://forja.ma/content/Moul-Dactylo --quality 720p

# تنزيل حلقات محددة مع ترجمتين
python main.py download https://forja.ma/content/biyed-w-khel --episodes 1,2 --subs ar,fr

# تنزيل مقطع محدد فقط: من الدقيقة 10:30 إلى 25:00
python main.py download https://forja.ma/content/biyed-w-khel --episodes 1 --from 10:30 --to 25:00

# نفس المقطع بحدود دقيقة بالثانية (إعادة ترميز)
python main.py download https://forja.ma/content/biyed-w-khel --episodes 1 --from 10:30 --to 12:00 --precise

# تنزيل الإعلان الرسمي فقط
python main.py download https://forja.ma/content/biyed-w-khel --trailer
```

الخيارات الكاملة: `python main.py download -h`

---

## كيف تعمل الأداة؟ (المعمارية)

```
رابط forja.ma
    │
    ▼
① بيانات العمل            GET api.forja.ma/pages/content/<slug>
    │                       → مسلسل (playlist) → مواسم → حلقات، أو عمل مفرد (video)
    ▼
② رابط البث               GET api.forja.ma/pages/proxy/content/<id>/stream_url
    │                       → https://vod.forja.ma/vod/SNRT/<id>/playlist.m3u8
    ▼
③ التوقيع                 GET token.forja.ma/prod?url=<الرابط>
    │                       → token=…&token_path=…&expires=…
    │                       (روابط vod.forja.ma ترفض الطلبات غير الموقعة بـ 403)
    ▼
④ القائمة الرئيسية          4 جودات (1080p…) + مسار صوتي + 8 لغات ترجمات
    │
    ▼
⑤ التنزيل المتوازي          مقاطع .ts (8-10 ثوانٍ للمقطع) — 8 عمال مع استئناف
    │                       وفحص بايت مزامنة TS لكل مقطع (0x47)
    ▼
⑥ الدمج                    قوائم m3u8 محلية (فيديو+صوت) ← مدخل ffmpeg واحد
    │                       بخط زمني مطلق — محاذاة الصوت/الصورة كما يفعل
    │                       مشغل المنصة، مهما اختلفت شبكتا المقاطع
    ▼
⑦ تحقق السلامة             المدة النهائية تطابق المصدر وإلا يُحذف الملف
    │                       التالف ويُفشل التنزيل بصوت عالٍ
    ▼
⑧ الناتج المنظم
    Downloads/Forja/بيض وكحل/
    ├── بيض وكحل - S01E01.mp4
    ├── بيض وكحل - S01E01.ar.vtt
    ├── بيض وكحل - S01E01.fr.vtt
    ├── info.json          ← كل البيانات الوصفية
    ├── صورة-poster.webp
    ├── صورة-tile.png
    └── صورة-vertical.webp
```

## بنية المشروع

```
Forja/
├── main.py                       نقطة التشغيل (GUI أو download)
├── requirements.txt
├── README.md
├── LICENSE                       ترخيص MIT (يغطي الشيفرة فقط — لا المحتوى المرئي)
├── docs/
│   ├── findings.md               توثيق التحليل التقني (مهم للتقرير!)
│   └── screenshot.png            لقطة الواجهة
├── forja_downloader/
│   ├── __init__.py
│   ├── config.py                 ثوابت وعناوين الخدمات
│   ├── http.py                   جلسات requests مع إعادة محاولات
│   ├── api.py                    عميل api.forja.ma
│   ├── tokenizer.py              خدمة التوقيع token.forja.ma
│   ├── hls.py                    تحليل m3u8 + تنزيل المقاطع بالتوازي
│   ├── mux.py                    اكتشاف ffmpeg والدمج
│   ├── metadata.py               info.json + الصور + تسمية آمنة
│   ├── core.py                   التنسيق: JobConfig/DownloadItem/DownloadJob
│   ├── cli.py                    واجهة سطر الأوامر
│   └── gui.py                    الواجهة الرسومية (Tkinter)
├── tests/
│   ├── test_gui_smoke.py         اختبار دخاني للواجهة
│   ├── test_layout.py            اختبار التخطيط: السجل والتقدم ظاهران دائماً
│   ├── test_paste.py             اختبار اللصق (بما فيه التخطيط العربي)
│   ├── test_time_range.py        اختبار النطاق الزمني وقص الترجمات
│   ├── test_integrity.py         اختبار طبقات السلامة ومزامنة الصوت/الصورة
│   ├── test_subprocess_utf8.py   اختبار ترميز مخرجات ffmpeg تحت أسماء عربية (شغّله بلا -X utf8)
│   ├── test_subtitles.py         اختبار مسار الترجمات
│   ├── test_episode_head.py      اختبار خط أنابيب حلقة كاملة
│   ├── capture_screenshot.py     أداة توليد لقطة README من جديد
│   ├── measure_av2.py            قياس مدد المسارين في أي MP4
│   ├── detect_gaps.py            كاشف الفجوات الزمنية داخل MP4
│   └── diag_event_generate.py    توثيق قيد محاكاة المفاتيح في بيئة الاختبار
└── analysis/                     (محلي، مستثنى من المستودع) أدلة التحليل الخام
```

## الاختبارات

```powershell
python -X utf8 tests\test_gui_smoke.py      # الواجهة
python -X utf8 tests\test_layout.py         # التخطيط والأحجام
python -X utf8 tests\test_paste.py          # اللصق بكل طرقه
python tests\test_subprocess_utf8.py        # ترميز ffmpeg تحت أسماء عربية — بلا -X utf8 عمداً!
python -X utf8 tests\test_time_range.py     # النطاق الزمني (يشمل تنزيلاً حقيقياً)
python -X utf8 tests\test_integrity.py       # السلامة + مزامنة الصوت/الصورة (تنزيل حقيقي)
python -X utf8 tests\test_subtitles.py       # الترجمات عبر خدمة التوكن
python -X utf8 tests\test_episode_head.py   # خط أنابيب حلقة كاملة
```

## ميزات إضافية مدمجة

- **مزامنة صوت/صورة مضمونة**: الدمج عبر قائمة رئيسية محلية بخط زمني مطلق واحد
  (لا كملفين منفصلين) — بعض الأعمال تستخدم شبكات مقاطع مختلفة للمسارين
  (فيديو 10 ثوانٍ وصوت 8 ثوانٍ) والدمج المنفصل يزحزح الصوت بثوانٍ كاملة.
- **نطاق زمني**: حمّل مقطعاً محدداً فقط (`من/إلى`) بدل العمل كاملاً —
  الوضع السريع ينطق عند حدود مقاطع البث (~8-10 ثوانٍ) بلا إعادة ترميز،
  ووضع «قص دقيق» يعطي الحدود بالثانية عبر إعادة ترميز. الترجمات تُقصّ
  وتُزحزح تلقائياً لتبقى متزامنة مع المقطع.
- **تحقق السلامة على أربع طبقات**: فحص بايت مزامنة TS لكل مقطع، بصمة دفعة
  تحمي الاستئناف من خلط مقاطع مختلفة، تحقق اكتمال القوائم (EXT-X-ENDLIST
  ومطابقة المدد المعلنة) قبل التنزيل، وتحقق المدة النهائية بعد الدمج —
  أي فساد يُكتشف ويُحذف بدل تسليم ملف مبتور.
- **الاستئناف**: أعد تشغيل التنزيل المقطوع — المقاطع المنزّلة تُتخطى تلقائياً
  (تُكتب في ملفات `.part` ثم تُنقل ذرياً).
- **تجديد التوكن تلقائياً** قبل انتهاء صلاحيته الزمنية.
- **إعادة محاولات** على مستوى الطلبات والمقاطع مع تراجع تصاعدي.
- **تسمية آمنة** لأسماء الملفات العربية على ويندوز.
- **إيقاف نظيف**: زر الإيقاف يُوقف عند أقرب مقطع ويُبقي ما نُزّل قابلاً للاستئناف.
- **لصق يدعم التخطيط العربي**: عبر كشف المفتاح الفيزيائي (keycode) وليس الرمز النصي.

## حدود معروفة (نقاش صادق للتقرير)

1. **البث المشفّر AES** لو ظهر في عملٍ ما فالأداة تتوقف برسالة واضحة
   (كل المحتوى المفحوص حالياً غير مشفر).
2. **المحتوى المدفوع/المقيد** إن كان يتطلب تسجيل دخول فالأداة تدعم
   المحتوى العام فقط (كل ما فحصناه عام ومجاني).
3. **تصفح الفهرس الكامل** عبر الـ API يرجع حتى 50 عملاً لكل تصنيف
   (مقيّد من جهة المنصة) — لكن أي عمل يظل قابلاً للتنزيل برابطه المباشر.
4. **أحجام كبيرة**: حلقة 53 دقيقة بجودة 1080p ≈ 600MB (طبيعة HLS).

## الترخيص

شيفرة هذا المشروع تحت [ترخيص MIT](LICENSE).
المحتوى المرئي لمنصة فرجة مملوك للـ SNRT ولا يُضمَّ إلى هذا المستودع إطلاقاً.

</div>

---

## 🇬🇧 English Summary

**Forja Downloader** is a desktop tool (Python / Tkinter) that downloads
video, subtitles and metadata from **forja.ma** — the Moroccan SNRT public
VOD platform. Built as an official school assignment on an institution-owned
website.

**How it works (the interesting part):**

1. The site is a Nuxt.js SSR app — we discovered a clean JSON API on
   `api.forja.ma` (no HTML scraping needed).
2. Media links are protected: direct requests to `vod.forja.ma` get **403**.
   The official player signs each URL through a hidden token service
   (`token.forja.ma`) that issues path-scoped, time-limited signatures —
   the tool replicates that handshake.
3. Streams are HLS (m3u8): 4 qualities, a separate audio track, and VTT
   subtitles in 8 languages. Segments are downloaded in parallel (8 workers,
   resumable, TS-sync-byte verified), then muxed **through local HLS playlists
   into a single ffmpeg input** — one absolute timeline guarantees A/V sync
   even when shows use different segment grids for video (10s) and audio (8s).
4. Integrity is verified in layers: playlist completeness vs the platform's
   declared duration, segment-count checks, and a final duration audit that
   deletes any corrupted output instead of delivering it.
5. Output is organized per show: `Show - S01E01.mp4`, `.ar.vtt`, `.fr.vtt`,
   `info.json` and poster images.

**Features:** partial time-range downloads (fast boundary-snapped or exact
re-encoded cuts, with subtitles automatically trimmed and re-synced), resume
support with batch fingerprints, token auto-refresh, retries with backoff,
Arabic keyboard layout–aware paste, safe Arabic filenames, clean cancel.

See [`docs/findings.md`](docs/findings.md) for the full technical analysis
(in Arabic) — how each hidden endpoint was discovered.
