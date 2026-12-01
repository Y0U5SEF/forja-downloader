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


def cut_precise(clip_mp4, out_mp4, offset: float, duration: float) -> None:
    """قص دقيق لمقطع MP4 عند ثانية معينة — يتطلب إعادة ترميز.

    القص عند حدود مقاطع HLS (كل ~8 ثوانٍ) لا يحتاج هذه الدالة؛ نستدعيها فقط
    حين يطلب المستخدم حدوداً أدق من شبكة المقاطع.
    """
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg غير متوفر على هذا الجهاز.\n"
            "الحل الأسرع:  pip install imageio-ffmpeg\n"
            "أو ثبّته رسمياً:  winget install Gyan.FFmpeg"
        )
    command = [
        ffmpeg, "-y", "-loglevel", "error",
        "-ss", f"{max(0.0, offset):.3f}",
        "-i", str(clip_mp4),
        "-t", f"{max(0.5, duration):.3f}",
        # إعادة ترميز سريعة نسبياً — القص الدقيق يستحيل بلا إعادة ترميز
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-c:a", "aac", "-b:a", "128k",
        str(out_mp4),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"فشل القص الدقيق عبر ffmpeg:\n{result.stderr[:500]}")
