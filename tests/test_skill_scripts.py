import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
EXAMPLES_DIR = REPO_ROOT / "examples"

sys.path.insert(0, str(SCRIPTS_DIR))
os.environ["_STORYBOARD_BOOTSTRAPPED"] = "1"
os.environ["_VIDEO_PROBE_BOOTSTRAPPED"] = "1"

import length_ruler as lr  # noqa: E402
import build_storyboard_excel as bse  # noqa: E402


class TestViralCopyStoryboardCloner(unittest.TestCase):
    def test_sample_1to1_passes_triple_gate(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "length_ruler.py"),
                "--orig",
                str(EXAMPLES_DIR / "sample_orig_en.txt"),
                "--rewrite",
                str(EXAMPLES_DIR / "sample_rewrite_en.txt"),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        res = json.loads(proc.stdout)
        self.assertTrue(res["passed"])
        self.assertEqual(res["paragraph_count_orig"], 5)
        self.assertEqual(res["paragraph_count_rewrite"], 5)
        self.assertGreaterEqual(res["ratio_percent"], 93.0)
        self.assertLessEqual(res["ratio_percent"], 100.0)

    def test_rejects_merged_single_paragraph_blob(self) -> None:
        orig_5p = "\n\n".join([" ".join(["word"] * 40) for _ in range(5)])
        bad_1p = " ".join(["word"] * 195)
        with tempfile.TemporaryDirectory() as td:
            p_orig = Path(td) / "o.txt"
            p_rew = Path(td) / "r.txt"
            p_orig.write_text(orig_5p, encoding="utf-8")
            p_rew.write_text(bad_1p, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "length_ruler.py"), "--orig", str(p_orig), "--rewrite", str(p_rew)],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("段落骨架严重跑偏", proc.stdout)

    def test_rejects_gutted_paragraph_drift(self) -> None:
        orig_3p = "\n\n".join([" ".join(["word"] * 50), " ".join(["word"] * 50), " ".join(["word"] * 50)])
        bad_3p = "\n\n".join([" ".join(["word"] * 80), " ".join(["word"] * 50), " ".join(["word"] * 15)])
        with tempfile.TemporaryDirectory() as td:
            p_orig = Path(td) / "o.txt"
            p_rew = Path(td) / "r.txt"
            p_orig.write_text(orig_3p, encoding="utf-8")
            p_rew.write_text(bad_3p, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS_DIR / "length_ruler.py"), "--orig", str(p_orig), "--rewrite", str(p_rew)],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("比例失衡", proc.stdout)

    def test_windows_encodings_bom_gbk_crlf(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p_orig = Path(td) / "orig_bom.txt"
            p_rew = Path(td) / "rew_gbk.txt"
            p_orig.write_bytes("第一段爆款文案测试内容\r\n\r\n第二段爆款文案测试内容".encode("utf-8-sig"))
            p_rew.write_bytes("第一段行业改写测试内容\r\n\r\n第二段行业改写测试内容".encode("gb18030"))
            self.assertEqual(lr.read_text_smart(p_orig).count("爆款"), 2)
            self.assertEqual(lr.read_text_smart(p_rew).count("改写"), 2)

    def test_windows_cp936_console_safety(self) -> None:
        raw_buf = io.BytesIO()
        gbk_stream = io.TextIOWrapper(raw_buf, encoding="cp936", errors="strict")
        old_stdout = sys.stdout
        try:
            sys.stdout = gbk_stream
            lr._configure_utf8_stdio()
            print("Arrow ➔ Emoji 🌍 Spanish ¿Sabías? Arabic بوابة")
            sys.stdout.flush()
        finally:
            sys.stdout = old_stdout

    def test_windows_filename_sanitization_and_registry_desktop(self) -> None:
        clean = bse.sanitize_filename('Brand/Product*2.0:3.0?"Quote"|Table.xlsx')
        for ch in '<>:"/\\|?*':
            self.assertNotIn(ch, clean)
        self.assertTrue(clean.endswith(".xlsx"))

        with tempfile.TemporaryDirectory() as fake_d:
            desk = Path(fake_d) / "Redirected_Desktop"
            desk.mkdir()
            fake_winreg = types.ModuleType("winreg")
            fake_winreg.HKEY_CURRENT_USER = 1

            class DummyKey:
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    pass

            fake_winreg.OpenKey = lambda *a, **kw: DummyKey()
            fake_winreg.QueryValueEx = lambda k, name: (str(desk), 1)
            with mock.patch.dict(sys.modules, {"winreg": fake_winreg}), mock.patch(
                "platform.system", return_value="Windows"
            ):
                self.assertEqual(bse.find_desktop_dir(), desk)

    def test_stdlib_fallback_and_cli_excel_generation(self) -> None:
        spec = json.loads((EXAMPLES_DIR / "sample_storyboard_spec.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            bare_out = Path(td) / "bare.xlsx"
            bse.build_stdlib_fallback_xlsx(spec, bare_out)
            self.assertTrue(bare_out.is_file())
            self.assertGreater(bare_out.stat().st_size, 1000)

            cli_out = Path(td) / "cli:test*out?.xlsx"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "build_storyboard_excel.py"),
                    "--spec",
                    str(EXAMPLES_DIR / "sample_storyboard_spec.json"),
                    "--out",
                    str(cli_out),
                    "--no-desktop-copy",
                    "--no-open",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            meta = json.loads(proc.stdout)
            self.assertEqual(meta["status"], "ok")
            self.assertTrue(Path(meta["workspace_xlsx"]).is_file())


if __name__ == "__main__":
    unittest.main()
