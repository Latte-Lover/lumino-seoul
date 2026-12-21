#!/usr/bin/env python3
"""Comprehensive stdlib unittest suite for the Lumino Seoul Threads API v1.0 pipeline."""

from __future__ import annotations

import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import threads_publish  # noqa: E402

EXCLUDED_SUBSTRINGS = (
    "DSC00418",
    "DSC00431",
    "DSC00514",
    "IMG_9235",
    "DSC03335",
    "DSC07553",
    "홍보카드",
)


class _FakeHTTPResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class TestThreadsQueueIntegrity(unittest.TestCase):
    def test_queue_schema_and_entries_when_present(self) -> None:
        raw_queue = json.loads((REPO_ROOT / "content" / "threads_queue.json").read_text(encoding="utf-8"))
        for key in ("brand", "channel", "language", "market", "portfolio_url", "posts"):
            self.assertIn(key, raw_queue, f"Missing required metadata key: {key}")
        self.assertEqual(raw_queue["brand"], "Lumino Seoul")
        self.assertEqual(raw_queue["channel"], "threads")
        self.assertEqual(raw_queue["language"], "ko")
        self.assertEqual(raw_queue["market"], "kr_domestic")
        self.assertIsInstance(raw_queue["posts"], list)
        self.assertNotIn("airbnb.com", json.dumps(raw_queue, ensure_ascii=False))

        queue = threads_publish.load_queue()
        seen_ids = set()
        for post in queue:
            pid = post["id"]
            self.assertNotIn(pid, seen_ids, f"Duplicate post id: {pid}")
            seen_ids.add(pid)

            media_type, text, assets = threads_publish.validate_post(post, check_remote=False)
            self.assertIn(media_type, ("TEXT", "IMAGE", "CAROUSEL"))
            self.assertLessEqual(
                len(text),
                threads_publish.MAX_TEXT_LENGTH,
                f"Post {pid} exceeds 500 chars ({len(text)})",
            )
            self.assertNotIn("airbnb.com", text.lower())
            self.assertNotIn("video_url", post)
            for forbidden in EXCLUDED_SUBSTRINGS:
                self.assertNotIn(forbidden, text)

            for asset in assets:
                self.assertTrue(asset["local_path"].startswith("assets/photos/"))
                self.assertTrue((REPO_ROOT / asset["local_path"]).is_file())
                self.assertFalse(asset["url"].lower().endswith((".mp4", ".mov", ".webm")))
                for forbidden in EXCLUDED_SUBSTRINGS:
                    self.assertNotIn(forbidden, asset["url"])

    def test_validation_rejects_overlong_text_and_disallowed_types(self) -> None:
        long_post = {"id": "too_long", "type": "TEXT", "text": "x" * 501}
        with self.assertRaises(ValueError):
            threads_publish.validate_post(long_post)

        video_post = {"id": "no_reels", "type": "REEL", "text": "hello"}
        with self.assertRaises(ValueError):
            threads_publish.validate_post(video_post)

        short_carousel = {
            "id": "bad_car",
            "type": "CAROUSEL",
            "text": "Need at least two images.",
            "media_urls": ["https://latte-lover.github.io/lumino-seoul/assets/photos/hanna_DSC01701.jpg"],
        }
        with self.assertRaises(ValueError):
            threads_publish.validate_post(short_carousel)


