#!/usr/bin/env python3
"""
Cross-platform (macOS + Windows + Linux) Storyboard Excel Builder & Keyframe Extractor.

Hardened against real-world Windows & macOS pitfalls:
1. Safe cross-platform interpreter bootstrap via `subprocess.run` (never `os.execve`, which
   breaks asynchronously on Windows), scanning both POSIX `bin/python3` and Windows `Scripts/python.exe`.
2. Windows GBK (cp936) console protection (`reconfigure(encoding='utf-8', errors='replace')`)
   plus smart input decoding (`utf-8-sig`, `utf-8`, `utf-16`, `gb18030`) for Notepad-edited JSONs.
3. True Windows Desktop discovery via Registry (`User Shell Folders\\Desktop`) so redirected D:/E:/OneDrive
   Desktops are always found accurately.
4. Strict Windows filename sanitization (`\\/:*?"<>|`) and XML control-character stripping so
   Excel/WPS never reports corrupted XML or invalid path errors.
5. Four-tier keyframe extraction (macOS AVFoundation -> FFmpeg/imageio_ffmpeg with CREATE_NO_WINDOW ->
   OpenCV -> graceful text fallback) + zero-dependency stdlib `.xlsx` fallback with wrapText & column widths.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape


def _configure_utf8_stdio() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_configure_utf8_stdio()

ILLEGAL_WIN_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
ILLEGAL_XML_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def sanitize_filename(name: str) -> str:
    cleaned = ILLEGAL_WIN_FILENAME_RE.sub("_", name.strip()).strip(" .")
    if not cleaned:
        cleaned = "广告实拍分镜头脚本.xlsx"
    if not cleaned.lower().endswith(".xlsx"):
        cleaned += ".xlsx"
    return cleaned


def clean_excel_text(val: object) -> str:
    if val is None:
        return ""
    s = str(val).replace("\r\n", "\n").replace("\r", "\n")
    return ILLEGAL_XML_CHARS_RE.sub("", s)


def read_json_smart(path: Path) -> dict:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return json.loads(raw.decode("utf-16"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return json.loads(raw.decode("utf-8", errors="replace"))


def _win_no_window_kwargs() -> dict:
    if platform.system() == "Windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
    return {}


def _try_bootstrap_rich_python() -> None:
    """If openpyxl or PIL is missing, safely re-run in a local/cached venv via subprocess.run."""
    if os.environ.get("_STORYBOARD_BOOTSTRAPPED") == "1":
        return
    try:
        import openpyxl  # noqa: F401
        import PIL.Image  # noqa: F401
        return
    except ImportError:
        pass

    home = Path.home()
    search_roots = [
        home / ".cache" / "uv" / "archive-v0",
        Path(os.environ.get("LOCALAPPDATA", "")) / "uv" / "cache" / "archive-v0"
        if os.environ.get("LOCALAPPDATA")
        else None,
    ]

    for uv_cache in [r for r in search_roots if r and r.is_dir()]:
        openpyxl_dirs = [str(p.parent) for p in uv_cache.glob("*/openpyxl")]
        et_dirs = [str(p.parent) for p in uv_cache.glob("*/et_xmlfile")]
        pil_dirs = [str(p.parent) for p in uv_cache.glob("*/PIL")]
        extra_paths = openpyxl_dirs[:1] + et_dirs[:1] + pil_dirs

        for ep in extra_paths:
            if ep not in sys.path:
                sys.path.insert(0, ep)
        try:
            import openpyxl  # noqa: F401
            import PIL.Image  # noqa: F401
            return
        except ImportError:
            pass

        py_candidates = list(uv_cache.glob("*/bin/python3")) + list(uv_cache.glob("*/Scripts/python.exe"))
        for py_bin in py_candidates:
            env = os.environ.copy()
            env["_STORYBOARD_BOOTSTRAPPED"] = "1"
            existing_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = os.pathsep.join(extra_paths + ([existing_pp] if existing_pp else []))
            probe = subprocess.run(
                [str(py_bin), "-c", "import openpyxl, PIL.Image"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **_win_no_window_kwargs(),
            )
            if probe.returncode == 0:
                proc = subprocess.run([str(py_bin)] + sys.argv, env=env)
                sys.exit(proc.returncode)


_try_bootstrap_rich_python()


def find_desktop_dir() -> Path:
    """Accurately locate Desktop on Windows (including D:/E:/OneDrive redirected Desktops) and macOS."""
    if platform.system() == "Windows":
        try:
            import winreg  # type: ignore
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "Desktop")
                if val:
                    expanded = Path(os.path.expandvars(str(val)))
                    if expanded.is_dir():
                        return expanded
        except Exception:
            pass

    home = Path.home()
    candidates = [
        home / "Desktop",
        home / "桌面",
        home / "OneDrive" / "Desktop",
        home / "OneDrive" / "桌面",
    ]
    for c in candidates:
        if c.is_dir():
            return c
    return home / "Desktop"


def extract_keyframes(video_path: Path, timestamps: list[float], out_dir: Path) -> tuple[list[Path | None], str]:
    """Extract keyframe PNGs across macOS and Windows with 4-tier fallback. Returns (paths, method_used)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Path | None] = [None] * len(timestamps)
    if not video_path or not video_path.is_file() or not timestamps:
        return results, "none"

    # Tier 1: macOS native Swift + AVFoundation (zero external dependencies)
    if platform.system() == "Darwin" and shutil.which("swift"):
        swift_code = """
import Foundation
import AVFoundation
import AppKit

let args = CommandLine.arguments
let videoPath = args[1]
let outDir = args[2]
let tsStrings = args[3].split(separator: ",")

let url = URL(fileURLWithPath: videoPath)
let asset = AVURLAsset(url: url)
let generator = AVAssetImageGenerator(asset: asset)
generator.appliesPreferredTrackTransform = true
generator.requestedTimeToleranceBefore = .zero
generator.requestedTimeToleranceAfter = .zero
generator.maximumSize = CGSize(width: 360, height: 640)

for (idx, tsStr) in tsStrings.enumerated() {
    guard let sec = Double(tsStr) else { continue }
    let time = CMTime(seconds: sec, preferredTimescale: 600)
    do {
        let cgImage = try generator.copyCGImage(at: time, actualTime: nil)
        let rep = NSBitmapImageRep(cgImage: cgImage)
        if let png = rep.representation(using: .png, properties: [:]) {
            let outPath = String(format: "%@/shot_%02d.png", outDir, idx + 1)
            try png.write(to: URL(fileURLWithPath: outPath))
        }
    } catch {
        fputs("Frame warn at \\(sec)s: \\(error)\\n", stderr)
    }
}
"""
        with tempfile.NamedTemporaryFile("w", suffix=".swift", delete=False, encoding="utf-8") as sf:
            sf.write(swift_code)
            swift_file = sf.name
        try:
            ts_arg = ",".join(f"{max(0.0, float(t)):.2f}" for t in timestamps)
            subprocess.run(
                ["swift", swift_file, str(video_path), str(out_dir), ts_arg],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=90,
            )
        except Exception:
            pass
        finally:
            try:
                os.remove(swift_file)
            except OSError:
                pass

        extracted_any = False
        for i in range(len(timestamps)):
            p = out_dir / f"shot_{i + 1:02d}.png"
            if p.is_file() and p.stat().st_size > 0:
                results[i] = p
                extracted_any = True
        if extracted_any:
            return results, "macos_avfoundation"

    # Tier 2: ffmpeg CLI or imageio_ffmpeg (Windows / macOS / Linux)
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        try:
            import imageio_ffmpeg  # type: ignore
            ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            ffmpeg_bin = None

    if ffmpeg_bin:
        extracted_any = False
        for i, sec in enumerate(timestamps):
            p = out_dir / f"shot_{i + 1:02d}.png"
            # Avoid single quotes in filter string for maximum Windows build compatibility
            cmd = [
                ffmpeg_bin, "-y", "-ss", f"{max(0.0, float(sec)):.2f}",
                "-i", str(video_path),
                "-frames:v", "1", "-vf", "scale=360:-2",
                str(p),
            ]
            try:
                subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=30,
                    **_win_no_window_kwargs(),
                )
                if p.is_file() and p.stat().st_size > 0:
                    results[i] = p
                    extracted_any = True
            except Exception:
                continue
        if extracted_any:
            return results, "ffmpeg"

    # Tier 3: OpenCV (cv2)
    try:
        import cv2  # type: ignore
        cap = cv2.VideoCapture(str(video_path))
        if cap.isOpened():
            extracted_any = False
            for i, sec in enumerate(timestamps):
                cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, float(sec)) * 1000.0)
                ok, frame = cap.read()
                if ok and frame is not None:
                    h, w = frame.shape[:2]
                    if w > 360:
                        new_h = max(1, int(h * (360.0 / w)))
                        frame = cv2.resize(frame, (360, new_h))
                    p = out_dir / f"shot_{i + 1:02d}.png"
                    # Use imencode + Path.write_bytes so Windows non-ASCII paths never fail in cv2.imwrite!
                    ok_enc, buf = cv2.imencode(".png", frame)
                    if ok_enc:
                        p.write_bytes(buf.tobytes())
                        if p.is_file() and p.stat().st_size > 0:
                            results[i] = p
                            extracted_any = True
            cap.release()
            if extracted_any:
                return results, "opencv"
    except Exception:
        pass

    return results, "text_placeholder_fallback"


