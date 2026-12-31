# Admin Service

Panelin FastAPI servisi: şirket, kullanıcı, takım ve rol yönetimi, çağrı yükleme, değerlendirme kuyruğu, skor kartları, yayınlama, raporlar ve ajan ayarları. Veriler PostgreSQL'de tutulur, şema Alembic ile yönetilir.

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
| Kalite Analisti | `hr` | Kendi şirketi |
| Temsilci | `operator` | Kendi şirketi |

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

## Çağrı yükleme ve işlem durumu (SCRUM-81)

Panel, ses kaydını doğrudan STT Service'e değil bu servise gönderir. Admin Service oturumu ve rolü doğrular, bir `correlation_id` üretir ve kaydı `STT_SERVICE_URL` adresindeki STT Service'e iletir. Yükleme kaydı (`call_uploads` tablosu) çağrıyı şirkete, yükleyen kullanıcıya ve `correlation_id`'ye bağlar.

Uçları yalnızca `company_admin` ve `hr` rolleri kullanabilir. `operator` ve `super_admin` `403`, kimliksiz istekler `401` alır. Başka şirketin çağrısı `404` döner.

| Uç | Açıklama |
| --- | --- |
| `POST /calls` | `multipart/form-data`: zorunlu `representative_id` (aktif Temsilci UUID), `product_id` (acentedeki ürün kodu, ör. `1001`) ve `audio` (MP3 veya WAV, en fazla `MAX_UPLOAD_SIZE_MB`), isteğe bağlı `external_call_id`, `caller_number`, `callee_number`, `call_date`. `201` ile çağrı durumunu ve üretilen `correlation_id` değerini döner. |
| `GET /calls/{call_id}` | Çağrının güncel aşaması. |
| `GET /calls/correlation/{correlation_id}` | Aynı durum, korelasyon kimliğiyle. Bilinmeyen id `404`. |
| `GET /calls/{call_id}/evaluation/versions` | Çağrının bütün değerlendirmelerini yeniden eskiye listeler. |
| `GET /calls/{call_id}/evaluation/versions/{number}` | Bir versiyonu taslak skor kartı biçiminde döndürür. |
| `POST /calls/{call_id}/evaluation/versions/{number}/use` | Eski bir versiyonu puanları, transkripti ve tool kayıtlarıyla güncel yapar. Değerlendirme sürerken `409` döner. |
| `POST /calls/{call_id}/evaluation/rerun` | Transkriptten değerlendirmeyi yeniden kuyruğa alır (`AIP_SERVICE_URL` gerekir). İsteğe bağlı gövde: `{"call_type": "booking"}`. |
| `GET /calls/{call_id}/transcript` | Transkript hazırsa `200`, hazır değilse veya başarısız olduysa `409`. |

Durum yanıtı: `call_id`, `correlation_id`, `representative_id`, `representative_name`, `product_id`, `call_date`, `original_filename`, `stage`, `is_terminal`, `error_message`, `waiting_for_llm_limit`, `uploaded_at`, `updated_at`. Sözleşme: [docs/correlation-id.md](docs/correlation-id.md).

| `stage` | Ne zaman | Son durum mu? |
| --- | --- | --- |
| `uploaded` | STT `pending` | Hayır |
| `transcribing` | STT `processing` | Hayır |
| `transcribed` | STT `completed`, değerlendirme başlamadı | Hayır |
| `evaluating` | AIP değerlendirme kuyruğunda veya çalışıyor | Hayır |
| `evaluation_complete` | AIP değerlendirmesi bitti | Evet; yeniden değerlendirme hata verdiyse önceki sonuç kalır ve `error_message` doludur |
| `failed` | STT veya ilk değerlendirme başarısız. AIP'ye ulaşılamazsa ya da AIP 5xx dönerse iş en fazla 3 kez denenir, diğer hatalarda hemen biter | Evet; `error_message` doludur |

`correlation_id`, STT'ye hem `X-Correlation-ID` başlığında hem de `correlation_id` form alanında gönderilir. STT bu değeri çağrı kaydında saklar ve `GET` yanıtlarında geri verir. Admin log satırlarında `correlation_id=` alanı vardır.

STT'nin doğrulama hataları (`413`, `415`, `422`) aynı durum koduyla ve ayrıntıyla Panel'e iletilir; bu durumda çağrı kaydı oluşmaz. STT Service'e ulaşılamazsa `502` döner.

## Konuşmacı rolü düzeltme (SCRUM-82)

Önce `alembic upgrade head` çalıştırın. Kalite Analisti, kendi şirketine
ait bir çağrının rollerini `PATCH /calls/{call_id}/transcript/speakers` ile
düzeltebilir. Company Admin de aynısını yapabilir.

