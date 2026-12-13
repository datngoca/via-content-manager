# ViaOps Manager — Quản lý Via, Fanpage & Content Plan (Siêu nhẹ cho VPS 1–2GB RAM)

Ứng dụng web quản trị gọn nhẹ thay thế hoàn toàn Google Sheets để quản lý **Via, Fanpage, Content Plan và Nhật ký đăng bài**, tích hợp trực tiếp với **n8n** qua REST API.

- **Backend:** FastAPI (Python 3.12) + `uvicorn` (~45MB RAM)
- **Database:** SQLite (WAL mode, Foreign Keys, Migrations rõ ràng, Online Backup 1-click)
- **Frontend:** Jinja2 + HTMX + Alpine.js + Tailwind CSS (không cần build Node/SSR)
- **Deploy:** Docker + Docker Compose + optional Caddy Reverse Proxy tự động HTTPS

---

## 1. Cấu trúc thư mục

```text
via-content-manager/
├── app/
│   ├── main.py                 # FastAPI app factory & startup migrations
│   ├── config.py               # Đọc cấu hình từ .env
│   ├── database.py             # SQLite WAL, migration runner, online backup
│   ├── auth.py                 # Admin session cookie & X-API-Key guard
│   ├── utils.py                # Tách video_id TikTok, slugify, CSV & bulk parser
│   ├── schemas.py              # Pydantic models cho n8n REST API
│   ├── repositories/           # Tầng truy vấn SQLite (vias, groups, pages, contents)
│   ├── routers/                # Web UI routes & /api/n8n/* routes
│   ├── templates/              # Giao diện Jinja2 + HTMX + Alpine.js
│   └── static/css/app.css      # Design tokens & custom styles
├── migrations/
│   └── 001_initial_schema.sql  # 5 bảng + indexes
├── docs/
│   └── N8N_API_EXAMPLES.md     # Mẫu cấu hình HTTP Request trong n8n
├── tests/
│   └── test_app.py             # Unit & Integration tests (pytest)
├── Dockerfile
├── docker-compose.yml
├── Caddyfile
├── .env.example
└── requirements.txt
```

---

## 2. Cài đặt & Chạy trên VPS Ubuntu (Docker + Caddy HTTPS)

### Bước 1: Cài Docker & Docker Compose trên Ubuntu

```bash
sudo apt update && sudo apt upgrade -y
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER
newgrp docker
docker --version
docker compose version
```

### Bước 2: Tải mã nguồn lên VPS & tạo file `.env`

```bash
mkdir -p ~/via-content-manager
cd ~/via-content-manager
# Copy/clone mã nguồn vào thư mục này, sau đó tạo file .env:
cp .env.example .env
```

Tạo khóa bảo mật ngẫu nhiên và cập nhật vào `.env`:

```bash
openssl rand -hex 32   # Dùng cho SECRET_KEY
openssl rand -hex 24   # Dùng cho N8N_API_KEY
nano .env
```

Cấu hình tối thiểu trong `.env`:

```env
ADMIN_USERNAME=admin
ADMIN_PASSWORD=MatKhauManhCuaBan_2026!
SECRET_KEY=<chuoi-64-ky-tu-ngau-nhien>
N8N_API_KEY=<chuoi-api-key-cho-n8n>
COOKIE_SECURE=true
DOMAIN=ops.yourdomain.com
APP_BIND_PORT=127.0.0.1:8000
```

> Lưu ý: Khi chạy sau Caddy HTTPS, đặt `APP_BIND_PORT=127.0.0.1:8000` để chỉ Caddy truy cập cổng 8000, không mở trực tiếp cổng 8000 ra internet. Nếu chưa dùng domain/HTTPS, giữ `COOKIE_SECURE=false` và `APP_BIND_PORT=8000`.

### Bước 3: Trỏ Domain & Mở tường lửa (UFW)

1. Tại nhà cung cấp DNS (Cloudflare / Namecheap / ...), tạo bản ghi **A Record**:
   - **Host:** `ops` (tạo thành `ops.yourdomain.com`)
   - **Value:** `<IP công khai của VPS>`
   - *(Nếu dùng Cloudflare, tắt Proxy / để DNS Only trong bước đầu để Caddy cấp chứng chỉ Let's Encrypt nhanh nhất, hoặc dùng Full Strict sau khi cấp xong).*
2. Mở cổng 80 & 443 trên VPS:

```bash
sudo ufw allow 22/tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

### Bước 4: Khởi chạy ứng dụng

- **Chạy kèm Domain + SSL tự động (Caddy):**

```bash
docker compose --profile https up -d --build
```

- **Hoặc chạy chỉ app (không dùng Caddy, truy cập qua `http://<IP>:8000`):**

```bash
docker compose up -d --build
```

### Bước 5: Kiểm tra trạng thái & Log

```bash
docker compose ps
docker compose logs -f app
# Nếu dùng Caddy:
docker compose logs -f caddy
```

Truy cập `https://ops.yourdomain.com` và đăng nhập bằng `ADMIN_USERNAME` / `ADMIN_PASSWORD`.

---

## 3. Sao lưu dữ liệu định kỳ trên VPS

Toàn bộ dữ liệu nằm trong 1 file duy nhất `./data/app.db`:
- **Cách 1 (Trên Web UI):** Nhấn nút **"Tải Backup SQLite (.db)"** ở góc dưới thanh menu trái (dùng SQLite Online Backup API nên an toàn tuyệt đối ngay cả khi n8n đang ghi).
- **Cách 2 (Cron trên VPS):**

```bash
# Backup lúc 3:00 sáng mỗi ngày, giữ lại 7 ngày gần nhất
0 3 * * * sqlite3 /home/ubuntu/via-content-manager/data/app.db ".backup '/home/ubuntu/backups/viaops_$(date +\%F).db'" && find /home/ubuntu/backups -name "viaops_*.db" -mtime +7 -delete
```

---

## 4. Chạy Local Development & Test

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# Linux/macOS:
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

Chạy bộ test tự động:

```bash
pytest -v
```
