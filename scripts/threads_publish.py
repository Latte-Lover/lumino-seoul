#!/usr/bin/env python3
"""Official Meta Threads API (v1.0) 0-KRW Auto-Publisher for Lumino Seoul.

Pure Python 3 standard library implementation (zero external pip dependencies).
Supports clean editorial TEXT (<= 500 chars), IMAGE, and CAROUSEL (2–20 images)
posts only — zero video/reel gimmicks. Reads THREADS_USER_ID and
THREADS_ACCESS_TOKEN from environment variables or a local gitignored `.env`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

THREADS_API_VERSION = "v1.0"
THREADS_BASE_URL = f"https://graph.threads.net/{THREADS_API_VERSION}"
PUBLIC_BASE_URL = "https://latte-lover.github.io/lumino-seoul/"

MAX_TEXT_LENGTH = 500
MIN_CAROUSEL_ITEMS = 2
MAX_CAROUSEL_ITEMS = 20
ALLOWED_MEDIA_TYPES = ("TEXT", "IMAGE", "CAROUSEL")
ALLOWED_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_QUEUE_PATH = REPO_ROOT / "content" / "threads_queue.json"
DEFAULT_LOG_PATH = REPO_ROOT / "content" / "threads_published_log.json"


def default_env_search_paths() -> List[Path]:
    """Return ordered fallback .env locations across repo, XDG config, and main Orca checkout."""
    home = Path.home()
    return [
        REPO_ROOT / ".env",
        home / ".config" / "lumino-seoul" / ".env",
        home / "orca" / "projects" / "lumino-seoul" / ".env",
    ]


def resolve_dotenv_path(
    env_path: Optional[Path] = None,
    search_paths: Optional[Sequence[Path]] = None,
) -> Optional[Path]:
    """Return the first existing .env file from explicit path or ordered fallback paths."""
    candidates = [env_path] if env_path is not None else list(search_paths or default_env_search_paths())
    for candidate in candidates:
        if candidate is not None and Path(candidate).is_file():
            return Path(candidate)
    return None


def load_dotenv_file(
    env_path: Optional[Path] = None,
    search_paths: Optional[Sequence[Path]] = None,
) -> Dict[str, str]:
    """Safely parse KEY=VALUE pairs from a local .env file without overriding os.environ.

    When `env_path` is None, checks `search_paths` (defaulting to
    `default_env_search_paths()`) in order and loads from the first existing file.
    """
    loaded: Dict[str, str] = {}
    target = resolve_dotenv_path(env_path=env_path, search_paths=search_paths)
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


def write_env_key_safely(env_path: Path, key: str, value: str) -> Path:
    """Safely upsert KEY=VALUE in a .env file while enforcing mode 0600."""
    target = Path(env_path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)

    existing_lines: List[str] = []
    if target.is_file():
        existing_lines = target.read_text(encoding="utf-8").splitlines()

    updated_lines: List[str] = []
    replaced = False
    for raw_line in existing_lines:
        stripped = raw_line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            existing_key = stripped.split("=", 1)[0].strip()
            if existing_key == key:
                updated_lines.append(f"{key}={value}")
                replaced = True
                continue
        updated_lines.append(raw_line)

    if not replaced:
        updated_lines.append(f"{key}={value}")

    content = "\n".join(updated_lines) + "\n"

    fd, tmp_name = tempfile.mkstemp(prefix=".env.tmp.", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, target)
        os.chmod(target, 0o600)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    # Verify strict 0600 permissions
    mode = stat.S_IMODE(target.stat().st_mode)
    if mode != 0o600:
        os.chmod(target, 0o600)
    return target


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


def get_published_ids(published_log: Dict[str, Any]) -> set[str]:
    return {
        str(entry["id"])
        for entry in published_log.get("published", [])
        if isinstance(entry, dict) and entry.get("id")
    }


def select_next_post(
    queue: Sequence[Dict[str, Any]],
    published_log: Dict[str, Any],
    post_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Select the requested post_id or the next unpublished post in queue order."""
    published_ids = get_published_ids(published_log)
    if post_id is not None:
        for post in queue:
            if post.get("id") == post_id:
                return post
        raise KeyError(f"Post id not found in queue: {post_id}")

    for post in queue:
        if post.get("id") not in published_ids:
            return post
    return None


