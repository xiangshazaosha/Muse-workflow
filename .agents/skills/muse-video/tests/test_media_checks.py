"""Offline, tiny decoder fixtures only. No user assets or external services."""

import io
from pathlib import Path
import sys
import tempfile
import unittest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "scripts"))
from media_checks import image_info, video_info


def container_bytes(fmt="mp4", audio=False, rotate=False, picture=True, seconds=1):
    """64×36 test data in memory; optionally one silent audio track."""
    import av

    buf = io.BytesIO()
    with av.open(buf, mode="w", format=fmt) as out:
        if picture:
            video = out.add_stream("libvpx" if fmt == "webm" else "mpeg4", rate=10)
            video.width, video.height, video.pix_fmt = 64, 36, "yuv420p"
            if rotate:
                video.set_display_rotation(90)
        if audio:
            sound = out.add_stream("aac", rate=8000)
            sound.layout = "mono"
        if picture:
            for _ in range(10 * seconds):
                frame = av.VideoFrame(64, 36, "yuv420p")
                for plane in frame.planes:
                    plane.update(bytes(plane.buffer_size))
                out.mux(video.encode(frame))
            out.mux(video.encode())
        if audio:
            frame = av.AudioFrame("s16", "mono", samples=8000 * seconds)
            frame.sample_rate = 8000
            frame.planes[0].update(bytes(frame.planes[0].buffer_size))
            out.mux(sound.encode(frame))
            out.mux(sound.encode())
    return buf.getvalue()


class MediaChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TESTS)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_still_formats_and_sheet(self):
        from PIL import Image
        for ext in ("jpg", "png", "webp"):
            with self.subTest(ext=ext):
                path = self.folder / ("首帧." + ext)
                Image.new("RGB", (64, 36)).save(path)
                self.assertEqual(image_info(path, "16:9"), {"width": 64, "height": 36})
                self.assertEqual(image_info(path, None)["height"], 36)
                with self.assertRaisesRegex(ValueError, "画幅"):
                    image_info(path, "9:16")

    def test_exif_orientation(self):
        from PIL import Image
        path = self.folder / "P01.jpg"
        im = Image.new("RGB", (36, 64))
        exif = im.getexif()
        exif[274] = 6
        im.save(path, exif=exif)
        self.assertEqual(image_info(path, "16:9")["width"], 64)

    def test_animated_damaged_and_mislabeled_stills(self):
        from PIL import Image
        path = self.folder / "P01.png"
        im = Image.new("RGB", (64, 36))
        im.save(path, save_all=True, append_images=[Image.new("RGB", im.size, "white")])
        with self.assertRaisesRegex(ValueError, "动图"):
            image_info(path, None)
        for data in (path.read_bytes()[:40], b"", b"<html>"):
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                image_info(path, None)
        im.save(path, format="JPEG")
        with self.assertRaises(ValueError):
            image_info(path, None)

    def test_local_containers(self):
        for fmt in ("mp4", "mov", "webm"):
            with self.subTest(fmt=fmt):
                path = self.folder / ("原片." + fmt)
                data = container_bytes(fmt)
                path.write_bytes(data)
                self.assertEqual(video_info(path, "16:9", 1),
                                 {"width": 64, "height": 36, "duration": 1.0, "audio": False})
                self.assertEqual(path.read_bytes(), data)

    def test_audio_rotation_duration(self):
        path = self.folder / "P01.mp4"
        path.write_bytes(container_bytes(audio=True, rotate=True))
        info = video_info(path, "9:16", 1.05)
        self.assertTrue(info["audio"])
        self.assertEqual(info["width"], 36)
        with self.assertRaisesRegex(ValueError, "预期"):
            video_info(path, "9:16", 2)
        with self.assertRaisesRegex(ValueError, "画幅"):
            video_info(path, "16:9", 1)

    def test_not_a_complete_clip(self):
        raw = container_bytes()
        for filename, data in [
            ("file.mp4.crdownload", raw), ("file.webm", raw), ("file.mp4", raw[:-200]),
            ("file.webm", container_bytes("webm")[:-1]),
            ("file.mp4", b"#EXTM3U\n#EXTINF:10,\nmissing.ts"), ("file.mp4", b""),
            ("file.mp4", container_bytes(audio=True, picture=False)),
        ]:
            path = self.folder / filename
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                video_info(path, "16:9", 1)

    def test_reject_urls_before_open(self):
        with self.assertRaisesRegex(ValueError, "本地文件"):
            video_info(Path("https://example.invalid/file.mp4"), "16:9", 1)


if __name__ == "__main__":
    unittest.main()
