/**
 * dsh-vision-local — DSH plugin entry.
 *
 * Registers five local-vision tools backed by python/vision.py:
 *   vision_local_probe / vision_local_ocr / vision_local_find / vision_local_crop / vision_local_grid
 *
 * Fully offline: no API key, no network. OCR uses RapidOCR (PP-OCRv4 ONNX);
 * on Windows, Windows.Media.Ocr is the fallback engine.
 */
import { defineToolCompat } from './define-tool.js';
import { resolvePython, runVision, VisionError, SETUP_HINT } from './engine.js';

export const name = 'dsh-vision-local';
export const inject = ['tools'];

async function loadDefineTool() {
  try {
    const mod = await import('@deepseek-ai/dsh-tools');
    if (mod?.defineTool) return mod.defineTool;
  } catch { /* host bundles it into app.asar; fall through to the compat copy */ }
  const override = process.env.DSH_TOOLS_PATH;
  if (override) {
    try {
      const { pathToFileURL } = await import('node:url');
      const mod = await import(pathToFileURL(override).href);
      if (mod?.defineTool) return mod.defineTool;
    } catch { /* bad path should not kill the plugin */ }
  }
  return defineToolCompat;
}

const jsonRender = (value) => JSON.stringify(value, null, 2);

export async function apply(ctx, config = {}) {
  const defineTool = await loadDefineTool();
  const py = resolvePython(config);
  const timeoutMs = Number.isFinite(config.timeoutMs) ? config.timeoutMs : 120000;
  if (!py) {
    ctx.logger?.warn?.(`[dsh-vision-local] ${SETUP_HINT}`);
  }

  const call = async (args) => {
    try {
      return await runVision(py, args, { timeoutMs });
    } catch (e) {
      if (e instanceof VisionError) throw new Error(e.message);
      throw e;
    }
  };

  const tools = [
    defineTool({
      name: 'vision_local_probe',
      description:
        '检查一张本地图片的基本信息：尺寸、格式、体积、亮度（是否深色背景）、'
        + '以及送进模型前会被压缩到多少。在决定要不要裁剪/放大之前先调用它。返回 JSON。',
      parameters: {
        image: { type: 'string', required: true, description: '本地图片路径。' },
      },
      output: { schema: { type: 'object' }, render: jsonRender },
      async execute(args) {
        return await call(['probe', String(args.image)]);
      },
    }),

    defineTool({
      name: 'vision_local_ocr',
      description:
        '识别图片中的文字（中英文混排、截图、表格、代码、弹窗、字幕）。'
        + '比直接看像素更可靠，特别是小字、被压缩过的图、深色界面、文字密集的情况。'
        + 'engine: auto（优先 PP-OCR，失败退回 Windows OCR）| rapid | win。'
        + 'box: 可选裁剪区域 "x,y,w,h"（原图像素坐标）。scale: auto|1|2|3。'
        + 'preprocess: auto|dark|none。with_boxes=true 时每行附带 [x,y,w,h]。返回 JSON。',
      parameters: {
        image: { type: 'string', required: true, description: '本地图片路径。' },
        engine: { type: 'string', enum: ['auto', 'rapid', 'win'], description: 'OCR 引擎，默认 auto。' },
        box: { type: 'string', description: '可选裁剪区域 "x,y,w,h"（原图像素坐标）。' },
        scale: { type: 'string', description: 'OCR 前放大倍数：auto | 1 | 2 | 3，默认 auto。' },
        preprocess: { type: 'string', enum: ['auto', 'dark', 'none'], description: '预处理：auto | dark | none。' },
        with_boxes: { type: 'boolean', description: 'true 时每行附带坐标。' },
      },
      output: { schema: { type: 'object' }, render: jsonRender },
      async execute(args) {
        const cli = ['ocr', String(args.image), '--json'];
        if (args.engine) cli.push('--engine', String(args.engine));
        if (args.box) cli.push('--box', String(args.box));
        if (args.scale !== undefined && args.scale !== '') cli.push('--scale', String(args.scale));
        if (args.preprocess) cli.push('--preprocess', String(args.preprocess));
        const res = await call(cli);
        if (args.with_boxes && Array.isArray(res.lines)) {
          res.box_lines = res.lines.map((ln) => ({
            box: [ln.box[0], ln.box[1], ln.box[2] - ln.box[0], ln.box[3] - ln.box[1]],
            text: ln.text,
            score: ln.score,
          }));
        }
        return res;
      },
    }),

    defineTool({
      name: 'vision_local_find',
      description:
        '在图片里找一段文字：先 OCR，再返回包含该子串的那些行及其像素框 [x0,y0,x1,y1]。'
        + '适合"某个按钮/数字/标题在图上哪里"，找到后把 box 交给 vision_local_crop 放大看。返回 JSON。',
      parameters: {
        image: { type: 'string', required: true, description: '本地图片路径。' },
        text: { type: 'string', required: true, description: '要找的文字（子串匹配）。' },
        ignore_case: { type: 'boolean', description: '是否忽略大小写，默认 true。' },
        engine: { type: 'string', enum: ['auto', 'rapid', 'win'], description: 'OCR 引擎，默认 auto。' },
      },
      output: { schema: { type: 'object' }, render: jsonRender },
      async execute(args) {
        const cli = ['find', String(args.image), String(args.text)];
        if (args.engine) cli.push('--engine', String(args.engine));
        if (args.ignore_case === false) cli.push('--case-sensitive');
        return await call(cli);
      },
    }),

    defineTool({
      name: 'vision_local_crop',
      description:
        '裁剪图片的一个区域并放大，把细节保存成新图（返回 JSON 里的 path）。'
        + '适合看不清某块文字/图标/控件时。box="x,y,w,h"（原图像素坐标）；'
        + '输出超过约 1.6 MP 会自动缩小。拿到 path 后用 read_image 看那张图。',
      parameters: {
        image: { type: 'string', required: true, description: '本地图片路径。' },
        box: { type: 'string', required: true, description: '"x,y,w,h"，原图像素坐标。' },
        scale: { type: 'number', description: '放大倍数，默认 2。' },
        sharpen: { type: 'boolean', description: '是否锐化（压缩过的截图有帮助）。' },
        out: { type: 'string', description: '可选输出路径；默认写到 python/out/。' },
      },
      output: { schema: { type: 'object' }, render: jsonRender },
      async execute(args) {
        const cli = ['crop', String(args.image), '--box', String(args.box)];
        if (args.scale !== undefined) cli.push('--scale', String(args.scale));
        if (args.sharpen) cli.push('--sharpen');
        if (args.out) cli.push('--out', String(args.out));
        return await call(cli);
      },
    }),

    defineTool({
      name: 'vision_local_grid',
      description:
        '把整张图切成 n×n 块，每块存成单独的图片（返回 JSON 里的 tiles[].path）。'
        + '大图会被模型压缩到 ~1.65MP；切块后每块都能以接近原始分辨率看。n=2..4。'
        + '拿到 path 后用 read_image 逐块看。',
      parameters: {
        image: { type: 'string', required: true, description: '本地图片路径。' },
        n: { type: 'integer', description: '切分成 n×n，默认 2。' },
        out_dir: { type: 'string', description: '可选输出目录；默认写到 python/out/。' },
      },
      output: { schema: { type: 'object' }, render: jsonRender },
      async execute(args) {
        const cli = ['grid', String(args.image)];
        if (args.n !== undefined) cli.push('--n', String(args.n));
        if (args.out_dir) cli.push('--out-dir', String(args.out_dir));
        return await call(cli);
      },
    }),
  ];

  const disposers = [];
  for (const tool of tools) {
    try {
      const d = ctx.tools.register(tool);
      if (typeof d === 'function') disposers.push(d);
    } catch (e) {
      const msg = String(e?.message ?? e);
      if (/already registered/i.test(msg)) {
        ctx.logger?.info?.(`[dsh-vision-local] 工具 ${tool.name} 已经被注册过，跳过`);
      } else {
        ctx.logger?.warn?.(`[dsh-vision-local] 注册工具 ${tool.name} 失败：${msg}`);
      }
    }
  }
  ctx.logger?.info?.(`[dsh-vision-local] 已注册 ${disposers.length} 个视觉工具（python=${py ? py.cmd : '未找到'}）`);
  return () => {
    for (const d of disposers.reverse()) {
      try { d?.(); } catch { /* ignore */ }
    }
  };
}
