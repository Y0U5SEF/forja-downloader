"""نقطة تشغيل Forja Downloader.

    python main.py              ← يفتح الواجهة الرسومية
    python main.py download ... ← وضع سطر الأوامر (شغّل: python main.py download -h)
"""

import sys


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "download":
        from forja_downloader.cli import main as cli_main

        raise SystemExit(cli_main(sys.argv[2:]))
    from forja_downloader.gui import main as gui_main

    gui_main()


if __name__ == "__main__":
    main()
