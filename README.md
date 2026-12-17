# dsh-vision-local

**给 DeepSeek Harness（DSH）用的本地识图工具**：PP-OCR 文字识别、按文字定位、裁剪放大、n×n 切块、图片信息探测。

完全离线：不要 API Key、不联网。OCR 用 RapidOCR（PP-OCRv4 ONNX），Windows 上可用系统 OCR 兜底。

## 为什么需要它

模型看到的图会先被压到约 1.65 MP，小字和细节会糊掉。这套工具让模型能：

- 用专用 OCR 引擎**读出文字**，而不是从像素里猜
- **先找文字位置**，再裁剪放大那一块看
- 把大图**切成块**，每块都以接近原始分辨率送达

实测（本机，带标准答案）：2400×1600 密集表格，PP-OCR 与原生识图都是 100%；小字 9 行测试 PP-OCR 99.1%。

## 工具

| 工具 | 作用 |
| --- | --- |
| `vision_local_probe` | 看图的信息：尺寸、格式、体积、亮度（是否深色背景）、送模型前会被压缩到多少 |
| `vision_local_ocr` | 识别文字：`engine`(auto/rapid/win)、`box` 区域、`scale` 放大、`preprocess`(auto/dark/none)、`with_boxes` 坐标 |
| `vision_local_find` | 在图上找一段文字，返回包含它的行和像素框 `[x0,y0,x1,y1]`（拿到框交给 `vision_local_crop`） |
| `vision_local_crop` | 裁剪 + 放大一块区域，返回新图路径（再用 `read_image` / 你的看图工具看） |
| `vision_local_grid` | 把整张图切成 n×n 块，返回每个块的路径和坐标 |

`vision_local_crop` / `vision_local_grid` 返回的是 JSON 里的文件路径；模型拿到后用自己看图的工具打开即可。

## 安装

### 方式 A：作为 DSH 插件（推荐）

> **注意：npm 上的 `dsh-vision-local` 是另一个项目（作者 glorynpm），不是本仓库。**
> 不要运行 `npm install dsh-vision-local` 或 `dsh plugin add dsh-vision-local`，那会装错包。
> 请先 `git clone` 本仓库，再用本地路径（`link:` 或 `file:`）安装。

```bash
# 1. 克隆本仓库（不要用 npm 上的同名包）
git clone https://github.com/FPDLDX/dsh-vision-local.git

# 2. 把本地目录装进正在使用的 profile（web / desktop 看你现在跑哪个）
dsh plugin --profile <profile> add link:<克隆目录的绝对路径>

# 没有 dsh 命令时，在 ~/.dsh/profiles/<profile> 下手工等价：
#   pnpm add link:<克隆目录的绝对路径>
#   再把 "dsh-vision-local" 加进该 profile 的 package.json 的 dsh.profile.bundles
# （用 pnpm add file:<路径> 也可以，0.1.1 起 cordis.patch.yml 已在 files 白名单里）

# 3. 建 Python 环境（一次）
node <克隆目录的绝对路径>/scripts/setup.mjs   # 创建 ~/.dsh/cache/dsh-vision-local/venv 并安装依赖

# 4. 重启 DSH
```

安装脚本会建一个托管 venv（`~/.dsh/cache/dsh-vision-local/venv`）并装 `pillow numpy rapidocr_onnxruntime`，先走清华镜像，失败再回退 PyPI。`link:` 安装时 `node_modules/dsh-vision-local` 指向克隆目录，目录里的 `cordis.patch.yml` 必须在，否则 DSH 会跳过这个 bundle。

### 方式 B：作为标准 MCP 服务器（Claude Desktop / 其它 MCP 客户端）

```jsonc
{
  "mcpServers": {
    "vision": {
      "command": "<你的 python.exe 绝对路径>",
      "args": ["<仓库目录>/python/server.py"]
    }
  }
}
```

服务用 `mcp<2`（FastMCP 1.x）——依赖 Python ≥ 3.10。

### 依赖

- Node ≥ 20（DSH 插件）
- Python 3.10+ 和 Pillow（裁剪/切块/探测）；`numpy` + `rapidocr_onnxruntime`（OCR）。Windows 上没装 RapidOCR 时自动退回 Windows.Media.Ocr
- 支持 Windows / macOS / Linux

## 配置

- 环境变量 `DSH_VISION_PYTHON` 或插件配置 `python: "C:\\path\\to\\python.exe"` —— 指定解释器
- 插件配置 `timeoutMs` —— 单次调用超时，默认 120000 ms
- 缓存目录可用 `DSH_HOME` 覆盖（默认 `~/.dsh`）

## 稳定性与适配

- 命令行输出强制 UTF-8（`PYTHONIOENCODING=utf-8`），Windows 下不会乱码
- 每次调用有超时，超时会杀掉子进程，不会留后台进程
- 输出不是 JSON / 退出码非 0 时，错误信息里带 stderr 尾部，便于定位
- 图片路径不存在、box 格式不对会在 Python 层给出明确报错
- `src/define-tool.js` 是 `@deepseek-ai/dsh-tools` 的离线兜底：宿主把该包打进 app.asar，插件解析不到时用它生成等价的工具定义

## 开发

```bash
node --test test/plugin.test.mjs
# 端到端（需要 Python 依赖和一张图）：
DSH_VISION_PYTHON=<python.exe> VISION_TEST_IMAGE=<some.png> node --test test/plugin.test.mjs
python test/bench.py     # OCR 准确率/耗时基准（需自行改路径）
```

## 目录

```
src/index.js      插件入口（注册 5 个工具）
src/engine.js     找 Python、起子进程、解析 JSON
src/define-tool.js 自己实现的 defineTool 兜底
python/vision.py  核心：probe / ocr / find / crop / grid + CLI
python/server.py  MCP stdio 服务器
python/winocr.ps1 Windows OCR 辅助脚本（UTF-8 BOM）
scripts/setup.mjs 建 venv + 装依赖
test/             测试
```

## 许可

MIT。全部代码为本项目自写。运行时依赖（各自按其许可证分发）：Pillow、numpy、RapidOCR；可选 Windows OCR（仅 Windows）。
