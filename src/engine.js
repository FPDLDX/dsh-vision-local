/**
 * engine.js — 找 Python、调 python/vision.py、把 JSON 拿回来。
 *
 * 插件本身是 Node 写的（DSH 插件必须是 JS）；OCR 的模型推理在
 * python/vision.py 里（RapidOCR / PP-OCRv4 + Pillow）。这里只做桥接，
 * 所有失败都抛 VisionError，execute 里统一转成可读的错误文本。
 */
import { spawn, spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
/** python/vision.py 的绝对路径（npm pack 会把 python/ 一起带上） */
export const VISION_PY = path.join(HERE, '..', 'python', 'vision.py');

/** 缓存目录：~/.dsh/cache/dsh-vision-local（可用 DSH_HOME 覆盖） */
export function cacheDir() {
  const base = process.env.DSH_HOME || path.join(os.homedir(), '.dsh');
  return path.join(base, 'cache', 'dsh-vision-local');
}

export function venvPython() {
  const v = path.join(cacheDir(), 'venv');
  return process.platform === 'win32'
    ? path.join(v, 'Scripts', 'python.exe')
    : path.join(v, 'bin', 'python');
}

export class VisionError extends Error {
  constructor(message, details) {
    super(message);
    this.name = 'VisionError';
    this.details = details;
  }
}

function canRun(cmd, pre, code) {
  try {
    const r = spawnSync(cmd, [...pre, '-c', code], {
      stdio: 'ignore',
      timeout: 20000,
      windowsHide: true,
    });
    return r.status === 0;
  } catch {
    return false;
  }
}

/**
 * 按优先级找一个能用 Pillow 的 Python：
 * 1. plugin 配置里的 `python`（或环境变量 DSH_VISION_PYTHON）
 * 2. 托管 venv（scripts/setup.ps1 或 setup.sh 建的）
 * 3. Windows: `py -3` → `python`；其它平台: `python3` → `python`
 * 找不到返回 null（调用方给出安装指引）。
 */
export function resolvePython(config = {}) {
  const explicit = config.python || process.env.DSH_VISION_PYTHON || '';
  const candidates = [];
  if (explicit) candidates.push({ cmd: explicit, pre: [] });
  const vp = venvPython();
  if (existsSync(vp)) candidates.push({ cmd: vp, pre: [] });
  if (process.platform === 'win32') {
    candidates.push({ cmd: 'py', pre: ['-3'] }, { cmd: 'python', pre: [] });
  } else {
    candidates.push({ cmd: 'python3', pre: [] }, { cmd: 'python', pre: [] });
  }
  for (const c of candidates) {
    if ((c.cmd.includes('/') || c.cmd.includes('\\')) && !existsSync(c.cmd)) continue;
    if (canRun(c.cmd, c.pre, 'import PIL')) return c;
  }
  return null;
}

/** 给用户看的安装提示（找不到 Python / 缺 Pillow 时用） */
export const SETUP_HINT =
  '没有找到带 Pillow 的 Python。在插件目录跑 scripts/setup.ps1（Windows）或 scripts/setup.sh（macOS/Linux），'
  + '或把环境变量 DSH_VISION_PYTHON 指向一个装了 Pillow 的 python，或者 plugin 配置里写 python: <路径>。'
  + '快速手动安装：python -m venv .venv && .venv\\Scripts\\pip install -i https://pypi.tuna.tsinghua.edu.cn/simple pillow numpy rapidocr_onnxruntime';

/**
 * 跑一次 vision.py 子命令，解析 stdout 的 JSON。
 * @param {{cmd:string,pre:string[]}} py resolvePython() 的返回值
 * @param {string[]} args 例如 ['ocr', 'a.png', '--json']
 * @param {{timeoutMs?:number}} [opts]
 */
export function runVision(py, args, opts = {}) {
  const timeoutMs = Number.isFinite(opts.timeoutMs) ? Math.max(1000, opts.timeoutMs) : 120000;
  if (!py) return Promise.reject(new VisionError('找不到可用的 Python 解释器。' + SETUP_HINT));
  if (!existsSync(VISION_PY)) {
    return Promise.reject(new VisionError(`插件自带的 vision.py 不见了：${VISION_PY}`));
  }
  return new Promise((resolve, reject) => {
    let done = false;
    const finish = (fn, value) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      fn(value);
    };
    let child;
    try {
      child = spawn(py.cmd, [...py.pre, VISION_PY, ...args], {
        env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe'],
      });
    } catch (e) {
      reject(new VisionError(`启动 python 失败: ${e?.message ?? e}`));
      return;
    }
    let out = '';
    let err = '';
    const timer = setTimeout(() => {
      try { child.kill(); } catch { /* ignore */ }
      finish(reject, new VisionError(`vision.py ${args[0]} 超过 ${timeoutMs} ms 未返回，已终止。`));
    }, timeoutMs);
    child.stdout.setEncoding('utf8');
    child.stderr.setEncoding('utf8');
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    child.on('error', (e) => finish(reject, new VisionError(`启动 python 失败: ${e?.message ?? e}`)));
    child.on('close', (code) => {
      if (code !== 0) {
        const tail = (err || out).trim().slice(-600);
        finish(reject, new VisionError(`vision.py ${args[0]} 退出码 ${code}${tail ? `：${tail}` : ''}`, { code, stderr: err, stdout: out }));
        return;
      }
      try {
        finish(resolve, JSON.parse(out));
      } catch (e) {
        finish(reject, new VisionError('vision.py 的输出不是 JSON（可能被别的输出混进来了）', {
          stdout: out.slice(0, 800), stderr: err.slice(0, 800),
        }));
      }
    });
  });
}
