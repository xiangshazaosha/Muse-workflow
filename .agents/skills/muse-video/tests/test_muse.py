"""Exercise only local state transitions; no bridge, network or real footage."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_media_checks import TESTS, container_bytes

sys.path.insert(0, str(TESTS.parent / "scripts"))
import muse


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="港口 #", dir=TESTS)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "plan.json"
        self.first = dict(id="P01", mode="text", action="小船向右入港", end="船靠岸", seconds=1)
        self.second = dict(id="P02", mode="extend", after="P01", action="水手抛绳", seconds=1)
        self.plan = dict(ratio="16:9", entry="离线夹具", keep="桅杆一面红旗",
                         modes={"text": [1], "extend": [1]}, shots=[self.first, self.second])
        self.save()

    def save(self):
        self.file.write_text(json.dumps(self.plan, ensure_ascii=False), "utf-8")

    def cli(self, *args):
        return muse.run(muse.parse([str(self.root), *args]))

    def process(self, *args):
        return subprocess.Popen([sys.executable, "-B", muse.__file__, str(self.root), *args],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8")

    def rows(self):
        return self.cli()["shots"]

    def hold(self, index=0):
        row = self.rows()[index]
        return self.cli("reserve", row["id"], "--key", row["key"], "--thread", "港口-1")["token"]

    def receive(self):
        self.cli("init")
        token = self.hold()
        self.cli("sent", token, "--receipt", "r1")
        return token

    def review(self, *extra):
        token = self.receive()
        (self.root / "原片.mp4").write_bytes(container_bytes(audio=True))
        self.cli("collect", token, "原片.mp4", "--original", "--receipt", "r1")
        self.cli("accept", token, "--observed", "距码头一米，尚未靠岸", *extra)

    def test_dry_run_and_missing_ledger(self):
        self.assertFalse(self.cli()["tracked"])
        self.assertNotIn("key", self.rows()[0])
        with self.assertRaises(ValueError):
            self.cli("reserve", "P01", "--thread", "T1", "--key", "fake")
        self.assertEqual(list(self.root.iterdir()), [self.file])
        self.cli("init")
        self.hold()
        with self.assertRaises(FileExistsError):
            self.cli("init")
        self.assertEqual(self.rows()[0]["state"], "unknown")

    def test_capability_is_per_mode_and_no_silent_fallback(self):
        self.cli("init")
        del self.plan["modes"]["text"]
        self.save()
        self.assertNotIn("key", self.rows()[0])
        self.plan["modes"]["text"] = [5, 10]
        self.save()
        self.assertIn("[5, 10]", self.rows()[0]["next"])
        self.first.pop("seconds")
        self.save()
        self.assertEqual(self.rows()[0]["request"]["seconds"], 10)

    def test_concurrent_reservations_then_resume(self):
        self.cli("init")
        key = self.rows()[0]["key"]
        workers = [self.process("reserve", "P01", "--thread", "T", "--key", key) for _ in range(4)]
        for worker in workers:
            output, errors = worker.communicate(timeout=30)
            self.assertFalse(errors)
            self.assertEqual("error" in json.loads(output), worker.returncode != 0)
        self.assertEqual(sorted(w.returncode for w in workers), [0, 1, 1, 1])
        self.assertEqual(len(self.cli("log")), 1)
        self.first["action"] = "断线后换词"
        self.second.update(mode="text")
        self.second.pop("after")
        self.save()
        rows = self.rows()
        self.assertIn("warning", rows[0])
        self.assertNotIn("key", rows[1])
        self.file.write_text("{", "utf-8")
        self.assertIn("向右", self.cli("log")[0]["request"]["prompt"])
        self.assertEqual(self.cli("log")[0]["spec"]["shot"]["end"], "船靠岸")
        self.cli("sent", "P01.1", "--receipt", "r1")
        self.assertEqual(self.cli("log")[0]["state"], "sent")

    def test_retry_requires_evidence_and_fresh_key(self):
        self.cli("init")
        key = self.rows()[0]["key"]
        token = self.hold()
        with self.assertRaises(ValueError):
            self.cli("close", token, "--verified", "failed", "--evidence", "超时")
        self.cli("close", token, "--verified", "not-sent", "--evidence", "操作者确认未点击")
        args = ["reserve", "P01", "--thread", "T", "--key"]
        with self.assertRaises(ValueError):
            self.cli(*args, key, "--retry-of", token)
        fresh = self.rows()[0]["key"]
        with self.assertRaises(ValueError):
            self.cli(*args, fresh)
        self.assertEqual(self.cli(*args, fresh, "--retry-of", token)["token"], "P01.2")
        with self.assertRaises(ValueError):
            self.cli("sent", token, "--receipt", "stale")

    def test_first_auto_match_pair_and_changed_bytes(self):
        from PIL import Image
        self.first.pop("mode")
        self.plan["modes"].update(first=[1], pair=[1])
        self.save()
        self.cli("init")
        self.assertIn("首帧", self.rows()[0]["next"])
        img = Image.new("RGB", (64, 36))
        img.save(self.root / "P01.jpg")
        key = self.rows()[0]["key"]
        Image.new("RGB", img.size, "white").save(self.root / "P01.jpg")
        with self.assertRaisesRegex(ValueError, "失效"):
            self.cli("reserve", "P01", "--thread", "T", "--key", key)
        img.save(self.root / "P01.png")
        self.assertNotIn("key", self.rows()[0])
        self.first.update(mode="pair", first="P01.jpg", last="P01.png")
        self.save()
        req = self.rows()[0]["request"]
        self.assertEqual([f["role"] for f in req["files"]], ["首帧", "尾帧"])
        self.assertNotIn(str(self.root), req["prompt"])

    def test_reference_order_and_limit(self):
        from PIL import Image
        refs = [{"file": "人.png", "role": "船长"}, {"file": "船.png", "role": "船型"}]
        for ref in refs:
            Image.new("RGB", (36, 36)).save(self.root / ref["file"])
        self.first.update(mode="reference", refs=refs)
        self.plan["modes"]["reference"] = [1]
        self.save()
        self.cli("init")
        self.assertNotIn("key", self.rows()[0])
        self.plan["max_images"] = 2
        self.save()
        row = self.rows()[0]
        self.assertIn("图1参考：船长", row["request"]["prompt"])
        refs.reverse()
        self.save()
        self.assertNotEqual(self.rows()[0]["key"], row["key"])

    def test_no_renumber_or_duplicate_receipt(self):
        self.receive()
        self.plan["shots"] = [self.first, dict(self.first, id="P03")]
        self.save()
        self.assertNotIn("key", self.rows()[1])
        with self.assertRaisesRegex(ValueError, "回执"):
            self.cli("adopt", "P03", "--thread", "T", "--receipt", "r1")
        self.plan["shots"] = [dict(self.first, id="P03", action="换词")]
        self.save()
        self.assertNotIn("key", self.rows()[0])
        self.assertIn("P01.1", self.cli()["warning"])

    def test_legacy_import_does_not_send(self):
        self.first["mode"] = "first"  # old image is unavailable
        self.save()
        self.assertIn("adopt", self.cli()["next"])
        self.cli("init")
        self.cli("adopt", "P01", "--thread", "T")
        self.assertEqual(self.rows()[0]["state"], "unknown")
        self.cli("sent", "P01.1", "--receipt", "r1")
        self.assertNotIn("key", self.rows()[0])
        self.cli("close", "P01.1", "--verified", "failed", "--evidence", "任务明确失败")
        self.assertEqual(self.cli("log")[0]["reason"], "failed")

    def test_legacy_import_cannot_be_repeated_as_new_text_shot(self):
        self.plan["shots"] = [self.first, dict(self.first, id="P03")]
        self.save()
        self.cli("init")
        self.cli("adopt", "P01", "--thread", "T", "--receipt", "old")
        self.assertNotIn("key", self.rows()[1])

    def test_correct_a_wrong_download_without_a_new_generation(self):
        self.first["sound"] = "一声汽笛"
        self.save()
        t = self.receive()
        args = ("--receipt", "r1", "--original")
        (self.root / "x.mp4").write_bytes(container_bytes())
        (self.root / "y.mp4").write_bytes(container_bytes(audio=True))
        self.cli("collect", t, "x.mp4", *args)
        self.assertIn("未检出音轨", self.rows()[0]["next"])
        with self.assertRaises(ValueError):
            self.cli("collect", t, "y.mp4", *args)
        self.cli("collect", t, "y.mp4", *args, "--replace-reason", "原消息中另有带声原片")
        log = self.cli("log")
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["replaced"][0]["media"]["file"], "x.mp4")
        self.assertTrue(log[0]["media"]["audio"])
        self.assertNotIn("未检出音轨", self.rows()[0]["next"])
        self.assertNotIn("key", self.rows()[0])
        self.cli("accept", t, "--observed", "已入港")
        with self.assertRaises(ValueError):
            self.cli("collect", t, "x.mp4", *args, "--replace-reason", "禁止改验收片")

    def test_source_and_download_errors_do_not_unlock_submission(self):
        t = self.receive()
        (self.root / "x.mp4").write_bytes(b"<html>")
        for receipt, path in (("r2", "x.mp4"), ("r1", "x.mp4"), ("r1", "../x.mp4")):
            with self.assertRaises(ValueError):
                self.cli("collect", t, path, "--receipt", receipt, "--original")
        self.assertEqual(self.rows()[0]["state"], "sent")
        (self.root / "x.mp4").write_bytes(container_bytes())
        self.cli("collect", t, "x.mp4", "--receipt", "r1", "--original")
        self.assertNotIn("key", self.rows()[1])
        with self.assertRaises(ValueError):
            self.cli("accept", t, "--observed", "过", "--trim", "0", "2")
        (self.root / "x.mp4").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "字节"):
            self.cli("accept", t, "--observed", "过")
        self.assertEqual(self.rows()[0]["state"], "collected")

    def test_observed_handoff_and_full_return_prefix(self):
        self.review()
        row = self.rows()[1]
        self.assertIn("尚未靠岸", row["request"]["prompt"])
        self.assertNotIn("船靠岸", row["request"]["prompt"])
        self.assertEqual(row["request"]["files"][0]["role"], "续写原片")
        token = self.hold(1)
        self.cli("sent", token, "--receipt", "r2")
        args = ("collect", token, "续片.mp4", "--receipt", "r2", "--original")
        path = self.root / "续片.mp4"
        path.write_bytes((self.root / "原片.mp4").read_bytes())
        with self.assertRaisesRegex(ValueError, "归属"):
            self.cli(*args)
        path.write_bytes(container_bytes(seconds=2))
        with self.assertRaisesRegex(ValueError, "预期"):
            self.cli(*args)
        self.cli(*args, "--prefix", "1")
        with self.assertRaises(ValueError):
            self.cli("accept", token, "--observed", "绳已抛出", "--trim", "0", "2")
        self.cli("accept", token, "--observed", "绳已抛出")
        self.assertEqual(self.cli()["edit"][1]["trim"], [1, 2])
        path.unlink()
        self.assertNotIn("edit", self.cli())
        self.assertNotIn("key", self.rows()[1])

    def test_bad_tail_and_replaced_parent(self):
        self.review("--trim", "0.1", "0.9")
        self.assertIn("坏尾", self.rows()[1]["next"])
        (self.root / "原片.mp4").write_bytes(b"x")
        self.assertNotIn("key", self.rows()[1])
        with self.assertRaises(ValueError):
            self.cli("close", "P01.1", "--verified", "rejected", "--evidence", "不能丢弃")

    def test_extension_plus_identity_needs_its_own_capability(self):
        from PIL import Image
        self.review()
        Image.new("RGB", (32, 32)).save(self.root / "人.png")
        self.second.update(mode="extend_ref", refs=[{"file": "人.png", "role": "船长衣着"}])
        self.save()
        self.assertNotIn("key", self.rows()[1])
        self.plan["modes"]["extend_ref"] = [1]
        self.save()
        row = self.rows()[1]
        self.assertIn("key", row)
        self.assertEqual([f["role"] for f in row["request"]["files"]], ["续写原片", "船长衣着"])
        self.assertIn("图1参考：船长衣着", row["request"]["prompt"])

    def test_invalid_plan_refused_before_init(self):
        for change in ({"id": "P01"}, {"after": "P02"}, {"first": "x.png"}, {"seconds": True}):
            self.plan["shots"][1] = dict(self.second, **change)
            self.save()
            with self.assertRaises(ValueError):
                self.cli("init")
        self.file.write_text('{"shots":[],"shots":[]}', "utf-8")
        with self.assertRaisesRegex(ValueError, "重复"):
            self.cli("init")
        self.assertFalse((self.root / ".muse.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
