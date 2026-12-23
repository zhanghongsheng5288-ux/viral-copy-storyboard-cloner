#!/usr/bin/env python3
"""
Cross-language character / word / duration & paragraph-structure ruler for 1:1 viral copy cloning.

Triple physical quality gate:
1. Total length gate: must stay within [min_ratio, max_ratio] (default 93.0% ~ 100.0%).
2. Paragraph count gate (--strict-paragraphs, default ON): if original has N paragraphs (N > 1),
   rewrite MUST also have N paragraphs. Merging 5 paragraphs into 1 generic blob is IMMEDIATELY REJECTED.
3. Per-paragraph balance gate (--max-para-drift, default 0.28): each substantial paragraph must stay
   proportionate to its counterpart in the original script so no structural beat is gutted or bloated.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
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

CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]")
THAI_RE = re.compile(r"[\u0e00-\u0e7f]")


def read_text_smart(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def detect_metric_type(text: str) -> str:
    stripped = re.sub(r"\s+", "", text)
    if not stripped:
        return "words"
    cjk_count = len(CJK_RE.findall(stripped)) + len(THAI_RE.findall(stripped))
    if cjk_count / max(len(stripped), 1) >= 0.25:
        return "chars"
    return "words"


def count_units(text: str, metric: str) -> int:
    if metric == "chars":
        return len(re.sub(r"\s+", "", text))
    return len(text.strip().split())


def estimate_seconds(text: str, metric: str) -> float:
    units = count_units(text, metric)
    if metric == "chars":
        return units / 4.3
    return units / 2.6


def split_paragraphs(text: str) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    blocks = re.split(r"\n\s*\n", normalized)
    if len(blocks) > 1:
        return [b.strip() for b in blocks if b.strip()]
    return [line.strip() for line in normalized.splitlines() if line.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify 1:1 rewrite length and paragraph structure fidelity."
    )
    parser.add_argument("--orig", required=True, help="Path to original reference script text file.")
    parser.add_argument("--rewrite", required=True, help="Path to rewritten script text file.")
    parser.add_argument("--min-ratio", type=float, default=0.93, help="Minimum allowed total ratio (default: 0.93).")
    parser.add_argument("--max-ratio", type=float, default=1.00, help="Maximum allowed total ratio (default: 1.00).")
    parser.add_argument(
        "--allow-paragraph-merge",
        action="store_true",
        help="Disable strict paragraph-count matching (NOT recommended; default enforces 1:1 paragraph count).",
    )
    parser.add_argument(
        "--max-para-drift",
        type=float,
        default=0.28,
        help="Maximum allowed per-paragraph relative drift for substantial paragraphs (default: 0.28 = +/-28%%).",
    )
    parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    parser.add_argument("-o", "--out", default="", help="Optional UTF-8 file path to write output.")
    args = parser.parse_args()

    orig_path = Path(args.orig).expanduser()
    rew_path = Path(args.rewrite).expanduser()
    if not orig_path.is_file() or not rew_path.is_file():
        print("ERROR: --orig or --rewrite file does not exist.", file=sys.stderr)
        return 2

    orig_text = read_text_smart(orig_path).strip()
    rew_text = read_text_smart(rew_path).strip()

    if not orig_text or not rew_text:
        print("ERROR: --orig and --rewrite files must both be non-empty.", file=sys.stderr)
        return 2

    orig_metric = detect_metric_type(orig_text)
    rew_metric = detect_metric_type(rew_text)

    if orig_metric == rew_metric:
        compare_mode = orig_metric
        orig_val = float(count_units(orig_text, orig_metric))
        rew_val = float(count_units(rew_text, rew_metric))
        unit_label = "字(非空字符)" if compare_mode == "chars" else "词(words)"
    else:
        compare_mode = "estimated_seconds"
        orig_val = estimate_seconds(orig_text, orig_metric)
        rew_val = estimate_seconds(rew_text, rew_metric)
        unit_label = "预计口播秒数(s)"

    ratio = rew_val / orig_val if orig_val > 0 else 0.0
    length_ok = args.min_ratio <= ratio <= args.max_ratio

    orig_paras = split_paragraphs(orig_text)
    rew_paras = split_paragraphs(rew_text)

    errors: list[str] = []
    if not length_ok:
        if ratio > args.max_ratio:
            over = round(rew_val - orig_val * args.max_ratio, 1)
            errors.append(f"总长度超标约 {over} {unit_label}！请削掉说明书式的解释定语，严禁超过原稿长度。")
        else:
            under = round(orig_val * args.min_ratio - rew_val, 1)
            errors.append(f"总长度缩水约 {under} {unit_label}！请补齐原稿对应的铺垫与细节槽位，严禁阉割精髓。")

    para_count_ok = True
    if not args.allow_paragraph_merge and len(orig_paras) > 1 and len(orig_paras) != len(rew_paras):
        para_count_ok = False
        errors.append(
            f"段落骨架严重跑偏！原稿共 {len(orig_paras)} 段，改写稿却是 {len(rew_paras)} 段。"
            f"严禁把多段爆款骨架合并成一整坨普通软文！必须严格按原稿分成 {len(orig_paras)} 段逐段对位复刻。"
        )

    para_details = []
    para_balance_ok = True
    min_substantial = 35 if orig_metric == "chars" else 20
    if len(orig_paras) == len(rew_paras):
        for idx, (op, rp) in enumerate(zip(orig_paras, rew_paras), 1):
            ov = count_units(op, orig_metric) if orig_metric == rew_metric else round(estimate_seconds(op, orig_metric), 1)
            rv = count_units(rp, rew_metric) if orig_metric == rew_metric else round(estimate_seconds(rp, rew_metric), 1)
            p_ratio = (rv / ov) if ov > 0 else 1.0
            drift_bad = False
            if not args.allow_paragraph_merge and count_units(op, orig_metric) >= min_substantial:
                if abs(p_ratio - 1.0) > args.max_para_drift:
                    drift_bad = True
                    para_balance_ok = False
                    errors.append(
                        f"第 {idx} 段比例失衡（原段 {ov} vs 改写 {rv}，比例 {p_ratio*100:.1f}%，允许范围 "
                        f"{(1-args.max_para_drift)*100:.0f}%~{(1+args.max_para_drift)*100:.0f}%）："
                        f"请检查该段是否丢掉了原稿的清单/实测/复购等核心句式槽位，或塞了过多废话！"
                    )
            para_details.append({
                "paragraph": idx,
                "orig": ov,
                "rewrite": rv,
                "diff": round(rv - ov, 1),
                "ratio_percent": round(p_ratio * 100, 1),
                "drift_alert": drift_bad,
            })

    passed = length_ok and para_count_ok and para_balance_ok

    result = {
        "passed": passed,
        "length_ok": length_ok,
        "paragraph_count_ok": para_count_ok,
        "paragraph_balance_ok": para_balance_ok,
        "compare_mode": compare_mode,
        "unit": unit_label,
        "orig_total": round(orig_val, 1) if compare_mode == "estimated_seconds" else int(orig_val),
        "rewrite_total": round(rew_val, 1) if compare_mode == "estimated_seconds" else int(rew_val),
        "ratio_percent": round(ratio * 100, 2),
        "target_window_percent": [round(args.min_ratio * 100, 1), round(args.max_ratio * 100, 1)],
        "paragraph_count_orig": len(orig_paras),
        "paragraph_count_rewrite": len(rew_paras),
        "paragraphs": para_details,
        "errors": errors,
    }

    if args.json:
        output_text = json.dumps(result, ensure_ascii=False, indent=2)
    else:
        lines = []
        status_str = "PASS (总长度与逐段骨架全部达标)" if passed else "FAIL (未达标，严禁出稿，必须返工对齐骨架)"
        lines.append(f"[{status_str}] 计量口径: {unit_label}")
        lines.append(
            f"总计 -> 原稿: {result['orig_total']} | 改写稿: {result['rewrite_total']} | "
            f"比例: {result['ratio_percent']}% (要求: {result['target_window_percent'][0]}%~{result['target_window_percent'][1]}%) | "
            f"段落数: 原稿 {len(orig_paras)} 段 vs 改写 {len(rew_paras)} 段"
        )
        for p in para_details:
            flag = " [⚠️比例失衡]" if p["drift_alert"] else ""
            lines.append(
                f"  - 第{p['paragraph']}段: 原稿={p['orig']} vs 改写={p['rewrite']} "
                f"(差值={p['diff']:+}, 比例={p['ratio_percent']}%){flag}"
            )
        for err in errors:
            lines.append(f"  [拦截原因] {err}")
        output_text = "\n".join(lines)

    if args.out:
        out_p = Path(args.out).expanduser()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(output_text + "\n", encoding="utf-8")

    print(output_text)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