def build_with_openpyxl(spec: dict, frame_paths: list[Path | None], out_xlsx: Path) -> None:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    has_pil = False
    try:
        import PIL.Image  # noqa: F401
        from openpyxl.drawing.image import Image as XLImage
        has_pil = True
    except ImportError:
        XLImage = None  # type: ignore

    wb = openpyxl.Workbook()
    is_mac = platform.system() == "Darwin"
    cn_font_name = "PingFang SC" if is_mac else "Microsoft YaHei"

    title_font = Font(name=cn_font_name, size=15, bold=True, color="FFFFFF")
    sec_font = Font(name=cn_font_name, size=12, bold=True, color="FFFFFF")
    sub_hdr_en_font = Font(name=cn_font_name, size=11, bold=True, color="065F46")
    sub_hdr_zh_font = Font(name=cn_font_name, size=11, bold=True, color="1E3A8A")
    header_font = Font(name=cn_font_name, size=11, bold=True, color="FFFFFF")
    bold_cell_font = Font(name=cn_font_name, size=10, bold=True, color="1F2937")
    cell_font = Font(name=cn_font_name, size=10, color="111827")
    target_font = Font(name="Calibri", size=10.5, color="0F172A")
    tip_font = Font(name=cn_font_name, size=10, color="9A3412")

    title_fill = PatternFill("solid", fgColor="1E3A8A")
    sec_fill = PatternFill("solid", fgColor="0F172A")
    sub_en_hdr_fill = PatternFill("solid", fgColor="D1FAE5")
    sub_zh_hdr_fill = PatternFill("solid", fgColor="DBEAFE")
    header_fill = PatternFill("solid", fgColor="1F4E79")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")
    white_fill = PatternFill("solid", fgColor="FFFFFF")
    tip_fill = PatternFill("solid", fgColor="FFF7ED")
    en_fill = PatternFill("solid", fgColor="F0FDF4")

    thin_side = Side(border_style="thin", color="CBD5E1")
    med_navy = Side(border_style="medium", color="1E3A8A")
    border_all = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    border_box = Border(left=med_navy, right=med_navy, top=thin_side, bottom=med_navy)

    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    align_top_left = Alignment(horizontal="left", vertical="top", wrap_text=True)

    ws1 = wb.active
    ws1.title = "01_改写全文与实拍分镜头脚本"
    ws1.views.sheetView[0].showGridLines = True

    col_widths = [9, 14, 18, 16, 17, 38, 30, 36, 34, 30]
    for idx, w in enumerate(col_widths, 1):
        ws1.column_dimensions[get_column_letter(idx)].width = w

    project_title = clean_excel_text(spec.get("title", "海外爆款广告 1:1 改写与实拍分镜头脚本"))
    target_country = clean_excel_text(spec.get("target_country", "海外目标市场"))
    target_lang = clean_excel_text(spec.get("target_language", "英文"))
    length_summary = clean_excel_text(spec.get("length_check_summary", "已过时长/词数卡尺校验（93%~100%）"))
    rewritten_target = clean_excel_text(spec.get("rewritten_target_copy", "")).strip()
    rewritten_zh = clean_excel_text(spec.get("rewritten_chinese_copy", "")).strip()
    fb_post_target = clean_excel_text(spec.get("fb_post_target", "")).strip()
    fb_post_zh = clean_excel_text(spec.get("fb_post_chinese", "")).strip()
    shots = spec.get("shots", [])

    ws1.merge_cells("A1:J1")
    ws1["A1"] = f"{project_title}（投放目标：{target_country}｜投放语种：{target_lang}）"
    ws1["A1"].font = title_font
    ws1["A1"].fill = title_fill
    ws1["A1"].alignment = align_center
    ws1.row_dimensions[1].height = 36

    ws1.merge_cells("A2:J2")
    ws1["A2"] = f"【第一部分：1:1 改写后完整文案（最上方一键复制区｜{length_summary}）】"
    ws1["A2"].font = sec_font
    ws1["A2"].fill = sec_fill
    ws1["A2"].alignment = align_left
    ws1.row_dimensions[2].height = 28

    ws1.merge_cells("A3:E3")
    ws1.merge_cells("F3:J3")
    ws1["A3"] = f"改写后全文 · 地道{target_lang}投流版（零标签，直接复制配音/提词）"
    ws1["A3"].font = sub_hdr_en_font
    ws1["A3"].fill = sub_en_hdr_fill
    ws1["A3"].alignment = align_center

    ws1["F3"] = "改写后全文 · 中文审阅对译版（老板与拍摄团队核对用）"
    ws1["F3"].font = sub_hdr_zh_font
    ws1["F3"].fill = sub_zh_hdr_fill
    ws1["F3"].alignment = align_center
    ws1.row_dimensions[3].height = 26
    for c_i in range(1, 11):
        ws1.cell(row=3, column=c_i).border = border_all

    ws1.merge_cells("A4:E4")
    ws1.merge_cells("F4:J4")
    ws1["A4"] = rewritten_target
    ws1["A4"].font = target_font
    ws1["A4"].fill = en_fill
    ws1["A4"].alignment = align_top_left

    ws1["F4"] = rewritten_zh
    ws1["F4"].font = cell_font
    ws1["F4"].fill = white_fill
    ws1["F4"].alignment = align_top_left
    line_est = max(rewritten_target.count("\n"), rewritten_zh.count("\n"), len(rewritten_zh) // 36) + 4
    ws1.row_dimensions[4].height = max(160, min(320, line_est * 16))
    for c_i in range(1, 11):
        ws1.cell(row=4, column=c_i).border = border_box

    cur_row = 5
    if fb_post_target or fb_post_zh:
        ws1.merge_cells(f"A{cur_row}:E{cur_row}")
        ws1.merge_cells(f"F{cur_row}:J{cur_row}")
        ws1[f"A{cur_row}"] = f"FB 广告后台配套帖子正文 + 按钮标题（{target_lang}直接粘贴）"
        ws1[f"A{cur_row}"].font = sub_hdr_en_font
        ws1[f"A{cur_row}"].fill = sub_en_hdr_fill
        ws1[f"A{cur_row}"].alignment = align_center

        ws1[f"F{cur_row}"] = "FB 广告后台配套帖子正文 + 按钮标题（中文对照）"
        ws1[f"F{cur_row}"].font = sub_hdr_zh_font
        ws1[f"F{cur_row}"].fill = sub_zh_hdr_fill
        ws1[f"F{cur_row}"].alignment = align_center
        ws1.row_dimensions[cur_row].height = 24
        for c_i in range(1, 11):
            ws1.cell(row=cur_row, column=c_i).border = border_all

        cur_row += 1
        ws1.merge_cells(f"A{cur_row}:E{cur_row}")
        ws1.merge_cells(f"F{cur_row}:J{cur_row}")
        ws1[f"A{cur_row}"] = fb_post_target
        ws1[f"A{cur_row}"].font = target_font
        ws1[f"A{cur_row}"].fill = en_fill
        ws1[f"A{cur_row}"].alignment = align_top_left

        ws1[f"F{cur_row}"] = fb_post_zh
        ws1[f"F{cur_row}"].font = cell_font
        ws1[f"F{cur_row}"].fill = white_fill
        ws1[f"F{cur_row}"].alignment = align_top_left
        ws1.row_dimensions[cur_row].height = 110
        for c_i in range(1, 11):
            ws1.cell(row=cur_row, column=c_i).border = border_box
        cur_row += 1

    ws1.row_dimensions[cur_row].height = 12
    cur_row += 1

    ws1.merge_cells(f"A{cur_row}:J{cur_row}")
    ws1[f"A{cur_row}"] = f"【第二部分：1:1 逐镜实拍分镜头脚本（共 {len(shots)} 镜｜摄影师参照原片构图拍自家产品）】"
    ws1[f"A{cur_row}"].font = sec_font
    ws1[f"A{cur_row}"].fill = sec_fill
    ws1[f"A{cur_row}"].alignment = align_left
    ws1.row_dimensions[cur_row].height = 28
    cur_row += 1

    header_row = cur_row
    headers1 = [
        "镜号", "时间轴\n(时长)", "转化阶段", "原片构图参考\n(按此景别实拍)", "景别与运镜",
        "怎么拍自家产品\n(画面内容、人物动作与道具)", "画面花字 / 屏幕字幕",
        f"本镜改写后【{target_lang}台词】", "本镜改写后【中文意思】", "实拍避坑与导演提示"
    ]
    ws1.row_dimensions[header_row].height = 32
    for col_idx, h in enumerate(headers1, 1):
        c = ws1.cell(row=header_row, column=col_idx, value=h)
        c.font = header_font
        c.fill = header_fill
        c.alignment = align_center
        c.border = border_all

    for idx, shot in enumerate(shots, 1):
        r = header_row + idx
        img_p = frame_paths[idx - 1] if idx - 1 < len(frame_paths) else None
        has_img = bool(has_pil and img_p and img_p.is_file())
        ws1.row_dimensions[r].height = 132 if has_img else 78

        t_range = clean_excel_text(shot.get("time_range", ""))
        placeholder = "" if has_img else f"参考原片\n{t_range}\n画面构图"
        row_vals = [
            clean_excel_text(shot.get("shot_no", f"第{idx:02d}镜")),
            t_range,
            clean_excel_text(shot.get("stage", "")),
            placeholder,
            clean_excel_text(shot.get("camera", "")),
            clean_excel_text(shot.get("action", "")),
            clean_excel_text(shot.get("overlay", "")),
            clean_excel_text(shot.get("target_line", "")),
            clean_excel_text(shot.get("chinese_line", "")),
            clean_excel_text(shot.get("director_tip", "")),
        ]
        bg = zebra_fill if idx % 2 == 0 else white_fill
        for c_idx, val in enumerate(row_vals, 1):
            cell = ws1.cell(row=r, column=c_idx, value=val)
            cell.border = border_all
            if c_idx in (1, 2, 3, 4, 5):
                cell.alignment = align_center
                cell.font = bold_cell_font if c_idx in (1, 3) else cell_font
                cell.fill = bg
            elif c_idx == 8:
                cell.alignment = align_left
                cell.font = target_font
                cell.fill = en_fill
            elif c_idx == 10:
                cell.alignment = align_left
                cell.font = tip_font
                cell.fill = tip_fill
            else:
                cell.alignment = align_left
                cell.font = cell_font
                cell.fill = bg

        if has_img and XLImage is not None and img_p is not None:
            import PIL.Image as PILImage
            with PILImage.open(img_p) as im:
                iw, ih = im.size
            if ih >= iw:
                disp_h = 160
                disp_w = max(60, min(108, int(iw * (160.0 / max(ih, 1)))))
            else:
                disp_w = 108
                disp_h = max(60, min(155, int(ih * (108.0 / max(iw, 1)))))
            xl_img = XLImage(str(img_p))
            xl_img.width = disp_w
            xl_img.height = disp_h
            ws1.add_image(xl_img, f"D{r}")

    if shots:
        ws1.auto_filter.ref = f"A{header_row}:J{header_row + len(shots)}"

    orig_en = clean_excel_text(spec.get("original_english_copy", "")).strip()
    orig_zh = clean_excel_text(spec.get("original_chinese_copy", "")).strip()
    if orig_en or orig_zh:
        ws2 = wb.create_sheet(title="02_对标原片原文案备查")
        ws2.views.sheetView[0].showGridLines = True
        ws2.column_dimensions["A"].width = 56
        ws2.column_dimensions["B"].width = 56

        ws2.merge_cells("A1:B1")
        ws2["A1"] = "对标原视频提取原文案备查（英文版 + 保真中文版）"
        ws2["A1"].font = title_font
        ws2["A1"].fill = title_fill
        ws2["A1"].alignment = align_center
        ws2.row_dimensions[1].height = 32

        ws2["A2"] = "原视频英文版原文案"
        ws2["A2"].font = header_font
        ws2["A2"].fill = header_fill
        ws2["A2"].alignment = align_center
        ws2["A2"].border = border_all

        ws2["B2"] = "原视频保真中文翻译"
        ws2["B2"].font = header_font
        ws2["B2"].fill = header_fill
        ws2["B2"].alignment = align_center
        ws2["B2"].border = border_all
        ws2.row_dimensions[2].height = 28

        ws2["A3"] = orig_en
        ws2["A3"].font = target_font
        ws2["A3"].fill = zebra_fill
        ws2["A3"].alignment = align_top_left
        ws2["A3"].border = border_all

        ws2["B3"] = orig_zh
        ws2["B3"].font = cell_font
        ws2["B3"].fill = white_fill
        ws2["B3"].alignment = align_top_left
        ws2["B3"].border = border_all
        ws2.row_dimensions[3].height = 260

    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_xlsx))


