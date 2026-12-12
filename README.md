# Ahi

**English summary.** Ahi is a WhatsApp-first agent that sells on behalf of a small restaurant owner
("usta") within a written mandate ("vekâlet"): menu, prices, stock, maximum discounts, delivery
hours, promises and health claims. Customers order through Claude via a custom MCP connector.
Prices and totals are computed by the mandate code, never by the model. Anything outside the
mandate goes to the owner on WhatsApp, who answers by text or voice note. Every decision is
written to a hash-chained ledger that an auditor can re-run without the model. Built at the
COSMOPOL Hackathon, Istanbul, 12 December 2026.

## Ne yapar

Küçük bir lokantanın ustası her mesaja yetişemez. Ahi, ustanın yazılı vekâletiyle onun yerine satış yapar.

- Vekâlet ustanın kurallarıdır: menü, fiyatlar, stok (`var`, `az`, `bitti`), en fazla ne kadar
  indirim yapılabileceği, teslimat saatleri, verilen sözler ve sağlık iddiaları
  (`ahi/mandate.py`, örnek: `data/shop.json`).
- Müşteri Claude üzerinden sipariş verir. Claude'a özel bir MCP bağlayıcısı eklenir. Araçlar:
  `menu`, `quote`, `place_order`, `order_status`, `ask_shop`, `wait_owner` (`ahi/mcp_server.py`).
- Fiyatı ve toplamı model hesaplamaz. Hesabı vekâlet kodu yapar (`ahi/decide.py`).
- Vekâletin dışındaki her istek (örneğin daha büyük bir indirim) ustaya WhatsApp'tan sorulur.
  Usta yazıyla ya da sesli mesajla cevap verir.
- Usta `dur` derse Ahi durur, `devam` derse devam eder, `rapor` derse günün raporunu gönderir
  (`ahi/owner.py`).
- Akşam raporu günü özetler ve bir vekâlet değişikliği önerir. Değişiklik ancak usta onaylarsa
  uygulanır (`ahi/report.py`).

## Nasıl çalışır

```
 müşteri ──► Claude ──► MCP bağlayıcısı (/mcp/<token>)
                              │
                              ▼
                        vekâlet kontrolü (ahi/decide.py)
                         │                 │
                 vekâlet içinde       vekâlet dışında
                         │                 │
                         ▼                 ▼
                   teklif / sipariş   usta, WhatsApp (Meta Cloud API)
                         │            yazı ya da sesli mesaj (faster-whisper)
                         │                 │
                         └──────┬──────────┘
                                ▼
                    hash zincirli defter (ahi/ledger.py)
                                │
                                ▼
                  denetçi (ahi/audit.py) ──► /sahne ekranı
```

- Ustanın kanalı: Meta'nın WhatsApp Cloud API'si (`ahi/channels/meta.py`). Telegram ve 360dialog
  da var. Testlerde `fake` kanal kullanılır.
- Sesli mesajlar sunucuda faster-whisper ile yazıya çevrilir (`ahi/stt.py`). Model Docker
  imajına gömülüdür.
- Modelin ürettiği her metin bir metin kapısından geçer (`ahi/textgate.py`, `gishem/safety`).
  Vekâlette olmayan bir fiyat ya da sağlık iddiası müşteriye gitmez.
- Her karar, girdileri ve vekâlet sürümüyle birlikte deftere yazılır. Her satır bir öncekinin
  hash'ini taşır.
- Denetçi zinciri kontrol eder, sonra her kararı saklanan girdilerden model olmadan yeniden
  hesaplar. `/sahne` sahne ekranıdır. Defter kurcalanırsa ekran kırmızıya döner.
- MCP bağlayıcısı olmayanlar için `/dene/<token>` sayfası aynı araçları butonlarla çağırır.

## Güvenlik ve sınırlar

- Para hesabı kodda. Model fiyat, toplam ya da indirim uyduramaz.
- Ustanın onayı olmadan vekâlet değişmez.
- MCP ve webhook adresleri gizli bir token içerir. Bu yüzden erişim kayıtları kapalıdır.
- Defter kurcalanırsa ekran kırmızıya döner. Ama denetçi her şeyi yakalamaz: veritabanına yazma
  yetkisi olan biri satırları tutarlı biçimde değiştirip zinciri baştan hesaplarsa bu
  yakalanmaz.
- Webhook'ta henüz Meta imza kontrolü (`X-Hub-Signature-256`) yok.
- `data/shop.json` örnek bir dükkândır. Gerçek bir işletmeye ait değildir.

## Çalıştırma

Ortam değişkenleri `.env.example` dosyasında. Kopyalayıp `.env` yapın ve doldurun. `.env`
dosyasını asla commit etmeyin. Başlıcaları: `DATABASE_URL`, `CUSTOMER_HASH_SALT`,
`MCP_PATH_TOKEN`, `OWNER_HOOK_TOKEN`, `OWNER_CHANNEL` (`meta`, `telegram`, `dialog360`, `fake`),
`OWNER_ID`, `META_TOKEN`, `META_PHONE_NUMBER_ID`, `WIRO_API_KEY`.

**Docker.** `docker-compose.yml` yalnızca yerel Postgres'i açar (`127.0.0.1:55434`).
`docker-compose.prod.yml` Coolify içindir: uygulama ve veritabanı birlikte kalkar, gizli
değerleri Coolify üretir. `Dockerfile` açılışta `python -m ahi.cli init` ve ardından
`python -m ahi.serve` çalıştırır.

**Yerel (Windows).** Python 3.12 gerekir.

```
docker compose up -d db
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m ahi.cli init
.venv\Scripts\python -m ahi.cli load data/shop.json
.venv\Scripts\python -m ahi.serve
```

Sunucu `8000` portunda açılır (`PORT` ile değişir).

Diğer komutlar (`ahi/cli.py`):

| Komut | Ne yapar |
|---|---|
| `python -m ahi.cli init` | Boş veritabanında şemayı kurar ve örnek dükkânı yükler |
| `python -m ahi.cli load <shop.json>` | Bir dükkânın vekâletini yükler |
| `python -m ahi.cli reset [shop.json]` | Siparişleri ve defteri siler, dükkânı yeniden yükler |
| `python -m ahi.cli tamper <satır_id>` | Demo için bir defter satırını bozar |
| `python -m ahi.cli report` | Akşam raporunu ustaya gönderir |
| `python -m ahi.audit` | Denetçiyi çalıştırır |

## Testler

Testler yerel Postgres'teki `gishem_test` veritabanını kullanır. Bu veritabanını
`docker compose up -d db` kurar.

```
.venv\Scripts\python -m pytest -q
```

Testler model çağırmaz. HTTP çağrıları `respx` ile taklit edilir.

## Klasörler

| Yol | İçerik |
|---|---|
| `ahi/` | Ürün: vekâlet, karar, defter, denetçi, MCP sunucusu, usta akışı, rapor |
| `ahi/channels/` | Ustanın kanalları: Meta, 360dialog, Telegram |
| `ahi/static/` | `sahne.html` (sahne ekranı), `dene.html` (web ile deneme) |
| `gishem/` | Takımın daha önce yazdığı çekirdek kütüphane: güvenlik kapısı, LLM, veritabanı |
| `db/` | SQL şeması |
| `data/` | Örnek dükkân (`shop.json`) |
| `tests/` | pytest testleri |

`gishem`, takımın önceki projesinden gelen ortak kütüphanedir ve burada yeniden kullanıldı.

## Lisans

MIT. Ayrıntı için `LICENSE`.
