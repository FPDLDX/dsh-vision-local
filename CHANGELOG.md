# Changelog

## 0.1.1 (2026-12-18)

- Packaging fix: include `cordis.patch.yml` in the npm `files` whitelist. Without it,
  `pnpm add file:` copies a package whose declared bundle patch is missing, and DSH
  skips the bundle (no `vision_local_*` tools).
- README: warn that npm's `dsh-vision-local` is a different project; install from a
  clone with `link:`/`file:` instead of `npm add` / `dsh plugin add dsh-vision-local`.
- Setup hint now points to `scripts/setup.mjs` (there is no `setup.ps1`/`setup.sh`).

## 0.1.0 (2026-12-18)

Initial release.

- DSH plugin entry (`dsh-vision-local`) registering five tools:
  `vision_local_probe`, `vision_local_ocr`, `vision_local_find`, `vision_local_crop`, `vision_local_grid`
- Python engine `python/vision.py`: PP-OCR (RapidOCR) with Windows OCR fallback,
  text search (`find`), crop + upscale, n×n tiling, image probing
- `python/server.py`: standalone MCP stdio server exposing the same tools
- `scripts/setup.mjs`: managed venv bootstrap (Tsinghua mirror with PyPI fallback)
- `node --test` smoke tests
- Cross-platform Python discovery (config `python`, `DSH_VISION_PYTHON`, managed venv,
  `py -3` / `python3` / `python`)
- Hardened subprocess handling: UTF-8 pipes, per-call timeout with process kill,
  actionable error messages on non-JSON output
