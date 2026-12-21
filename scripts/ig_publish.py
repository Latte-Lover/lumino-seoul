#!/usr/bin/env python3
"""Official Meta Instagram Graph API (v21.0) Auto-Publisher for Lumino Seoul.

Pure Python 3 standard library implementation (zero external pip dependencies).
Reads IG_USER_ID and IG_ACCESS_TOKEN strictly from environment variables or a
local gitignored `.env` file.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

GRAPH_API_VERSION = "v21.0"
GRAPH_BASE_URL = f"https://graph.facebook.com/{GRAPH_API_VERSION}"
PUBLIC_BASE_URL = "https://latte-lover.github.io/lumino-seoul/"

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_QUEUE_PATH = REPO_ROOT / "content" / "queue.json"
DEFAULT_LOG_PATH = REPO_ROOT / "content" / "published_log.json"
DEFAULT_ENV_PATH = REPO_ROOT / ".env"


def default_env_search_paths() -> List[Path]:
    """Return ordered fallback .env locations across repo, XDG config, and main Orca checkout."""
    home = Path.home()
    return [
        REPO_ROOT / ".env",
        home / ".config" / "lumino-seoul" / ".env",
        home / "orca" / "projects" / "lumino-seoul" / ".env",
    ]


def load_dotenv_file(
    env_path: Optional[Path] = None,
    search_paths: Optional[Sequence[Path]] = None,
) -> Dict[str, str]:
    """Safely parse KEY=VALUE pairs from a local .env file without overriding os.environ.

    When `env_path` is None, checks `search_paths` (defaulting to
    `default_env_search_paths()`) in order and loads from the first existing file.
    """
    loaded: Dict[str, str] = {}
    candidates = [env_path] if env_path is not None else list(search_paths or default_env_search_paths())
    target: Optional[Path] = None
    for candidate in candidates:
        if candidate is not None and Path(candidate).is_file():
            target = Path(candidate)
            break
    if target is None:
        return loaded

    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


def load_queue(queue_path: Path = DEFAULT_QUEUE_PATH) -> List[Dict[str, Any]]:
    data = json.loads(queue_path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "posts" in data:
        posts = data["posts"]
    elif isinstance(data, list):
        posts = data
    else:
        raise ValueError(f"Unexpected queue format in {queue_path}")
    if not isinstance(posts, list):
        raise ValueError("Queue 'posts' must be a list.")
    return posts


def load_published_log(log_path: Path = DEFAULT_LOG_PATH) -> Dict[str, Any]:
    if not log_path.exists():
        return {"published": []}
    data = json.loads(log_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("published"), list):
        raise ValueError(f"Invalid published log format in {log_path}")
    return data


def save_published_log(log_data: Dict[str, Any], log_path: Path = DEFAULT_LOG_PATH) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(log_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def select_next_post(
    queue: Sequence[Dict[str, Any]],
    published_log: Dict[str, Any],
    post_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Select the requested post_id or the next unpublished post in queue order."""
    published_ids = {
        entry.get("id")
        for entry in published_log.get("published", [])
        if isinstance(entry, dict) and entry.get("id")
    }
    if post_id is not None:
        for post in queue:
            if post.get("id") == post_id:
                return post
        raise KeyError(f"Post id not found in queue: {post_id}")

    for post in queue:
        if post.get("id") not in published_ids:
            return post
    return None


def extract_media_urls(post: Dict[str, Any]) -> List[str]:
    """Return all public media URLs referenced by a queue post."""
    media_type = str(post.get("type", "")).lower()
    urls: List[str] = []
    if media_type == "carousel":
        items = post.get("media_urls") or []
        if len(items) < 2 or len(items) > 10:
            raise ValueError(f"Carousel post '{post.get('id')}' must have 2–10 media_urls.")
        urls.extend(items)
    elif media_type == "reel":
        video_url = post.get("video_url")
        if not video_url:
            raise ValueError(f"Reel post '{post.get('id')}' is missing video_url.")
        urls.append(video_url)
        if post.get("cover_url"):
            urls.append(post["cover_url"])
    elif media_type == "image":
        image_url = post.get("image_url")
        if not image_url:
            raise ValueError(f"Image post '{post.get('id')}' is missing image_url.")
        urls.append(image_url)
    else:
        raise ValueError(f"Unsupported post type '{media_type}' for post '{post.get('id')}'.")
    return urls


