# Tài liệu cấu hình HTTP Request Node cho n8n

Tất cả các API dưới `/api/n8n/*` yêu cầu Header:

```text
X-API-Key: <N8N_API_KEY trong file .env>
Content-Type: application/json
```

> Khuyến nghị trong n8n: Tạo 1 Credential dạng **Header Auth** (`Name: X-API-Key`, `Value: <N8N_API_KEY>`) để tái sử dụng cho mọi HTTP Request node.

---

## 1. Lấy bài viết tiếp theo + Danh sách Fanpage đang Active

Thay thế cho node **Google Sheets -> Get Rows** và **Hardcode Page ID**.

- **Method:** `GET`
- **URL:** `https://ops.yourdomain.com/api/n8n/next-content?group=home-decor&limit=1&lock=true`
- **Headers:** `X-API-Key: <YOUR_N8N_API_KEY>`
- **Query Params:**
  - `group` *(bắt buộc)*: `slug` của nhóm nội dung (vd: `pet`, `home-decor`, `home-decor-2`).
  - `limit` *(mặc định `1`)*: Số bài lấy mỗi lần (1–20).
  - `lock` *(mặc định `true`)*: Tự động chuyển trạng thái bài sang `processing` trong transaction `BEGIN IMMEDIATE` để tránh 2 workflow chạy trùng bài.
  - `ignore_schedule` *(mặc định `false`)*: Đặt `true` nếu muốn bỏ qua cột `scheduled_at`.

### Response mẫu (`200 OK`)

```json
{
  "group": {
    "id": 2,
    "name": "Home Decor",
    "slug": "home-decor"
  },
  "locked": true,
  "count": 1,
  "item": {
    "id": 15,
    "group_id": 2,
    "caption": "Góc decor phòng ngủ cực chill #homedecor",
    "video_url": "https://www.tiktok.com/@decorhome/video/7412345678901234567",
    "video_id": "7412345678901234567",
    "product_links_raw": "Đèn ngủ: https://geni.us/abc | Kệ gỗ: https://geni.us/xyz",
    "product_links": [
      "Đèn ngủ: https://geni.us/abc",
      "Kệ gỗ: https://geni.us/xyz"
    ],
    "status": "processing",
    "scheduled_at": null
  },
  "items": [ ... ],
  "pages": [
    {
      "id": 1,
      "page_id": "104829103847123",
      "page_name": "Cozy Home US",
      "status": "active",
      "via_id": 1,
      "via_name": "FB_US_01",
      "via_uid": "100089123456789",
      "n8n_credential_id": "cred_fb_us_01",
      "proxy": "192.168.1.10:8080:user:pass"
    }
  ]
}
```

> Lưu ý: Chỉ các Page có `status = 'active'` **và** Via quản lý đang `active` (hoặc chưa gán Via) mới được trả về.

---

## 2. Gửi kết quả đăng bài từng Page về hệ thống

Thay thế cho node **Google Sheets -> Update Row**.

- **Method:** `POST`
- **URL:** `https://ops.yourdomain.com/api/n8n/publish-result`
- **Headers:**
  - `X-API-Key: <YOUR_N8N_API_KEY>`
  - `Content-Type: application/json`

### Body JSON mẫu

```json
{
  "content_id": 15,
  "status": "posted",
  "status_detail": "Thành công 9/10 Page",
  "results": [
    {
      "page_id": "104829103847123",
      "status": "success",
      "post_url": "https://facebook.com/104829103847123_999888777",
      "error_message": ""
    },
    {
      "page_id": "104829103847999",
      "status": "failed",
      "post_url": "",
      "error_message": "OAuthException: Error validating access token"
    }
  ]
}
```

> Mẹo: Nếu bạn bỏ trống `status` và `status_detail`, backend tự động tính toán (vd: `Thành công 9/10 Page` và đặt `posted` nếu có ít nhất 1 page thành công, ngược lại `error`).

---

## 3. Lấy danh sách Page động (Báo cáo View Reels / Cập nhật Comment)

- **Method:** `GET`
- **URL:** `https://ops.yourdomain.com/api/n8n/pages?via=FB_US_01&group=home-decor&status=active`
- **Headers:** `X-API-Key: <YOUR_N8N_API_KEY>`
- **Query Params (tất cả đều tùy chọn):**
  - `via`: Tên Via (vd: `FB_US_01`) hoặc ID số của Via.
  - `group`: Slug nhóm (vd: `home-decor`) hoặc ID số của nhóm.
  - `status`: `active` (mặc định), `paused`, `die`, hoặc `all`.

---

## 4. Đánh dấu Via bị Checkpoint tự động

Dùng trong nhánh Error / Catch của workflow Báo cáo hoặc Đăng bài khi phát hiện không lấy được token.

- **Method:** `PATCH`
- **URL:** `https://ops.yourdomain.com/api/n8n/vias/FB_US_01/status` *(hỗ trợ cả ID số như `/api/n8n/vias/1/status`)*
- **Headers:**
  - `X-API-Key: <YOUR_N8N_API_KEY>`
  - `Content-Type: application/json`

### Body JSON mẫu

```json
{
  "status": "checkpoint",
  "notes": "Auto-marked by n8n: Failed to refresh Page Access Token",
  "append_note": true
}
```
