#!/usr/bin/env python3
"""
Cross-platform (macOS + Windows + Linux) Video Probe & Contact-Sheet Grid Generator.

Used when the host AI environment (e.g. Codex CLI on Windows/macOS) cannot directly
read binary `.mp4` files with `read_file`, enabling the AI to inspect timestamped
storyboard contact sheets (`grid_01.png`, `grid_02.png`, ...) and optional audio track.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def _configure_utf8_stdio() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


_configure_utf8_stdio()


def _win_no_window_kwargs() -> dict:
    if platform.system() == "Windows" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}  # type: ignore[attr-defined]
    return {}


def _try_bootstrap_pil() -> None:
    if os.environ.get("_VIDEO_PROBE_BOOTSTRAPPED") == "1":
        return
    try:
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
        pil_dirs = [str(p.parent) for p in uv_cache.glob("*/PIL")]
        for ep in pil_dirs:
            if ep not in sys.path:
                sys.path.insert(0, ep)
        try:
            import PIL.Image  # noqa: F401
            return
        except ImportError:
            pass
        py_candidates = list(uv_cache.glob("*/bin/python3")) + list(uv_cache.glob("*/Scripts/python.exe"))
        for py_bin in py_candidates:
            env = os.environ.copy()
            env["_VIDEO_PROBE_BOOTSTRAPPED"] = "1"
            existing_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = os.pathsep.join(pil_dirs + ([existing_pp] if existing_pp else []))
            probe = subprocess.run(
                [str(py_bin), "-c", "import PIL.Image"],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **_win_no_window_kwargs(),
            )
            if probe.returncode == 0:
                proc = subprocess.run([str(py_bin)] + sys.argv, env=env)
                sys.exit(proc.returncode)


_try_bootstrap_pil()


def find_ffmpeg_bin() -> str | None:
    ff = shutil.which("ffmpeg")
    if ff:
        return ff
    try:
        import imageio_ffmpeg  # type: ignore
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def probe_and_sample_macos(video_path: Path, out_dir: Path, interval_sec: float) -> tuple[float, list[tuple[float, Path]], Path | None]:
    """Zero-dependency macOS AVFoundation duration probe + uniform frame sampler + m4a audio export."""
    swift_script = """
import Foundation
import AVFoundation
import AppKit

let args = CommandLine.arguments
let videoPath = args[1]
let outDir = args[2]
let step = Double(args[3]) ?? 2.5

let url = URL(fileURLWithPath: videoPath)
let asset = AVURLAsset(url: url)
let durationSec = CMTimeGetSeconds(asset.duration)
print(String(format: "DURATION=%.2f", durationSec.isFinite ? durationSec : 0.0))

let generator = AVAssetImageGenerator(asset: asset)
generator.appliesPreferredTrackTransform = true
generator.requestedTimeToleranceBefore = .zero
generator.requestedTimeToleranceAfter = .zero
generator.maximumSize = CGSize(width: 360, height: 640)

