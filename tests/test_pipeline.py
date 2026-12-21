#!/usr/bin/env python3
"""Unit and smoke tests for the Lumino Seoul marketing & media pipeline."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import ig_publish  # noqa: E402
import render_reel  # noqa: E402

EXCLUDED_SUBSTRINGS = (
    "DSC00418",
    "DSC00431",
    "DSC00514",
    "IMG_9235",
    "DSC03335",
    "DSC07553",
    "홍보카드",
)


def ffprobe_json(video_path: Path) -> dict:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


class TestQueueAndPublisher(unittest.TestCase):
    def test_queue_integrity_and_assets_exist(self) -> None:
        queue = ig_publish.load_queue()
        self.assertGreaterEqual(len(queue), 10)
        seen_ids = set()
        for post in queue:
            pid = post["id"]
            self.assertNotIn(pid, seen_ids, f"Duplicate post id: {pid}")
            seen_ids.add(pid)
            self.assertIn("https://www.airbnb.com/sv/lumino-seoul", post["caption"])
            assets = ig_publish.validate_post_assets(post, check_remote=False)
            self.assertGreaterEqual(len(assets), 1)
            for asset in assets:
                for forbidden in EXCLUDED_SUBSTRINGS:
                    self.assertNotIn(forbidden, asset["url"])
        self.assertNotIn("post_01_seoul_alleys_reel", seen_ids)
        self.assertNotIn("post_02_winter_cafe_reel", seen_ids)
        self.assertFalse(any(p.get("type") == "reel" for p in queue), "No unapproved reels should remain in queue")

    def test_queue_selection_and_deduplication(self) -> None:
        sample_queue = [
            {"id": "p1", "type": "reel", "caption": "one"},
            {"id": "p2", "type": "carousel", "caption": "two"},
            {"id": "p3", "type": "carousel", "caption": "three"},
        ]
        log = {"published": []}
        self.assertEqual(ig_publish.select_next_post(sample_queue, log)["id"], "p1")

        log["published"].append({"id": "p1"})
        self.assertEqual(ig_publish.select_next_post(sample_queue, log)["id"], "p2")

        log["published"].extend([{"id": "p2"}, {"id": "p3"}])
        self.assertIsNone(ig_publish.select_next_post(sample_queue, log))

        # Explicit post_id lookup works even if already published, and raises if missing
        self.assertEqual(ig_publish.select_next_post(sample_queue, log, post_id="p2")["id"], "p2")
        with self.assertRaises(KeyError):
            ig_publish.select_next_post(sample_queue, log, post_id="does_not_exist")

    def test_dry_run_carousel_and_reel_payloads(self) -> None:
        queue = ig_publish.load_queue()
        carousel_post = next(p for p in queue if p["type"] == "carousel")
        reel_post = {
            "id": "synthetic_reel_fixture",
            "type": "reel",
            "video_url": "https://latte-lover.github.io/lumino-seoul/assets/reels/example.mp4",
            "cover_url": "https://latte-lover.github.io/lumino-seoul/assets/photos/hanna_DSC01701.jpg",
            "share_to_feed": True,
            "caption": "Fixture reel caption — https://www.airbnb.com/sv/lumino-seoul",
        }

        reel_plan = ig_publish.build_publish_plan(reel_post, ig_user_id="17841400000000000")
        self.assertEqual(reel_plan[0]["step"], "create_reel_container")
        self.assertEqual(reel_plan[0]["payload"]["media_type"], "REELS")
        self.assertIn("video_url", reel_plan[0]["payload"])
        self.assertEqual(reel_plan[1]["step"], "poll_container_status")
        self.assertEqual(reel_plan[2]["step"], "publish_media")

        car_plan = ig_publish.build_publish_plan(carousel_post, ig_user_id="17841400000000000")
        n_items = len(carousel_post["media_urls"])
        self.assertEqual(len(car_plan), n_items + 3)
        for i in range(n_items):
            self.assertEqual(car_plan[i]["payload"]["is_carousel_item"], "true")
            self.assertIn("image_url", car_plan[i]["payload"])
        parent_step = car_plan[n_items]
        self.assertEqual(parent_step["payload"]["media_type"], "CAROUSEL")
        self.assertEqual(len(parent_step["payload"]["children"].split(",")), n_items)
        self.assertEqual(car_plan[-1]["step"], "publish_media")

    def test_cli_dry_run_execution(self) -> None:
        # Default --dry-run picks the next pending post (first carousel in queue)
        default_proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "ig_publish.py"), "--dry-run"],
            capture_output=True,
            text=True,
            check=True,
        )
        default_payload = json.loads(default_proc.stdout)
        self.assertEqual(default_payload["mode"], "dry-run")
        self.assertEqual(default_payload["post_id"], "post_03_hidden_alleys_carousel")
        self.assertEqual(default_payload["type"], "carousel")
        self.assertGreaterEqual(len(default_payload["graph_api_calls"]), 5)

        for post_id in ("post_03_hidden_alleys_carousel", "post_06_cny2027_seongsu_citywalk"):
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "ig_publish.py"), "--dry-run", "--post-id", post_id],
                capture_output=True,
                text=True,
                check=True,
            )
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["mode"], "dry-run")
            self.assertEqual(payload["post_id"], post_id)
            self.assertGreaterEqual(len(payload["graph_api_calls"]), 3)

    def test_dotenv_fallback_resolution_order_and_no_override(self) -> None:
        default_paths = ig_publish.default_env_search_paths()
        self.assertEqual(
            default_paths,
            [
                ig_publish.REPO_ROOT / ".env",
                Path.home() / ".config" / "lumino-seoul" / ".env",
                Path.home() / "orca" / "projects" / "lumino-seoul" / ".env",
            ],
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            p_repo = tmp_path / "repo" / ".env"
            p_xdg = tmp_path / "config" / "lumino-seoul" / ".env"
            p_orca = tmp_path / "orca" / "projects" / "lumino-seoul" / ".env"
            p_xdg.parent.mkdir(parents=True)
            p_orca.parent.mkdir(parents=True)

            p_xdg.write_text("IG_USER_ID=from_xdg\nIG_ACCESS_TOKEN=tok_xdg\n", encoding="utf-8")
            p_orca.write_text("IG_USER_ID=from_orca\nIG_ACCESS_TOKEN=tok_orca\n", encoding="utf-8")

            # Repo .env missing -> loads first existing fallback (~/.config/lumino-seoul/.env),
            # never overriding an already-set environment variable.
            with mock.patch.dict(os.environ, {"IG_USER_ID": "preset_env"}, clear=True):
                loaded = ig_publish.load_dotenv_file(search_paths=[p_repo, p_xdg, p_orca])
                self.assertEqual(os.environ["IG_USER_ID"], "preset_env")
                self.assertEqual(os.environ["IG_ACCESS_TOKEN"], "tok_xdg")
                self.assertEqual(loaded, {"IG_ACCESS_TOKEN": "tok_xdg"})

            # When repo .env also exists, it takes priority over fallback paths
            p_repo.parent.mkdir(parents=True)
            p_repo.write_text("IG_USER_ID=from_repo\nIG_ACCESS_TOKEN=tok_repo\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = ig_publish.load_dotenv_file(search_paths=[p_repo, p_xdg, p_orca])
                self.assertEqual(os.environ["IG_USER_ID"], "from_repo")
                self.assertEqual(os.environ["IG_ACCESS_TOKEN"], "tok_repo")
                self.assertEqual(loaded, {"IG_USER_ID": "from_repo", "IG_ACCESS_TOKEN": "tok_repo"})

            # When both repo and xdg are missing, falls back to the 3rd path (orca main checkout)
            p_repo.unlink()
            p_xdg.unlink()
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = ig_publish.load_dotenv_file(search_paths=[p_repo, p_xdg, p_orca])
                self.assertEqual(os.environ["IG_USER_ID"], "from_orca")
                self.assertEqual(os.environ["IG_ACCESS_TOKEN"], "tok_orca")
                self.assertEqual(loaded, {"IG_USER_ID": "from_orca", "IG_ACCESS_TOKEN": "tok_orca"})


class TestCropMathAndReelRenderer(unittest.TestCase):
    def test_vertical_crop_math_portrait_landscape_and_tall(self) -> None:
        # Standard 2:3 portrait (1067x1600): wider than 9:16 -> full height, centered horizontally
        l, t, r, b = render_reel.compute_vertical_crop_box(1067, 1600, y_bias=0.22)
        self.assertEqual((t, b), (0, 1600))
        self.assertAlmostEqual((r - l) / (b - t), 9 / 16, places=2)
        self.assertGreater(l, 0)

        # Landscape 3:2 (1600x1076): full height, centered horizontally
        l, t, r, b = render_reel.compute_vertical_crop_box(1600, 1076, y_bias=0.22)
        self.assertEqual((t, b), (0, 1076))
        self.assertAlmostEqual((r - l) / (b - t), 9 / 16, places=2)

        # Ultra-tall image (1000x3000): narrower than 9:16 -> upper-center y_bias=0.22
        l, t, r, b = render_reel.compute_vertical_crop_box(1000, 3000, y_bias=0.22)
        self.assertEqual((l, r), (0, 1000))
        crop_h = b - t
        expected_top = int(round((3000 - crop_h) * 0.22))
        self.assertEqual(t, expected_top)
        self.assertLess(t, (3000 - crop_h) // 2)  # strictly biased toward upper headroom

    def test_exif_orientation_transpose_on_rotated_jpeg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "rotated.jpg"
            dst = Path(tmp) / "prepared.jpg"
            # Raw stored as 600x400 with EXIF Orientation=6 (90 deg CW -> upright 400x600)
            img = Image.new("RGB", (600, 400), color=(20, 40, 60))
            # Paint top band (which is left strip prior to 90 CW rotation) bright red
            for x in range(100):
                for y in range(400):
                    img.putpixel((x, y), (220, 30, 30))
            exif = Image.Exif()
            exif[274] = 6  # Orientation: Rotate 90 CW
            img.save(src, format="JPEG", exif=exif, quality=95)

            size = render_reel.prepare_frame_image(src, dst, out_size=(1080, 1920), y_bias=0.22)
            self.assertEqual(size, (1080, 1920))
            with Image.open(dst) as out:
                self.assertEqual(out.size, (1080, 1920))
                # Top center pixel should be reddish after EXIF transpose
                r, g, b = out.getpixel((540, 60))
                self.assertGreater(r, 150)
                self.assertLess(g, 80)

    def test_drop_dir_rhythm_smoke_meets_instagram_specs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            drop = Path(tmp) / "batch"
            drop.mkdir()
            for idx, name in enumerate(("hanna_DSC01701.jpg", "okhap_DSC06185.jpg")):
                (drop / f"{idx}_{name}").write_bytes((REPO_ROOT / "assets" / "photos" / name).read_bytes())
            out_mp4 = Path(tmp) / "smoke.mp4"
            subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "render_reel.py"),
                    "--drop-dir",
                    str(drop),
                    "--mode",
                    "rhythm",
                    "--output",
                    str(out_mp4),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertTrue(out_mp4.is_file())
            self.assertLess(out_mp4.stat().st_size, 4 * 1024 * 1024)
            info = ffprobe_json(out_mp4)
            v_streams = [s for s in info["streams"] if s["codec_type"] == "video"]
            a_streams = [s for s in info["streams"] if s["codec_type"] == "audio"]
            self.assertEqual(len(v_streams), 1)
            self.assertEqual(len(a_streams), 1)
            v = v_streams[0]
            self.assertEqual(v["codec_name"], "h264")
            self.assertEqual((v["width"], v["height"]), (1080, 1920))
            self.assertEqual(v["pix_fmt"], "yuv420p")
            self.assertEqual(v["r_frame_rate"], "30/1")
            self.assertEqual(a_streams[0]["codec_name"], "aac")
            duration = float(info["format"]["duration"])
            self.assertGreaterEqual(duration, 2.0)
            self.assertLessEqual(duration, 5.0)


class TestStaticSiteIntegrity(unittest.TestCase):
    def test_html_pages_local_assets_and_exclusions(self) -> None:
        html_pages = [
            REPO_ROOT / "index.html",
            REPO_ROOT / "zh" / "index.html",
            REPO_ROOT / "ja" / "index.html",
            REPO_ROOT / "guides" / "seoul-hidden-alley-photo-spots.html",
            REPO_ROOT / "guides" / "winter-seoul-photoshoot-guide.html",
        ]
        for page in html_pages:
            self.assertTrue(page.is_file(), f"Missing HTML page: {page}")
            content = page.read_text(encoding="utf-8")
            self.assertIn("https://www.airbnb.com/sv/lumino-seoul", content)
            for forbidden in EXCLUDED_SUBSTRINGS:
                self.assertNotIn(forbidden, content)
            for match in re.finditer(r'(?:src|href)="([^"]+)"', content):
                ref = match.group(1)
                if ref.startswith(("http://", "https://", "#", "mailto:")):
                    continue
                target_path = ref.split("#", 1)[0]
                if not target_path:
                    continue
                resolved = (page.parent / target_path).resolve()
                if resolved.is_dir():
                    resolved = resolved / "index.html"
                self.assertTrue(resolved.is_file(), f"Broken local link {ref} in {page}")


if __name__ == "__main__":
    unittest.main()
