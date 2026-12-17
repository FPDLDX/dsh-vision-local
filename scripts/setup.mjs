#!/usr/bin/env node
/**
 * setup.mjs — 建托管 venv 并装依赖（Pillow / numpy / RapidOCR）。
 *
 *   node scripts/setup.mjs          # 安装
 *   node scripts/setup.mjs --check  # 只检查环境，不动文件
 *
 * venv 位置：~/.dsh/cache/dsh-vision-local/venv/（可用 DSH_HOME 覆盖 ~/.dsh）
 */
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync } from 'node:fs';
import path from 'node:path';
import { cacheDir, venvPython } from '../src/engine.js';

const check = process.argv.includes('--check');
const isWin = process.platform === 'win32';

function basePython() {
  const list = [];
  if (process.env.DSH_VISION_PYTHON) list.push({ cmd: process.env.DSH_VISION_PYTHON, pre: [] });
  if (isWin) list.push({ cmd: 'py', pre: ['-3'] }, { cmd: 'python', pre: [] });
  else list.push({ cmd: 'python3', pre: [] }, { cmd: 'python', pre: [] });
  for (const c of list) {
    try {
      const r = spawnSync(c.cmd, [...c.pre, '-c', 'import sys; print(sys.version)'], {
        encoding: 'utf8', timeout: 20000, windowsHide: true,
      });
      if (r.status === 0) return { ...c, version: (r.stdout || '').trim().split(/\r?\n/)[0] };
    } catch { /* try next */ }
  }
  return null;
}

function hasModule(py, mod) {
  try {
    return spawnSync(py, ['-c', `import ${mod}`], { stdio: 'ignore', timeout: 30000, windowsHide: true }).status === 0;
  } catch { return false; }
}

function run(cmd, args, label) {
  console.log(`> ${label}`);
  const r = spawnSync(cmd, args, { stdio: 'inherit', windowsHide: true });
  if (r.status !== 0) {
    console.error(`\n[失败] ${label}（退出码 ${r.status}）`);
    process.exit(1);
  }
}

const base = basePython();
if (!base) {
  console.error('找不到 Python 3。请先安装 Python 3.10+（Windows 可在 microsoft Store 或 python.org 装）。');
  process.exit(1);
}
console.log(`Python: ${base.cmd} ${base.pre.join(' ')} (${base.version})`);

const vp = venvPython();
if (check) {
  console.log(`venv: ${existsSync(vp) ? vp : '(不存在)'}`);
  for (const m of ['PIL', 'numpy', 'rapidocr_onnxruntime']) {
    console.log(`  ${m}: ${existsSync(vp) && hasModule(vp, m) ? 'OK' : '缺失'}`);
  }
  process.exit(0);
}

if (!existsSync(vp)) {
  mkdirSync(cacheDir(), { recursive: true });
  const venvDir = path.join(cacheDir(), 'venv');
  run(base.cmd, [...base.pre, '-m', 'venv', venvDir], `创建 venv: ${venvDir}`);
}

const pip = [vp, '-m', 'pip', 'install', '--disable-pip-version-check'];
const pkgs = ['pillow', 'numpy', 'rapidocr_onnxruntime'];
const mirror = ['-i', 'https://pypi.tuna.tsinghua.edu.cn/simple'];
run(pip[0], [...pip.slice(1), ...mirror, ...pkgs], 'pip install (清华镜像)');

if (!hasModule(vp, 'rapidocr_onnxruntime')) {
  run(pip[0], [...pip.slice(1), ...pkgs], 'pip install (官方源兜底)');
}

for (const m of ['PIL', 'numpy', 'rapidocr_onnxruntime']) {
  console.log(`  ${m}: ${hasModule(vp, m) ? 'OK' : '缺失'}`);
}
console.log(`\n完成。插件会自动使用 ${vp}`);
console.log('自检：node scripts/setup.mjs --check');
