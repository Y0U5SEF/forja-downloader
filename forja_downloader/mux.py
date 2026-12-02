"""الدمج النهائي: مقاطع الفيديو + الصوت → ملف MP4 واحد عبر ffmpeg.

بث HLS على المنصة يفصل الفيديو عن الصوت، لذا لا مفر من ffmpeg للدمج.
البحث عنه يكون في مسار النظام أولاً ثم في حزمة imageio-ffmpeg (تُثبّت عبر pip
وتأتي بffmpeg مدمج — أسهل حل لعرض المشروع المدرسي دون تثبيت يدوي).
"""

import re
import shutil
import subprocess

from .hls import HlsError, segment_file_name


def _run_ffmpeg(command: list) -> subprocess.CompletedProcess:
    """يشغّل ffmpeg ويقرأ مخرجاته بترميز UTF-8 صريح دائماً.

    مخرجات ffmpeg دائماً UTF-8 وتتضمن أسماء الملفات — وبأسماء عربية على
    ويندوز، تركُ الترميز للافتراضي (cp1252) يفجر UnicodeDecodeError في
    خيوط القراءة، فيظهر التنزيل «فاشلاً» رغم أن الملف اكتمل فعلاً.
    errors=replace يضمن ألا يعطل أي بايت شاذ القراءة أبداً.
    """
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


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

    result = _run_ffmpeg(command)
    if result.returncode != 0:
        raise RuntimeError(f"فشل الدمج عبر ffmpeg:\n{result.stderr[:500]}")


def mp4_duration(path) -> float | None:
    """مدة ملف MP4 بالثواني عبر ffmpeg (للتحقق من السلامة)."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    result = _run_ffmpeg([ffmpeg, "-hide_banner", "-i", str(path)])
    match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", result.stderr)
    if not match:
        return None
    return (
        int(match.group(1)) * 3600
        + int(match.group(2)) * 60
        + float(match.group(3))
    )


def _write_playlist_lines(segments, prefix: str) -> list:
    """يبني سطور قائمة m3u8 محلية تشير لملفات المقاطع المنزّلة."""
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-PLAYLIST-TYPE:VOD"]
    if segments:
        target = max(1, int(max(s.duration for s in segments) or 8))
        lines.append(f"#EXT-X-TARGETDURATION:{target}")
    for index, segment in enumerate(segments):
        duration = max(0.001, segment.duration or 8.0)
        lines.append(f"#EXTINF:{duration:.3f},")
        lines.append(segment_file_name(prefix, index, segment.url))
    lines.append("#EXT-X-ENDLIST")
    return lines


def mux_local_hls(parts_dir, video_segments, audio_segments, out_mp4, variant=None, audio_track=None) -> None:
    """يدمج المقاطع المنزّلة عبر قوائم m3u8 محلية كمدخل ffmpeg واحد.

    لماذا لا ندمج كملفين منفصلين؟ لأن ffmpeg يعيد تموضع كل مدخل للصفر على
    حدة، فإذا اختلفت شبكتا المقاطع (فيديو 10 ثوانٍ وصوت 8 ثوانٍ عند بعض
    الأعمال) انزاح الصوت عن الصورة بثوانٍ كاملة. قائمة رئيسية واحدة بخط
    زمني مطلق واحد تحافظ على المحاذاة — تماماً كما يفعل مشغل المنصة.

    ملاحظة حرجة: يجب تضمين سمات CODECS/RESOLUTION/AUDIO في القائمة
    الرئيسية المحلية بأسلوب المنصة نفسها — بدونهما يتجاهل ffmpeg مسار
    الصوت (قوائم منفردة تعمل، والمجمّع لا يتعرف عليه كـ rendition).
    """
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg غير متوفر على هذا الجهاز.\n"
            "الحل الأسرع:  pip install imageio-ffmpeg\n"
            "أو ثبّته رسمياً:  winget install Gyan.FFmpeg"
        )

    # تحقق وجود كل الملفات المتوقعة قبل أي دمج (لا ملفات ناقصة أو فارغة)
    for prefix, segs in (("video", video_segments), ("audio", audio_segments or [])):
        missing = 0
        for index, segment in enumerate(segs):
            path = parts_dir / segment_file_name(prefix, index, segment.url)
            if not path.exists() or path.stat().st_size == 0:
                missing += 1
        if missing:
            raise HlsError(
                f"نقص {missing} مقطعاً من «{prefix}» في {parts_dir} — "
                "الحالة المحلية غير متسقة، أعد التنزيل"
            )

    video_playlist = parts_dir / "video.m3u8"
    audio_playlist = parts_dir / "audio.m3u8"
    master_playlist = parts_dir / "master.m3u8"
    video_playlist.write_text(
        "\n".join(_write_playlist_lines(video_segments, "video")) + "\n",
        encoding="utf-8",
    )

    bandwidth = getattr(variant, "bandwidth", 0) or 1460800
    codecs = getattr(variant, "codecs", "") or "avc1.640029,mp4a.40.2"
    resolution = ""
    if getattr(variant, "width", 0) and getattr(variant, "height", 0):
        resolution = f"RESOLUTION={variant.width}x{variant.height},"
    stream_inf = (
        f"#EXT-X-STREAM-INF:BANDWIDTH={bandwidth},{resolution}CODECS=\"{codecs}\""
    )
    master_lines = ["#EXTM3U", "#EXT-X-VERSION:3"]
    if audio_segments:
        audio_playlist.write_text(
            "\n".join(_write_playlist_lines(audio_segments, "audio")) + "\n",
            encoding="utf-8",
        )
        audio_name = getattr(audio_track, "name", "") or "audio"
        audio_language = getattr(audio_track, "language", "") or "ENG"
        master_lines += [
            f'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="group_audio",NAME="{audio_name}",'
            f'DEFAULT=YES,AUTOSELECT=YES,LANGUAGE="{audio_language}",'
            'URI="audio.m3u8"',
            stream_inf + ',AUDIO="group_audio"',
            "video.m3u8",
        ]
    else:
        master_lines += [stream_inf, "video.m3u8"]
    master_playlist.write_text("\n".join(master_lines) + "\n", encoding="utf-8")

    command = [
        ffmpeg, "-y", "-loglevel", "error",
        "-protocol_whitelist", "file,pipe,tcp,crypto,data",
        "-allowed_extensions", "ALL",
        "-i", str(master_playlist),
    ]
    if audio_segments:
        command += ["-map", "0:v:0", "-map", "0:a:0", "-c", "copy",
                    "-bsf:a", "aac_adtstoasc"]
    else:
        command += ["-map", "0:v:0", "-c", "copy"]
    command += [str(out_mp4)]

    result = _run_ffmpeg(command)
    if result.returncode != 0:
        raise RuntimeError(f"فشل الدمج عبر ffmpeg:\n{result.stderr[:600]}")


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
    result = _run_ffmpeg(command)
    if result.returncode != 0:
        raise RuntimeError(f"فشل القص الدقيق عبر ffmpeg:\n{result.stderr[:500]}")