def map_public_url_to_local_path(
    url: str,
    repo_root: Path = REPO_ROOT,
    public_base_url: str = PUBLIC_BASE_URL,
) -> Optional[Path]:
    """Map a GitHub Pages asset URL back to its local repository file path."""
    base = public_base_url.rstrip("/") + "/"
    if not url.startswith(base):
        return None
    rel = url[len(base):].lstrip("/")
    return (repo_root / rel).resolve()


def validate_post_assets(
    post: Dict[str, Any],
    repo_root: Path = REPO_ROOT,
    public_base_url: str = PUBLIC_BASE_URL,
    check_remote: bool = False,
) -> List[Dict[str, Any]]:
    """Verify every media URL in a post maps to an existing file (and optionally HTTP 200)."""
    urls = extract_media_urls(post)
    results: List[Dict[str, Any]] = []
    for url in urls:
        if not url.startswith("https://"):
            raise ValueError(f"Media URL must use HTTPS: {url}")
        local_path = map_public_url_to_local_path(url, repo_root=repo_root, public_base_url=public_base_url)
        if local_path is None:
            raise ValueError(f"Media URL does not start with expected public base {public_base_url}: {url}")
        if not local_path.is_file():
            raise FileNotFoundError(f"Local asset missing for {url}: {local_path}")
        entry: Dict[str, Any] = {
            "url": url,
            "local_path": str(local_path.relative_to(repo_root)),
            "bytes": local_path.stat().st_size,
        }
        if check_remote:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "LuminoSeoulPublisher/1.0"})
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    entry["http_status"] = resp.status
                    if resp.status >= 400:
                        raise RuntimeError(f"Remote asset returned HTTP {resp.status}: {url}")
            except urllib.error.HTTPError as exc:
                raise RuntimeError(f"Remote asset check failed (HTTP {exc.code}): {url}") from exc
        results.append(entry)
    return results


def build_publish_plan(post: Dict[str, Any], ig_user_id: str) -> List[Dict[str, Any]]:
    """Build the ordered sequence of Meta Graph API calls for a carousel, reel, or image post."""
    media_type = str(post.get("type", "")).lower()
    caption = str(post.get("caption", "")).strip()
    if not caption:
        raise ValueError(f"Post '{post.get('id')}' has an empty caption.")

    steps: List[Dict[str, Any]] = []
    if media_type == "carousel":
        child_placeholders: List[str] = []
        for idx, url in enumerate(post["media_urls"]):
            placeholder = f"<CHILD_CONTAINER_ID_{idx + 1}>"
            child_placeholders.append(placeholder)
            payload: Dict[str, Any] = {
                "image_url": url,
                "is_carousel_item": "true",
            }
            steps.append({
                "step": f"create_carousel_child_{idx + 1}",
                "method": "POST",
                "endpoint": f"{GRAPH_BASE_URL}/{ig_user_id}/media",
                "payload": payload,
                "returns": placeholder,
            })
        steps.append({
            "step": "create_carousel_parent",
            "method": "POST",
            "endpoint": f"{GRAPH_BASE_URL}/{ig_user_id}/media",
            "payload": {
                "media_type": "CAROUSEL",
                "children": ",".join(child_placeholders),
                "caption": caption,
            },
            "returns": "<CAROUSEL_CONTAINER_ID>",
        })
        steps.append({
            "step": "poll_container_status",
            "method": "GET",
            "endpoint": f"{GRAPH_BASE_URL}/<CAROUSEL_CONTAINER_ID>?fields=status_code,status",
            "payload": {},
        })
        steps.append({
            "step": "publish_media",
            "method": "POST",
            "endpoint": f"{GRAPH_BASE_URL}/{ig_user_id}/media_publish",
            "payload": {"creation_id": "<CAROUSEL_CONTAINER_ID>"},
        })

    elif media_type == "reel":
        payload = {
            "media_type": "REELS",
            "video_url": post["video_url"],
            "caption": caption,
            "share_to_feed": "true" if post.get("share_to_feed", True) else "false",
        }
        if post.get("cover_url"):
            payload["cover_url"] = post["cover_url"]
        steps.append({
            "step": "create_reel_container",
            "method": "POST",
            "endpoint": f"{GRAPH_BASE_URL}/{ig_user_id}/media",
            "payload": payload,
            "returns": "<REEL_CONTAINER_ID>",
        })
        steps.append({
            "step": "poll_container_status",
            "method": "GET",
            "endpoint": f"{GRAPH_BASE_URL}/<REEL_CONTAINER_ID>?fields=status_code,status",
            "payload": {},
        })
        steps.append({
            "step": "publish_media",
            "method": "POST",
            "endpoint": f"{GRAPH_BASE_URL}/{ig_user_id}/media_publish",
            "payload": {"creation_id": "<REEL_CONTAINER_ID>"},
        })

    elif media_type == "image":
        steps.append({
            "step": "create_image_container",
            "method": "POST",
            "endpoint": f"{GRAPH_BASE_URL}/{ig_user_id}/media",
            "payload": {
                "image_url": post["image_url"],
                "caption": caption,
            },
            "returns": "<IMAGE_CONTAINER_ID>",
        })
        steps.append({
            "step": "publish_media",
            "method": "POST",
            "endpoint": f"{GRAPH_BASE_URL}/{ig_user_id}/media_publish",
            "payload": {"creation_id": "<IMAGE_CONTAINER_ID>"},
        })
    else:
        raise ValueError(f"Unsupported post type: {media_type}")

    return steps


