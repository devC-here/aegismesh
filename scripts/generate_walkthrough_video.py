#!/usr/bin/env python3
"""Encode a 1080p H.264 walkthrough video for AegisMesh from PNG screenshots + manifest JSON.

Produces an upload-ready MP4 (1920x1080, H.264 yuv420p, AAC stereo, +faststart, < 50 MB)
with synthesized dark-slate chapter cards, lower-third callouts, bottom progress bar,
and smooth crossfade transitions. Requires only Python 3.10+ stdlib and ffmpeg.

Usage:
    python scripts/generate_walkthrough_video.py \
        --manifest scripts/walkthrough_manifest.json \
        --output aegismesh_walkthrough.mp4

    # Generate a ready-to-edit 2:30 storyboard manifest template:
    python scripts/generate_walkthrough_video.py --write-sample-manifest scratch/manifest.json

    # Validate manifest and preview timeline without encoding:
    python scripts/generate_walkthrough_video.py --manifest scratch/manifest.json --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_FPS = 30
DEFAULT_WIDTH = 1920
DEFAULT_HEIGHT = 1080
DEFAULT_TRANSITION_SEC = 0.6
DEFAULT_CRF = 22
DEFAULT_MAX_SIZE_MB = 50.0

SAMPLE_MANIFEST: dict[str, Any] = {
    "title": "AegisMesh — Technical Walkthrough",
    "subtitle": "Autonomous Fault-Tolerant Multi-Agent SRE & Data Remediation Runtime",
    "fps": DEFAULT_FPS,
    "width": DEFAULT_WIDTH,
    "height": DEFAULT_HEIGHT,
    "transition_sec": DEFAULT_TRANSITION_SEC,
    "output_crf": DEFAULT_CRF,
    "max_size_mb": DEFAULT_MAX_SIZE_MB,
    "scenes": [
        {
            "type": "slate",
            "duration_sec": 7.0,
            "badge": "ZYRELYX GLOBAL AI HACKATHON",
            "title": "AegisMesh",
            "subtitle": "Autonomous Fault-Tolerant Multi-Agent SRE & Data Remediation Runtime",
            "footer": "github.com/devC-here/aegismesh   |   devc-here.github.io/aegismesh",
        },
        {
            "type": "screenshot",
            "image": "screenshots/01_cockpit_overview.png",
            "duration_sec": 20.0,
            "chapter": "01 / CONTROL PLANE",
            "headline": "Zero-Cold-Start Multi-Agent Cockpit",
            "callout": "5-agent Supervisor/Specialist DAG running in-browser via WebWorker + optional FastAPI SSE bridge",
        },
        {
            "type": "screenshot",
            "image": "screenshots/02_fault_injection_dag.png",
            "duration_sec": 24.0,
            "chapter": "02 / CHAOS & RESILIENCE",
            "headline": "Live Fault Injection & Circuit-Breaker Recovery",
            "callout": "429 storms, timeouts, corrupted JSON repair, OCC conflicts, and bad-patch rollback under one click",
        },
        {
            "type": "screenshot",
            "image": "screenshots/03_diff_sandbox_verify.png",
            "duration_sec": 26.0,
            "chapter": "03 / SANDBOX VERIFY",
            "headline": "Real SQLite, AST & Config Execution",
            "callout": "Broken vs synthesized patch diff with deterministic assertion verification and EXPLAIN plan checks",
        },
        {
            "type": "screenshot",
            "image": "screenshots/04_ledger_memory.png",
            "duration_sec": 24.0,
            "chapter": "04 / STATE & MEMORY",
            "headline": "OCC Version Ledger & Context Compaction",
            "callout": "SHA-256 tamper-evident audit chain + pinned causal anchors preserved across token-budget compaction",
        },
        {
            "type": "screenshot",
            "image": "screenshots/05_benchmark_matrix.png",
            "duration_sec": 22.0,
            "chapter": "05 / BENCHMARK",
            "headline": "Naive Baseline vs AegisMesh Across 5 Incidents",
            "callout": "Measured fault recovery, rollbacks, compaction savings, and end-to-end remediation latency",
        },
        {
            "type": "screenshot",
            "image": "screenshots/06_github_diagnostics.png",
            "duration_sec": 18.0,
            "chapter": "06 / LIVE BRIDGE",
            "headline": "Public GitHub Triage & Local Python Runtime",
            "callout": "Graceful circuit-breaker fallback on 403/429 + optional BYOK LLM routing and FastAPI SSE stream",
        },
        {
            "type": "slate",
            "duration_sec": 9.0,
            "badge": "OPEN SOURCE  |  MIT LICENSE",
            "title": "Try AegisMesh Live",
            "subtitle": "Live Demo: devc-here.github.io/aegismesh   •   Repo: github.com/devC-here/aegismesh",
            "footer": "Built by Dev Chaudhary  |  December 2026",
        },
    ],
}


def find_ffmpeg(explicit_path: str | None) -> str:
    if explicit_path:
        candidate = Path(explicit_path)
        if candidate.is_file():
            return str(candidate)
        resolved = shutil.which(explicit_path)
        if resolved:
            return resolved
        raise FileNotFoundError(f"FFmpeg binary not found at: {explicit_path}")
    resolved = shutil.which("ffmpeg")
    if resolved:
        return resolved
    raise FileNotFoundError(
        "ffmpeg not found on PATH. Install FFmpeg or pass --ffmpeg <path-to-ffmpeg.exe>."
    )


def find_font(preferred: str | None, *, monospace: bool = False) -> str | None:
    if preferred:
        p = Path(preferred)
        if p.is_file():
            return str(p)
        raise FileNotFoundError(f"Font file not found at: {preferred}")

    if monospace:
        candidates = [
            r"C:\Windows\Fonts\consola.ttf",
            r"C:\Windows\Fonts\cour.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
            "/System/Library/Fonts/Menlo.ttc",
        ]
    else:
        candidates = [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
    for path in candidates:
        if Path(path).is_file():
            return path
    return None


def escape_filter_path(path: str | Path) -> str:
    """Escape a filesystem path for FFmpeg filter options (Windows-safe)."""
    posix = str(Path(path).resolve()).replace("\\", "/")
    # Escape drive colon and special characters expected by ffmpeg's filter parser.
    return posix.replace(":", r"\:").replace("'", r"\'")


def write_text_file(directory: Path, stem: str, text: str) -> Path:
    out = directory / f"{stem}.txt"
    out.write_text(text.replace("\r\n", "\n"), encoding="utf-8")
    return out


def compute_total_duration(scenes: list[dict[str, Any]], transition_sec: float) -> float:
    if not scenes:
        return 0.0
    total = sum(float(s["duration_sec"]) for s in scenes)
    if len(scenes) > 1:
        total -= transition_sec * (len(scenes) - 1)
    return max(total, 0.0)


def validate_manifest(
    manifest: dict[str, Any], manifest_dir: Path, *, check_files: bool
) -> tuple[list[dict[str, Any]], float]:
    scenes = manifest.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("Manifest must contain a non-empty 'scenes' array.")

    transition_sec = float(manifest.get("transition_sec", DEFAULT_TRANSITION_SEC))
    if transition_sec < 0:
        raise ValueError("'transition_sec' must be >= 0.")

    for idx, scene in enumerate(scenes):
        stype = scene.get("type", "screenshot")
        if stype not in {"slate", "screenshot"}:
            raise ValueError(f"Scene {idx}: unsupported type {stype!r} (expected 'slate' or 'screenshot').")
        dur = float(scene.get("duration_sec", 0))
        if dur <= max(transition_sec + 0.5, 0.5):
            raise ValueError(
                f"Scene {idx}: duration_sec ({dur}) must be > transition_sec + 0.5 ({transition_sec + 0.5})."
            )
        if stype == "screenshot":
            raw_img = scene.get("image")
            if not raw_img:
                raise ValueError(f"Scene {idx}: screenshot scene requires an 'image' path.")
            img_path = (manifest_dir / raw_img).resolve() if not Path(raw_img).is_absolute() else Path(raw_img)
            if check_files and not img_path.is_file():
                raise FileNotFoundError(f"Scene {idx}: image not found: {img_path}")
        if scene.get("audio"):
            raw_aud = scene["audio"]
            aud_path = (manifest_dir / raw_aud).resolve() if not Path(raw_aud).is_absolute() else Path(raw_aud)
            if check_files and not aud_path.is_file():
                raise FileNotFoundError(f"Scene {idx}: audio file not found: {aud_path}")

    return scenes, compute_total_duration(scenes, transition_sec)


def drawtext_clause(
    text_file: Path,
    font_path: str | None,
    fontsize: int,
    fontcolor: str,
    x: str,
    y: str,
) -> str:
    parts = []
    if font_path:
        parts.append(f"fontfile='{escape_filter_path(font_path)}'")
    parts.extend(
        [
            f"textfile='{escape_filter_path(text_file)}'",
            "reload=0",
            "expansion=none",
            f"fontsize={fontsize}",
            f"fontcolor={fontcolor}",
            f"x={x}",
            f"y={y}",
        ]
    )
    return "drawtext=" + ":".join(parts)


def run_ffmpeg(cmd: list[str], *, label: str) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.splitlines()[-30:])
        raise RuntimeError(f"FFmpeg failed during {label} (exit {proc.returncode}):\n{tail}")


def render_scene_clip(
    ffmpeg: str,
    scene: dict[str, Any],
    idx: int,
    *,
    manifest_dir: Path,
    work_dir: Path,
    width: int,
    height: int,
    fps: int,
    font_sans: str | None,
    font_mono: str | None,
    total_scenes: int,
) -> Path:
    stype = scene.get("type", "screenshot")
    duration = float(scene["duration_sec"])
    out_clip = work_dir / f"scene_{idx:02d}.mp4"
    progress_frac = (idx + 1) / max(total_scenes, 1)
    bar_w = max(8, int(width * progress_frac))

    filters: list[str] = []
    inputs: list[str] = []

    if stype == "slate":
        inputs.extend(
            [
                "-f",
                "lavfi",
                "-i",
                f"color=c=0x0b1220:s={width}x{height}:r={fps}:d={duration:.3f}",
            ]
        )
        # Subtle layered accent geometry for crisp engineering slate framing.
        filters.extend(
            [
                f"drawbox=x=0:y=0:w={width}:h=6:color=0x14b8a6@0.95:t=fill",
                f"drawbox=x=120:y=220:w={width - 240}:h={height - 440}:color=0x1e293b@0.95:t=2",
                f"drawbox=x=120:y=220:w=8:h={height - 440}:color=0x14b8a6@0.95:t=fill",
                f"drawbox=x=0:y={height - 8}:w={bar_w}:h=8:color=0x14b8a6@0.95:t=fill",
            ]
        )
        badge = scene.get("badge", "")
        if badge:
            tf = write_text_file(work_dir, f"s{idx}_badge", badge)
            filters.append(drawtext_clause(tf, font_mono or font_sans, 28, "0x2dd4bf", "180", "295"))
        title = scene.get("title", "AegisMesh")
        tf = write_text_file(work_dir, f"s{idx}_title", title)
        filters.append(drawtext_clause(tf, font_sans, 96, "0xf8fafc", "180", "380"))
        subtitle = scene.get("subtitle", "")
        if subtitle:
            tf = write_text_file(work_dir, f"s{idx}_sub", subtitle)
            filters.append(drawtext_clause(tf, font_sans, 38, "0x94a3b8", "180", "520"))
        footer = scene.get("footer", "")
        if footer:
            tf = write_text_file(work_dir, f"s{idx}_footer", footer)
            filters.append(drawtext_clause(tf, font_mono or font_sans, 26, "0x64748b", "180", "760"))
    else:
        raw_img = scene["image"]
        img_path = (manifest_dir / raw_img).resolve() if not Path(raw_img).is_absolute() else Path(raw_img)
        inputs.extend(["-loop", "1", "-framerate", str(fps), "-t", f"{duration:.3f}", "-i", str(img_path)])
        filters.extend(
            [
                (
                    f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x0b1220,setsar=1"
                ),
                # Sleek translucent lower-third callout card.
                f"drawbox=x=48:y={height - 178}:w={width - 96}:h=136:color=0x090f1d@0.88:t=fill",
                f"drawbox=x=48:y={height - 178}:w={width - 96}:h=136:color=0x334155@0.85:t=1",
                f"drawbox=x=48:y={height - 178}:w=6:h=136:color=0x14b8a6@0.98:t=fill",
                f"drawbox=x=0:y={height - 6}:w={bar_w}:h=6:color=0x14b8a6@0.95:t=fill",
            ]
        )
        chapter = scene.get("chapter", "")
        if chapter:
            tf = write_text_file(work_dir, f"s{idx}_chap", chapter)
            filters.append(
                drawtext_clause(tf, font_mono or font_sans, 22, "0x2dd4bf", "84", str(height - 158))
            )
        headline = scene.get("headline", "")
        if headline:
            tf = write_text_file(work_dir, f"s{idx}_head", headline)
            filters.append(
                drawtext_clause(tf, font_sans, 38, "0xf8fafc", "84", str(height - 126))
            )
        callout = scene.get("callout", "")
        if callout:
            tf = write_text_file(work_dir, f"s{idx}_call", callout)
            filters.append(
                drawtext_clause(tf, font_sans, 25, "0xcbd5e1", "84", str(height - 78))
            )

    filters.append("format=yuv420p")

    if scene.get("audio"):
        raw_aud = scene["audio"]
        aud_path = (manifest_dir / raw_aud).resolve() if not Path(raw_aud).is_absolute() else Path(raw_aud)
        inputs.extend(["-i", str(aud_path)])
        audio_map = "1:a"
        audio_filters = ["-af", f"apad=whole_dur={duration:.3f},atrim=0:{duration:.3f}"]
    else:
        inputs.extend(
            [
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=channel_layout=stereo:sample_rate=48000",
            ]
        )
        audio_map = "1:a"
        audio_filters = ["-t", f"{duration:.3f}"]

    cmd = [
        ffmpeg,
        "-y",
        *inputs,
        "-vf",
        ",".join(filters),
        "-map",
        "0:v",
        "-map",
        audio_map,
        *audio_filters,
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-r",
        str(fps),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-ac",
        "2",
        str(out_clip),
    ]
    run_ffmpeg(cmd, label=f"scene {idx} ({stype})")
    return out_clip


def stitch_with_crossfades(
    ffmpeg: str,
    clips: list[Path],
    durations: list[float],
    *,
    output: Path,
    transition_sec: float,
    crf: int,
    fps: int,
    master_audio: Path | None,
) -> None:
    if len(clips) == 1:
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(clips[0]),
            *(["-i", str(master_audio), "-map", "0:v", "-map", "1:a", "-shortest"] if master_audio else []),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(output),
        ]
        run_ffmpeg(cmd, label="single-scene encode")
        return

    inputs: list[str] = []
    for clip in clips:
        inputs.extend(["-i", str(clip)])
    if master_audio:
        inputs.extend(["-i", str(master_audio)])

    filter_parts: list[str] = []
    if transition_sec <= 0:
        v_inputs = "".join(f"[{i}:v]" for i in range(len(clips)))
        a_inputs = "".join(f"[{i}:a]" for i in range(len(clips)))
        filter_parts.append(f"{v_inputs}concat=n={len(clips)}:v=1:a=0[vout]")
        if not master_audio:
            filter_parts.append(f"{a_inputs}concat=n={len(clips)}:v=0:a=1[aout]")
    else:
        running_dur = durations[0]
        prev_v = "[0:v]"
        prev_a = "[0:a]"
        for i in range(1, len(clips)):
            offset = max(0.0, running_dur - transition_sec)
            out_v = "[vout]" if i == len(clips) - 1 else f"[vx{i}]"
            out_a = "[aout]" if i == len(clips) - 1 else f"[ax{i}]"
            filter_parts.append(
                f"{prev_v}[{i}:v]xfade=transition=fade:duration={transition_sec:.3f}:offset={offset:.3f}{out_v}"
            )
            if not master_audio:
                filter_parts.append(
                    f"{prev_a}[{i}:a]acrossfade=d={transition_sec:.3f}:c1=tri:c2=tri{out_a}"
                )
            prev_v = out_v
            prev_a = out_a
            running_dur = offset + durations[i]

    audio_map = f"{len(clips)}:a" if master_audio else "[aout]"
    cmd = [
        ffmpeg,
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(filter_parts),
        "-map",
        "[vout]",
        "-map",
        audio_map,
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        str(crf),
        "-r",
        str(fps),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-ac",
        "2",
        *(["-shortest"] if master_audio else []),
        str(output),
    ]
    run_ffmpeg(cmd, label="crossfade stitch")


def build_manifest_from_dir(screenshots_dir: Path) -> dict[str, Any]:
    images = sorted(screenshots_dir.glob("*.png"))
    if not images:
        raise FileNotFoundError(f"No PNG screenshots found in {screenshots_dir}")
    scenes: list[dict[str, Any]] = [
        dict(SAMPLE_MANIFEST["scenes"][0]),
    ]
    per_shot = max(12.0, min(28.0, round(130.0 / len(images), 1)))
    for idx, img in enumerate(images, start=1):
        label = img.stem.replace("_", " ").replace("-", " ").title()
        scenes.append(
            {
                "type": "screenshot",
                "image": str(img.resolve()),
                "duration_sec": per_shot,
                "chapter": f"{idx:02d} / WALKTHROUGH",
                "headline": label,
                "callout": "AegisMesh — Autonomous Fault-Tolerant Multi-Agent SRE Runtime",
            }
        )
    scenes.append(dict(SAMPLE_MANIFEST["scenes"][-1]))
    return {
        "title": "AegisMesh — Technical Walkthrough",
        "fps": DEFAULT_FPS,
        "width": DEFAULT_WIDTH,
        "height": DEFAULT_HEIGHT,
        "transition_sec": DEFAULT_TRANSITION_SEC,
        "output_crf": DEFAULT_CRF,
        "max_size_mb": DEFAULT_MAX_SIZE_MB,
        "scenes": scenes,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Encode a 1080p H.264 AegisMesh walkthrough video using ffmpeg."
    )
    parser.add_argument("--manifest", type=Path, help="Path to scene manifest JSON file.")
    parser.add_argument(
        "--screenshots-dir",
        type=Path,
        help="Fallback directory of ordered PNG screenshots when no manifest is provided.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("aegismesh_walkthrough.mp4"),
        help="Output MP4 path (default: aegismesh_walkthrough.mp4).",
    )
    parser.add_argument("--audio", type=Path, help="Optional master narration audio track (wav/mp3/m4a).")
    parser.add_argument("--ffmpeg", type=str, help="Explicit path to ffmpeg executable.")
    parser.add_argument("--font", type=str, help="Explicit path to sans-serif TTF/OTF font.")
    parser.add_argument("--mono-font", type=str, help="Explicit path to monospace TTF/OTF font.")
    parser.add_argument(
        "--write-sample-manifest",
        type=Path,
        help="Write a template 2:30 storyboard manifest JSON and exit.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate manifest, fonts, and ffmpeg availability without encoding.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.write_sample_manifest:
        args.write_sample_manifest.parent.mkdir(parents=True, exist_ok=True)
        args.write_sample_manifest.write_text(json.dumps(SAMPLE_MANIFEST, indent=2) + "\n", encoding="utf-8")
        total = compute_total_duration(SAMPLE_MANIFEST["scenes"], SAMPLE_MANIFEST["transition_sec"])
        print(f"Wrote sample manifest to {args.write_sample_manifest} (total runtime ~{total:.1f}s)")
        return 0

    if not args.manifest and not args.screenshots_dir:
        print("Error: pass --manifest <file.json>, --screenshots-dir <dir>, or --write-sample-manifest <file.json>.", file=sys.stderr)
        return 2

    if args.manifest:
        manifest_path = args.manifest.resolve()
        manifest_dir = manifest_path.parent
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    else:
        manifest_dir = args.screenshots_dir.resolve()
        manifest = build_manifest_from_dir(manifest_dir)

    width = int(manifest.get("width", DEFAULT_WIDTH))
    height = int(manifest.get("height", DEFAULT_HEIGHT))
    fps = int(manifest.get("fps", DEFAULT_FPS))
    transition_sec = float(manifest.get("transition_sec", DEFAULT_TRANSITION_SEC))
    crf = int(manifest.get("output_crf", DEFAULT_CRF))
    max_size_mb = float(manifest.get("max_size_mb", DEFAULT_MAX_SIZE_MB))

    scenes, total_duration = validate_manifest(manifest, manifest_dir, check_files=not args.dry_run)
    ffmpeg = find_ffmpeg(args.ffmpeg)
    font_sans = find_font(args.font, monospace=False)
    font_mono = find_font(args.mono_font, monospace=True)

    print(f"FFmpeg     : {ffmpeg}")
    print(f"Fonts      : sans={font_sans or 'default'} | mono={font_mono or 'default'}")
    print(f"Resolution : {width}x{height} @ {fps} fps | transition={transition_sec:.2f}s | crf={crf}")
    print(f"Scenes     : {len(scenes)} | Estimated duration: {total_duration:.1f}s ({total_duration / 60:.2f} min)")

    if args.dry_run:
        for idx, s in enumerate(scenes):
            label = s.get("title") or s.get("headline") or s.get("image", "")
            print(f"  [{idx:02d}] {s.get('type', 'screenshot'):10s} {float(s['duration_sec']):5.1f}s  {label}")
        return 0

    master_audio = args.audio.resolve() if args.audio else None
    if master_audio and not master_audio.is_file():
        raise FileNotFoundError(f"Master audio file not found: {master_audio}")

    output_path = args.output.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="aegismesh_video_") as tmp:
        work_dir = Path(tmp)
        clips: list[Path] = []
        durations: list[float] = []
        for idx, scene in enumerate(scenes):
            print(f"Rendering scene {idx + 1}/{len(scenes)} ({scene.get('type', 'screenshot')})...")
            clip = render_scene_clip(
                ffmpeg,
                scene,
                idx,
                manifest_dir=manifest_dir,
                work_dir=work_dir,
                width=width,
                height=height,
                fps=fps,
                font_sans=font_sans,
                font_mono=font_mono,
                total_scenes=len(scenes),
            )
            clips.append(clip)
            durations.append(float(scene["duration_sec"]))

        print(f"Stitching {len(clips)} scenes into {output_path}...")
        stitch_with_crossfades(
            ffmpeg,
            clips,
            durations,
            output=output_path,
            transition_sec=transition_sec,
            crf=crf,
            fps=fps,
            master_audio=master_audio,
        )

    size_mb = output_path.stat().st_size / (1024 * 1024)
    print(f"Done: {output_path} ({size_mb:.2f} MB, ~{total_duration:.1f}s)")
    if size_mb > max_size_mb:
        print(
            f"WARNING: Output size {size_mb:.2f} MB exceeds target max_size_mb={max_size_mb:.1f} MB. "
            "Re-run with higher output_crf (e.g. 26).",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
