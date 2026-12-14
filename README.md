# Restaurant Ordering & Management System

Aplikasi Flask + SQLite ini merupakan upgrade dari project awal `Kelompok3.zip`. Fitur inti lama dipertahankan: CRUD Orders, Table Usage, Usage Metering, dan Billing Calculation. Ditambahkan dashboard web, authentication, role-based access control (ADMIN/USER), password hashing, CSRF protection, security headers, logging, dan konfigurasi container yang lebih ketat.

## Stack
- Python 3.12, Flask, SQLite
- Flask-WTF CSRF protection
- Werkzeug password hashing
- Gunicorn production WSGI server
- Docker / Docker Compose

## Fitur dan hak akses
| Fitur | ADMIN | USER |
|---|---:|---:|
| Dashboard, metrik, dan reservasi meja | Ya | Ya (hanya reservasi milik sendiri) |
| Buat reservasi & pre-order menu (`POST /reservations`) | Ya | Ya (status awal `PENDING`) |
| Approve / Reject reservasi (`POST /reservations/<id>/status`) | Ya | Tidak |
| Edit / hapus reservasi (`POST /reservations/<id>/edit`, `/delete`) | Ya (semua) | Tidak |
| GET `/orders` | Ya | Ya |
| POST/PUT/DELETE `/orders` | Ya | Tidak |
| POST `/table-usage` | Ya | Tidak |
| GET `/usage` | Ya | Ya |
| GET `/billing` | Ya | Tidak |
| Admin console `/admin` | Ya | Tidak |

## Jalankan lokal (PowerShell / VS Code)
1. Install Python 3.12.
2. Buat virtual environment: `py -3.12 -m venv .venv` lalu aktifkan.
3. Install dependency: `pip install -r requirements.txt`.
4. Salin `.env.example` menjadi `.env`.
5. Isi `SECRET_KEY`, `ADMIN_PASSWORD`, dan `USER_PASSWORD` dengan nilai unik (minimal 12 karakter untuk password akun). Jangan commit `.env`.
6. Jalankan `python app.py` dan buka `http://127.0.0.1:5000`.

Generate secret key yang aman:
```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```
Akun awal dibuat dari environment saat database pertama kali diinisialisasi. Jika username sudah ada, proses bootstrap tidak mengganti password yang tersimpan. Buat akun tambahan dari menu Admin.

## Jalankan dengan Docker Desktop
1. Salin `.env.example` menjadi `.env`, lalu ganti seluruh placeholder dengan secret unik.
2. Build dan start: `docker compose up --build -d`.
3. Periksa: `docker compose ps` dan `docker compose logs -f`.
4. Buka `http://localhost:5000`.
5. Stop: `docker compose down`. Data SQLite tetap tersimpan di named volume `restaurant_data`.

Alternatif perintah Docker manual:
```bash
docker build -t restaurant-ordering:secure .
docker run -d --name restaurant-ordering -p 5000:5000 --env-file .env -e DB_PATH=/data/restaurant.db -v restaurant_data:/data --read-only --tmpfs /tmp:rw,noexec,nosuid,size=16m --cap-drop ALL --security-opt no-new-privileges:true restaurant-ordering:secure
```

## API endpoints
All endpoints except `/health` and `/login` require a logged-in session. All write endpoints require ADMIN. USER is read-only. CSRF token is required for POST/PUT/DELETE requests; obtain it from a rendered page's hidden `csrf_token` field and send it as form field `csrf_token` or request header `X-CSRFToken`.

| Method | Path | Access | Purpose |
|---|---|---|---|
| GET | `/health` | Public | Health check |
| GET/POST | `/login` | Public | Login |
| POST | `/logout` | Authenticated | Logout |
| POST | `/reservations` | ADMIN, USER | Create table reservation & optional pre-order |
| POST | `/reservations/<id>/edit` | ADMIN | Edit reservation |
| POST | `/reservations/<id>/status` | ADMIN | Approve or reject reservation |
| POST | `/reservations/<id>/delete` | ADMIN | Delete reservation |
| GET | `/orders` | ADMIN, USER | Read orders |
| POST | `/orders` | ADMIN | Create order |
| PUT | `/orders/<id>` | ADMIN | Update order |
| DELETE | `/orders/<id>` | ADMIN | Delete order (API) |
| POST | `/orders/<id>/delete` | ADMIN | Delete order (web form) |
| POST | `/table-usage` | ADMIN | Record table usage |
| GET | `/usage` | ADMIN, USER | Usage metering |
| GET | `/billing` | ADMIN | Billing calculation |
| GET | `/admin` | ADMIN | Admin console |

Billing rates are preserved from the original app: Rp1,000 per transaction, Rp500 per portion, and Rp2,000 per table-hour.

## Existing database/data
The original `restaurant.db` is retained in this project directory as the legacy SQLite database. Local execution defaults to that file. Docker intentionally excludes database files from the image and uses persistent volume `/data`. To import the old database into the Docker volume, first start the service once to create the volume, then copy the old database into it:
```bash
docker compose up -d
docker cp restaurant.db restaurant-ordering:/data/restaurant.db
docker compose restart
```
Stop the app before replacing the DB file if it already contains new data. Back up the file first.

## Automated tests
Run `python -m unittest discover -s tests -v`. The tests cover successful login, failed login, role denial, read/write permissions, CRUD create/read, health endpoint, and security headers. The test app disables CSRF only in the isolated test configuration; CSRF remains enabled in normal runtime.

## Container security controls
- `python:3.12-slim` base image; dependencies installed without pip cache.
- Dedicated non-root UID/GID `10001:10001`.
- Read-only root filesystem and writable data volume only.
- All Linux capabilities dropped; `no-new-privileges` enabled.
- `/tmp` mounted as small `noexec,nosuid` tmpfs.
- `.dockerignore` excludes virtualenv, database, cache, and `.env` secrets.
- No credentials are copied into the image; secrets are injected at runtime through environment variables.
- Gunicorn production server; Flask debug mode is not enabled.
- HTTP security headers, HttpOnly/SameSite session cookie, CSRF protection, password hashing, parameterized SQL, and role checks.

## Security assessment summary
See [`docs/SECURITY_ASSESSMENT.md`](docs/SECURITY_ASSESSMENT.md) for the audit matrix, test evidence checklist, Zero Trust mini-analysis, and answers to the assignment questions. See [`docs/SCREENSHOT_CHECKLIST.md`](docs/SCREENSHOT_CHECKLIST.md) for required evidence.

## Limitations
This is a learning project, not a production deployment. It uses SQLite and a simple session-based role model. In a real deployment, serve over HTTPS, set `COOKIE_SECURE=true`, use a managed secret store, add rate limiting and account lockout, rotate credentials, perform dependency/image vulnerability scans, and review operational logs. No real vulnerability scan or Docker image build is claimed until run on the student's machine.