def get_post_type(post: Dict[str, Any]) -> str:
    """Normalize and validate Threads post type (TEXT, IMAGE, or CAROUSEL only)."""
    media_type = str(post.get("type", "")).strip().upper()
    if media_type not in ALLOWED_MEDIA_TYPES:
        raise ValueError(
            f"Unsupported Threads post type '{post.get('type')}' for post '{post.get('id')}'. "
            f"Allowed types: {', '.join(ALLOWED_MEDIA_TYPES)}."
        )
    return media_type


def get_post_text(post: Dict[str, Any]) -> str:
    """Extract and validate Threads post text against the 500-character Meta limit."""
    raw = post.get("text")
    if raw is None:
        raw = post.get("caption", "")
    text = str(raw).strip()
    if not text:
        raise ValueError(f"Post '{post.get('id')}' has empty text.")
    if len(text) > MAX_TEXT_LENGTH:
        raise ValueError(
            f"Post '{post.get('id')}' text length {len(text)} exceeds Meta Threads limit of {MAX_TEXT_LENGTH} characters."
        )
    return text


def extract_media_urls(post: Dict[str, Any]) -> List[str]:
    """Return all public image URLs referenced by a Threads queue post."""
    media_type = get_post_type(post)
    if media_type == "TEXT":
        if post.get("image_url") or post.get("media_urls") or post.get("video_url"):
            raise ValueError(f"TEXT post '{post.get('id')}' must not include media URLs.")
        return []
    if media_type == "IMAGE":
        image_url = post.get("image_url")
        if not image_url or not isinstance(image_url, str):
            raise ValueError(f"IMAGE post '{post.get('id')}' is missing image_url.")
        return [image_url]
    if media_type == "CAROUSEL":
        items = post.get("media_urls") or []
        if not isinstance(items, list) or len(items) < MIN_CAROUSEL_ITEMS or len(items) > MAX_CAROUSEL_ITEMS:
            raise ValueError(
                f"CAROUSEL post '{post.get('id')}' must have {MIN_CAROUSEL_ITEMS}–{MAX_CAROUSEL_ITEMS} media_urls."
            )
        return [str(u) for u in items]
    raise ValueError(f"Unsupported Threads post type: {media_type}")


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


def _check_remote_url(url: str, timeout: int = 15) -> int:
    """Verify remote media URL via HTTP HEAD (falling back to GET on HTTP 405)."""
    headers = {"User-Agent": "LuminoSeoulThreadsPublisher/1.0"}
    req = urllib.request.Request(url, method="HEAD", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"Remote asset returned HTTP {resp.status}: {url}")
            return int(resp.status)
    except urllib.error.HTTPError as exc:
        if exc.code == 405:
            get_req = urllib.request.Request(url, method="GET", headers=headers)
            try:
                with urllib.request.urlopen(get_req, timeout=timeout) as resp:
                    if resp.status >= 400:
                        raise RuntimeError(f"Remote asset returned HTTP {resp.status}: {url}")
                    return int(resp.status)
            except urllib.error.HTTPError as get_exc:
                raise RuntimeError(f"Remote asset check failed (HTTP {get_exc.code}): {url}") from get_exc
        raise RuntimeError(f"Remote asset check failed (HTTP {exc.code}): {url}") from exc