def build_stdlib_fallback_xlsx(spec: dict, out_xlsx: Path) -> None:
    """Zero-dependency stdlib OpenXML `.xlsx` fallback with wrapText, column widths, and 2 sheets."""
    target_country = clean_excel_text(spec.get("target_country", "海外目标市场"))
    target_lang = clean_excel_text(spec.get("target_language", "英文"))
    project_title = clean_excel_text(spec.get("title", "海外爆款广告 1:1 改写与实拍分镜头脚本"))

    rows_s1: list[tuple[int, list[tuple[int, str]]]] = [
        (32, [(1, f"{project_title}（投放目标：{target_country}｜语种：{target_lang}）")]),
        (26, [(1, f"【第一部分：1:1 改写后全文 · {target_lang}投流版】"), (2, "【第一部分：1:1 改写后全文 · 中文审阅版】")]),
        (180, [(0, clean_excel_text(spec.get("rewritten_target_copy", ""))), (0, clean_excel_text(spec.get("rewritten_chinese_copy", "")))]),
    ]
    if spec.get("fb_post_target") or spec.get("fb_post_chinese"):
        rows_s1.append((24, [(1, f"【FB后台帖文 · {target_lang}】"), (2, "【FB后台帖文 · 中文对照】")]))
        rows_s1.append((95, [(0, clean_excel_text(spec.get("fb_post_target", ""))), (0, clean_excel_text(spec.get("fb_post_chinese", "")))]))
    rows_s1.append((14, []))
    rows_s1.append((30, [
        (1, "镜号"), (1, "时间轴(时长)"), (1, "转化阶段"), (1, "原片参考时间点"), (1, "景别与运镜"),
        (1, "怎么拍自家产品(动作与道具)"), (1, "画面花字/字幕"), (1, f"本镜{target_lang}台词"), (1, "本镜中文意思"), (1, "实拍避坑提示")
    ]))
    for idx, s in enumerate(spec.get("shots", []), 1):
        tr = clean_excel_text(s.get("time_range", ""))
        rows_s1.append((78, [
            (0, clean_excel_text(s.get("shot_no", f"第{idx:02d}镜"))),
            (0, tr),
            (0, clean_excel_text(s.get("stage", ""))),
            (0, f"参考原片 {tr}"),
            (0, clean_excel_text(s.get("camera", ""))),
            (0, clean_excel_text(s.get("action", ""))),
            (0, clean_excel_text(s.get("overlay", ""))),
            (0, clean_excel_text(s.get("target_line", ""))),
            (0, clean_excel_text(s.get("chinese_line", ""))),
            (0, clean_excel_text(s.get("director_tip", ""))),
        ]))

    def col_letter(n: int) -> str:
        res = ""
        while n > 0:
            n, rem = divmod(n - 1, 26)
            res = chr(65 + rem) + res
        return res

    def render_sheet(rows_spec: list[tuple[int, list[tuple[int, str]]]], widths: list[int]) -> str:
        cols_xml = "".join(
            f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths, 1)
        )
        r_xml = []
        for r_idx, (ht, cells) in enumerate(rows_spec, 1):
            c_xml = []
            for c_idx, (style_id, val) in enumerate(cells, 1):
                ref = f"{col_letter(c_idx)}{r_idx}"
                safe = xml_escape(clean_excel_text(val))
                c_xml.append(f'<c r="{ref}" s="{style_id}" t="inlineStr"><is><t xml:space="preserve">{safe}</t></is></c>')
            r_xml.append(f'<row r="{r_idx}" ht="{ht}" customHeight="1">{"".join(c_xml)}</row>')
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<cols>{cols_xml}</cols>'
            f'<sheetData>{"".join(r_xml)}</sheetData>'
            '</worksheet>'
        )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="10"/><name val="Microsoft YaHei"/></font>'
        '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font>'
        '</fonts>'
        '<fills count="4">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1F4E79"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1E3A8A"/></patternFill></fill>'
        '</fills>'
        '<borders count="2">'
        '<border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border><left style="thin"/><right style="thin"/><top style="thin"/><bottom style="thin"/><diagonal/></border>'
        '</borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyAlignment="1" applyBorder="1"><alignment vertical="top" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="1" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '</cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>'
    )

    s1_xml = render_sheet(rows_s1, [12, 16, 18, 18, 18, 38, 28, 36, 34, 28])
    rows_s2 = [
        (28, [(1, "原视频英文版原文案"), (1, "原视频保真中文翻译")]),
        (240, [(0, spec.get("original_english_copy", "")), (0, spec.get("original_chinese_copy", ""))]),
    ]
    s2_xml = render_sheet(rows_s2, [55, 55])

    wb_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        '<sheet name="01_改写全文与实拍分镜头脚本" sheetId="1" r:id="rId1"/>'
        '<sheet name="02_对标原片原文案备查" sheetId="2" r:id="rId2"/>'
        '</sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '</Types>'
    )

    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_xlsx, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", wb_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", s1_xml)
        zf.writestr("xl/worksheets/sheet2.xml", s2_xml)


