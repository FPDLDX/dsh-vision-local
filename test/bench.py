# -*- coding: utf-8 -*-
"""Compare OCR engines against known ground truth (character-similarity)."""
import difflib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
import vision as V  # noqa: E402

GT = """识图能力测试 2026
第二行中文，含标点：，。！？【】
Hello Vision SDK v1.2.3 — Mixed English 测试
订单号 20261005-8848，金额 ¥1,234.56
小字灰体：深色背景上的浅灰色文字，12px 级别识别测试
反色测试 白色文字 #FFFFFF
SELECT * FROM users WHERE id = 8848;
https://example.com/path?q=识图&v=1
低对比度文字 barely readable contrast test"""


def norm(s: str) -> str:
    s = s.replace("\u3000", " ")
    s = re.sub(r"\s+", "", s)
    return s


def score(a: str, b: str) -> float:
    return round(difflib.SequenceMatcher(None, norm(a), norm(b)).ratio() * 100, 1)


def cer(a: str, b: str) -> float:
    """Character error rate via Levenshtein distance / len(gt)."""
    ga, gb = norm(a), norm(b)
    prev = list(range(len(gb) + 1))
    for i, ca in enumerate(ga, 1):
        cur = [i] + [0] * len(gb)
        for j, cb in enumerate(gb, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return round(prev[-1] / max(1, len(gb)) * 100, 1)


def main() -> int:
    img = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).parent / "ocr_test.png")
    if not Path(img).exists():
        print(f"image not found: {img}\nusage: python test/bench.py <image.png>")
        return 2
    results = {}
    for eng in ("rapid", "win"):
        try:
            r = V.ocr(img, engine=eng, scale="auto")
            results[eng] = r
        except Exception as exc:  # noqa: BLE001
            print(f"{eng}: FAILED {exc}")
    print(f"{'engine':10} {'line_sim%':>9} {'char_sim%':>10} {'CER%':>6} {'lines':>6} {'ms':>6}")
    for eng, r in results.items():
        print(
            f"{eng:10} {score(r['text'], GT):9} {score(r['text'], GT):10} {cer(GT, r['text']):6} "
            f"{r['line_count']:6} {r['ms']:6}"
        )
    print("\n=== rapid output ===")
    print(results.get("rapid", {}).get("text", "<none>"))
    print("\n=== win output ===")
    print(results.get("win", {}).get("text", "<none>"))
    print("\n=== GT ===")
    print(GT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
