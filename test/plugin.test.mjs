/**
 * Plugin smoke test (no DSH host needed): register tools with a fake ctx and call each one.
 *
 *   node --test test/plugin.test.mjs
 *   # needs Pillow + numpy (+ rapidocr_onnxruntime for OCR):
 *   DSH_VISION_PYTHON=C:\path\to\python.exe node --test test/plugin.test.mjs
 */
import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdtempSync, existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { apply } from '../src/index.js';
import { resolvePython } from '../src/engine.js';

const py = resolvePython();
const IMG = process.env.VISION_TEST_IMAGE || '';

const registered = new Map();
const ctx = {
  tools: { register: (t) => { registered.set(t.name, t); return () => registered.delete(t.name); } },
  logger: { info() {}, warn() {}, error() {} },
};

test('apply registers five tools', async () => {
  const dispose = await apply(ctx, {});
  assert.deepEqual([...registered.keys()].sort(), [
    'vision_local_crop', 'vision_local_find', 'vision_local_grid', 'vision_local_ocr', 'vision_local_probe',
  ]);
  dispose();
  assert.equal(registered.size, 0);
});

test('tools execute against a real image', async (t) => {
  if (!py) return t.skip('no Python with Pillow available');
  if (!IMG || !existsSync(IMG)) return t.skip('set VISION_TEST_IMAGE to run this');

  await apply(ctx, {});
  const probe = await registered.get('vision_local_probe').execute({ image: IMG }, {});
  assert.ok(probe.size[0] > 0 && probe.size[1] > 0, 'probe returns size');

  const ocr = await registered.get('vision_local_ocr').execute({ image: IMG, with_boxes: true }, {});
  assert.equal(typeof ocr.text, 'string');

  const n = await registered.get('vision_local_find').execute({ image: IMG, text: 'the' }, {});
  assert.equal(typeof n.count, 'number');

  const cropOut = path.join(mkdtempSync(path.join(os.tmpdir(), 'dsh-vision-')), 'crop.png');
  const crop = await registered.get('vision_local_crop').execute({ image: IMG, box: '0,0,120,60', scale: 2, out: cropOut }, {});
  assert.ok(existsSync(crop.path), 'crop file written');

  const grid = await registered.get('vision_local_grid').execute({ image: IMG, n: 2 }, {});
  assert.equal(grid.tiles.length, 4);
  for (const tile of grid.tiles) assert.ok(existsSync(tile.path));
});
