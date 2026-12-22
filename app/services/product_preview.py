"""Lightweight product image extractor (OpenGraph + e-commerce landing image) with SQLite caching."""

from __future__ import annotations

import html as html_lib
import ipaddress
import re
import socket
from datetime import datetime, timedelta, timezone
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
RETRY_NOT_FOUND_HOURS = 24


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