```json
{
  "transcription_id": "<GET /calls/{call_id}/transcript yanıtındaki UUID>",
  "corrections": { "<segment_id>": "customer" }
}
```

Düzeltmeler orijinal STT verisinden ayrı saklanır. Panel ve düzeltilmiş rolleri
kullanması gereken tüketiciler Admin'deki `GET /calls/{call_id}/transcript`
yanıtını okur. `segments` içindeki `start` ve `end` saniye cinsindendir ve
AIP şemasına uygundur. Transkript değişirse eski düzeltmeler uygulanmaz ve
eski transkript kimliğiyle kaydetme isteği `409` döner.

## Değerlendirme kuyruğu (SCRUM-102)

Yüklenen her çağrı için `evaluation_jobs` tablosuna `waiting` durumunda bir iş yazılır. Arka plandaki worker transkript hazır olunca değerlendirmeyi başlatır; durum ekranının açık olması gerekmez. Bir iş en fazla 3 kez denenir, denemeler arasında 15 ve 60 saniye beklenir. Servis değerlendirme sırasında kapanırsa iş açılışta kuyruğa döner, hakkı bittiyse `failed` olur. İşi olmayan eski çağrılar kendiliğinden değerlendirilmez. Bu düzen tek bir Admin süreci içindir.

- **Versiyonlar:** Her değerlendirme `evaluation_versions` tablosunda ayrı bir versiyondur; yeniden değerlendirme eskisini silmez. Elle yapılan düzeltmeler güncel versiyona yazılır, AI'ın kendi sonucu `ai_result` alanında değişmeden kalır. Yeniden değerlendirme hata verirse önceki versiyon güncel kalır ve hata `error_message` ile döner.
- **İnceleme nedenleri (SCRUM-117):** AI'ın emin olmadığı sonuç `review_required` ve `review_reasons` ile döner. Bir kriter elle puanlanınca onun nedeni kalkar ve `coverage` yeniden hesaplanır. Nedeni kalan kart yalnızca `confirm_review=true` ile yayınlanır; puanı olmayan kart yayınlanmaz.
- **Çağrı türü:** AI türü bulamazsa kart puansız döner. Şirket yöneticisi veya Kalite Analisti'nin seçtiği tür `selected_call_type` alanında, AI'ın bulduğu tür ise sonuçtaki `detected_call_type` alanında durur.
- **Çağrı tarihi:** `POST /calls` isteğe bağlı `call_date` (`YYYY-MM-DD`) alır ve AIP'ye iletir. STT Service'e gönderilmez.
- **İstek sınırı:** AI sağlayıcısının sınırı dolduğunda `GET /calls/{call_id}` yanıtında `waiting_for_llm_limit` `true` olur.

## Ajan ayarları (SCRUM-96)

Bütün değerlendirme ayarları bu servisin veritabanındadır. `catalog_agents` ortak (kök) ajanı, `company_agent_bindings` şirketin ajanını tutar. Şirket satırı kopya değildir; yalnızca ortak ajandan farkları saklar, bu yüzden ortak bir düzeltme şirketin değiştirmediği her alana yansır.

| Uç | Rol | Açıklama |
| --- | --- | --- |
| `GET /evaluation/agents`, `PUT /evaluation/agents/{key}` | `super_admin` | Ortak prompt, kriterler ve `is_ready`. Listede olmayan kriter silinir. |
| `GET /evaluation/catalog` | `super_admin`, `company_admin` | Ajan ve tool adları. Prompt içermez. |
| `GET`, `PUT /companies/me/evaluation` | `company_admin` | Kendi şirketinin kriterleri, ağırlıkları, çağrı türleri, kuralları ve toolları. Gönderilmeyen `criteria` ve `call_types` değişmez. |
| `GET /internal/companies/{company_id}/evaluation-config` | AIP Service | Birleştirilmiş ayarlar. `X-Service-Token` başlığı ister. |

- **Ajanlar:** beş ortak ajan da hazır gelir. Prosedür, satış ve problem çözme ajanlarının promptunu ve kriterlerini migration `014` ekler (SCRUM-98). Süper adminin daha önce düzenlediği ajana dokunmaz.
- **Toollar:** `get_product`, `get_availability`, `get_hotel` (otel olanakları, SCRUM-97) ve `get_procedure`. Yeni tool eklemek için AIP Service, `READY_TOOLS` ve `ToolKey` birlikte değişir.
- **Kimlikler:** kriter kimliğini servis verir. Ortak kriterler 1–100, şirket kriterleri 101'den başlar.
- **Tool adresi:** şirket, acentenin API adresini tool tanımında girer. Adreste değerin yeri süslü parantezle gösterilir: `https://acente.example/v1/products/{product_id}`. Aynı toolun adresi şirketin bütün ajanlarında aynıdır.
- **Sürüm:** `config_version` ayarların SHA-256 özetidir. AIP'ye verilen her farklı sürüm `evaluation_config_snapshots` tablosunda saklanır; taslak skor kartı da bu değeri taşır.
- **Token:** `SERVICE_TOKEN` en az 32 karakterdir ve AIP Service ile aynı olmalıdır. Boşsa `/internal` uçları `503` döner. Bu servis de AIP Service'e aynı token'ı ve çağrının `X-Correlation-ID` değerini gönderir (SCRUM-113).
- **Puan:** elle düzeltilen kartın genel puanı kriter ağırlıklarıyla hesaplanır. Ağırlığı olmayan eski taslaklarda ağırlık 1 sayılır.

