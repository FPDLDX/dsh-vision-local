# -*- coding: utf-8 -*-
"""
dsh-vision-local: local image-inspection tools (OCR / find / crop / tile / probe) over MCP stdio.

Why this exists: raw images get downscaled to ~1.65 MP before they reach the model,
so small text and fine detail are lost. These tools let the model zoom into regions
and extract text with a dedicated OCR engine instead of guessing from pixels.

Runs fully offline: PP-OCR (RapidOCR + onnxruntime) with Windows.Media.Ocr as fallback.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from mcp.server.fastmcp import FastMCP, Image  # noqa: E402

import vision as V  # noqa: E402

# Warm the heavy import once at startup: doing it inside a tool call was measured
# to stall for ~60 s in this environment (first numpy import under the MCP worker
# thread), which looks exactly like a hung tool call.
try:
    import numpy  # noqa: F401
except Exception:  # pragma: no cover - numpy is a soft dependency
    pass

mcp = FastMCP("vision")


def _err(exc: Exception) -> str:
    return f"ERROR: {type(exc).__name__}: {exc}"


@mcp.tool()
def vision_probe(image: str) -> str:
    """检查一张图片的基本信息：尺寸、格式、体积、亮度、深色背景判断，以及送进模型前会被压缩到什么比例。

    在决定“要不要裁剪/放大”之前先调用它。返回 JSON。

    Args:
        image: 本地图片路径（可以是 QQ 下载的附件路径、截图路径等）。
    """
    try:
        return json.dumps(V.probe(image), ensure_ascii=False, indent=2)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def vision_ocr(
    image: str,
    engine: str = "auto",
    box: str = "",
    scale: str = "auto",
    preprocess: str = "auto",
    with_boxes: bool = False,
) -> str:
    """识别图片中的文字（中英文混排、截图、表格、代码、弹窗、字幕都可以）。

    这是比“直接看像素”更可靠地读取文字的途径，尤其是在字很小、图片被压缩过、
    深色界面、或者文字密集的情况下。用它来确认菜单项、按钮、数字、URL、错误码等细节。

    参数:
        image: 本地图片路径。
        engine: auto（优先 PP-OCR，失败退回 Windows OCR）| rapid | win。
        box: 可选裁剪区域 "x,y,w,h"（原图像素坐标），只识别该区域。先用 vision_probe 得到尺寸。
        scale: auto | 1 | 2 | 3，OCR 前的放大倍数，字很小时用 2 或 auto。
        preprocess: auto（自动判断深色背景并反色）| dark | none。
        with_boxes: true 时每行前面附带 [x,y,w,h] 坐标，方便之后裁剪对应区域。

    返回: 按阅读顺序排列的文本行。
    """
    try:
        region = None
        if box.strip():
            region = tuple(int(float(v)) for v in box.replace("x", ",").replace(" ", ",").split(",") if v != "")
            if len(region) != 4:
                return "ERROR: box 需要是 x,y,w,h 四个数字"
        res = V.ocr(
            image,
            engine=engine,
            box=region,  # type: ignore[arg-type]
            scale=scale,
            preprocess=preprocess,
        )
        if with_boxes:
            body = "\n".join(
                f"[{ln['box'][0]},{ln['box'][1]},{ln['box'][2] - ln['box'][0]},{ln['box'][3] - ln['box'][1]}] {ln['text']}"
                for ln in res["lines"]
            )
        else:
            body = res["text"]
        meta = (
            f"-- engine={res['engine']} lines={res['line_count']} ms={res['ms']} "
            f"prep={json.dumps(res['prep'], ensure_ascii=False)}"
        )
        if res["errors"]:
            meta += " errors=" + " | ".join(res["errors"])
        if not res["lines"]:
            return f"（没有识别到文字）\n{meta}"
        return f"{body}\n\n{meta}"
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def vision_find(image: str, text: str, ignore_case: bool = True, engine: str = "auto") -> str:
    """在图片里找一段文字：OCR 后返回包含该文字的那些行及其像素框 [x0,y0,x1,y1]。

    适合"在界面上找某个按钮/数字/标题在哪"，找到后把 box 交给 vision_crop 放大看细节。

    Args:
        image: 本地图片路径。
        text: 要找的文字（子串匹配）。
        ignore_case: 是否忽略大小写，默认 true。
        engine: auto | rapid | win。

    返回: JSON（matches 每条含 text / box / score）。
    """
    try:
        res = V.find(image, text, ignore_case=ignore_case, engine=engine)
        return json.dumps(res, ensure_ascii=False, indent=2)
    except Exception as exc:  # noqa: BLE001
        return _err(exc)


@mcp.tool()
def vision_crop(
    image: str,
    box: str,
    scale: float = 2.0,
    sharpen: bool = False,
):
    """裁剪图片的一个区域并放大，把细节以原始分辨率返回到视觉上下文里。

    适用场景：图里某块文字/图标/UI 元素看不清、想看某个角落、想看某个控件的确切样子。
    先 vision_probe 拿到尺寸，或先 vision_ocr(with_boxes=true) 拿到坐标。

    Args:
        image: 本地图片路径。
        box: "x,y,w,h"，原图像素坐标。
        scale: 放大倍数，默认 2。输出超过约 1.6 MP 时会自动降到预算内。
        sharpen: 是否加一点锐化，压缩过的截图有帮助。

    返回: 裁剪后的图片（直接进入视觉上下文）+ 元信息。
    """
    try:
        parts = [int(float(v)) for v in box.replace("x", ",").replace(" ", ",").split(",") if v != ""]
        if len(parts) != 4:
            return ["ERROR: box 需要是 x,y,w,h 四个数字"]
        res = V.crop(image, tuple(parts), scale=scale, sharpen=sharpen)  # type: ignore[arg-type]
        meta = (
            f"crop {res['box']} from {res['source']} -> {res['out_size']} (scale {res['scale']})\n"
            f"saved: {res['path']}"
        )
        return [meta, Image(path=res["path"])]
    except Exception as exc:  # noqa: BLE001
        return [_err(exc)]


@mcp.tool()
def vision_grid(image: str, n: int = 2):
    """把整张图切成 n×n 块，每块单独返回。适合“整张图都看不清”时逐块看细节。

    大图（>1.65 MP）会被模型端压缩；切块后每块都能以接近原始分辨率到达视觉上下文。
    默认 2×2 四块。n 最多 4。

    Args:
        image: 本地图片路径。
        n: 切块数（2/3/4）。

    返回: 按阅读顺序排列的图块 + 元信息。
    """
    try:
        res = V.grid(image, n=n)
        out: list = [
            f"grid {res['grid']}x{res['grid']} of {res['source']} ({res['source_size'][0]}x{res['source_size'][1]}) -> {len(res['tiles'])} tiles"
        ]
        for t in res["tiles"]:
            out.append(f"r{t['row']}c{t['col']} box={t['box']} path={t['path']}")
            out.append(Image(path=t["path"]))
        return out
    except Exception as exc:  # noqa: BLE001
        return [_err(exc)]


if __name__ == "__main__":
    mcp.run()
