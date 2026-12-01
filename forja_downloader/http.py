"""إنشاء جلسات HTTP موحّدة مع إعادة محاولات تلقائية.

المنصة تحدث أحياناً انقطاعات عابرة (إعادة تعيين TLS أو 5xx)،
فسنزوّد كل جلسة بمُعيد محاولات بتراجع تصاعدي بدل أن نفشل من أول مرة.
"""

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import REFERER, USER_AGENT

_RETRY_STATUSES = (429, 500, 502, 503, 504)


def make_session(extra_headers: dict | None = None, retries: int = 3):
    """جلسة requests بترويسات المتصفح وإعادة محاولات للطلبات GET."""
    session = requests.Session()
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        backoff_factor=0.8,
        status_forcelist=_RETRY_STATUSES,
        allowed_methods=("GET",),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    headers = {"User-Agent": USER_AGENT, "Referer": REFERER}
    if extra_headers:
        headers.update(extra_headers)
    session.headers.update(headers)
    return session
