#!/usr/bin/env python3
"""Curate, EXIF-transpose, and web-optimize approved Lumino Seoul photos.

Reads strictly from an explicit allowlist of approved portrait frames (read-only
source) and writes JPEG files (max 1600px on the longest edge, quality <= 88,
targeting <= 450KB) into assets/photos/.
"""

from __future__ import annotations

import argparse
import io
import os
import sys
import unicodedata
from pathlib import Path
from typing import Dict, List, Tuple

from PIL import Image, ImageOps

DEFAULT_SOURCE_DIR = Path("/Users/hongie/사진/작업용/홍보용")
REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = REPO_ROOT / "assets" / "photos"

# Strict curated allowlist: (source_subdir, source_filename, output_filename)
APPROVED_PHOTOS: List[Tuple[str, str, str]] = [
    ("한나", "DSC01701.JPG", "hanna_DSC01701.jpg"),
    ("옥합", "DSC06185.JPG", "okhap_DSC06185.jpg"),
    ("민유", "DSC02404.JPG", "minyu_DSC02404.jpg"),
    ("한나", "DSC01103.JPG", "hanna_DSC01103.jpg"),
    ("옥합", "DSC06079.JPG", "okhap_DSC06079.jpg"),
    ("한나", "DSC01713.JPG", "hanna_DSC01713.jpg"),
    ("옥합", "DSC05086.JPG", "okhap_DSC05086.jpg"),
    ("옥합", "DSC05117.JPG", "okhap_DSC05117.jpg"),
    ("한나", "DSC01279.JPG", "hanna_DSC01279.jpg"),
    ("옥합", "DSC05920.JPG", "okhap_DSC05920.jpg"),
    ("주이", "DSC02460.JPG", "juyi_DSC02460.jpg"),
    ("주이", "DSC02643.JPG", "juyi_DSC02643.jpg"),
    ("채은", "DSC00004.jpg", "chaeeun_DSC00004.jpg"),
    ("채은", "DSC00523.jpg", "chaeeun_DSC00523.jpg"),
    ("윤아", "DSC06452.JPG", "yuna_DSC06452.jpg"),
]


def resolve_nfc_path(base_dir: Path, subdir_nfc: str, filename_nfc: str) -> Path:
    """Resolve macOS NFD/NFC normalized paths safely."""
    target_dir = None
    want_dir = unicodedata.normalize("NFC", subdir_nfc)
    for entry in base_dir.iterdir():
        if entry.is_dir() and unicodedata.normalize("NFC", entry.name) == want_dir:
            target_dir = entry
            break
    if target_dir is None:
        raise FileNotFoundError(f"Subdirectory not found (NFC match): {subdir_nfc}")

    want_file = unicodedata.normalize("NFC", filename_nfc)
    for entry in target_dir.iterdir():
        if entry.is_file() and unicodedata.normalize("NFC", entry.name) == want_file:
            return entry
    raise FileNotFoundError(f"File not found in {target_dir}: {filename_nfc}")


def optimize_photo(
    src_path: Path,
    dst_path: Path,
    max_edge: int = 1600,
    quality: int = 88,
    max_bytes: int = 450 * 1024,
) -> Dict[str, object]:
    """EXIF-transpose, resize to max_edge, and save optimized sRGB JPEG under max_bytes."""
    with Image.open(src_path) as raw:
        img = ImageOps.exif_transpose(raw)
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)

        q = quality
        data = b""
        while q >= 72:
            buf = io.BytesIO()
            img.save(
                buf,
                format="JPEG",
                quality=q,
                optimize=True,
                progressive=True,
                subsampling="4:2:0",
            )
            data = buf.getvalue()
            if len(data) <= max_bytes or q == 72:
                break
            q -= 3

        dst_path.parent.mkdir(parents=True, exist_ok=True)
        dst_path.write_bytes(data)
        return {
            "output": dst_path.name,
            "width": img.width,
            "height": img.height,
            "quality": q,
            "bytes": len(data),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Optimize curated Lumino Seoul portrait assets.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE_DIR)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--max-edge", type=int, default=1600)
    parser.add_argument("--quality", type=int, default=88)
    parser.add_argument("--max-kb", type=int, default=450)
    args = parser.parse_args()

    if not args.source.exists():
        print(f"ERROR: Source directory not found: {args.source}", file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    for subdir, filename, out_name in APPROVED_PHOTOS:
        src = resolve_nfc_path(args.source, subdir, filename)
        dst = args.out / out_name
        info = optimize_photo(
            src,
            dst,
            max_edge=args.max_edge,
            quality=args.quality,
            max_bytes=args.max_kb * 1024,
        )
        kb = info["bytes"] / 1024
        orient = "portrait" if info["height"] >= info["width"] else "landscape"
        print(
            f"{info['output']:24s} {info['width']}x{info['height']} ({orient:9s}) "
            f"q={info['quality']} {kb:6.1f} KB"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
