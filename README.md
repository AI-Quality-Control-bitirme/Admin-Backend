# Admin Service

Şirket, kullanıcı ve rol yönetimini sağlayan FastAPI servisi. Veriler PostgreSQL'de tutulur, şema Alembic ile yönetilir.

## Çalıştırma

Python 3.12 ve Docker ile proje klasöründe:

```sh
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
copy .env.example .env            # macOS/Linux: cp .env.example .env
docker compose up -d db
alembic upgrade head
uvicorn app.main:app --reload --port 8001
```

`GET /health` veritabanına `SELECT 1` gönderir. Bağlantı varsa `200 {"status": "ok", "database": "ok"}`, yoksa `503` döner. API belgeleri `http://localhost:8001/docs` adresindedir.

## Roller ve şirket kaydı

| Rol | Değer | Şirket |
| --- | --- | --- |
| Super Admin | `super_admin` | Yok, platformun tamamını yönetir |
| Company Admin | `company_admin` | Kendi şirketi |
| HR | `hr` | Kendi şirketi |
| Operator | `operator` | Kendi şirketi |

`POST /companies/register` şirketi ve ilk Company Admin hesabını tek işlemde oluşturur. İstek gövdesi: `company_name`, `admin_full_name`, `admin_email`, `admin_password` (en az 8 karakter). Şirket adı (büyük/küçük harf farkı gözetmeden) ya da e-posta zaten kayıtlıysa `409` döner. Parolalar bcrypt ile saklanır ve hiçbir yanıtta dönmez.

`POST /auth/login` bütün aktif kullanıcı rolleri için e-posta ve parola kabul eder. Başarılı yanıtta HS256 imzalı, süreli bir Bearer token, kullanıcı bilgisi ve şirket adı döner. Korumalı uçlar kullanıcıyı bu token üzerinden veritabanından tekrar yükler; rol veya şirket bilgisi değişmiş eski tokenlar kabul edilmez.

## Super Admin hesabı

Super Admin API üzerinden oluşturulamaz. Sunucuda bir kez şu komutla oluşturulur:

```sh
python -m app.cli.create_super_admin --email admin@ornek.com --full-name "Platform Yöneticisi"
```

Parola gizli olarak iki kez sorulur ya da `SUPER_ADMIN_PASSWORD` ortam değişkeninden okunur, böylece komut geçmişinde görünmez. Veritabanı yalnızca bir Super Admin'e izin verir; ikinci denemede komut hata verir.

## Şirket kullanıcı yönetimi ve Super Admin uçları

- `POST /users` (yalnızca `company_admin`): oturum açan yöneticinin kendi şirketine `hr` veya `operator` hesabı ekler. Şirket bilgisi istek gövdesinden alınmaz, her zaman oturumdaki yöneticiden gelir. `company_admin` veya `super_admin` rolü verilmeye çalışılırsa `403`, mevcut e-posta için `409` döner.
- `GET /users` (yalnızca `company_admin`): yalnızca oturum açan yöneticinin kendi şirketindeki kullanıcıları listeler; diğer şirketlerin kullanıcıları dönmez.
- `GET /companies` ve `GET /companies/{company_id}` (yalnızca `super_admin`): kayıtlı şirketleri, şirket yöneticisi bilgilerini ve kullanıcı detaylarını listeler; diğer tüm roller `403` alır.
- Kimlik doğrulama `app/api/auth.py` içindeki `get_current_user` bağımlılığı üzerinden Bearer token ile yapılır. Kimliksiz, süresi dolmuş, değiştirilmiş veya veritabanındaki rol/şirket bilgisiyle uyuşmayan tokenlar `401` döner.

## Testler

```sh
pytest
```

Testler bellek içi SQLite kullanır, PostgreSQL gerektirmez.

## Yeni migration

```sh
alembic revision --autogenerate -m "açıklama"
alembic upgrade head
```