## Testler

```sh
pytest
```

Testler bellek içi SQLite kullanır, PostgreSQL gerektirmez. Çağrı uçlarının testleri STT Service yerine `httpx.MockTransport` ile çalışan sahte bir servis kullanır.

## Yeni migration

```sh
alembic revision --autogenerate -m "açıklama"
alembic upgrade head
```

## SCRUM-95, SCRUM-105, SCRUM-107

Run `alembic upgrade head` before deploying both Admin services. Revision 010 leaves old calls unassigned.
External clients must upgrade with the panel. Use the same bearer token for both requests.

```sh
curl -H "Authorization: Bearer $TOKEN" "$BASE/representatives"
curl -H "Authorization: Bearer $TOKEN" -F "representative_id=$OPERATOR_ID" -F "product_id=1001" -F "audio=@call.wav" "$BASE/calls"
```

Company Admin and Kalite Analisti may upload. Missing or malformed IDs return 422, unauthorized selections return 403.
The 201 response includes `call_id`, `correlation_id`, `stage`, `representative_id`, `representative_name` and `product_id`.
See /docs for tracking routes. The uploader remains a separate identity.

Company admins create teams at POST /teams and assign Kalite Analisti or Temsilci accounts via team_id on POST /users or PUT /users/{id}.
Kalite Analisti is the existing team leader role. GET /teams/{id}/report uses current team membership.
Kalite Analisti or the Company Admin approves the reviewed draft at POST /calls/{id}/evaluation/publish?version={version}
using the version returned by GET /calls/{id}/evaluation/draft. Changed drafts require another review.
A draft with `review_required` also needs `confirm_review=true`; without it the answer is 409.
GET /me/scorecards and GET /me/scorecards/{id} only expose that Temsilci's approved snapshots.
Later edits stay private until they are published in the same way; the new card then replaces the old one, so a call
counts once. Publishing the same content again returns 409. `published_score` in GET /calls and in the draft is what the
representative sees, and `unpublished_changes` in the draft says that it differs.

## SCRUM-101 · Parola kurtarma

Bu dalın eski deneme sürümünde `011_password_reset.py` uygulandıysa, yalnızca o sürümün
test veritabanında önce eski kodla `alembic downgrade 010` çalıştırın. Mevcut sıfırlama
bağlantıları ve oturum sürümleri silinir. Farklı bir 011 migration'ına bu işlemi uygulamayın.

`alembic upgrade head` ile 015 migration'ını uygulayın. `PANEL_URL` güvenilir panel adresidir.
Üretimde HTTPS, benzersiz bir JWT_SECRET, doğrulanmış SMTP_FROM, SMTP_HOST, SMTP_PORT,
SMTP_STARTTLS=true ve gerektiğinde SMTP_USERNAME ile SMTP_PASSWORD kullanın.
Mailpit bu depoda değil, Docker-Compose deposundadır; o yığın çalışırken kutu http://localhost:8025 adresindedir.
Backend'i Docker dışında çalıştırıyorsanız SMTP portunu ayrıca yalnızca localhost'a açın.

- `POST /auth/forgot-password` gövdesi `{"email":"user@example.com"}`. Geçerli e-posta biçiminde her istek 202 döner. Hesap kontrolü ve SMTP gönderimi yanıt sonrasında çalışır. Bu yanıt teslim garantisi vermez.
- Etkin hesap başına dakikada en fazla bir bağlantı oluşturulur. Yeni bağlantı öncekini geçersiz kılar. Veritabanında yalnızca anahtarın SHA-256 özeti ve 15 dakikalık son kullanım zamanı tutulur. Üretimde ayrıca giriş katmanında IP bazlı hız sınırı uygulayın.
- `POST /auth/reset-password` gövdesi `{"token":"…","new_password":"…"}`. Tek kullanımlık anahtar ve parola aynı işlemde güncellenir. Önceki oturumlar geçersiz olur. Geçersiz veya süresi dolmuş bağlantı 400 döner.
- `GET /auth/session` Bearer oturumunu doğrular ve güncel kullanıcı ile şirket adını döner. Eski JWT'ler ilk parola değişimine kadar sürüm 0 sayılır.
