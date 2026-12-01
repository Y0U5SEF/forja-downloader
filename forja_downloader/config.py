"""إعدادات عامة للأداة."""

SITE_URL = "https://forja.ma"
API_BASE = "https://api.forja.ma"
TOKENIZER_URL = "https://token.forja.ma/prod"

# ترويسات تحاكي متصفحاً حقيقياً — مطلوبة من خوادم المنصة وCDN الوسائط
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
REFERER = "https://forja.ma/"

DEFAULT_LANG = "ar"
DEFAULT_WORKERS = 8          # عدد التنزيلات المتوازية للمقاطع
REQUEST_TIMEOUT = 30         # ثوانٍ
SEGMENT_RETRIES = 3          # محاولات إعادة لكل مقطع فاشل
TOKEN_REFRESH_MARGIN = 120   # ثوانٍ قبل انتهاء الصلاحية نُجدد التوكن
