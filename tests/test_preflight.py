import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from PIL import Image
import preflight


def fixture(size=(300, 250), color="blue", fmt="PNG", orientation=None):
    dst = io.BytesIO()
    pic = Image.new("RGB", size, color)
    flags = {}
    if orientation is not None:
        exif = pic.getexif()
        exif[274] = orientation
        flags["exif"] = exif
    pic.save(dst, fmt, **flags)
    return dst.getvalue()


class Preflight(unittest.TestCase):
    def setUp(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.root = Path(tmpdir.name)
        self.folder = self.root / "ads"
        self.folder.mkdir()
        (self.folder / "leader_728x90.jpg").write_bytes(fixture((728, 90), fmt="JPEG"))
        (self.folder / "hero_300x250.png").write_bytes(fixture())
        self.zipped = self.root / "ads.zip"
        with zipfile.ZipFile(self.zipped, "w", zipfile.ZIP_DEFLATED) as z:
            for x in self.folder.iterdir():
                z.write(x, x.name)
            z.writestr("__MACOSX/._foo.jpg", b"mac metadata")
        self.brief = self.root / "brief.csv"

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = preflight.main(list(map(str, args)))
        return code, out.getvalue(), err.getvalue()

    def test_equal_delivery(self):
        code, line, _ = self.run_cli(self.folder, "--baseline", self.zipped, "--require-match")
        self.assertEqual((code, line.strip()), (0, "2 unchanged"))

    def test_change_only(self):
        (self.folder / "hero_300x250.png").write_bytes(fixture(color="red"))
        args = (self.folder, "--baseline", self.zipped)
        code, data, _ = self.run_cli(*args, "--json")
        self.assertEqual(code, 0)
        report = json.loads(data)
        self.assertEqual(report["summary"]["changed"], 1)
        self.assertEqual(report["summary"]["flagged"], 0)
        hero = report["files"][0]
        self.assertNotEqual(hero["sha256"], hero["prior_sha256"])
        self.assertEqual(self.run_cli(*args, "--require-match")[0], 1)

    def test_renamed(self):
        (self.folder / "hero_300x250.png").rename(self.folder / "new.png")
        code, data, _ = self.run_cli(self.folder, "--baseline", self.zipped, "--json")
        self.assertEqual(code, 1)
        summary = json.loads(data)["summary"]
        self.assertEqual((summary["missing"], summary["added"], summary["unchanged"]), (1, 1, 1))

    def test_exact_limit(self):
        fake = {"a": {"bytes": 150_000, "sha256": "abc", "size": [300, 250], "issues": []}}
        self.assertEqual(preflight.compare(fake)["summary"]["flagged"], 0)
        fake["a"]["bytes"] += 1
        self.assertEqual(preflight.compare(fake)["summary"]["flagged"], 1)

    def test_brief_and_unexpected(self):
        self.brief.write_text("Filename,Width,Height,Max KB\nleader_728x90.jpg,728,90,1\n"
                              "missing.jpg,300,250,150\n", encoding="utf-8-sig")
        code, out, _ = self.run_cli(self.folder, "--brief", self.brief)
        self.assertEqual(code, 1)
        for text in ("missing file", "not in brief", "over 1 KB"):
            self.assertIn(text, out)

    def test_custom_placement(self):
        (self.folder / "social.png").write_bytes(fixture((640, 640)))
        self.assertEqual(self.run_cli(self.folder)[0], 1)
        self.assertEqual(self.run_cli(self.folder, "--any-size")[0], 0)
        self.brief.write_text("Filename,Width,Height\nhero_300x250.png,300,250\n"
                              "leader_728x90.jpg,728,90\nsocial.png,640,640\n")
        self.assertEqual(self.run_cli(self.folder, "--brief", self.brief)[0], 0)

    def test_corrupt_png(self):
        (self.folder / "hero_300x250.png").write_bytes(b"not an image")
        code, out, _ = self.run_cli(self.folder)
        self.assertEqual(code, 1)
        self.assertIn("unreadable image", out)

    def test_file_name_and_type(self):
        (self.folder / "leader_728x90.jpg").write_bytes(fixture())
        code, out, _ = self.run_cli(self.folder)
        self.assertEqual(code, 1)
        self.assertIn("filename size", out)
        self.assertIn("extension does not match", out)

    def test_orientation(self):
        (self.folder / "hero_300x250.png").unlink()
        (self.folder / "hero_300x250.jpg").write_bytes(fixture((250, 300), fmt="JPEG", orientation=6))
        code, out, _ = self.run_cli(self.folder)
        self.assertEqual(code, 1)
        self.assertIn("EXIF rotation", out)
        self.assertNotIn("filename size", out)

    def test_empty_and_invalid_inputs(self):
        self.assertEqual(self.run_cli(self.root / "missing")[0], 2)
        with zipfile.ZipFile(self.zipped, "w"):
            pass
        self.assertEqual(self.run_cli(self.zipped)[0], 2)
        self.zipped.write_bytes(b"broken zip")
        self.assertEqual(self.run_cli(self.zipped)[0], 2)

    def test_ambiguous_names(self):
        for names in (["a.png", "A.png"], ["../outside.png"], ["foo\nbar.jpg"],
                      ["/absolute.png"], ["inside/../other.jpg"], ["e\u0301.png", "é.png"]):
            with self.subTest(names=names):
                with zipfile.ZipFile(self.zipped, "w") as z:
                    for name in names:
                        z.writestr(name, fixture())
                self.assertEqual(self.run_cli(self.zipped)[0], 2)
                self.assertFalse((self.root / "outside.png").exists())

    def test_bad_briefs(self):
        for content in ("", "Filename,Width,Height\nx.png,0,20\n",
                        "Filename,Width,Height\nx.png,300,250\nX.png,300,250\n",
                        "Filename,Width,Height\nx.png,200\n", "file,w,h\nx,1,1"):
            with self.subTest(content=content):
                self.brief.write_text(content)
                self.assertEqual(self.run_cli(self.folder, "--brief", self.brief)[0], 2)

    def test_paths_stay_distinct(self):
        with zipfile.ZipFile(self.zipped, "w") as z:
            for folder in ("en", "fr"):
                z.writestr(folder + "/ad.png", fixture())
        code, data, _ = self.run_cli(self.zipped, "--json")
        self.assertEqual(code, 0)
        self.assertEqual([x["path"] for x in json.loads(data)["files"]], ["en/ad.png", "fr/ad.png"])


if __name__ == "__main__":
    unittest.main()
