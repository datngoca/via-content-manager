"""Comprehensive integration & unit tests for ViaOps Manager."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.services.product_preview import extract_product_image_from_html, is_safe_public_url
from app.utils import (
    extract_tiktok_video_id,
    local_dt_to_utc_iso,
    parse_bulk_contents_tsv,
    parse_bulk_pages_text,
    parse_product_items,
    split_product_links,
    utc_iso_to_local_display,
)


@pytest.fixture()
def client(tmp_path: Path):
    settings = Settings(
        app_name="ViaOps Test",
        database_path=tmp_path / "test.db",
        migrations_dir=Path(__file__).resolve().parent.parent / "migrations",
        admin_username="admin",
        admin_password="secret-password",
        secret_key="test-secret-key-for-signing",
        n8n_api_key="test-n8n-api-key",
        session_max_age=3600,
        cookie_secure=False,
        timezone_offset_hours=7,
        host="127.0.0.1",
        port=8000,
    )
    app = create_app(settings=settings)
    with TestClient(app) as tc:
        yield tc


def _login(client: TestClient):
    res = client.post(
        "/login",
        data={"username": "admin", "password": "secret-password", "next_url": "/"},
        follow_redirects=False,
    )
    assert res.status_code == 303
    assert "viaops_session" in res.cookies


def test_utils_helpers():
    assert (
        extract_tiktok_video_id("https://www.tiktok.com/@catlover/video/7412345678901234567?is_from_webapp=1")
        == "7412345678901234567"
    )
    assert extract_tiktok_video_id("https://vt.tiktok.com/ZS2abcXYZ/") == "ZS2abcXYZ"
    assert split_product_links(" Link 1: https://a.co | Link 2: https://b.co | ") == [
        "Link 1: https://a.co",
        "Link 2: https://b.co",
    ]
    parsed = parse_bulk_pages_text("Page Name\tPage ID\nCozy Home\t10001\nPet World\t10002\n")
    assert parsed == [("Cozy Home", "10001"), ("Pet World", "10002")]

    prods = parse_product_items(
        "Here's the Clear Zippered Chenille Letter Travel Makeup Pouch Bag you asked for! ✨👇: https://geni.us/k0UE25M"
    )
    assert len(prods) == 1
    assert prods[0]["label"] == "Clear Zippered Chenille Letter Travel Makeup Pouch Bag"
    assert prods[0]["url"] == "https://geni.us/k0UE25M"

    assert local_dt_to_utc_iso("2026-12-14T15:00", tz_offset_hours=7) == "2026-12-14T08:00:00Z"
    assert utc_iso_to_local_display("2026-12-14T08:00:00Z", tz_offset_hours=7) == "14/12/2026 15:00"

    assert extract_product_image_from_html('<meta property="og:image" content="https://cdn.example.com/a.jpg">') == "https://cdn.example.com/a.jpg"
    assert extract_product_image_from_html('data-old-hires="https://m.media-amazon.com/images/I/61abc._AC_SL1500_.jpg"') == "https://m.media-amazon.com/images/I/61abc._AC_SL1500_.jpg"
    assert is_safe_public_url("http://127.0.0.1:8000/secret") is False
    assert is_safe_public_url("http://localhost/test") is False
    assert is_safe_public_url("http://192.168.1.1/admin") is False


def test_health_and_auth_guards(client: TestClient):
    assert client.get("/health").json() == {"status": "ok"}

    # Unauthenticated web UI redirects to /login
    res = client.get("/", follow_redirects=False)
    assert res.status_code == 303
    assert "/login" in res.headers["location"]

    # Unauthenticated n8n API returns 401
    res_api = client.get("/api/n8n/pages")
    assert res_api.status_code == 401

    # Wrong password returns 401
    bad_login = client.post("/login", data={"username": "admin", "password": "wrong"})
    assert bad_login.status_code == 401

    # Valid login allows dashboard access
    _login(client)
    dash = client.get("/")
    assert dash.status_code == 200
    assert "Tổng quan vận hành" in dash.text


def test_end_to_end_via_group_page_content_and_n8n_api(client: TestClient):
    _login(client)
    headers = {"X-API-Key": "test-n8n-api-key"}

    # 1. Create two Vias
    r = client.post(
        "/vias/create",
        data={
            "name": "FB_US_01",
            "uid": "1000888999",
            "n8n_credential_id": "cred_01",
            "proxy": "1.2.3.4:8000:u:p",
            "status": "active",
            "notes": "Main US via",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303

    r2 = client.post(
        "/vias/create",
        data={"name": "FB_US_02", "status": "active"},
        follow_redirects=False,
    )
    assert r2.status_code == 303

    # 2. Create Group
    rg = client.post(
        "/groups/create",
        data={"name": "Home Decor", "slug": "", "description": "Decor Reels"},
        follow_redirects=False,
    )
    assert rg.status_code == 303

    # 3. Bulk Import Pages from Excel/Sheet format
    rb = client.post(
        "/pages/bulk-import",
        data={
            "raw_lines": "Cozy Room\t104800001\nMinimal Living\t104800002\nPaused Page\t104800003",
            "via_id": "1",
            "group_id": "1",
            "status": "active",
        },
        follow_redirects=False,
    )
    assert rb.status_code == 303

    # Toggle 3rd page to paused via HTMX
    rt = client.post("/pages/3/toggle", headers={"HX-Request": "true"})
    assert rt.status_code == 200
    assert "Paused" in rt.text

    # Transfer 2nd page to Via #2 via 1-click HTMX
    rtr = client.post("/pages/2/transfer-via", data={"via_id": "2"}, headers={"HX-Request": "true"})
    assert rtr.status_code == 200

    # 4. Import Content Plan CSV
    csv_data = (
        "Content,URL,Link sp,Trạng thái\n"
        "Bedroom lighting idea,https://www.tiktok.com/@a/video/7410000000000000001,Link 1: https://geni.us/1 | Link 2: https://geni.us/2,scheduled\n"
        "Kitchen hack,https://www.tiktok.com/@a/video/7410000000000000002,Link: https://geni.us/3,scheduled\n"
    ).encode("utf-8")
    rc = client.post(
        "/contents/import-csv",
        data={"group_id": "1"},
        files={"csv_file": ("plan.csv", csv_data, "text/csv")},
        follow_redirects=False,
    )
    assert rc.status_code == 303

    # 5. n8n GET /api/n8n/next-content (locks item #1 to processing)
    n1 = client.get("/api/n8n/next-content?group=home-decor&limit=1&lock=true", headers=headers)
    assert n1.status_code == 200
    body = n1.json()
    assert body["count"] == 1
    assert body["item"]["id"] == 1
    assert body["item"]["video_id"] == "7410000000000000001"
    assert body["item"]["status"] == "processing"
    assert body["item"]["product_links"] == ["Link 1: https://geni.us/1", "Link 2: https://geni.us/2"]
    # Only 2 active pages (page 3 is paused)
    assert len(body["pages"]) == 2
    assert {p["page_id"] for p in body["pages"]} == {"104800001", "104800002"}

    # Second call should fetch item #2 because item #1 is locked
    n2 = client.get("/api/n8n/next-content?group=home-decor&limit=1&lock=true", headers=headers)
    assert n2.status_code == 200
    assert n2.json()["item"]["id"] == 2

    # 6. n8n POST /api/n8n/publish-result
    pub = client.post(
        "/api/n8n/publish-result",
        headers=headers,
        json={
            "content_id": 1,
            "results": [
                {
                    "page_id": "104800001",
                    "status": "success",
                    "post_url": "https://facebook.com/104800001_555",
                    "error_message": "",
                },
                {
                    "page_id": "104800002",
                    "status": "failed",
                    "post_url": "",
                    "error_message": "Token expired",
                },
            ],
        },
    )
    assert pub.status_code == 200
    pub_json = pub.json()
    assert pub_json["ok"] is True
    assert pub_json["success_count"] == 1
    assert pub_json["failed_count"] == 1
    assert pub_json["content"]["status"] == "posted"
    assert pub_json["content"]["status_detail"] == "Thành công 1/2 Page"

    # Logs partial renders both results
    logs_html = client.get("/contents/1/logs")
    assert logs_html.status_code == 200
    assert "https://facebook.com/104800001_555" in logs_html.text
    assert "Token expired" in logs_html.text

    # Reset content #1 back to scheduled
    reset_res = client.post("/contents/1/reset", headers={"HX-Request": "true"})
    assert reset_res.status_code == 200
    assert "Scheduled" in reset_res.text

    # 7. n8n GET /api/n8n/pages?via=FB_US_01&group=home-decor&status=active
    pages_api = client.get("/api/n8n/pages?via=FB_US_01&group=home-decor&status=active", headers=headers)
    assert pages_api.status_code == 200
    assert pages_api.json()["count"] == 1
    assert pages_api.json()["pages"][0]["page_id"] == "104800001"

    # 8. n8n PATCH /api/n8n/vias/FB_US_01/status -> checkpoint
    patch_via = client.patch(
        "/api/n8n/vias/FB_US_01/status",
        headers=headers,
        json={"status": "checkpoint", "notes": "Token fetch failed"},
    )
    assert patch_via.status_code == 200
    assert patch_via.json()["via"]["status"] == "checkpoint"

    # After FB_US_01 is checkpoint, next-content should exclude its page (104800001)
    n3 = client.get("/api/n8n/next-content?group=home-decor&limit=1&lock=false", headers=headers)
    assert n3.status_code == 200
    assert [p["page_id"] for p in n3.json()["pages"]] == ["104800002"]

    # 9. Backup SQLite & Export CSV
    bak = client.get("/backups/sqlite")
    assert bak.status_code == 200
    assert bak.content.startswith(b"SQLite format 3\x00")

    csv_exp = client.get("/backups/export-csv?group_id=1")
    assert csv_exp.status_code == 200
    assert "Bedroom lighting idea" in csv_exp.content.decode("utf-8-sig")

    # 10. Bulk Paste TSV (Excel/Google Sheets 3-column copy-paste)
    tsv_sample = (
        "The perfect Christmas gift idea #amazonfind\thttps://www.tiktok.com/@inspiredshoppers/video/7706724769898499341\tHere's the Pouch Bag: https://geni.us/k0UE25M\n"
        "Mini burr basket gift idea #burrbaskets\thttps://www.tiktok.com/@inspiredshoppers/video/7704879439083064590\tHere's the Buckets Set: https://geni.us/3vRKb\n"
    )
    parsed_tsv = parse_bulk_contents_tsv(tsv_sample)
    assert len(parsed_tsv) == 2
    assert parsed_tsv[0]["video_id"] == "7706724769898499341"
    assert parsed_tsv[0]["product_links"] == "Here's the Pouch Bag: https://geni.us/k0UE25M"

    # Create a second group to verify multi-group bulk paste
    rg2 = client.post(
        "/groups/create",
        data={"name": "Home Decor 2", "slug": "home-decor-2", "description": "Decor 2"},
        follow_redirects=False,
    )
    assert rg2.status_code == 303

    bp = client.post(
        "/contents/bulk-paste",
        data={
            "group_ids": ["1", "2"],
            "raw_text": tsv_sample,
            "default_status": "scheduled",
        },
        follow_redirects=False,
    )
    assert bp.status_code == 303
    contents_html = client.get("/contents?group_id=1&tab=pending&sort=queue")
    assert "7706724769898499341" in contents_html.text
    assert "7704879439083064590" in contents_html.text
    assert "1/2" in contents_html.text
    assert "Trang 1 / 1" in contents_html.text

    # Posted tab excludes scheduled posts
    posted_html = client.get("/contents?group_id=1&tab=posted")
    assert "7704879439083064590" not in posted_html.text

    # Error tab surfaces posts with failed publish_logs (e.g. content #1 had 1 failed page)
    error_html = client.get("/contents?group_id=1&tab=error")
    assert error_html.status_code == 200
    assert "Token expired" in error_html.text

    contents_g2 = client.get("/contents?group_id=2&sort=queue")
    assert "7706724769898499341" in contents_g2.text
    assert "7704879439083064590" in contents_g2.text

    # Inline schedule update endpoint still works for backend compatibility
    sched_res = client.post(
        "/contents/3/schedule",
        data={"scheduled_at": "2026-12-15T20:30"},
        headers={"HX-Request": "true"},
    )
    assert sched_res.status_code == 200

    # 11. Prioritize content #4 ("Chạy trước") -> n8n must pick #4 before #1 or #3
    prio = client.post(
        "/contents/4/prioritize",
        data={"group_id": "1", "sort": "queue"},
        follow_redirects=False,
    )
    assert prio.status_code == 303
    n_prio = client.get("/api/n8n/next-content?group=home-decor&limit=1&lock=false", headers=headers)
    assert n_prio.status_code == 200
    assert n_prio.json()["item"]["id"] == 4
    assert n_prio.json()["item"]["priority"] >= 1

    # 12. Zero-reload HTMX single delete & Bulk delete
    del_single = client.post("/contents/3/delete", headers={"HX-Request": "true"})
    assert del_single.status_code == 200
    assert del_single.text == ""

    del_bulk = client.post("/contents/bulk-delete", json={"ids": [4, 5]})
    assert del_bulk.status_code == 200
    assert del_bulk.json()["ok"] is True
    assert del_bulk.json()["deleted"] == 2

    # 13. n8n Post Metrics & Trending Analytics (/analytics)
    pfm = client.get("/api/n8n/posts-for-metrics?days=30", headers=headers)
    assert pfm.status_code == 200
    assert pfm.json()["count"] >= 1
    first_post = pfm.json()["posts"][0]
    assert first_post["fb_post_id"] == "104800001_555"

    # First metrics sync: 10,000 views
    pm1 = client.post(
        "/api/n8n/post-metrics",
        headers=headers,
        json={
            "items": [
                {
                    "fb_post_id": "104800001_555",
                    "views": 10000,
                    "likes": 450,
                    "comments": 32,
                    "shares": 120,
                }
            ]
        },
    )
    assert pm1.status_code == 200
    assert pm1.json()["updated"] == 1

    # Second metrics sync: 25,000 views -> delta = +15,000
    pm2 = client.post(
        "/api/n8n/post-metrics",
        headers=headers,
        json={
            "items": [
                {
                    "fb_post_id": "104800001_555",
                    "views": 25000,
                    "likes": 900,
                    "comments": 60,
                    "shares": 250,
                }
            ]
        },
    )
    assert pm2.status_code == 200
    assert pm2.json()["updated"] == 1

    analytics_html = client.get("/analytics?trend_min=5000")
    assert analytics_html.status_code == 200
    assert "25,000" in analytics_html.text
    assert "+15,000" in analytics_html.text
    assert "TREND" in analytics_html.text


def test_video_thumbnail_api_and_media_route(client: TestClient, monkeypatch):
    from app.services import product_preview

    assert product_preview.is_tiktok_url("https://www.tiktok.com/@a/video/7410000000000000001") is True
    assert product_preview.is_tiktok_url("https://vt.tiktok.com/ZS2abcXYZ/") is True
    assert product_preview.is_tiktok_url("https://amazon.com/dp/B001") is False

    _login(client)

    calls = {"fetch": 0, "download": 0}

    def fake_fetch_tiktok(url: str):
        calls["fetch"] += 1
        return "https://p16.tiktokcdn-us.com/cover.jpg", url

    def fake_download(image_url: str, thumbs_dir: Path, cache_key: str):
        calls["download"] += 1
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        fname = "a" * 24 + ".jpg"
        (thumbs_dir / fname).write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 300)
        return f"/media/thumbs/{fname}"

    monkeypatch.setattr(product_preview, "_fetch_tiktok_thumbnail_url", fake_fetch_tiktok)
    monkeypatch.setattr(product_preview, "_download_thumb_to_disk", fake_download)

    video_url = "https://www.tiktok.com/@a/video/7410000000000000009"
    r1 = client.get("/api/video-thumb", params={"url": video_url})
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["status"] == "ok"
    assert body1["image_url"] == f"/media/thumbs/{'a' * 24}.jpg"
    assert calls == {"fetch": 1, "download": 1}

    # Second call should serve from SQLite + disk cache without re-fetching
    r2 = client.get("/api/video-thumb", params={"url": video_url})
    assert r2.status_code == 200
    assert r2.json()["image_url"] == body1["image_url"]
    assert calls == {"fetch": 1, "download": 1}

    # Media endpoint serves cached JPEG with immutable cache headers
    img_res = client.get(body1["image_url"])
    assert img_res.status_code == 200
    assert img_res.content.startswith(b"\xff\xd8\xff\xe0")
    assert "immutable" in img_res.headers.get("cache-control", "")

    # Path traversal / invalid filenames are blocked
    bad_res = client.get("/media/thumbs/../../app.db")
    assert bad_res.status_code == 404
    bad_res2 = client.get("/media/thumbs/invalid_name.jpg")
    assert bad_res2.status_code == 404