def open_in_spreadsheet_app(xlsx_path: Path) -> str:
    """Open finished Excel in WPS Office (preferred) or default spreadsheet app on macOS & Windows."""
    system = platform.system()
    if system == "Darwin":
        wps_mac = Path("/Applications/wpsoffice.app")
        if wps_mac.exists():
            subprocess.run(["open", "-a", str(wps_mac), str(xlsx_path)], check=False)
            return "WPS Office (macOS)"
        subprocess.run(["open", str(xlsx_path)], check=False)
        return "System Default Spreadsheet App (macOS)"
    elif system == "Windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        wps_patterns = [
            os.path.join(local_app, "Kingsoft", "WPS Office", "*", "office6", "wps.exe"),
            os.path.join(prog_files, "Kingsoft", "WPS Office", "*", "office6", "wps.exe"),
            os.path.join(prog_x86, "Kingsoft", "WPS Office", "*", "office6", "wps.exe"),
        ]
        for pat in wps_patterns:
            matches = sorted(glob.glob(pat), reverse=True)
            if matches:
                subprocess.Popen([matches[0], str(xlsx_path)], **_win_no_window_kwargs())
                return "WPS Office (Windows)"
        if hasattr(os, "startfile"):
            os.startfile(str(xlsx_path))  # type: ignore[attr-defined]
            return "System Default Excel/WPS (Windows)"
    else:
        if shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", str(xlsx_path)])
            return "xdg-open (Linux)"
    return "Not opened (headless environment)"


