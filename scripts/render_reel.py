#!/usr/bin/env python3
"""FFmpeg Automated 9:16 Instagram Reels Renderer for Lumino Seoul.

Generates Instagram-ready vertical 1080x1920, 30fps, H.264 (yuv420p) MP4 Reels
with silent AAC audio track (for strict Meta Graph API Reels compliance) directly
from still photographs. Zero text is baked over frames to preserve a clean
editorial aesthetic.

Modes:
  - cinematic: subtle Ken Burns zoom anchored at upper-center (y_bias=0.22)
               with smooth crossfades across 4–6 frames (~9–12s).
  - rhythm:    crisp beat-paced 1.3s cuts across 5–7 frames (~7–9s).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from PIL import Image, ImageOps

TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
TARGET_RATIO = TARGET_WIDTH / TARGET_HEIGHT
DEFAULT_FPS = 30
DEFAULT_Y_BIAS = 0.22
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GENERATED_DIR = REPO_ROOT / "generated" / "reels"


def find_ffmpeg() -> str:
    """Locate ffmpeg binary, preferring PATH then Homebrew default."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    homebrew = Path("/opt/homebrew/bin/ffmpeg")
    if homebrew.exists():
        return str(homebrew)
    raise FileNotFoundError("ffmpeg not found in PATH or /opt/homebrew/bin/ffmpeg")


