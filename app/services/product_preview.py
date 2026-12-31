"""Lightweight product & video thumbnail extractor with SQLite + local disk caching."""

from __future__ import annotations

import hashlib
import html as html_lib
import ipaddress
import re
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import httpx

from app.database import Database
from app.utils import utc_now_iso

IMAGE_PATTERNS = [
    # Standard OpenGraph & Twitter Card tags
    re.compile(r'<meta[^>]+(?:property|name)=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']og:image["\']', re.I),
    re.compile(r'<meta[^>]+(?:property|name)=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']twitter:image["\']', re.I),
    # Amazon product main image attributes
    re.compile(r'data-old-hires="(https://m\.media-amazon\.com/images/I/[^"]+)"', re.I),
    re.compile(r'"hiRes"\s*:\s*"(https://m\.media-amazon\.com/images/I/[^"]+)"'),
    re.compile(r'"large"\s*:\s*"(https://m\.media-amazon\.com/images/I/[^"]+)"'),
]

REQUEST_HEADERS = {
    "User-Agent": "ViaOpsManager/1.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

MAX_HTML_BYTES = 2 * 1024 * 1024  # 2MB cap for low-RAM VPS safety
MAX_THUMB_BYTES = 1536 * 1024  # 1.5MB cap for downloaded thumbnail images
RETRY_NOT_FOUND_HOURS = 24
TIKWM_MIN_INTERVAL_SEC = 1.15
SAFE_THUMB_FILENAME_RE = re.compile(r"^[a-f0-9]{24}\.(jpg|jpeg|png|webp)$")

_TIKWM_LOCK = threading.Lock()
_TIKWM_LAST_CALL = 0.0


def is_safe_public_url(url: str) -> bool:
    """Block non-HTTP(S) schemes and private/loopback/link-local hosts (SSRF guard)."""
    try:
        parsed = urlparse(url.strip())
        if parsed.scheme not in ("http", "https"):
            return False
        host = parsed.hostname
        if not host or host in ("localhost", "127.0.0.1", "::1"):
            return False
        try:
            ip = ipaddress.ip_address(host)
            return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast)
        except ValueError:
            pass
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except Exception:
        return False


def extract_product_image_from_html(html_text: str) -> str:
    """Extract product preview image URL from HTML (OpenGraph / Twitter / Amazon)."""
    for pattern in IMAGE_PATTERNS:
        m = pattern.search(html_text)
        if m:
            candidate = html_lib.unescape(m.group(1).strip())
            if candidate.startswith(("http://", "https://")):
                return candidate
    return ""


def _fetch_product_image(url: str) -> tuple[str, str]:
    """Fetch URL with bounded size and extract its product image. Returns (image_url, final_url)."""
    if not is_safe_public_url(url):
        return "", ""
    try:
        with httpx.Client(
            headers=REQUEST_HEADERS,
            follow_redirects=True,
            timeout=10.0,
        ) as client:
            with client.stream("GET", url) as resp:
                final_url = str(resp.url)
                if resp.status_code >= 400:
                    return "", final_url
                content_type = resp.headers.get("content-type", "").lower()
                if content_type.startswith("image/"):
                    return final_url, final_url
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    chunks.append(chunk)
                    total += len(chunk)
                    if total >= MAX_HTML_BYTES:
                        break
                html_text = b"".join(chunks).decode("utf-8", errors="ignore")
                img = extract_product_image_from_html(html_text)
                return img, final_url
    except Exception:
        return "", ""


def get_cached_images_map(db: Database, urls: list[str]) -> dict[str, dict[str, str]]:
    """Batch-load cached product images from SQLite for a list of URLs."""
    unique_urls = list({u.strip() for u in urls if u and u.strip()})
    if not unique_urls:
        return {}
    placeholders = ",".join("?" for _ in unique_urls)
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT url, image_url, status FROM product_images WHERE url IN ({placeholders})",
            unique_urls,
        ).fetchall()
        return {r["url"]: {"image_url": r["image_url"], "status": r["status"]} for r in rows}


def get_or_fetch_product_image(
    db: Database,
    url: str,
    fallback_video_url: str = "",
) -> dict[str, str]:
    """Return cached product image or fetch once and cache in SQLite."""
    clean_url = (url or "").strip()
    if not clean_url:
        return {"url": "", "image_url": "", "status": "not_found"}

    with db.connect() as conn:
        row = conn.execute(
            "SELECT url, image_url, status, fetched_at FROM product_images WHERE url = ?",
            (clean_url,),
        ).fetchone()

    if row:
        if row["status"] == "ok" and row["image_url"]:
            return {"url": clean_url, "image_url": row["image_url"], "status": "ok"}
        try:
            fetched_dt = datetime.strptime(row["fetched_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - fetched_dt < timedelta(hours=RETRY_NOT_FOUND_HOURS):
                return {"url": clean_url, "image_url": "", "status": "not_found"}
        except ValueError:
            pass

    image_url, final_url = _fetch_product_image(clean_url)
    if not image_url and fallback_video_url:
        image_url, _ = _fetch_product_image(fallback_video_url.strip())

    status = "ok" if image_url else "not_found"
    now = utc_now_iso()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO product_images (url, image_url, final_url, status, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                image_url = excluded.image_url,
                final_url = excluded.final_url,
                status = excluded.status,
                fetched_at = excluded.fetched_at
            """,
            (clean_url, image_url, final_url, status, now),
        )
    return {"url": clean_url, "image_url": image_url, "status": status}


def is_tiktok_url(url: str) -> bool:
    """Return True if the URL points to TikTok."""
    try:
        host = (urlparse(url.strip()).hostname or "").lower()
        return host == "tiktok.com" or host.endswith(".tiktok.com")
    except Exception:
        return False


def _fetch_tiktok_thumbnail_url(url: str) -> tuple[str, str]:
    """Fetch a TikTok video cover URL via TikWM API (rate-limited) with oEmbed/HTML fallback."""
    global _TIKWM_LAST_CALL
    if not is_safe_public_url(url):
        return "", ""

    # 1. TikWM public API (returns fresh TikTok CDN cover URL)
    try:
        with _TIKWM_LOCK:
            wait = TIKWM_MIN_INTERVAL_SEC - (time.monotonic() - _TIKWM_LAST_CALL)
            if wait > 0:
                time.sleep(wait)
            _TIKWM_LAST_CALL = time.monotonic()

        with httpx.Client(
            headers={"User-Agent": "ViaOpsManager/1.0", "Accept": "application/json"},
            follow_redirects=True,
            timeout=10.0,
        ) as client:
            resp = client.get("https://www.tikwm.com/api/", params={"url": url})
            if resp.status_code == 200:
                payload = resp.json()
                data = payload.get("data") if isinstance(payload, dict) else None
                if isinstance(data, dict):
                    for key in ("cover", "origin_cover", "ai_dynamic_cover"):
                        val = (data.get(key) or "").strip()
                        if val.startswith(("http://", "https://")):
                            return val, url
    except Exception:
        pass

    # 2. TikTok official oEmbed fallback (in case thumbnail_url is present)
    try:
        with httpx.Client(
            headers={"User-Agent": "ViaOpsManager/1.0", "Accept": "application/json"},
            follow_redirects=True,
            timeout=8.0,
        ) as client:
            resp = client.get("https://www.tiktok.com/oembed", params={"url": url})
            if resp.status_code == 200:
                payload = resp.json()
                thumb = (payload.get("thumbnail_url") or "").strip() if isinstance(payload, dict) else ""
                if thumb.startswith(("http://", "https://")):
                    return thumb, url
    except Exception:
        pass

    # 3. Direct HTML OpenGraph fallback
    return _fetch_product_image(url)


def _download_thumb_to_disk(image_url: str, thumbs_dir: Path, cache_key: str) -> str:
    """Download a remote thumbnail to local disk so signed CDN links never expire.

    Returns local web path '/media/thumbs/<filename>' or '' on failure.
    """
    if not image_url or not is_safe_public_url(image_url):
        return ""
    try:
        with httpx.Client(
            headers={"User-Agent": "ViaOpsManager/1.0", "Accept": "image/*,*/*;q=0.8"},
            follow_redirects=True,
            timeout=12.0,
        ) as client:
            with client.stream("GET", image_url) as resp:
                if resp.status_code >= 400:
                    return ""
                ct = resp.headers.get("content-type", "").lower().split(";")[0].strip()
                if not ct.startswith("image/"):
                    return ""
                ext_map = {
                    "image/jpeg": "jpg",
                    "image/jpg": "jpg",
                    "image/png": "png",
                    "image/webp": "webp",
                }
                ext = ext_map.get(ct, "jpg")
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > MAX_THUMB_BYTES:
                        return ""
                if total < 200:
                    return ""

        thumbs_dir.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:24]
        filename = f"{digest}.{ext}"
        dest = thumbs_dir / filename
        tmp_dest = thumbs_dir / f"{filename}.tmp"
        tmp_dest.write_bytes(b"".join(chunks))
        tmp_dest.replace(dest)
        return f"/media/thumbs/{filename}"
    except Exception:
        return ""


def get_or_fetch_video_thumbnail(
    db: Database,
    url: str,
    thumbs_dir: Optional[Path] = None,
    force_refresh: bool = False,
) -> dict[str, str]:
    """Return cached video thumbnail (locally persisted) or fetch once and cache."""
    clean_url = (url or "").strip()
    if not clean_url:
        return {"url": "", "image_url": "", "status": "not_found"}

    if not force_refresh:
        with db.connect() as conn:
            row = conn.execute(
                "SELECT url, image_url, status, fetched_at FROM product_images WHERE url = ?",
                (clean_url,),
            ).fetchone()

        if row:
            cached_img = row["image_url"] or ""
            if row["status"] == "ok" and cached_img:
                if cached_img.startswith("/media/thumbs/") and thumbs_dir is not None:
                    fname = cached_img.rsplit("/", 1)[-1]
                    if SAFE_THUMB_FILENAME_RE.match(fname) and (thumbs_dir / fname).is_file():
                        return {"url": clean_url, "image_url": cached_img, "status": "ok"}
                elif cached_img.startswith(("http://", "https://")):
                    return {"url": clean_url, "image_url": cached_img, "status": "ok"}
            elif row["status"] == "not_found":
                try:
                    fetched_dt = datetime.strptime(row["fetched_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                    if datetime.now(timezone.utc) - fetched_dt < timedelta(hours=RETRY_NOT_FOUND_HOURS):
                        return {"url": clean_url, "image_url": "", "status": "not_found"}
                except ValueError:
                    pass

    if is_tiktok_url(clean_url):
        remote_img, final_url = _fetch_tiktok_thumbnail_url(clean_url)
    else:
        remote_img, final_url = _fetch_product_image(clean_url)

    saved_img = ""
    if remote_img:
        if thumbs_dir is not None:
            saved_img = _download_thumb_to_disk(remote_img, thumbs_dir, clean_url)
        if not saved_img:
            saved_img = remote_img

    status = "ok" if saved_img else "not_found"
    now = utc_now_iso()
    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO product_images (url, image_url, final_url, status, fetched_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(url) DO UPDATE SET
                image_url = excluded.image_url,
                final_url = excluded.final_url,
                status = excluded.status,
                fetched_at = excluded.fetched_at
            """,
            (clean_url, saved_img, final_url or clean_url, status, now),
        )
    return {"url": clean_url, "image_url": saved_img, "status": status}