class TestThreadsDotenvFallback(unittest.TestCase):
    def test_dotenv_fallback_order_and_non_override(self) -> None:
        self.assertEqual(
            threads_publish.default_env_search_paths(),
            [
                threads_publish.REPO_ROOT / ".env",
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

            p_xdg.write_text(
                "THREADS_USER_ID=uid_xdg\nTHREADS_ACCESS_TOKEN=tok_xdg\n",
                encoding="utf-8",
            )
            p_orca.write_text(
                "THREADS_USER_ID=uid_orca\nTHREADS_ACCESS_TOKEN=tok_orca\n",
                encoding="utf-8",
            )

            # Repo missing -> uses XDG fallback without overriding preset os.environ
            with mock.patch.dict(os.environ, {"THREADS_USER_ID": "preset_uid"}, clear=True):
                loaded = threads_publish.load_dotenv_file(search_paths=[p_repo, p_xdg, p_orca])
                self.assertEqual(os.environ["THREADS_USER_ID"], "preset_uid")
                self.assertEqual(os.environ["THREADS_ACCESS_TOKEN"], "tok_xdg")
                self.assertEqual(loaded, {"THREADS_ACCESS_TOKEN": "tok_xdg"})

            # Repo present -> takes priority over XDG & Orca
            p_repo.parent.mkdir(parents=True)
            p_repo.write_text(
                "THREADS_USER_ID=uid_repo\nTHREADS_ACCESS_TOKEN=tok_repo\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = threads_publish.load_dotenv_file(search_paths=[p_repo, p_xdg, p_orca])
                self.assertEqual(os.environ["THREADS_USER_ID"], "uid_repo")
                self.assertEqual(os.environ["THREADS_ACCESS_TOKEN"], "tok_repo")
                self.assertEqual(loaded, {"THREADS_USER_ID": "uid_repo", "THREADS_ACCESS_TOKEN": "tok_repo"})

            # Explicit --env-file overrides search order
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = threads_publish.load_dotenv_file(env_path=p_orca, search_paths=[p_repo, p_xdg, p_orca])
                self.assertEqual(os.environ["THREADS_USER_ID"], "uid_orca")
                self.assertEqual(os.environ["THREADS_ACCESS_TOKEN"], "tok_orca")
                self.assertEqual(loaded, {"THREADS_USER_ID": "uid_orca", "THREADS_ACCESS_TOKEN": "tok_orca"})

            # Both repo and xdg missing -> falls back to Orca main checkout path
            p_repo.unlink()
            p_xdg.unlink()
            with mock.patch.dict(os.environ, {}, clear=True):
                loaded = threads_publish.load_dotenv_file(search_paths=[p_repo, p_xdg, p_orca])
                self.assertEqual(os.environ["THREADS_USER_ID"], "uid_orca")
                self.assertEqual(os.environ["THREADS_ACCESS_TOKEN"], "tok_orca")


class TestThreadsPublishPayloadsAndMockedAPI(unittest.TestCase):
    def _record_urlopen(self, responses: list[dict]):
        calls: list[dict] = []
        iterator = iter(responses)

        def fake_urlopen(req, timeout=30):
            url = req.full_url
            method = req.get_method()
            body_params = {}
            if req.data:
                body_params = {k: v[0] for k, v in urllib.parse.parse_qs(req.data.decode("utf-8")).items()}
            query_params = {
                k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()
            }
            calls.append({
                "method": method,
                "url": url.split("?", 1)[0],
                "query": query_params,
                "body": body_params,
            })
            return _FakeHTTPResponse(next(iterator))

        return calls, fake_urlopen

    def test_publish_text_post_payloads(self) -> None:
        post = {
            "id": "t_text",
            "type": "TEXT",
            "text": "Quiet red-brick alleys in Seochon. https://latte-lover.github.io/lumino-seoul/",
        }
        plan = threads_publish.build_publish_plan(post, threads_user_id="999001")
        self.assertEqual(len(plan), 3)
        self.assertEqual(plan[0]["endpoint"], "https://graph.threads.net/v1.0/999001/threads")
        self.assertEqual(plan[0]["payload"]["media_type"], "TEXT")
        self.assertEqual(plan[2]["endpoint"], "https://graph.threads.net/v1.0/999001/threads_publish")

        calls, fake_urlopen = self._record_urlopen([
            {"id": "ct_text_1"},
            {"id": "ct_text_1", "status": "FINISHED"},
            {"id": "pub_text_1"},
        ])
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            creation_id, media_id = threads_publish.publish_post_live(
                post, threads_user_id="999001", access_token="secret_tok", poll_interval=0.0
            )
        self.assertEqual((creation_id, media_id), ("ct_text_1", "pub_text_1"))
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0]["method"], "POST")
        self.assertEqual(calls[0]["url"], "https://graph.threads.net/v1.0/999001/threads")
        self.assertEqual(calls[0]["body"]["media_type"], "TEXT")
        self.assertEqual(calls[0]["body"]["text"], post["text"])
        self.assertEqual(calls[1]["method"], "GET")
        self.assertEqual(calls[1]["url"], "https://graph.threads.net/v1.0/ct_text_1")
        self.assertEqual(calls[2]["method"], "POST")
        self.assertEqual(calls[2]["url"], "https://graph.threads.net/v1.0/999001/threads_publish")
        self.assertEqual(calls[2]["body"]["creation_id"], "ct_text_1")

    def test_publish_image_post_payloads(self) -> None:
        post = {
            "id": "t_img",
            "type": "IMAGE",
            "image_url": "https://latte-lover.github.io/lumino-seoul/assets/photos/okhap_DSC06079.jpg",
            "text": "Golden hour in Seoul. https://www.airbnb.com/sv/lumino-seoul",
        }
        calls, fake_urlopen = self._record_urlopen([
            {"id": "ct_img_1"},
            {"id": "ct_img_1", "status": "IN_PROGRESS"},
            {"id": "ct_img_1", "status": "FINISHED"},
            {"id": "pub_img_1"},
        ])
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            creation_id, media_id = threads_publish.publish_post_live(
                post, threads_user_id="999002", access_token="secret_tok", poll_interval=0.0
            )
        self.assertEqual((creation_id, media_id), ("ct_img_1", "pub_img_1"))
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0]["body"]["media_type"], "IMAGE")
        self.assertEqual(calls[0]["body"]["image_url"], post["image_url"])
        self.assertEqual(calls[0]["body"]["text"], post["text"])
        self.assertEqual(calls[3]["url"], "https://graph.threads.net/v1.0/999002/threads_publish")
        self.assertEqual(calls[3]["body"]["creation_id"], "ct_img_1")

    def test_publish_carousel_post_payloads(self) -> None:
        urls = [
            "https://latte-lover.github.io/lumino-seoul/assets/photos/hanna_DSC01701.jpg",
            "https://latte-lover.github.io/lumino-seoul/assets/photos/okhap_DSC06185.jpg",
            "https://latte-lover.github.io/lumino-seoul/assets/photos/hanna_DSC01103.jpg",
        ]
        post = {
            "id": "t_car",
            "type": "CAROUSEL",
            "media_urls": urls,
            "text": "Three frames from Seochon. https://latte-lover.github.io/lumino-seoul/",
        }
        calls, fake_urlopen = self._record_urlopen([
            {"id": "child_1"},
            {"id": "child_2"},
            {"id": "child_3"},
            {"id": "parent_car_1"},
            {"id": "parent_car_1", "status": "FINISHED"},
            {"id": "pub_car_1"},
        ])
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            creation_id, media_id = threads_publish.publish_post_live(
                post, threads_user_id="999003", access_token="secret_tok", poll_interval=0.0
            )
        self.assertEqual((creation_id, media_id), ("parent_car_1", "pub_car_1"))
        self.assertEqual(len(calls), 6)
        for idx, url in enumerate(urls):
            self.assertEqual(calls[idx]["url"], "https://graph.threads.net/v1.0/999003/threads")
            self.assertEqual(calls[idx]["body"]["media_type"], "IMAGE")
            self.assertEqual(calls[idx]["body"]["image_url"], url)
            self.assertEqual(calls[idx]["body"]["is_carousel_item"], "true")
            self.assertNotIn("text", calls[idx]["body"])

        parent_call = calls[3]
        self.assertEqual(parent_call["url"], "https://graph.threads.net/v1.0/999003/threads")
        self.assertEqual(parent_call["body"]["media_type"], "CAROUSEL")
        self.assertEqual(parent_call["body"]["children"], "child_1,child_2,child_3")
        self.assertEqual(parent_call["body"]["text"], post["text"])

        publish_call = calls[5]
        self.assertEqual(publish_call["url"], "https://graph.threads.net/v1.0/999003/threads_publish")
        self.assertEqual(publish_call["body"]["creation_id"], "parent_car_1")

    def test_check_token_and_refresh_token_never_leak_secret(self) -> None:
        secret_old = "THAA_SUPER_SECRET_OLD_TOKEN_12345"
        secret_new = "THAA_SUPER_SECRET_NEW_TOKEN_67890"

        calls, fake_urlopen = self._record_urlopen([
            {
                "id": "123456789",
                "username": "scnd_life_forme",
                "name": "Lumino Seoul",
                "threads_profile_picture_url": "https://example.com/pic.jpg",
            },
            {
                "access_token": secret_new,
                "token_type": "bearer",
                "expires_in": 5184000,
            },
        ])

        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                f"IG_USER_ID=ig_123\nTHREADS_USER_ID=123456789\nTHREADS_ACCESS_TOKEN={secret_old}\n",
                encoding="utf-8",
            )
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                with mock.patch.dict(os.environ, {}, clear=True):
                    buf_check = io.StringIO()
                    with redirect_stdout(buf_check):
                        rc1 = threads_publish.main(["--check-token", "--env-file", str(env_file)])
                    self.assertEqual(rc1, 0)
                    out_check = buf_check.getvalue()
                    self.assertNotIn(secret_old, out_check)
                    parsed_check = json.loads(out_check)
                    self.assertEqual(parsed_check["account"]["username"], "scnd_life_forme")
                    self.assertEqual(calls[0]["url"], "https://graph.threads.net/v1.0/123456789")
                    self.assertEqual(
                        calls[0]["query"]["fields"],
                        "id,username,name,threads_profile_picture_url",
                    )

                with mock.patch.dict(os.environ, {}, clear=True):
                    buf_ref = io.StringIO()
                    with redirect_stdout(buf_ref):
                        rc2 = threads_publish.main(
                            ["--refresh-token", "--write-env", "--env-file", str(env_file)]
                        )
                    self.assertEqual(rc2, 0)
                    out_ref = buf_ref.getvalue()
                    self.assertNotIn(secret_old, out_ref)
                    self.assertNotIn(secret_new, out_ref)
                    parsed_ref = json.loads(out_ref)
                    self.assertEqual(parsed_ref["expires_in_seconds"], 5184000)
                    self.assertEqual(parsed_ref["expires_in_days"], 60.0)
                    self.assertTrue(parsed_ref["env_updated"])
                    self.assertEqual(calls[1]["url"], "https://graph.threads.net/v1.0/refresh_access_token")
                    self.assertEqual(calls[1]["query"]["grant_type"], "threads_refresh_token")

            # Verify .env preserved IG_USER_ID, updated THREADS_ACCESS_TOKEN, and enforced mode 0600
            env_text = env_file.read_text(encoding="utf-8")
            self.assertIn("IG_USER_ID=ig_123", env_text)
            self.assertIn("THREADS_USER_ID=123456789", env_text)
            self.assertIn(f"THREADS_ACCESS_TOKEN={secret_new}", env_text)
            self.assertNotIn(secret_old, env_text)
            self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)


