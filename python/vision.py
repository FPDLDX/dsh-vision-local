# -*- coding: utf-8 -*-
"""
dsh-vision-local: local image-inspection toolkit (OCR / find / crop / grid / probe).

Core capabilities
-----------------
* ocr()   -- extract text (RapidOCR / PP-OCRv4 via onnxruntime, or Windows OCR fallback)
* find()  -- run OCR and return the boxes of lines containing a given string
* crop()  -- crop + upscale a region so small details survive the image downscale budget
* grid()  -- split into tiles so each tile reaches the model at native resolution
* probe() -- dimensions / format / EXIF / exposure stats

No network, no API keys. Everything runs on this machine.

CLI
---
  python vision.py probe  IMAGE
  python vision.py ocr    IMAGE [--engine auto|rapid|win] [--lang zh-Hans-CN] [--box x,y,w,h] [--scale auto|1|2] [--preprocess dark|none]
  python vision.py find   IMAGE QUERY [--engine auto|rapid|win] [--case-sensitive]
  python vision.py crop   IMAGE --box x,y,w,h [--scale 2] [--out PATH] [--sharpen] [--preview]
  python vision.py grid   IMAGE [--n 2] [--out-dir DIR]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps, ImageStat

HERE = Path(__file__).resolve().parent
OUT_DIR = HERE / "out"
WINOCR_PS1 = HERE / "winocr.ps1"
WINDOWS = os.name == "nt"
POWERSHELL = (
    r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    if WINDOWS
    else "powershell"  # non-Windows: only used by WindowsEngine.available() (always False)
)

CJK_RE = re.compile(
    "[\u2e80-\u9fff\uf900-\ufaff\ufe30-\ufe4f\u3000-\u303f\uff00-\uffef\u3040-\u30ff\uac00-\ud7af]"
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
DEBUG = os.environ.get("VISION_DEBUG", "") == "1"


def dbg(msg: str) -> None:
    if DEBUG:
        print(f"[vision {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def _ensure_out() -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUT_DIR


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]


def load_image(path: str | Path) -> Image.Image:
    """Open with EXIF rotation applied and alpha flattened onto white."""
    p = Path(path).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"image not found: {p}")
    im = Image.open(p)
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        bg.alpha_composite(im)
        im = bg.convert("RGB")
    elif im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    return im


def is_dark(im: Image.Image) -> bool:
    return ImageStat.Stat(im.convert("L")).mean[0] < 100


def is_cjk(ch: str) -> bool:
    return bool(CJK_RE.match(ch))


def despace_cjk(text: str) -> str:
    """Windows OCR inserts a space between every CJK glyph; glue them back."""
    out: list[str] = []
    for i, ch in enumerate(text):
        if (
            ch == " "
            and out
            and i + 1 < len(text)
            and is_cjk(out[-1])
            and is_cjk(text[i + 1])
        ):
            continue
        out.append(ch)
    return "".join(out)


def prepare_for_ocr(
    im: Image.Image, scale: str | int = "auto", preprocess: str = "auto"
) -> tuple[Image.Image, dict]:
    """Upscale small text and normalise white-on-dark before recognition."""
    info: dict = {"orig": im.size}
    work = im
    if preprocess == "auto":
        preprocess = "dark" if is_dark(work) else "none"
    if preprocess == "dark":
        work = ImageOps.invert(work.convert("RGB"))
        info["inverted"] = True

    if scale == "auto":
        w, h = work.size
        factor = 1
        if max(w, h) < 1200:
            factor = 2
        elif max(w, h) < 600:
            factor = 3
        if factor > 1:
            work = work.resize((w * factor, h * factor), Image.LANCZOS)
            info["upscaled"] = factor
    elif int(scale) > 1:
        w, h = work.size
        work = work.resize((w * int(scale), h * int(scale)), Image.LANCZOS)
        info["upscaled"] = int(scale)

    # never hand the engine something absurdly large
    w, h = work.size
    max_side = max(w, h)
    if max_side > 4000:
        f = 4000 / max_side
        work = work.resize((int(w * f), int(h * f)), Image.LANCZOS)
        info["downscaled_for_ocr"] = round(f, 3)
    info["ocr_input"] = work.size
    return work, info


def _box_to_xyxy(box) -> list[int]:
    xs = [p[0] for p in box]
    ys = [p[1] for p in box]
    return [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))]


def _sort_lines(lines: list[dict]) -> list[dict]:
    """Group detections into reading order: top-to-bottom, then left-to-right."""
    if not lines:
        return lines
    heights = [max(1, ln["box"][3] - ln["box"][1]) for ln in lines]
    tol = max(8, int(sum(heights) / len(heights) * 0.6))
    rows: list[list[dict]] = []
    for ln in sorted(lines, key=lambda x: x["box"][1]):
        if rows and abs(ln["box"][1] - rows[-1][0]["box"][1]) <= tol:
            rows[-1].append(ln)
        else:
            rows.append([ln])
    out: list[dict] = []
    for row in rows:
        out.extend(sorted(row, key=lambda x: x["box"][0]))
    return out


# --------------------------------------------------------------------------- #
# engines
# --------------------------------------------------------------------------- #
class RapidEngine:
    """PP-OCR (RapidOCR) running on onnxruntime -- CPU, no network after install."""

    _inst = None

    @classmethod
    def available(cls) -> bool:
        return importlib.util.find_spec("rapidocr_onnxruntime") is not None

    @classmethod
    def get(cls):
        if cls._inst is None:
            from rapidocr_onnxruntime import RapidOCR

            cls._inst = RapidOCR()
        return cls._inst

    @classmethod
    def run(cls, im: Image.Image) -> list[dict]:
        if not cls.available():
            raise RuntimeError("rapidocr_onnxruntime not installed")
        dbg("rapid: importing numpy")
        import numpy as np

        dbg("rapid: numpy ok, creating engine")
        engine = cls.get()
        dbg("rapid: engine ready, running")
        arr = np.array(im.convert("RGB"))
        result, _elapse = engine(arr)
        lines = []
        for item in result or []:
            box, text, score = item[0], item[1], float(item[2])
            if not text or not text.strip():
                continue
            lines.append({"text": text, "box": _box_to_xyxy(box), "score": round(score, 3)})
        return lines


class WindowsEngine:
    """Windows.Media.Ocr -- always present on Win10/11, weaker on small glyphs."""

    @classmethod
    def available(cls) -> bool:
        return WINDOWS and WINOCR_PS1.exists() and Path(POWERSHELL).exists()

    @classmethod
    def run(cls, path: Path, lang: str = "zh-Hans-CN") -> list[dict]:
        # Results go through a UTF-8 file, not stdout: PowerShell's console code
        # page mangles Chinese when its stdout is a pipe.
        out_json = _ensure_out() / f"winocr-{_stamp()}.json"
        cmd = [
            POWERSHELL,
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(WINOCR_PS1),
            "-Path",
            str(path),
            "-Lang",
            lang,
            "-Json",
            "-OutFile",
            str(out_json),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=120)
            dbg(f"powershell finished rc={proc.returncode}")
            if proc.returncode != 0:
                raise RuntimeError(
                    "Windows OCR failed: "
                    + proc.stderr.decode("utf-8", "replace")[:500]
                    + proc.stdout.decode("utf-8", "replace")[:300]
                )
            if not out_json.exists():
                raise RuntimeError("Windows OCR produced no output file")
            raw = out_json.read_text(encoding="utf-8").strip()
        finally:
            out_json.unlink(missing_ok=True)
        if not raw:
            return []
        data = json.loads(raw)
        lines = []
        for ln in data.get("lines", []):
            text = despace_cjk(ln.get("text", "")).strip()
            if not text:
                continue
            words = ln.get("words") or []
            if words:
                x0 = min(w["x"] for w in words)
                y0 = min(w["y"] for w in words)
                x1 = max(w["x"] + w["w"] for w in words)
                y1 = max(w["y"] + w["h"] for w in words)
            else:
                x0 = y0 = 0
                x1 = y1 = 0
            lines.append({"text": text, "box": [x0, y0, x1, y1], "score": None})
        return lines


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def probe(path: str | Path) -> dict:
    p = Path(path).expanduser()
    im = load_image(p)
    info = {
        "path": str(p),
        "size": im.size,
        "megapixels": round(im.size[0] * im.size[1] / 1e6, 2),
        "format": im.format or Image.open(p).format,
        "mode": im.mode,
        "bytes": p.stat().st_size,
        "mean_luma": round(ImageStat.Stat(im.convert("L")).mean[0], 1),
        "dark_background": is_dark(im),
        "downscale_to_165mp": round(
            min(1.0, (1650000 / (im.size[0] * im.size[1])) ** 0.5), 3
        ),
    }
    try:
        exif = Image.open(p).getexif()
        if exif:
            info["exif_orientation"] = exif.get(274)
    except Exception:
        pass
    return info


def ocr(
    path: str | Path,
    engine: str = "auto",
    lang: str = "zh-Hans-CN",
    box: tuple[int, int, int, int] | None = None,
    scale: str | int = "auto",
    preprocess: str = "auto",
    debug_dir: Path | None = None,
) -> dict:
    t0 = time.time()
    im = load_image(path)
    origin = (0, 0)
    if box:
        x, y, w, h = box
        im = im.crop((x, y, x + w, y + h))
        origin = (x, y)

    work, prep = prepare_for_ocr(im, scale=scale, preprocess=preprocess)

    used_engine = engine
    lines: list[dict] = []
    errors: list[str] = []

    def _try(name: str) -> list[dict] | None:
        dbg(f"try engine={name}")
        if name == "win" and not WindowsEngine.available():
            errors.append("win: Windows OCR 不可用（仅 Windows 上提供）")
            return None
        try:
            if name == "rapid":
                out = RapidEngine.run(work)
                dbg(f"rapid ok lines={len(out)}")
                return out
            tmp = _ensure_out() / f"ocr-{_stamp()}.png"
            work.save(tmp)
            dbg(f"saved ocr input {tmp} {work.size}")
            try:
                out = WindowsEngine.run(tmp, lang=lang)
                dbg(f"win ok lines={len(out)}")
                return out
            finally:
                tmp.unlink(missing_ok=True)
        except Exception as exc:  # noqa: BLE001
            dbg(f"engine {name} failed: {exc}")
            errors.append(f"{name}: {exc}")
            return None

    order = ["rapid", "win"] if engine == "auto" else [engine]
    for name in order:
        got = _try(name)
        if got:
            lines, used_engine = got, name
            break
        if engine == "auto":
            continue

    if debug_dir:
        debug_dir.mkdir(parents=True, exist_ok=True)
        work.save(debug_dir / f"ocr-input-{_stamp()}.png")

    # map boxes back into the coordinate space of the *original* image
    sx = im.size[0] / work.size[0]
    sy = im.size[1] / work.size[1]
    for ln in lines:
        b = ln["box"]
        ln["box"] = [
            int(b[0] * sx) + origin[0],
            int(b[1] * sy) + origin[1],
            int(b[2] * sx) + origin[0],
            int(b[3] * sy) + origin[1],
        ]
    lines = _sort_lines(lines)

    text = "\n".join(ln["text"] for ln in lines)
    return {
        "engine": used_engine,
        "text": text,
        "lines": lines,
        "line_count": len(lines),
        "prep": prep,
        "ms": int((time.time() - t0) * 1000),
        "errors": errors,
    }


def find(
    path: str | Path,
    query: str,
    ignore_case: bool = True,
    **ocr_kwargs,
) -> dict:
    """OCR the image and return the lines that contain ``query``.

    Each match is a line dict from :func:`ocr` (text / box / score), so the caller
    can feed its box straight into :func:`crop`.
    """
    q = (query or "").strip()
    if not q:
        raise ValueError("query must not be empty")
    res = ocr(path, **ocr_kwargs)
    needle = q.casefold() if ignore_case else q
    matches = []
    for ln in res["lines"]:
        hay = ln["text"].casefold() if ignore_case else ln["text"]
        if needle in hay:
            matches.append(ln)
    return {
        "query": q,
        "count": len(matches),
        "matches": matches,
        "engine": res["engine"],
        "line_count": res["line_count"],
        "ms": res["ms"],
        "text": res["text"],
        "errors": res["errors"],
    }


def crop(
    path: str | Path,
    box: tuple[int, int, int, int],
    scale: float = 2.0,
    out: str | Path | None = None,
    sharpen: bool = False,
) -> dict:
    im = load_image(path)
    x, y, w, h = box
    W, H = im.size
    x = max(0, min(x, W - 1))
    y = max(0, min(y, H - 1))
    w = max(1, min(w, W - x))
    h = max(1, min(h, H - y))
    part = im.crop((x, y, x + w, y + h))
    if scale and scale != 1:
        nw, nh = int(w * scale), int(h * scale)
        # keep the tile inside the ~1.65 MP delivery budget
        if nw * nh > 1_600_000:
            f = (1_600_000 / (nw * nh)) ** 0.5
            nw, nh = int(nw * f), int(nh * f)
            scale = round(scale * f, 2)
        part = part.resize((nw, nh), Image.LANCZOS)
    if sharpen:
        part = part.filter(ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3))
    dst = Path(out) if out else _ensure_out() / f"crop-{_stamp()}.png"
    dst.parent.mkdir(parents=True, exist_ok=True)
    part.save(dst, "PNG")
    return {
        "path": str(dst),
        "source": str(path),
        "box": [x, y, w, h],
        "scale": scale,
        "out_size": part.size,
        "out_bytes": dst.stat().st_size,
    }


def grid(path: str | Path, n: int = 2, out_dir: str | Path | None = None) -> dict:
    im = load_image(path)
    W, H = im.size
    n = max(2, min(n, 4))
    ov = int(min(W, H) * 0.02)  # 2% overlap so glyphs on the seam stay readable
    d = Path(out_dir) if out_dir else _ensure_out() / f"grid-{_stamp()}"
    d.mkdir(parents=True, exist_ok=True)
    tiles = []
    for r in range(n):
        for c in range(n):
            x0 = max(0, int(c * W / n) - ov)
            y0 = max(0, int(r * H / n) - ov)
            x1 = min(W, int((c + 1) * W / n) + ov)
            y1 = min(H, int((r + 1) * H / n) + ov)
            t = im.crop((x0, y0, x1, y1))
            dst = d / f"tile-r{r + 1}c{c + 1}.png"
            t.save(dst, "PNG")
            tiles.append(
                {"path": str(dst), "row": r + 1, "col": c + 1, "box": [x0, y0, x1 - x0, y1 - y0]}
            )
    return {"grid": n, "tiles": tiles, "source": str(path), "source_size": [W, H]}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _parse_box(raw: str) -> tuple[int, int, int, int]:
    parts = [int(float(v)) for v in re.split(r"[,\sx]+", raw.strip()) if v != ""]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("box must be x,y,w,h")
    return parts[0], parts[1], parts[2], parts[3]


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

    ap = argparse.ArgumentParser(prog="vision", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_probe = sub.add_parser("probe", help="image metadata")
    p_probe.add_argument("image")

    p_ocr = sub.add_parser("ocr", help="extract text")
    p_ocr.add_argument("image")
    p_ocr.add_argument("--engine", default="auto", choices=["auto", "rapid", "win"])
    p_ocr.add_argument("--lang", default="zh-Hans-CN")
    p_ocr.add_argument("--box", type=_parse_box, default=None)
    p_ocr.add_argument("--scale", default="auto")
    p_ocr.add_argument("--preprocess", default="auto", choices=["auto", "dark", "none"])
    p_ocr.add_argument("--json", action="store_true", help="full JSON instead of plain text")
    p_ocr.add_argument("--boxes", action="store_true", help="append [x,y,w,h] per line")

    p_crop = sub.add_parser("crop", help="crop + upscale a region")
    p_crop.add_argument("image")
    p_crop.add_argument("--box", type=_parse_box, required=True)
    p_crop.add_argument("--scale", type=float, default=2.0)
    p_crop.add_argument("--out", default=None)
    p_crop.add_argument("--sharpen", action="store_true")

    p_grid = sub.add_parser("grid", help="split into n x n tiles")
    p_grid.add_argument("image")
    p_grid.add_argument("--n", type=int, default=2)
    p_grid.add_argument("--out-dir", default=None)

    p_find = sub.add_parser("find", help="find OCR lines containing text")
    p_find.add_argument("image")
    p_find.add_argument("query")
    p_find.add_argument("--engine", default="auto", choices=["auto", "rapid", "win"])
    p_find.add_argument("--box", type=_parse_box, default=None)
    p_find.add_argument("--scale", default="auto")
    p_find.add_argument("--preprocess", default="auto", choices=["auto", "dark", "none"])
    p_find.add_argument("--case-sensitive", action="store_true")

    args = ap.parse_args(argv)

    if args.cmd == "probe":
        print(json.dumps(probe(args.image), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "ocr":
        res = ocr(
            args.image,
            engine=args.engine,
            lang=args.lang,
            box=args.box,
            scale=args.scale,
            preprocess=args.preprocess,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            if args.boxes:
                for ln in res["lines"]:
                    x0, y0, x1, y1 = ln["box"]
                    print(f"[{x0},{y0},{x1 - x0},{y1 - y0}] {ln['text']}")
            else:
                print(res["text"])
            print(
                f"\n-- engine={res['engine']} lines={res['line_count']} ms={res['ms']} prep={res['prep']}",
                file=sys.stderr,
            )
            if res["errors"]:
                print("-- errors: " + " | ".join(res["errors"]), file=sys.stderr)
        return 0

    if args.cmd == "crop":
        res = crop(args.image, args.box, scale=args.scale, out=args.out, sharpen=args.sharpen)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "grid":
        res = grid(args.image, n=args.n, out_dir=args.out_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "find":
        res = find(
            args.image,
            args.query,
            ignore_case=not args.case_sensitive,
            engine=args.engine,
            box=args.box,
            scale=args.scale,
            preprocess=args.preprocess,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
