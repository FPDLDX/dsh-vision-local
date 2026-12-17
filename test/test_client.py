# -*- coding: utf-8 -*-
"""End-to-end smoke test: spawn the MCP server over stdio and call every tool."""
import asyncio
import base64
import io
import json
import os
import sys
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "python" / "server.py"
IMG = os.environ.get("VISION_TEST_IMAGE", str(HERE / "ocr_test.png"))
SCREEN = os.environ.get("VISION_TEST_SCREEN", IMG)


def summarize(res) -> str:
    out = []
    for c in res.content:
        if c.type == "text":
            out.append("[text] " + (c.text or "")[:400].replace("\n", "\n        "))
        elif c.type == "image":
            raw = base64.b64decode(c.data)
            out.append(f"[image] {c.mimeType} {len(raw)} bytes")
        else:
            out.append(f"[{c.type}]")
    return "\n      ".join(out)


async def main() -> int:
    if not Path(IMG).exists():
        print(f"missing test image: {IMG} (set VISION_TEST_IMAGE)")
        return 0
    server_py = os.environ.get("SERVER_PY") or sys.executable
    params = StdioServerParameters(command=server_py, args=[str(SERVER)], env=None)
    print(f"server: {server_py}", flush=True)
    t0 = time.time()
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as s:
            await s.initialize()
            print(f"initialize ok in {int((time.time() - t0) * 1000)} ms")
            tools = await s.list_tools()
            print(f"tools ({len(tools.tools)}): " + ", ".join(t.name for t in tools.tools))
            for t in tools.tools:
                desc = (t.description or "").split("\n")[0]
                print(f"  - {t.name}: {desc[:90]}")
                if not t.inputSchema.get("properties"):
                    print("    !! no input schema properties")

            calls = [
                ("vision_probe", {"image": IMG}),
                ("vision_ocr", {"image": IMG}),
                ("vision_ocr", {"image": IMG, "with_boxes": True}),
                ("vision_find", {"image": IMG, "text": "测试"}),
                ("vision_crop", {"image": IMG, "box": "40,275,660,60", "scale": 3}),
                ("vision_grid", {"image": SCREEN, "n": 2}),
                ("vision_ocr", {"image": "D:/nope/missing.png"}),
                ("vision_crop", {"image": IMG, "box": "bad"}),
            ]
            for name, args in calls:
                t = time.time()
                try:
                    res = await s.call_tool(name, args)
                    ok = not res.isError
                    print(f"\n{name}({json.dumps(args, ensure_ascii=False)}) -> isError={res.isError} {int((time.time() - t) * 1000)}ms")
                    print("      " + summarize(res))
                except Exception as exc:  # noqa: BLE001
                    print(f"\n{name} EXCEPTION: {type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