var t = 0.5
var idx = 1
while t < durationSec && idx <= 120 {
    let cm = CMTime(seconds: t, preferredTimescale: 600)
    if let cg = try? generator.copyCGImage(at: cm, actualTime: nil) {
        let rep = NSBitmapImageRep(cgImage: cg)
        if let png = rep.representation(using: .png, properties: [:]) {
            let p = String(format: "%@/frame_%03d.png", outDir, idx)
            try? png.write(to: URL(fileURLWithPath: p))
            print(String(format: "FRAME=%.2f|%@", t, p))
            idx += 1
        }
    }
    t += step
}
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".swift", delete=False, encoding="utf-8") as sf:
        sf.write(swift_script)
        sf_path = sf.name
    duration = 0.0
    frames: list[tuple[float, Path]] = []
    try:
        proc = subprocess.run(
            ["swift", sf_path, str(video_path), str(out_dir), f"{interval_sec:.2f}"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        for line in proc.stdout.splitlines():
            if line.startswith("DURATION="):
                duration = float(line.split("=", 1)[1])
            elif line.startswith("FRAME="):
                sec_s, p_s = line.split("=", 1)[1].split("|", 1)
                fp = Path(p_s)
                if fp.is_file():
                    frames.append((float(sec_s), fp))
    finally:
        try:
            os.remove(sf_path)
        except OSError:
            pass
    return duration, frames, None


def probe_and_sample_ffmpeg(ffmpeg_bin: str, video_path: Path, out_dir: Path, interval_sec: float) -> tuple[float, list[tuple[float, Path]], Path | None]:
    out_dir.mkdir(parents=True, exist_ok=True)
    probe = subprocess.run(
        [ffmpeg_bin, "-i", str(video_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        **_win_no_window_kwargs(),
    )
    duration = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
    if m:
        duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))

    fps_expr = f"1/{max(0.5, interval_sec):.2f}"
    pattern = str(out_dir / "frame_%03d.png")
    subprocess.run(
        [
            ffmpeg_bin, "-y", "-i", str(video_path),
            "-vf", f"fps={fps_expr},scale=360:-2",
            "-frames:v", "120",
            pattern,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=120,
        **_win_no_window_kwargs(),
    )
    frames: list[tuple[float, Path]] = []
    for idx, fp in enumerate(sorted(out_dir.glob("frame_*.png"))):
        sec = round(idx * interval_sec + 0.5, 2)
        frames.append((sec, fp))

    audio_out = out_dir / "audio_track.mp3"
    subprocess.run(
        [ffmpeg_bin, "-y", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(audio_out)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
        **_win_no_window_kwargs(),
    )
    return duration, frames, (audio_out if audio_out.is_file() and audio_out.stat().st_size > 0 else None)


def build_contact_sheets(frames: list[tuple[float, Path]], out_dir: Path, cols: int = 4, rows_per_grid: int = 4) -> list[Path]:
    """Tile sampled frames into 4x4 timestamped contact sheets (PIL first, macOS AppKit zero-dep fallback)."""
    if not frames:
        return []

    try:
        from PIL import Image, ImageDraw
        per_sheet = cols * rows_per_grid
        grids: list[Path] = []
        with Image.open(frames[0][1]) as im0:
            tw, th = im0.size

        for g_idx in range(math.ceil(len(frames) / per_sheet)):
            chunk = frames[g_idx * per_sheet : (g_idx + 1) * per_sheet]
            cur_rows = math.ceil(len(chunk) / cols)
            canvas = Image.new("RGB", (tw * cols, th * cur_rows), (15, 23, 42))
            draw = ImageDraw.Draw(canvas)
            for i, (sec, fp) in enumerate(chunk):
                r, c = divmod(i, cols)
                x0, y0 = c * tw, r * th
                with Image.open(fp) as im:
                    if im.size != (tw, th):
                        im = im.resize((tw, th))
                    canvas.paste(im, (x0, y0))
                mm, ss = divmod(int(sec), 60)
                label = f" {mm:02d}:{ss:02d} ({sec:.1f}s) "
                draw.rectangle([x0 + 4, y0 + 4, x0 + 118, y0 + 24], fill=(0, 0, 0))
                draw.text((x0 + 8, y0 + 8), label, fill=(250, 204, 21))
            gp = out_dir / f"contact_grid_{g_idx + 1:02d}.png"
            canvas.save(gp)
            grids.append(gp)
        return grids
    except ImportError:
        pass

    # Zero-dependency macOS AppKit native contact sheet builder when Pillow is absent
    if platform.system() == "Darwin" and shutil.which("swift"):
        swift_tile = """
import Foundation
import AppKit

let args = CommandLine.arguments
let outDir = args[1]
let cols = Int(args[2]) ?? 4
let rowsPerGrid = Int(args[3]) ?? 4
let items = args[4].split(separator: ";").map { String($0) }

guard !items.isEmpty else { exit(0) }
let firstParts = items[0].split(separator: "|")
guard firstParts.count == 2, let firstImg = NSImage(contentsOfFile: String(firstParts[1])),
      let firstRep = firstImg.representations.first else { exit(0) }
let tw = firstRep.pixelsWide
let th = firstRep.pixelsHigh
let perSheet = cols * rowsPerGrid
let totalSheets = Int(ceil(Double(items.count) / Double(perSheet)))

for g in 0..<totalSheets {
    let start = g * perSheet
    let end = min(items.count, start + perSheet)
    let chunk = Array(items[start..<end])
    let curRows = Int(ceil(Double(chunk.count) / Double(cols)))
    let cw = tw * cols
    let ch = th * curRows

    guard let bmp = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: cw, pixelsHigh: ch,
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
        colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0
    ) else { continue }

    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bmp)
    NSColor(calibratedRed: 0.06, green: 0.09, blue: 0.16, alpha: 1.0).setFill()
    NSBezierPath.fill(NSRect(x: 0, y: 0, width: cw, height: ch))

    let attrs: [NSAttributedString.Key: Any] = [
        .font: NSFont.boldSystemFont(ofSize: 13),
        .foregroundColor: NSColor(calibratedRed: 0.98, green: 0.80, blue: 0.08, alpha: 1.0)
    ]

    for (i, entry) in chunk.enumerated() {
        let parts = entry.split(separator: "|")
        guard parts.count == 2, let sec = Double(parts[0]),
              let img = NSImage(contentsOfFile: String(parts[1])) else { continue }
        let r = i / cols
        let c = i % cols
        let x0 = c * tw
        let y0 = (curRows - 1 - r) * th
        img.draw(in: NSRect(x: x0, y: y0, width: tw, height: th))

        let mm = Int(sec) / 60
        let ss = Int(sec) % 60
        let label = String(format: " %02d:%02d (%.1fs) ", mm, ss, sec)
        NSColor(calibratedWhite: 0.0, alpha: 0.78).setFill()
        NSBezierPath.fill(NSRect(x: x0 + 4, y: y0 + th - 26, width: 122, height: 22))
        (label as NSString).draw(at: NSPoint(x: x0 + 6, y: y0 + th - 24), withAttributes: attrs)
    }
    NSGraphicsContext.restoreGraphicsState()

    if let png = bmp.representation(using: .png, properties: [:]) {
        let outP = String(format: "%@/contact_grid_%02d.png", outDir, g + 1)
        try? png.write(to: URL(fileURLWithPath: outP))
        print("GRID=" + outP)
    }
}
"""
        with tempfile.NamedTemporaryFile("w", suffix=".swift", delete=False, encoding="utf-8") as sf:
            sf.write(swift_tile)
            sf_path = sf.name
        grids_mac: list[Path] = []
        try:
            payload = ";".join(f"{sec:.2f}|{fp}" for sec, fp in frames)
            proc = subprocess.run(
                ["swift", sf_path, str(out_dir), str(cols), str(rows_per_grid), payload],
                capture_output=True, text=True, timeout=60,
            )
            for line in proc.stdout.splitlines():
                if line.startswith("GRID="):
                    gp = Path(line.split("=", 1)[1])
                    if gp.is_file():
                        grids_mac.append(gp)
        finally:
            try:
                os.remove(sf_path)
            except OSError:
                pass
        return grids_mac

    return []


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract timestamped contact sheets and metadata from a video file.")
    parser.add_argument("--video", required=True, help="Path to input .mp4/.mov video file.")
    parser.add_argument("--out-dir", required=True, help="Output directory for sampled frames & contact grids.")
    parser.add_argument("--interval", type=float, default=1.0, help="Sampling interval in seconds (default: 1.0 to catch fast dynamic subtitles).")
    args = parser.parse_args()

    vp = Path(args.video).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    if not vp.is_file():
        print(f"ERROR: video file not found: {vp}", file=sys.stderr)
        return 2

    duration = 0.0
    frames: list[tuple[float, Path]] = []
    audio_file: Path | None = None
    backend = "none"

    if platform.system() == "Darwin" and shutil.which("swift"):
        duration, frames, audio_file = probe_and_sample_macos(vp, out_dir / "frames", args.interval)
        if frames:
            backend = "macos_avfoundation"

    if not frames:
        ff = find_ffmpeg_bin()
        if ff:
            duration, frames, audio_file = probe_and_sample_ffmpeg(ff, vp, out_dir / "frames", args.interval)
            if frames:
                backend = "ffmpeg"

    if not frames:
        try:
            import cv2  # type: ignore
            cap = cv2.VideoCapture(str(vp))
            if cap.isOpened():
                fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
                fcount = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
                duration = fcount / fps if fps > 0 else 0.0
                fdir = out_dir / "frames"
                fdir.mkdir(parents=True, exist_ok=True)
                t = 0.5
                idx = 1
                while (duration <= 0 or t < duration) and idx <= 64:
                    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        break
                    h, w = frame.shape[:2]
                    if w > 360:
                        frame = cv2.resize(frame, (360, max(1, int(h * 360.0 / w))))
                    ok_e, buf = cv2.imencode(".png", frame)
                    if ok_e:
                        fp = fdir / f"frame_{idx:03d}.png"
                        fp.write_bytes(buf.tobytes())
                        frames.append((round(t, 2), fp))
                        idx += 1
                    t += args.interval
                cap.release()
                if frames:
                    backend = "opencv"
        except Exception:
            pass

    grids = build_contact_sheets(frames, out_dir, cols=4, rows_per_grid=5) if frames else []

    auto_transcript = None
    if audio_file and audio_file.is_file() and os.environ.get("OPENAI_API_KEY"):
        try:
            from openai import OpenAI  # type: ignore
            client = OpenAI()
            with open(audio_file, "rb") as af:
                tr = client.audio.transcriptions.create(model="gpt-4o-mini-transcribe", file=af)
            auto_transcript = getattr(tr, "text", None) or str(tr)
        except Exception:
            auto_transcript = None

    report = {
        "status": "ok" if frames else "no_extractor_available",
        "os": platform.system(),
        "backend": backend,
        "video": str(vp),
        "duration_sec": round(duration, 2),
        "sampled_frames_count": len(frames),
        "contact_grids": [str(g) for g in grids],
        "audio_track": str(audio_file) if audio_file else None,
        "auto_audio_transcript": auto_transcript,
        "sample_frames": [{"sec": s, "path": str(p)} for s, p in frames[:20]],
    }
    if not frames:
        py_cmd = "python" if platform.system() == "Windows" else "python3"
        report["hint"] = f"当前电脑未安装视频解码组件，请运行: {py_cmd} -m pip install Pillow imageio-ffmpeg"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if frames else 1


if __name__ == "__main__":
    sys.exit(main())