def compute_vertical_crop_box(
    width: int,
    height: int,
    target_ratio: float = TARGET_RATIO,
    y_bias: float = DEFAULT_Y_BIAS,
) -> Tuple[int, int, int, int]:
    """Compute an upper-center-biased 9:16 crop box (left, top, right, bottom).

    - When the source is wider than 9:16 (standard 2:3 portraits or 3:2 landscapes),
      keeps full height and centers horizontally so subject headroom is untouched.
    - When the source is taller than 9:16, crops vertically using `y_bias` (default
      0.22) so portrait faces and heads near the upper third are never cut off.
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"Invalid image dimensions: {width}x{height}")
    if not (0.0 <= y_bias <= 1.0):
        raise ValueError(f"y_bias must be within [0.0, 1.0], got {y_bias}")

    src_ratio = width / height
    if src_ratio > target_ratio:
        crop_h = height
        crop_w = max(1, min(width, int(round(height * target_ratio))))
        left = (width - crop_w) // 2
        top = 0
    else:
        crop_w = width
        crop_h = max(1, min(height, int(round(width / target_ratio))))
        left = 0
        top = int(round((height - crop_h) * y_bias))
        top = max(0, min(height - crop_h, top))

    return (left, top, left + crop_w, top + crop_h)


def prepare_frame_image(
    src_path: Path,
    dst_path: Path,
    out_size: Tuple[int, int] = (TARGET_WIDTH, TARGET_HEIGHT),
    y_bias: float = DEFAULT_Y_BIAS,
) -> Tuple[int, int]:
    """EXIF-transpose, smart 9:16 crop, and resize a source photo for FFmpeg."""
    with Image.open(src_path) as raw:
        img = ImageOps.exif_transpose(raw)
        if img.mode != "RGB":
            img = img.convert("RGB")
        box = compute_vertical_crop_box(img.width, img.height, TARGET_RATIO, y_bias=y_bias)
        cropped = img.crop(box)
        resized = cropped.resize(out_size, Image.Resampling.LANCZOS)
        resized.save(dst_path, format="JPEG", quality=94, subsampling=0)
        return resized.size


def discover_images_in_dir(drop_dir: Path) -> List[Path]:
    """Return sorted image files in a drop folder."""
    if not drop_dir.is_dir():
        raise FileNotFoundError(f"Drop directory not found: {drop_dir}")
    images = [
        p
        for p in sorted(drop_dir.iterdir(), key=lambda x: x.name.lower())
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in IMAGE_EXTENSIONS
    ]
    if not images:
        raise ValueError(f"No supported images found in {drop_dir}")
    return images


def render_reel(
    image_paths: Sequence[Path],
    output_path: Path,
    mode: str = "cinematic",
    fps: int = DEFAULT_FPS,
    y_bias: float = DEFAULT_Y_BIAS,
    clip_duration: Optional[float] = None,
    fade_duration: float = 0.45,
    crf: int = 24,
    maxrate: str = "2600k",
) -> Path:
    """Render a vertical 1080x1920 H.264 MP4 Instagram Reel from still photos."""
    if mode not in ("cinematic", "rhythm"):
        raise ValueError(f"Unsupported mode: {mode}. Use 'cinematic' or 'rhythm'.")

    paths = [Path(p) for p in image_paths]
    if not paths:
        raise ValueError("At least one input image is required.")
    for p in paths:
        if not p.is_file():
            raise FileNotFoundError(f"Image not found: {p}")

    ffmpeg_bin = find_ffmpeg()
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if clip_duration is None:
        clip_duration = 2.5 if mode == "cinematic" else 1.3

    if mode == "cinematic" and len(paths) > 1:
        if fade_duration <= 0 or fade_duration >= clip_duration:
            raise ValueError("fade_duration must be > 0 and < clip_duration")

    with tempfile.TemporaryDirectory(prefix="lumino_reel_") as tmp:
        tmp_dir = Path(tmp)
        prepared: List[Path] = []

        # Use 2x oversampled frames in cinematic mode for smooth subpixel Ken Burns zoom
        frame_size = (TARGET_WIDTH * 2, TARGET_HEIGHT * 2) if mode == "cinematic" else (TARGET_WIDTH, TARGET_HEIGHT)
        for idx, src in enumerate(paths):
            frame_out = tmp_dir / f"frame_{idx:03d}.jpg"
            prepare_frame_image(src, frame_out, out_size=frame_size, y_bias=y_bias)
            prepared.append(frame_out)

        cmd: List[str] = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
        filter_parts: List[str] = []

        if mode == "cinematic":
            n_frames = max(2, int(round(clip_duration * fps)))
            zoom_span = 0.065  # subtle 1.000 -> 1.065 editorial drift
            zoom_step = zoom_span / max(1, n_frames - 1)
            for idx, frame in enumerate(prepared):
                cmd.extend(["-i", str(frame)])
                # Alternate gentle zoom-in and zoom-out while anchoring vertically at y_bias
                if idx % 2 == 0:
                    z_expr = f"1+{zoom_step:.6f}*on"
                else:
                    z_expr = f"{1 + zoom_span:.6f}-{zoom_step:.6f}*on"
                x_expr = "iw/2-(iw/zoom/2)"
                y_expr = f"(ih-ih/zoom)*{y_bias:.3f}"
                filter_parts.append(
                    f"[{idx}:v]zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':"
                    f"d={n_frames}:s={TARGET_WIDTH}x{TARGET_HEIGHT}:fps={fps},"
                    f"setsar=1,scale=in_range=full:out_range=tv,format=yuv420p[v{idx}]"
                )

            if len(prepared) == 1:
                final_v = "v0"
                total_duration = clip_duration
            else:
                prev = "v0"
                for idx in range(1, len(prepared)):
                    offset = idx * (clip_duration - fade_duration)
                    out_lbl = f"xf{idx}"
                    filter_parts.append(
                        f"[{prev}][v{idx}]xfade=transition=fade:"
                        f"duration={fade_duration:.3f}:offset={offset:.3f}[{out_lbl}]"
                    )
                    prev = out_lbl
                final_v = prev
                total_duration = len(prepared) * clip_duration - (len(prepared) - 1) * fade_duration

        else:  # rhythm mode: crisp 1.3s beat-paced cuts
            for idx, frame in enumerate(prepared):
                cmd.extend(["-loop", "1", "-t", f"{clip_duration:.3f}", "-i", str(frame)])
                filter_parts.append(
                    f"[{idx}:v]fps={fps},scale={TARGET_WIDTH}:{TARGET_HEIGHT}:in_range=full:out_range=tv,"
                    f"setsar=1,format=yuv420p[v{idx}]"
                )
            concat_inputs = "".join(f"[v{idx}]" for idx in range(len(prepared)))
            filter_parts.append(f"{concat_inputs}concat=n={len(prepared)}:v=1:a=0[vout]")
            final_v = "vout"
            total_duration = len(prepared) * clip_duration

        # Add clean silent stereo AAC audio track for Meta Graph API Reels compliance
        audio_idx = len(prepared)
        cmd.extend(["-f", "lavfi", "-t", f"{total_duration:.3f}", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])

        filter_complex = ";".join(filter_parts)
        cmd.extend([
            "-filter_complex", filter_complex,
            "-map", f"[{final_v}]",
            "-map", f"{audio_idx}:a",
            "-c:v", "libx264",
            "-preset", "medium",
            "-profile:v", "high",
            "-level", "4.0",
            "-crf", str(crf),
            "-maxrate", maxrate,
            "-bufsize", "5200k",
            "-pix_fmt", "yuv420p",
            "-color_range", "tv",
            "-colorspace", "bt709",
            "-color_primaries", "bt709",
            "-color_trc", "bt709",
            "-r", str(fps),
            "-c:a", "aac",
            "-b:a", "96k",
            "-shortest",
            "-movflags", "+faststart",
            str(output_path),
        ])

        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"FFmpeg failed (exit {result.returncode}): {result.stderr.strip()}")

    return output_path


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render 1080x1920 30fps H.264 Instagram Reels from portrait photos."
    )
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument(
        "--images",
        nargs="+",
        type=Path,
        help="Ordered list of input image paths.",
    )
    src_group.add_argument(
        "--drop-dir",
        type=Path,
        help="Directory of photos to auto-render into generated/reels/ (or --output).",
    )
    parser.add_argument(
        "--mode",
        choices=("cinematic", "rhythm"),
        default="cinematic",
        help="cinematic: Ken Burns + crossfades (~9–12s); rhythm: 1.3s beat cuts (~7–9s).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output MP4 path. Defaults to generated/reels/<name>_<mode>.mp4.",
    )
    parser.add_argument("--y-bias", type=float, default=DEFAULT_Y_BIAS)
    parser.add_argument("--clip-duration", type=float, default=None)
    parser.add_argument("--fade", type=float, default=0.45)
    parser.add_argument("--crf", type=int, default=24)
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS)
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    if args.drop_dir is not None:
        images = discover_images_in_dir(args.drop_dir)
        default_name = f"{args.drop_dir.name}_{args.mode}.mp4"
    else:
        images = list(args.images)
        default_name = f"reel_{args.mode}.mp4"

    output = args.output if args.output is not None else (DEFAULT_GENERATED_DIR / default_name)
    rendered = render_reel(
        image_paths=images,
        output_path=output,
        mode=args.mode,
        fps=args.fps,
        y_bias=args.y_bias,
        clip_duration=args.clip_duration,
        fade_duration=args.fade,
        crf=args.crf,
    )
    size_mb = rendered.stat().st_size / (1024 * 1024)
    print(f"Rendered {rendered} ({size_mb:.2f} MB) from {len(images)} frames [{args.mode}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
