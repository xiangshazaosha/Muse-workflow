"""Read-only local media checks. Passing these does not verify source or story."""

from math import isfinite
from pathlib import Path


def _local(path, formats):
    if str(path).startswith(("//", "\\\\")) or ":" in str(path)[len(path.drive):]:
        raise ValueError("只接受本地文件，不接受网址或网络路径")
    fmt = formats.get(path.suffix.lower())
    if not fmt or not path.is_file():
        raise ValueError("请提供已下载完成的本地文件，扩展名：" + " / ".join(formats))
    return fmt


def _aspect(actual, ratio):
    w, h = map(int, ratio.split(":"))
    if min(w, h) <= 0 or abs(actual * h / w - 1) > 0.02:
        raise ValueError(f"显示画幅 {actual:.3f}:1 与目标 {ratio} 不符，请先核对方向和构图")


def image_info(path: Path, ratio: str | None) -> dict:
    """Require a complete still. Identity sheets may have a different shape."""
    try:
        from PIL import Image

        fmt = _local(path, {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"})
        with Image.open(path, formats=[fmt]) as im:
            im.verify()
        with Image.open(path, formats=[fmt]) as im:
            if getattr(im, "is_animated", False):
                raise ValueError("需要静态图，不接受动图")
            im.load()
            width, height = im.size
            if im.getexif().get(274) in (5, 6, 7, 8):
                width, height = height, width
        if ratio is not None:
            _aspect(width / height, ratio)
        return {"width": width, "height": height}
    except ImportError as exc:
        raise ValueError("本机缺少可用的 Pillow，尚未核验图片") from exc
    except Exception as exc:
        raise ValueError(f"图片核验失败（{path.name}）：{exc}") from exc


def _decode(movie, av):
    # Exclude cover art. Container duration alone can come from an audio track
    # or a complete header on an unfinished download.
    tracks = [s for s in movie.streams.video
              if not s.disposition & av.stream.Disposition.attached_pic]
    if len(tracks) != 1:
        raise ValueError("需要且仅接受一条正片视频流")
    video = tracks[0]
    count = 0
    audio = False
    for frame in movie.decode(video, *movie.streams.audio):
        if frame.is_corrupt:
            raise ValueError("音视频帧损坏")
        if isinstance(frame, av.AudioFrame):
            audio = True
            continue
        if frame.time is None or (count and frame.time <= last):
            raise ValueError("视频时间戳缺失或不递增")
        if not count:
            start = frame.time
            width, height = frame.width, frame.height
            aspect = width * float(video.sample_aspect_ratio or 1) / height
            if frame.rotation % 180 == 90:
                width, height, aspect = height, width, 1 / aspect
        last = frame.time
        tail = float(frame.duration * frame.time_base)
        count += 1
    if count < 2 or count < video.frames or (movie.streams.audio and not audio):
        raise ValueError("音视频帧数量不足，可能下载不完整")
    span = last - start
    duration = round(span + (tail or span / (count - 1)), 6)
    if video.duration and float(video.duration * video.time_base) - duration > 0.1:
        raise ValueError("解码画面短于视频流标注的时长，请检查文件是否截断")
    return width, height, aspect, duration, audio


def _check_webm(src):
    # PyAV may report EOF without error even if the last cluster is cut off.
    # Check a declared EBML Segment size (all ones means size unknown).
    head = src.read(4096)
    pos = head.find(b"\x18\x53\x80\x67")
    if pos < 0 or b"webm" not in head[:pos]:
        raise ValueError("文件头不是 WebM")
    pos += 4
    size_bytes = 9 - head[pos].bit_length()
    mask = (1 << (7 * size_bytes)) - 1
    length = int.from_bytes(head[pos:pos + size_bytes], "big") & mask
    if length != mask and pos + size_bytes + length > src.seek(0, 2):
        raise ValueError("WebM 文件不完整，请等下载完成")
    src.seek(0)


def video_info(path: Path, ratio: str, seconds: float) -> dict:
    """Decode the complete local file, not a URL, playlist, or player preview."""
    try:
        import av

        fmt = _local(path, {".mp4": "mov", ".mov": "mov", ".webm": "matroska"})
        # Force a container demuxer; never let a renamed playlist choose the IO.
        with path.open("rb") as src:
            if fmt == "matroska":
                _check_webm(src)
            opts = {"protocol_whitelist": "none", "err_detect": "explode"}
            with av.open(src, format=fmt, options=opts) as movie:
                width, height, aspect, duration, audio = _decode(movie, av)
        _aspect(aspect, ratio)
        if not isfinite(seconds) or seconds <= 0 or abs(duration - seconds) > max(0.2, seconds * 0.02):
            raise ValueError(f"解码画面 {duration:.3f} 秒，预期 {seconds} 秒；核对原片、样片或续片前缀")
        return {"width": width, "height": height, "duration": duration, "audio": audio}
    except ImportError as exc:
        raise ValueError("本机缺少可用的 PyAV（av），尚未核验原片") from exc
    except Exception as exc:
        raise ValueError(f"视频核验失败（{path.name}）：{exc}") from exc