def validate_post(
    post: Dict[str, Any],
    repo_root: Path = REPO_ROOT,
    public_base_url: str = PUBLIC_BASE_URL,
    check_remote: bool = False,
) -> Tuple[str, str, List[Dict[str, Any]]]:
    """Validate text length, media type, and all referenced media URLs for a Threads post."""
    media_type = get_post_type(post)
    text = get_post_text(post)
    urls = extract_media_urls(post)
    results: List[Dict[str, Any]] = []

    for url in urls:
        if not url.startswith("https://"):
            raise ValueError(f"Media URL must use HTTPS: {url}")
        parsed = urllib.parse.urlparse(url)
        ext = Path(parsed.path).suffix.lower()
        if ext not in ALLOWED_IMAGE_EXTENSIONS:
            raise ValueError(
                f"Only editorial image URLs ({', '.join(ALLOWED_IMAGE_EXTENSIONS)}) are allowed: {url}"
            )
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
            entry["http_status"] = _check_remote_url(url)
        results.append(entry)

    return media_type, text, results


def build_publish_plan(post: Dict[str, Any], threads_user_id: str) -> List[Dict[str, Any]]:
    """Build the ordered sequence of Meta Threads API v1.0 calls for TEXT, IMAGE, or CAROUSEL."""
    media_type = get_post_type(post)
    text = get_post_text(post)
    urls = extract_media_urls(post)

    steps: List[Dict[str, Any]] = []
    if media_type == "TEXT":
        steps.append({
            "step": "create_text_container",
            "method": "POST",
            "endpoint": f"{THREADS_BASE_URL}/{threads_user_id}/threads",
            "payload": {
                "media_type": "TEXT",
                "text": text,
            },
            "returns": "<TEXT_CONTAINER_ID>",
        })
        steps.append({
            "step": "poll_container_status",
            "method": "GET",
            "endpoint": f"{THREADS_BASE_URL}/<TEXT_CONTAINER_ID>?fields=status,error_message",
            "payload": {},
        })
        steps.append({
            "step": "publish_threads_container",
            "method": "POST",
            "endpoint": f"{THREADS_BASE_URL}/{threads_user_id}/threads_publish",
            "payload": {"creation_id": "<TEXT_CONTAINER_ID>"},
        })

    elif media_type == "IMAGE":
        steps.append({
            "step": "create_image_container",
            "method": "POST",
            "endpoint": f"{THREADS_BASE_URL}/{threads_user_id}/threads",
            "payload": {
                "media_type": "IMAGE",
                "image_url": urls[0],
                "text": text,
            },
            "returns": "<IMAGE_CONTAINER_ID>",
        })
        steps.append({
            "step": "poll_container_status",
            "method": "GET",
            "endpoint": f"{THREADS_BASE_URL}/<IMAGE_CONTAINER_ID>?fields=status,error_message",
            "payload": {},
        })
        steps.append({
            "step": "publish_threads_container",
            "method": "POST",
            "endpoint": f"{THREADS_BASE_URL}/{threads_user_id}/threads_publish",
            "payload": {"creation_id": "<IMAGE_CONTAINER_ID>"},
        })

    elif media_type == "CAROUSEL":
        child_placeholders: List[str] = []
        for idx, url in enumerate(urls):
            placeholder = f"<CHILD_CONTAINER_ID_{idx + 1}>"
            child_placeholders.append(placeholder)
            steps.append({
                "step": f"create_carousel_child_{idx + 1}",
                "method": "POST",
                "endpoint": f"{THREADS_BASE_URL}/{threads_user_id}/threads",
                "payload": {
                    "media_type": "IMAGE",
                    "image_url": url,
                    "is_carousel_item": "true",
                },
                "returns": placeholder,
            })
        steps.append({
            "step": "create_carousel_parent",
            "method": "POST",
            "endpoint": f"{THREADS_BASE_URL}/{threads_user_id}/threads",
            "payload": {
                "media_type": "CAROUSEL",
                "children": ",".join(child_placeholders),
                "text": text,
            },
            "returns": "<CAROUSEL_CONTAINER_ID>",
        })
        steps.append({
            "step": "poll_container_status",
            "method": "GET",
            "endpoint": f"{THREADS_BASE_URL}/<CAROUSEL_CONTAINER_ID>?fields=status,error_message",
            "payload": {},
        })
        steps.append({
            "step": "publish_threads_container",
            "method": "POST",
            "endpoint": f"{THREADS_BASE_URL}/{threads_user_id}/threads_publish",
            "payload": {"creation_id": "<CAROUSEL_CONTAINER_ID>"},
        })

    return steps