def graph_request(
    method: str,
    path_or_url: str,
    access_token: str,
    params: Optional[Dict[str, Any]] = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Perform a Graph API HTTP request using stdlib urllib."""
    url = path_or_url if path_or_url.startswith("https://") else f"{GRAPH_BASE_URL}/{path_or_url.lstrip('/')}"
    payload = dict(params or {})
    payload["access_token"] = access_token

    if method.upper() == "GET":
        sep = "&" if "?" in url else "?"
        full_url = f"{url}{sep}{urllib.parse.urlencode(payload)}"
        req = urllib.request.Request(full_url, method="GET")
    else:
        encoded = urllib.parse.urlencode(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=encoded,
            method=method.upper(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Meta Graph API error (HTTP {exc.code}): {body}") from exc


def wait_for_container_finished(
    container_id: str,
    access_token: str,
    poll_interval: float = 5.0,
    max_attempts: int = 24,
) -> Dict[str, Any]:
    """Poll container status_code until FINISHED (or raise on ERROR/EXPIRED/timeout)."""
    for attempt in range(1, max_attempts + 1):
        status = graph_request(
            "GET",
            f"/{container_id}",
            access_token=access_token,
            params={"fields": "status_code,status"},
        )
        code = str(status.get("status_code", "")).upper()
        if code in ("FINISHED", "PUBLISHED"):
            return status
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Container {container_id} failed with status: {status}")
        if attempt < max_attempts:
            time.sleep(poll_interval)
    raise TimeoutError(f"Container {container_id} did not reach FINISHED after {max_attempts} polls.")


def publish_post_live(
    post: Dict[str, Any],
    ig_user_id: str,
    access_token: str,
) -> Tuple[str, str]:
    """Execute the live Meta Graph API publishing workflow for a queue item."""
    media_type = str(post.get("type", "")).lower()
    caption = str(post["caption"]).strip()

    if media_type == "carousel":
        child_ids: List[str] = []
        for url in post["media_urls"]:
            res = graph_request(
                "POST",
                f"/{ig_user_id}/media",
                access_token=access_token,
                params={"image_url": url, "is_carousel_item": "true"},
            )
            child_ids.append(str(res["id"]))

        parent = graph_request(
            "POST",
            f"/{ig_user_id}/media",
            access_token=access_token,
            params={
                "media_type": "CAROUSEL",
                "children": ",".join(child_ids),
                "caption": caption,
            },
        )
        creation_id = str(parent["id"])
        wait_for_container_finished(creation_id, access_token)

    elif media_type == "reel":
        params: Dict[str, Any] = {
            "media_type": "REELS",
            "video_url": post["video_url"],
            "caption": caption,
            "share_to_feed": "true" if post.get("share_to_feed", True) else "false",
        }
        if post.get("cover_url"):
            params["cover_url"] = post["cover_url"]
        container = graph_request(
            "POST",
            f"/{ig_user_id}/media",
            access_token=access_token,
            params=params,
        )
        creation_id = str(container["id"])
        wait_for_container_finished(creation_id, access_token)

    elif media_type == "image":
        container = graph_request(
            "POST",
            f"/{ig_user_id}/media",
            access_token=access_token,
            params={"image_url": post["image_url"], "caption": caption},
        )
        creation_id = str(container["id"])
        wait_for_container_finished(creation_id, access_token)
    else:
        raise ValueError(f"Unsupported post type: {media_type}")

    published = graph_request(
        "POST",
        f"/{ig_user_id}/media_publish",
        access_token=access_token,
        params={"creation_id": creation_id},
    )
    return creation_id, str(published["id"])


def check_token(ig_user_id: Optional[str], access_token: str) -> Dict[str, Any]:
    """Check token validity via /me, /{IG_USER_ID}, and optionally /debug_token."""
    report: Dict[str, Any] = {"graph_version": GRAPH_API_VERSION}
    me = graph_request("GET", "/me", access_token=access_token, params={"fields": "id,name"})
    report["me"] = me

    if ig_user_id:
        ig = graph_request(
            "GET",
            f"/{ig_user_id}",
            access_token=access_token,
            params={"fields": "id,username,media_count"},
        )
        report["instagram_account"] = ig

    app_id = os.environ.get("META_APP_ID")
    app_secret = os.environ.get("META_APP_SECRET")
    if app_id and app_secret:
        app_token = f"{app_id}|{app_secret}"
        dbg = graph_request(
            "GET",
            "/debug_token",
            access_token=app_token,
            params={"input_token": access_token},
        )
        data = dbg.get("data", {})
        report["debug_token"] = {
            "is_valid": data.get("is_valid"),
            "expires_at": data.get("expires_at"),
            "scopes": data.get("scopes"),
        }
    return report


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Lumino Seoul official Meta Instagram Graph API (v21.0) auto-publisher."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="Validate assets & print exact API plan without sending.")
    mode.add_argument("--next", action="store_true", help="Publish the next unpublished post in content/queue.json.")
    mode.add_argument("--check-token", action="store_true", help="Verify IG_ACCESS_TOKEN and IG_USER_ID via Graph API.")
    mode.add_argument("--list", action="store_true", help="List queued posts and their publish status.")

    parser.add_argument("--post-id", default=None, help="Target a specific post ID instead of the next pending item.")
    parser.add_argument("--check-remote", action="store_true", help="During --dry-run, also HTTP HEAD public asset URLs.")
    parser.add_argument("--queue", type=Path, default=DEFAULT_QUEUE_PATH)
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG_PATH)
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional explicit .env path. When omitted, checks repo .env, ~/.config/lumino-seoul/.env, then ~/orca/projects/lumino-seoul/.env.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    load_dotenv_file(args.env_file)

    if args.check_token:
        token = os.environ.get("IG_ACCESS_TOKEN", "").strip()
        ig_user_id = os.environ.get("IG_USER_ID", "").strip() or None
        if not token:
            print("ERROR: IG_ACCESS_TOKEN is not set in environment or .env.", file=sys.stderr)
            return 1
        report = check_token(ig_user_id, token)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    queue = load_queue(args.queue)
    pub_log = load_published_log(args.log)

    if args.list:
        published_ids = {entry.get("id") for entry in pub_log.get("published", [])}
        for idx, post in enumerate(queue, 1):
            status = "PUBLISHED" if post.get("id") in published_ids else "PENDING"
            print(f"{idx:2d}. [{status:9s}] {post.get('id'):24s} ({post.get('type'):8s}) — {post.get('title')}")
        return 0

    post = select_next_post(queue, pub_log, post_id=args.post_id)
    if post is None:
        print("All posts in queue have already been published.")
        return 0

    assets = validate_post_assets(post, check_remote=args.check_remote)
    ig_user_id = os.environ.get("IG_USER_ID", "").strip()

    if args.dry_run:
        display_user_id = ig_user_id or "<IG_USER_ID>"
        plan = build_publish_plan(post, ig_user_id=display_user_id)
        output = {
            "mode": "dry-run",
            "post_id": post["id"],
            "title": post.get("title"),
            "type": post["type"],
            "validated_assets": assets,
            "graph_api_calls": plan,
        }
        print(json.dumps(output, indent=2, ensure_ascii=False))
        return 0

    # Live --next publish
    token = os.environ.get("IG_ACCESS_TOKEN", "").strip()
    if not ig_user_id or not token:
        print(
            "ERROR: Both IG_USER_ID and IG_ACCESS_TOKEN must be set in environment or .env to publish live.",
            file=sys.stderr,
        )
        return 1

    creation_id, ig_media_id = publish_post_live(post, ig_user_id=ig_user_id, access_token=token)
    record = {
        "id": post["id"],
        "title": post.get("title", ""),
        "type": post["type"],
        "creation_id": creation_id,
        "ig_media_id": ig_media_id,
        "published_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    pub_log["published"].append(record)
    save_published_log(pub_log, args.log)
    print(json.dumps({"status": "published", **record}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
