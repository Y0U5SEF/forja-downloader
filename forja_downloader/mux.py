"""الدمج النهائي: مقاطع الفيديو + الصوت → ملف MP4 واحد عبر ffmpeg.

بث HLS على المنصة يفصل الفيديو عن الصوت، لذا لا مفر من ffmpeg للدمج.
البحث عنه يكون في مسار النظام أولاً ثم في حزمة imageio-ffmpeg (تُثبّت عبر pip
وتأتي بffmpeg مدمج — أسهل حل لعرض المشروع المدرسي دون تثبيت يدوي).
"""

import shutil
import subprocess


def find_ffmpeg() -> str | None:
    """يعيد مسار ffmpeg أو None إن لم يتوفر بأي طريقة."""
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg  # حزمة pip اختيارية تحمل ffmpeg مدمجاً

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - غياب الحزمة حالة عادية
        return None


def mux_to_mp4(video_ts, audio_ts, out_mp4) -> None:
    """يدمج ملف فيديو TS مع ملف صوت TS في حاوية MP4 دون إعادة ترميز."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg غير متوفر على هذا الجهاز.\n"
            "الحل الأسرع:  pip install imageio-ffmpeg\n"
            "أو ثبّته رسمياً:  winget install Gyan.FFmpeg"
        )
    command = [ffmpeg, "-y", "-loglevel", "error", "-i", str(video_ts)]
    if audio_ts:
        command += ["-i", str(audio_ts)]
    command += ["-c", "copy"]
    if audio_ts:
        # نقل AAC من غلاف ADTS (TS) إلى MP4 يتطلب هذا المرشح
        command += ["-bsf:a", "aac_adtstoasc"]
    command += [str(out_mp4)]

    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"فشل الدمج عبر ffmpeg:\n{result.stderr[:500]}")