class TestThreadsDuplicatePreventionAndCLI(unittest.TestCase):
    def test_duplicate_prevention_via_published_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            queue_path = tmp_path / "threads_queue.json"
            log_path = tmp_path / "threads_published_log.json"
            queue_data = {
                "posts": [
                    {
                        "id": "p_one",
                        "title": "First",
                        "type": "TEXT",
                        "text": "Post one https://latte-lover.github.io/lumino-seoul/",
                    },
                    {
                        "id": "p_two",
                        "title": "Second",
                        "type": "IMAGE",
                        "image_url": "https://latte-lover.github.io/lumino-seoul/assets/photos/minyu_DSC02404.jpg",
                        "text": "Post two https://www.airbnb.com/sv/lumino-seoul",
                    },
                ]
            }
            queue_path.write_text(json.dumps(queue_data), encoding="utf-8")

            responses = iter([
                # First --next (p_one)
                {"id": "c_1"},
                {"id": "c_1", "status": "FINISHED"},
                {"id": "m_1"},
                # Second --next (p_two)
                {"id": "c_2"},
                {"id": "c_2", "status": "FINISHED"},
                {"id": "m_2"},
            ])

            def fake_urlopen(req, timeout=30):
                return _FakeHTTPResponse(next(responses))

            env_patch = {"THREADS_USER_ID": "888", "THREADS_ACCESS_TOKEN": "tok_test"}
            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                with mock.patch.dict(os.environ, env_patch, clear=True):
                    # 1st run publishes p_one
                    buf1 = io.StringIO()
                    with redirect_stdout(buf1):
                        rc1 = threads_publish.main(
                            ["--next", "--queue", str(queue_path), "--log", str(log_path)]
                        )
                    self.assertEqual(rc1, 0)
                    rec1 = json.loads(buf1.getvalue())
                    self.assertEqual(rec1["id"], "p_one")
                    self.assertEqual(rec1["threads_media_id"], "m_1")
                    self.assertEqual(rec1["type"], "TEXT")
                    self.assertIn("published_at", rec1)

                    # Re-publishing p_one explicitly is blocked
                    buf_dup_err = io.StringIO()
                    with redirect_stderr(buf_dup_err):
                        rc_dup = threads_publish.main(
                            ["--post-id", "p_one", "--queue", str(queue_path), "--log", str(log_path)]
                        )
                    self.assertEqual(rc_dup, 1)
                    self.assertIn("skipping duplicate publish", buf_dup_err.getvalue())

                    # 2nd --next skips p_one and publishes p_two
                    buf2 = io.StringIO()
                    with redirect_stdout(buf2):
                        rc2 = threads_publish.main(
                            ["--next", "--queue", str(queue_path), "--log", str(log_path)]
                        )
                    self.assertEqual(rc2, 0)
                    rec2 = json.loads(buf2.getvalue())
                    self.assertEqual(rec2["id"], "p_two")
                    self.assertEqual(rec2["threads_media_id"], "m_2")
                    self.assertEqual(rec2["type"], "IMAGE")

                    # 3rd --next finds nothing left to publish
                    buf3 = io.StringIO()
                    with redirect_stdout(buf3):
                        rc3 = threads_publish.main(
                            ["--next", "--queue", str(queue_path), "--log", str(log_path)]
                        )
                    self.assertEqual(rc3, 0)
                    self.assertIn("already been published", buf3.getvalue())

            saved = json.loads(log_path.read_text(encoding="utf-8"))
            self.assertEqual([e["id"] for e in saved["published"]], ["p_one", "p_two"])
            for entry in saved["published"]:
                for req_key in ("id", "published_at", "threads_media_id", "type"):
                    self.assertIn(req_key, entry)

    def test_cli_dry_run_and_list(self) -> None:
        # Empty repo queue exits cleanly on --list and --dry-run
        empty_list = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "threads_publish.py"), "--list"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(empty_list.returncode, 0)

        empty_dry = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "threads_publish.py"), "--dry-run"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(empty_dry.returncode, 0)

        # Fixture queue verifies --list and --dry-run across TEXT, IMAGE, and CAROUSEL
        fixture_queue = {
            "brand": "Lumino Seoul",
            "channel": "threads",
            "posts": [
                {
                    "id": "fx_carousel",
                    "title": "Fixture Carousel",
                    "type": "CAROUSEL",
                    "media_urls": [
                        "https://latte-lover.github.io/lumino-seoul/assets/photos/hanna_DSC01701.jpg",
                        "https://latte-lover.github.io/lumino-seoul/assets/photos/okhap_DSC06185.jpg",
                    ],
                    "text": "Fixture carousel test post.",
                },
                {
                    "id": "fx_image",
                    "title": "Fixture Image",
                    "type": "IMAGE",
                    "image_url": "https://latte-lover.github.io/lumino-seoul/assets/photos/okhap_DSC06079.jpg",
                    "text": "Fixture image test post.",
                },
                {
                    "id": "fx_text",
                    "title": "Fixture Text",
                    "type": "TEXT",
                    "text": "Fixture text test post.",
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            q_path = Path(tmp) / "threads_queue.json"
            l_path = Path(tmp) / "threads_published_log.json"
            q_path.write_text(json.dumps(fixture_queue), encoding="utf-8")

            list_proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "threads_publish.py"),
                    "--list",
                    "--queue",
                    str(q_path),
                    "--log",
                    str(l_path),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            lines = [ln for ln in list_proc.stdout.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 3)

            for extra_args in (
                ["--dry-run"],
                ["--dry-run", "--post-id", "fx_image"],
                ["--dry-run", "--post-id", "fx_text"],
            ):
                proc = subprocess.run(
                    [
                        sys.executable,
                        str(REPO_ROOT / "scripts" / "threads_publish.py"),
                        *extra_args,
                        "--queue",
                        str(q_path),
                        "--log",
                        str(l_path),
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                )
                payload = json.loads(proc.stdout)
                self.assertEqual(payload["mode"], "dry-run")
                self.assertLessEqual(payload["text_length"], 500)
                self.assertGreaterEqual(len(payload["threads_api_calls"]), 3)


if __name__ == "__main__":
    unittest.main()