def _redact_token(message: str, token: str) -> str:
    if not token:
        return message
    return message.replace(token, "[REDACTED]")


def threads_request(
    method: str,
    path_or_url: str,
    access_token: str,
    params: Optional[Dict[str, Any]] = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Perform a Meta Threads API v1.0 HTTP request using stdlib urllib."""
    url = path_or_url if path_or_url.startswith("https://") else f"{THREADS_BASE_URL}/{path_or_url.lstrip('/')}"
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
        safe_body = _redact_token(body, access_token)
        raise RuntimeError(f"Meta Threads API error (HTTP {exc.code}): {safe_body}") from exc
    except urllib.error.URLError as exc:
        safe_reason = _redact_token(str(exc.reason), access_token)
        raise RuntimeError(f"Meta Threads API network error: {safe_reason}") from exc


def wait_for_container_finished(
    container_id: str,
    access_token: str,
    poll_interval: float = 3.0,
    max_attempts: int = 20,
) -> Dict[str, Any]:
    """Poll Threads container status until FINISHED (or raise on ERROR/EXPIRED/timeout)."""
    for attempt in range(1, max_attempts + 1):
        status_resp = threads_request(
            "GET",
            f"/{container_id}",
            access_token=access_token,
            params={"fields": "status,error_message"},
        )
        code = str(status_resp.get("status") or status_resp.get("status_code") or "").upper()
        if code in ("FINISHED", "PUBLISHED"):
            return status_resp
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Threads container {container_id} failed with status: {status_resp}")
        if attempt < max_attempts:
            time.sleep(poll_interval)
    raise TimeoutError(f"Threads container {container_id} did not reach FINISHED after {max_attempts} polls.")


def publish_post_live(
    post: Dict[str, Any],
    threads_user_id: str,
    access_token: str,
    poll_interval: float = 3.0,
    max_attempts: int = 20,
) -> Tuple[str, str]:
    """Execute the live Meta Threads API v1.0 two-step publishing workflow."""
    media_type = get_post_type(post)
    text = get_post_text(post)
    urls = extract_media_urls(post)

    if media_type == "TEXT":
        container = threads_request(
            "POST",
            f"/{threads_user_id}/threads",
            access_token=access_token,
            params={"media_type": "TEXT", "text": text},
        )
        creation_id = str(container["id"])
        wait_for_container_finished(
            creation_id,
            access_token,
            poll_interval=poll_interval,
            max_attempts=max_attempts,
        )

    elif media_type == "IMAGE":
        container = threads_request(
            "POST",
            f"/{threads_user_id}/threads",
            access_token=access_token,
            params={"media_type": "IMAGE", "image_url": urls[0], "text": text},
        )
        creation_id = str(container["id"])
        wait_for_container_finished(
            creation_id,
            access_token,
            poll_interval=poll_interval,
            max_attempts=max_attempts,
        )

    elif media_type == "CAROUSEL":
        child_ids: List[str] = []
        for url in urls:
            child = threads_request(
                "POST",
                f"/{threads_user_id}/threads",
                access_token=access_token,
                params={
                    "media_type": "IMAGE",
                    "image_url": url,
                    "is_carousel_item": "true",
                },
            )
            child_ids.append(str(child["id"]))

        parent = threads_request(
            "POST",
            f"/{threads_user_id}/threads",
            access_token=access_token,
            params={
                "media_type": "CAROUSEL",
                "children": ",".join(child_ids),
                "text": text,
            },
        )
        creation_id = str(parent["id"])
        wait_for_container_finished(
            creation_id,
            access_token,
            poll_interval=poll_interval,
            max_attempts=max_attempts,
        )
    else:
        raise ValueError(f"Unsupported Threads post type: {media_type}")

    published = threads_request(
        "POST",
        f"/{threads_user_id}/threads_publish",
        access_token=access_token,
        params={"creation_id": creation_id},
    )
    return creation_id, str(published["id"])


def check_token(threads_user_id: Optional[str], access_token: str) -> Dict[str, Any]:
    """Fetch sanitized Threads account summary (never includes the token)."""
    target_node = threads_user_id.strip() if threads_user_id and threads_user_id.strip() else "me"
    account = threads_request(
        "GET",
        f"/{target_node}",
        access_token=access_token,
        params={"fields": "id,username,name,threads_profile_picture_url"},
    )
    return {
        "api_version": THREADS_API_VERSION,
        "account": {
            "id": account.get("id"),
            "username": account.get("username"),
            "name": account.get("name"),
            "threads_profile_picture_url": account.get("threads_profile_picture_url"),
        },
    }


def refresh_token(
    access_token: str,
    write_env: bool = False,
    env_target: Optional[Path] = None,
) -> Dict[str, Any]:
    """Refresh a long-lived Threads token via /refresh_access_token without printing the secret."""
    resp = threads_request(
        "GET",
        "/refresh_access_token",
        access_token=access_token,
        params={"grant_type": "threads_refresh_token"},
    )
    new_token = str(resp.get("access_token", "")).strip()
    if not new_token:
        raise RuntimeError("Meta Threads API /refresh_access_token response did not include access_token.")

    expires_in = int(resp.get("expires_in", 0))
    now = dt.datetime.now(dt.timezone.utc)
    expires_at = (now + dt.timedelta(seconds=expires_in)).isoformat() if expires_in > 0 else None

    summary: Dict[str, Any] = {
        "api_version": THREADS_API_VERSION,
        "status": "refreshed",
        "token_type": resp.get("token_type", "bearer"),
        "expires_in_seconds": expires_in,
        "expires_in_days": round(expires_in / 86400.0, 2) if expires_in > 0 else 0.0,
        "expires_at_utc": expires_at,
        "env_updated": False,
    }

    if write_env:
        target = env_target or (Path.home() / ".config" / "lumino-seoul" / ".env")
        written = write_env_key_safely(target, "THREADS_ACCESS_TOKEN", new_token)
        summary["env_updated"] = True
        summary["env_path"] = str(written)
        summary["env_mode"] = oct(stat.S_IMODE(written.stat().st_mode))

    return summary


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Lumino Seoul official Meta Threads API (v1.0) auto-publisher."
    )
    mode = parser.add_mutually_exclusive_group(required=False)
    mode.add_argument("--dry-run", action="store_true", help="Validate post & print exact API plan without sending.")
    mode.add_argument("--next", action="store_true", help="Publish the next unpublished post in content/threads_queue.json.")
    mode.add_argument("--check-token", action="store_true", help="Verify THREADS_ACCESS_TOKEN and THREADS_USER_ID.")
    mode.add_argument(
        "--refresh-token",
        action="store_true",
        help="Refresh long-lived THREADS_ACCESS_TOKEN (optionally persist via --write-env).",
    )
    mode.add_argument("--list", action="store_true", help="List queued Threads posts and their publish status.")

    parser.add_argument("--post-id", default=None, help="Target a specific post ID (works with --dry-run, --next, or standalone).")
    parser.add_argument("--check-remote", action="store_true", help="During --dry-run, HTTP HEAD/GET public asset URLs.")
    parser.add_argument(
        "--write-env",
        action="store_true",
        help="With --refresh-token, update THREADS_ACCESS_TOKEN in the active .env safely (mode 0600).",
    )
    parser.add_argument("--queue", type=Path, default=DEFAULT_QUEUE_PATH)
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG_PATH)
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional explicit .env path. When omitted, checks repo .env, ~/.config/lumino-seoul/.env, then ~/orca/projects/lumino-seoul/.env.",
    )
    args = parser.parse_args(argv)
    if not any((args.dry_run, args.next, args.check_token, args.refresh_token, args.list, args.post_id)):
        parser.error("one of --dry-run, --next, --post-id, --check-token, --refresh-token, or --list is required")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    resolved_env = resolve_dotenv_path(args.env_file)
    load_dotenv_file(args.env_file)

    if args.check_token:
        token = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()
        threads_user_id = os.environ.get("THREADS_USER_ID", "").strip() or None
        if not token:
            print("ERROR: THREADS_ACCESS_TOKEN is not set in environment or .env.", file=sys.stderr)
            return 1
        report = check_token(threads_user_id, token)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    if args.refresh_token:
        token = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()
        if not token:
            print("ERROR: THREADS_ACCESS_TOKEN is not set in environment or .env.", file=sys.stderr)
            return 1
        env_target = args.env_file or resolved_env or (Path.home() / ".config" / "lumino-seoul" / ".env")
        report = refresh_token(token, write_env=args.write_env, env_target=env_target)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    queue = load_queue(args.queue)
    pub_log = load_published_log(args.log)
    published_ids = get_published_ids(pub_log)

    if args.list:
        for idx, post in enumerate(queue, 1):
            status = "PUBLISHED" if post.get("id") in published_ids else "PENDING"
            ptype = str(post.get("type", "")).upper()
            text_len = len(str(post.get("text", post.get("caption", ""))).strip())
            print(
                f"{idx:2d}. [{status:9s}] {str(post.get('id')):32s} "
                f"({ptype:8s} {text_len:3d}/{MAX_TEXT_LENGTH}) — {post.get('title')}"
            )
        return 0

    post = select_next_post(queue, pub_log, post_id=args.post_id)
    if post is None:
        print("All posts in Threads queue have already been published.")
        return 0

    media_type, text, assets = validate_post(post, check_remote=args.check_remote)
    threads_user_id = os.environ.get("THREADS_USER_ID", "").strip()

    if args.dry_run:
        display_user_id = threads_user_id or "<THREADS_USER_ID>"
        plan = build_publish_plan(post, threads_user_id=display_user_id)
        output = {
            "mode": "dry-run",
            "post_id": post["id"],
            "title": post.get("title"),
            "type": media_type,
            "text_length": len(text),
            "max_text_length": MAX_TEXT_LENGTH,
            "validated_assets": assets,
            "threads_api_calls": plan,
        }
        print(json.dumps(output, indent=2, ensure_ascii=False))
        return 0

    # Live publish (--next or --post-id)
    if post["id"] in published_ids:
        print(
            f"Post '{post['id']}' is already recorded in {args.log}; skipping duplicate publish.",
            file=sys.stderr,
        )
        return 1

    token = os.environ.get("THREADS_ACCESS_TOKEN", "").strip()
    if not threads_user_id or not token:
        print(
            "ERROR: Both THREADS_USER_ID and THREADS_ACCESS_TOKEN must be set in environment or .env to publish live.",
            file=sys.stderr,
        )
        return 1

    creation_id, threads_media_id = publish_post_live(
        post,
        threads_user_id=threads_user_id,
        access_token=token,
    )
    record = {
        "id": post["id"],
        "title": post.get("title", ""),
        "type": media_type,
        "creation_id": creation_id,
        "threads_media_id": threads_media_id,
        "published_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    pub_log["published"].append(record)
    save_published_log(pub_log, args.log)
    print(json.dumps({"status": "published", **record}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