def main() -> int:
    parser = argparse.ArgumentParser(description="Build 1:1 rewritten ad storyboard Excel and open in WPS/Excel.")
    parser.add_argument("--spec", required=True, help="Path to storyboard JSON specification file.")
    parser.add_argument("--video", default="", help="Optional path to source .mp4 video for keyframe extraction.")
    parser.add_argument("--out", required=True, help="Workspace output .xlsx path.")
    parser.add_argument("--desktop-folder", default="广告视频拆解_分镜头脚本", help="Desktop subfolder name.")
    parser.add_argument("--no-desktop-copy", action="store_true", help="Skip copying to Desktop (for unit tests).")
    parser.add_argument("--no-open", action="store_true", help="Skip opening WPS/Excel automatically (for unit tests).")
    args = parser.parse_args()

    spec_path = Path(args.spec).expanduser()
    if not spec_path.is_file():
        print(f"ERROR: spec file not found: {spec_path}", file=sys.stderr)
        return 2

    spec = read_json_smart(spec_path)
    raw_out = Path(args.out).expanduser()
    safe_name = sanitize_filename(raw_out.name)
    out_xlsx = (raw_out.parent / safe_name).resolve()
    video_path = Path(args.video).expanduser().resolve() if args.video else Path("")

    shots = spec.get("shots", [])
    timestamps = [float(s.get("timestamp_sec", 0.0)) for s in shots]

    with tempfile.TemporaryDirectory(prefix="storyboard_frames_") as tmp_frames:
        if args.video and video_path.is_file():
            frame_paths, frame_method = extract_keyframes(video_path, timestamps, Path(tmp_frames))
        else:
            frame_paths, frame_method = [None] * len(shots), "no_video_provided"

        try:
            import openpyxl  # noqa: F401
            build_with_openpyxl(spec, frame_paths, out_xlsx)
            engine_used = "openpyxl"
        except ImportError:
            build_stdlib_fallback_xlsx(spec, out_xlsx)
            engine_used = "stdlib_openxml_fallback"

        embedded_count = sum(1 for p in frame_paths if p is not None and p.is_file())

    final_open_target = out_xlsx
    desktop_copy_path = None
    if not args.no_desktop_copy:
        safe_folder = ILLEGAL_WIN_FILENAME_RE.sub("_", args.desktop_folder.strip()) or "广告视频拆解_分镜头脚本"
        desktop_dir = find_desktop_dir() / safe_folder
        desktop_dir.mkdir(parents=True, exist_ok=True)
        desktop_copy_path = desktop_dir / out_xlsx.name
        shutil.copy2(out_xlsx, desktop_copy_path)
        final_open_target = desktop_copy_path

    opened_by = "Skipped (--no-open)"
    if not args.no_open:
        opened_by = open_in_spreadsheet_app(final_open_target)

    hint = None
    if args.video and embedded_count == 0:
        py_cmd = "python" if platform.system() == "Windows" else "python3"
        hint = f"如需在表格中自动嵌入原视频高清截图，可运行: {py_cmd} -m pip install openpyxl Pillow imageio-ffmpeg"

    summary = {
        "status": "ok",
        "os": platform.system(),
        "engine": engine_used,
        "frame_extractor": frame_method,
        "shots_count": len(shots),
        "keyframes_extracted": embedded_count,
        "workspace_xlsx": str(out_xlsx),
        "desktop_xlsx": str(desktop_copy_path) if desktop_copy_path else None,
        "opened_by": opened_by,
    }
    if hint:
        summary["hint"] = hint
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
