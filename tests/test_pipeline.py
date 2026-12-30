"""Offline tests. Only copy source files into an isolated, disposable library."""
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools/muse-video-v1"))
import av_alignment
import frame_inventory
import make_sample
import report_quality
import speech
import video


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class PortableLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        space = tempfile.TemporaryDirectory()
        cls.addClassCleanup(space.cleanup)
        cls.root = Path(space.name)
        cls.tool = cls.root / "tools/muse-video-v1"
        cls.tool.mkdir(parents=True)
        for src in (ROOT / "tools/muse-video-v1").glob("*.py"):
            shutil.copyfile(src, cls.tool / src.name)
        shutil.copyfile(ROOT / "pipeline.py", cls.root / "pipeline.py")
        cls.clip = cls.root / "合成 样片.mp4"
        make_sample.make_sample(cls.clip)

    def cli(self, *args, fails=False):
        res = subprocess.run([sys.executable, "-X", "utf8", self.root / "pipeline.py", *args],
                             capture_output=True, encoding="utf-8", cwd=self.root)
        if fails:
            self.assertNotEqual(res.returncode, 0)
            return res.stderr
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def test_consent(self):
        with self.assertRaisesRegex(ValueError, "allow-mto"):
            video.route("https://weixin.qq.com/sph/OfflineTest")
        self.assertIn("授权", self.cli("analyze", self.clip, "--allow-cloud", fails=True))
        self.assertIn("allow-cloud", self.cli("analyze", self.clip, "--engine", "groq", fails=True))
        self.assertIn("archive", self.cli("analyze", self.clip, "--keep-frames", fails=True))

    def test_speech_local_and_cloud_fallback(self):
        local = {"model": "mock", "segments": [], "words": [], "language": "zh"}
        output = self.root / "asr"
        for flags in ([], ["--allow-cloud"]):
            argv = ["speech.py", str(self.clip), "--out-dir", str(output), "--deep", "--no-cache", *flags]
            with patch.object(sys, "argv", argv), patch.object(sys, "stdout", io.StringIO()), \
                    patch.object(speech, "transcribe_groq", side_effect=OSError("mock failure")) as cloud, \
                    patch.object(speech, "transcribe_local", return_value=local.copy()):
                speech.main()
                self.assertEqual(cloud.call_count, int(bool(flags)))
            tr = read_json(output / "transcript.json")
            self.assertEqual(tr["engine"], "local")
            self.assertEqual("fallback_reason" in tr, bool(flags))

    def test_groq_request_shape_offline(self):
        import os
        payload = io.BytesIO(b'{"segments":[]}')
        with patch.dict(os.environ, {"GROQ_API_KEY": "placeholder"}), \
                patch.object(speech.urllib.request, "build_opener") as opener:
            opener.return_value.open.return_value = payload
            wav = self.root / "fixture.wav"
            wav.write_bytes(b"synthetic audio")
            self.assertEqual(speech.groq_request(wav, "zh"), {"segments": []})
            request = opener.return_value.open.call_args.args[0]
            self.assertEqual(request.full_url, speech.GROQ_URL)
            self.assertIn(b"whisper-large-v3", request.data)
            self.assertIn(b"synthetic audio", request.data)
            self.assertNotIn(wav.name.encode(), request.data)
            self.assertTrue(request.has_header("Authorization"))

    def test_cross_check(self):
        tr = {"segments": [{"start": 0, "end": 2, "text": "开始"},
                           {"start": 2, "end": 4, "text": "待核对"},
                           {"start": 4, "end": 6, "text": "哦"}]}
        ac = {"speech_segments": [{"start": 0, "end": 2}], "speech_prob_0p1s": [0.9]*20 + [0.0]*40}
        result = av_alignment.suppress_hallucinations(tr, ac)
        self.assertEqual([s["text"] for s in result["clean_segments"]], ["开始"])
        self.assertEqual(result["flags"][0]["status"], "pending_review")
        self.assertTrue(result["flags"][1]["removed"])
        self.assertEqual(len(result["raw_segments"]), 3)

    def test_deep_archive(self):
        item = self.cli("analyze", self.clip, "--depth", "deep", "--engine", "off",
                        "--archive", "--keep-frames", "--title", "合成三色 <abc>")
        self.assertEqual(item["cuts"], [2.0, 4.0])
        self.assertEqual(item["failed_modules"], [])
        self.assertEqual(item["status"], "部分完成")
        key = item["id"]
        path = Path(item["folder"])
        av = path / "av2"
        self.assertTrue((av / "contact_sheet.jpg").is_file())
        self.assertTrue((av / "opening_sheet.jpg").is_file())
        self.assertTrue((path / "evidence/contact_sheet_evidence.jpg").is_file())
        self.assertEqual(item["frame_problems"], [])
        inventory = read_json(av / "frame_inventory.json")
        sources = {s["file"]: s["frames"] for s in inventory["sources"]}
        self.assertEqual(sources["opening_sheet.jpg"], 6)
        self.assertEqual(sources["opening.jpg"], 30)
        self.assertEqual(sources["contact_sheet.jpg"], 12)
        self.assertEqual(sources["contact_sheet_evidence.jpg"], len(read_json(path / "report.json")["sample_seconds"]))
        self.assertEqual(inventory["opening_sheet_frames_generated"], 36)
        self.assertEqual(inventory["contact_sheet_frames_generated"], 12 + sources["contact_sheet_evidence.jpg"])
        self.assertTrue((av / "timeline.html").is_file())
        beats = read_json(av / "beat_analysis.json")
        self.assertTrue(beats["reliable"])
        self.assertAlmostEqual(beats["bpm"], 120, delta=5)
        self.assertEqual(beats["cut_sync"]["total"], 2)
        self.assertIn("合成三色 &lt;abc&gt;", (self.tool / "style_library.html").read_text(encoding="utf-8"))
        # Fixture ground truth from make_sample.py. Never reuse these observations for real media.
        sem = {"filled": True, "viewed_frames": ["contact_sheet.jpg"], "viewed_contact_frames": 12,
               "viewed_image_files": ["contact_sheet.jpg"], "viewed_extra_frames": 0, "viewed_opening_frames": 0,
               "video_type": "合成样片", "subtitle_segments": [], "line_relations": [],
               "style": {"剪辑节奏": "2 秒一切", "视觉记忆点": "纯色切换"},
               "style_tags": {"色彩": ["三色练习"], "剪辑节奏": ["等长切换"]}, "content_tags": ["色块"],
               "production_guidance": {"剪辑": "2 秒与 4 秒切换色块"},
               "shots": [{"shot": i+1, "content": color, "camera": "固定机位"}
                         for i, color in enumerate(["蓝色", "黄色", "红色"])],
               "internal_events": [{"start": i*2, "end": i*2+2, "event": color}
                                   for i, color in enumerate(["蓝色", "黄色", "红色"])]}
        # A 6-cell image must not borrow credit from a 30-cell image of the same segment.
        sem.pop("viewed_frames")
        invalid = dict(sem, viewed_image_files=["contact_sheet.jpg", "opening_sheet.jpg"], viewed_opening_frames=30)
        (av / "visual_semantics.json").write_text(json.dumps(invalid), encoding="utf-8")
        rejected = self.cli("finish", key)
        self.assertEqual(rejected["status"], "部分完成")
        self.assertIn("超过", rejected["frame_problems"][0])
        self.assertIn("部分完成", (av / "style_card.md").read_text(encoding="utf-8"))
        self.assertEqual(read_json(path / "unified_v22.json")["frames"]["opening_viewed"], "未知")
        self.assertFalse(self.cli("library", "search", "三色练习"))
        sem.update(viewed_image_files=["contact_sheet.jpg", "../evidence/opening.jpg"], viewed_opening_frames=30)
        (av / "visual_semantics.json").write_text(json.dumps(sem), encoding="utf-8")
        done = self.cli("finish", key)
        checks = read_json(av / "report_quality.json")["items"]
        self.assertEqual(done["status"], "完整", [i for i in checks if not i["ok"]])
        self.assertEqual(done["frame_problems"], [])
        self.assertEqual(read_json(path / "unified_v22.json")["frames"]["opening_viewed"], 30)
        # Regenerate the index from a modified declaration without trusting a stale "ok".
        (av / "visual_semantics.json").write_text(json.dumps(invalid), encoding="utf-8")
        self.cli("library", "migrate")
        self.assertFalse(read_json(path / "unified_v22.json")["frames"]["verified"])
        (av / "visual_semantics.json").write_text(json.dumps(sem), encoding="utf-8")
        self.cli("library", "migrate")
        for name in ["av_analysis.md", "style_card.md"]:
            text=(av / name).read_text(encoding="utf-8")
            self.assertIn("opening.jpg 30 帧", text)
            self.assertIn("opening_sheet.jpg 6 帧", text)
        self.assertEqual(len(read_json(av / "timeline.json")["rows"]), 3)
        self.assertIsNone(self.cli("library", "search", "三色练习")[0]["rating"])
        self.cli("library", "rate", key, "overall=4", "favorite=1")
        self.cli("library", "rate", key, "overall=9", fails=True)
        self.cli("clean", key)
        self.assertFalse((path / "evidence").exists())
        self.assertFalse((av / "contact_sheet.jpg").exists())
        self.assertTrue(report_quality.check(str(av))["passed"])
        self.assertEqual(self.cli("finish", key)["status"], "完整")
        archived=read_json(av / "frame_inventory.json")
        self.assertTrue(archived["verification"]["ok"])
        self.assertFalse(any(s["exists"] for s in archived["sources"] if s["kind"]=="opening"))
        before = Path(item["keyframes"]).read_bytes()
        frames = json.loads(before)["frames"]
        self.assertGreaterEqual(len(frames), 7)
        self.assertTrue(all((path / f["path"]).is_file() for f in frames))
        self.cli("library", "migrate")
        self.assertEqual(before, Path(item["keyframes"]).read_bytes())
        match = self.cli("library", "search", "三色练习", "min_rating=4", "has_kf=1")[0]
        self.assertEqual(match["rating"], 4)
        self.assertIn("色块", match["tags"])
        self.assertTrue(self.clip.is_file())
        self.assertEqual(self.cli("library", "summarize", key)["rated"], 1)

    def test_invalid_viewing_claims(self):
        av = self.root / "negative" / "av2"
        (av / "av_frames").mkdir(parents=True)
        for name in ("contact_sheet.jpg", "opening_sheet.jpg", "av_frames/a.jpg", "av_frames/b.jpg"):
            (av / name).write_bytes(b"fixture")
        for files, counts in [
            (["missing.jpg"], {}),
            (["contact_sheet.jpg"], {"viewed_opening_frames": 1}),
            (["contact_sheet.jpg"], {"viewed_contact_frames": 13}),
            (["contact_sheet.jpg"], {"viewed_extra_frames": 1}),
            (["av_frames/a.jpg"], {"viewed_extra_frames": 2}),
            (["av_frames/a.jpg", "av_frames/a.jpg"], {"viewed_extra_frames": 2}),
            (["contact_sheet.jpg"], {"viewed_contact_frames": -1}),
            (["opening_sheet.jpg"], {"viewed_opening_frames": 1.5}),
            ([], {}),
        ]:
            with self.subTest(files=files, counts=counts):
                sem = dict(filled=True, viewed_image_files=files, **counts)
                fi = frame_inventory.build(av, 6, sem=sem)
                self.assertFalse(fi["verification"]["ok"])
        good = dict(filled=True, viewed_frames=["contact_sheet.jpg(12帧)", "av_frames/a.jpg"],
                    viewed_contact_frames=12, viewed_extra_frames=1)
        fi = frame_inventory.build(av, 6, sem=good)
        self.assertTrue(fi["verification"]["ok"])
        fi["extra_frames_generated"] = 200
        self.assertFalse(frame_inventory.verify(av, fi, good, 6)["ok"])

    def test_legacy_archived_evidence(self):
        av = self.root / "legacy" / "av2"
        av.mkdir(parents=True)
        report = {"sample_seconds": {"frame_01.jpg": 0, "frame_02.jpg": 0.5}, "visual": {"opening_frames": 10}}
        (av.parent / "report.json").write_text(json.dumps(report), encoding="utf-8")
        sem = dict(filled=True, viewed_image_files=["opening.jpg", "contact_sheet_evidence.jpg"],
                   viewed_opening_frames=10, viewed_contact_frames=2)
        fi = frame_inventory.build(av, 1, sem=sem)
        self.assertTrue(fi["verification"]["ok"])
        self.assertEqual(fi["opening_sheet_frames_generated"], 10)
        self.assertEqual(fi["contact_sheet_frames_generated"], 2)
        sem["viewed_opening_frames"]=11
        self.assertFalse(frame_inventory.build(av, 1, sem=sem)["verification"]["ok"])

    def test_short_opening_excludes_padding(self):
        short = self.root / "one_second.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", self.clip, "-t", "1", "-an",
                        "-c:v", "mpeg4", short], check=True)
        item = self.cli("analyze", short, "--depth", "deep", "--engine", "off")
        fi = read_json(Path(item["frame_inventory"]))
        sources = {s["file"]: s["frames"] for s in fi["sources"]}
        self.assertEqual(sources["contact_sheet.jpg"], 2)
        self.assertEqual(sources["opening_sheet.jpg"], 2)
        self.assertEqual(sources["opening.jpg"], 10)
        self.assertEqual(fi["opening_sheet_frames_generated"], 12)
        self.cli("clean", item["id"])

    def test_without_audio_temporary(self):
        silent = self.root / "silent.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", self.clip, "-an", "-c:v", "copy", silent], check=True)
        before = self.cli("library", "migrate")["migrated"]
        item = self.cli("analyze", silent, "--depth", "deep")
        self.assertEqual(item["audio"], "no_audio")
        self.assertEqual(item["failed_modules"], [])
        self.assertFalse(item["archived"])
        self.assertEqual(self.cli("library", "migrate")["migrated"], before)
        self.assertNotIn("无人声", Path(item["report"]).read_text(encoding="utf-8"))
        self.cli("clean", item["id"])
        self.assertFalse(Path(item["folder"]).exists())
        self.assertTrue(silent.exists())

    def test_symbolic_similarity_and_ratings(self):
        import library_v22 as lib
        con = lib.db(":memory:")
        self.addCleanup(con.close)
        for i in range(5):
            key = str(i)
            con.execute("INSERT INTO videos(id,title,duration) VALUES(?,?,?)", (key, key, 10))
            for tag, dim in [("相同物件", "内容"), ("冷调" if i < 3 else "暖调", "色彩"), ("慢推", "运镜")]:
                con.execute("INSERT INTO tags(video_id,tag,dim) VALUES(?,?,?)", (key, tag, dim))
            lib.rate(con, key, overall=5-i)
        results = lib.similar(con, "0")
        self.assertEqual(results[0]["score"], 1)
        self.assertNotIn("相同物件", results[0]["shared"])
        self.assertTrue(lib.summarize(con)["preference_comparisons"])
        self.assertFalse(lib.summarize(con, ["0", "1"])["preference_comparisons"])


if __name__ == "__main__":
    unittest.main()
