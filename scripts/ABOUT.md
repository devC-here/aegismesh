# `archive/zyrelyx-agent/scripts` — Walkthrough Video Generator

## Purpose & Role

Python script generating `aegismesh_walkthrough.mp4`.

## Core Files & Key Symbols

| File | Size | Lines | Key Symbols / Summary |
| :--- | ---: | ---: | :--- |
| `generate_walkthrough_video.py` | 23.9 KB | 671 | Encode a 1080p H.264 walkthrough video for AegisMesh from PNG screenshots + manifest JSON. · Funcs: `find_ffmpeg`, `find_font`, `escape_filter_path`, `write_text_file`, `compute_total_duration`, `validate_manifest`, `drawtext_clause`, `run_ffmpeg`, `render_scene_clip`, `stitch_with_crossfades`, `build_manifest_from_dir`, `parse_args`... · CLI: `--manifest`, `--screenshots-dir`, `--output`, `--audio`, `--ffmpeg`, `--font`, `--mono-font`, `--write-sample-manifest` · `__main__` |

## Governing `AGENTS.md` Rules

- See [`../../../AGENTS.md`](../../../AGENTS.md).
