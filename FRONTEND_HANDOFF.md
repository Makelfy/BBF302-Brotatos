# FRONTEND_HANDOFF — Furkan'ın sayfaları (Piko için)

Bu dosya, Figma tasarımını (`furkan/figma-integration` dalı) Flask + Jinja + PostgreSQL
sistemine bağlarken Furkan'ın (Mehmet Furkan Unutan) sayfalarında bozulmaması gereken
sözleşmeyi listeler. **Backend'e, SQL'e ve endpoint adlarına dokunmadan** yalnızca
şablonları ve statik dosyaları değiştirin.

Kurallar:

- Tüm formlar `POST`, ham HTML formu (Flask-WTF yok, CSRF token yok). Alan adlarını
  (`name=` öznitelikleri) aynen koruyun.
- Bağlantılar `url_for('<endpoint>', ...)` ile kurulmalı; adresleri elle yazmayın.
- Flash mesajları `base.html` içindeki `get_flashed_messages(with_categories=true)`
  döngüsüyle gösteriliyor. Kategoriler: `success`, `error`, `info`. Yeni `base.html`
  bu döngüyü korumalı.
- Rol değerleri veritabanında `user`, `organizer`, `admin`. Tasarımdaki "Katılımcı" =
  `user`. `participant` değeri gönderilirse işlem `invalid_role` hatası verir.
- `current_user` (dict: `user_id, email, full_name, phone, role, is_active, created_at`)
  ve `switchable_users` her şablonda hazır (app.py context processor).

## 1. Eklenen ve değişen dosyalar (dal `furkan/admin-users-nfr07`)

| Dosya | Durum | Ne |
|---|---|---|
| `crud/admin_users.py` | yeni | FR-15 SQL fonksiyonları |
| `routes/admin_users.py` | yeni | FR-15 blueprint `admin_users` |
| `templates/users/admin.html` | yeni | `/admin/users` sayfası (sade, Piko yeniden tasarlayacak) |
| `crud/users.py` | küçük ayrım | `delete_or_deactivate_user` gövdesi `delete_or_deactivate_in(cur, user_id)`'e taşındı (davranış aynı) |
| `app.py` | +2 satır | `admin_users_bp` import + `register_blueprint` |
| `templates/base.html` | +1 satır | admin menüsüne `Users` linki (`admin_users.list_page`) |
| `sql/tables/event.sql` | +4 indeks satırı | NFR-07 |
| `perf/*` | yeni | NFR-07 veri üretici, ölçüm, sonuçlar, yerel veritabanı kontrolü (`perf/_guard.py`) |
| `tests/*` | yeni | pytest testleri (yerel veritabanıyla) |
| `FRONTEND_HANDOFF.md` | yeni | bu dosya |

Zaten main'de olan Furkan sayfaları (M3, PR #18): `/admin/categories` (FR-14, Q-03, Q-10)
ve `/favorites` + etkinlik detayındaki favori düğmesi (FR-03'ün tablo/SQL kısmı).

## 2. Endpoint'ler

| Endpoint (`url_for` adı) | Metot ve yol | Yetki | Sonuç |
|---|---|---|---|
| `admin_users.list_page` | `GET /admin/users?q=&role=&status=&page=` | admin | sayfa |
| `admin_users.role_action` | `POST /admin/users/<user_id>/role` | admin | 302 → liste |
| `admin_users.activate_action` | `POST /admin/users/<user_id>/activate` | admin | 302 → liste |
| `admin_users.deactivate_action` | `POST /admin/users/<user_id>/deactivate` | admin | 302 → liste |
| `admin_users.delete_action` | `POST /admin/users/<user_id>/delete` | admin | 302 → liste |
| `categories.admin_page` | `GET /admin/categories?min_favorites=N` | admin | sayfa |
| `categories.create_action` | `POST /admin/categories` | admin | 302 / hata varsa sayfa 400 (aynı ad 409) |
| `categories.edit_page` | `GET, POST /admin/categories/<category_id>/edit` | admin | sayfa / 302 |
| `categories.delete_action` | `POST /admin/categories/<category_id>/delete` | admin | 302 |
| `favorites.list_page` | `GET /favorites` | giriş yapmış | sayfa |
| `favorites.add_action` | `POST /events/<event_id>/favorite` | giriş yapmış | 302 |
| `favorites.remove_action` | `POST /events/<event_id>/unfavorite` | giriş yapmış | 302 |
| `favorites.note_action` | `POST /favorites/<favorite_id>/note` | giriş yapmış | 302 |

Yetki davranışı (NFR-02, `routes/_auth.py`): giriş yapmamış → 302 `/login`; yanlış rol → 403.

## 3. Şablon değişkenleri

### `templates/users/admin.html` (`admin_users.list_page`)

| Değişken | Tip | İçerik |
|---|---|---|
| `users` | list[dict] | `user_id, email, full_name, role, is_active (bool), created_at (datetime), order_count (int), organizer_status ('pending'/'verified'/'suspended' veya None)` |
| `summary` | dict | `total, active, orders` (Figma'daki üç özet kutusu) |
| `filters` | dict | `q (str), role ('' veya rol), status ('', 'active', 'inactive'), page (int)` |
| `total` | int | filtreye uyan kullanıcı sayısı |
| `page`, `page_count` | int | sayfalama (sayfa başı 50) |
| `roles` | tuple | `('user', 'organizer', 'admin')` |
| `me_id` | int | giriş yapan adminin id'si (kendi satırında işlem düğmesi gösterilmez) |

### `templates/categories/admin.html` (`categories.admin_page`)

- `stats`: list[dict] — `category_id, name, description, event_count, upcoming_count, tickets_sold, revenue (Decimal), favorite_count, can_delete (bool)`
- `conversion`: list[dict] — `name, favorites, converted, conversion_pct`
- `min_favorites` (int), `form` (dict, hata sonrası girilen değerler), `name_max_length` (50)

### `templates/categories/edit.html` (`categories.edit_page`)

- `category`: dict — `category_id, name, description`; `form`: dict

### `templates/favorites/list.html` (`favorites.list_page`)

- `favorites`: list[dict] — `favorite_id, event_id, event_title, event_status, start_datetime, category_name, venue_name, venue_district, venue_city, min_price (Decimal veya None), notes, created_at`
- `notes_max_length` (500)

### `templates/favorites/_button.html` (etkinlik detayında `{% include %}`)

- `event` (dict, `event_id`, `status`) bağlamda olmalı.
- Global fonksiyon `favorite_status(event_id)` → `{favorite_count, is_favorite}`.

## 4. Form alanları ve doğrulama

| Form | Alanlar | Kurallar (sunucuda) |
|---|---|---|
| Rol değiştir | `role` + gizli `q`, `role_filter`, `status`, `page` | `role` ∈ user/organizer/admin; organizer için doğrulanmış organizatör profili şart; kendi hesabın olmaz; son aktif admin düşürülemez |
| Aktif / pasif / sil | gizli `q`, `role_filter`, `status`, `page` | kendi hesabın olmaz; admin hesabı silinmez (önce rol değişmeli); siparişi veya etkinliği olan kullanıcı silinmez, pasifleştirilir |
| Liste filtresi (GET) | `q` (≤100 karakter), `role`, `status`, `page` | geçersiz değerler yok sayılır; arama Türkçe büyük/küçük harf duyarsız, `%` `_` düz karakter |
| Kategori ekle/düzenle | `name`, `description` | `name` zorunlu, ≤50, Türkçe kurallarla büyük/küçük harf duyarsız benzersiz; `description` isteğe bağlı |
| Kategori sil | — | etkinliği olan kategori silinmez (`can_delete`) |
| Favori notu | `notes` | ≤500 karakter, boş = notu sil |
| Favoriye ekle | — | yalnızca `published` etkinlik |

Gizli filtre alanları: işlemden sonra aynı filtreli listeye dönmek için. Şablonda
`keep_filters()` makrosu bunları üretiyor; yeni tasarımda da her işlem formunda kalmalı.

## 5. Figma ↔ mevcut sistem eşlemesi

| Figma çerçevesi | Endpoint | Not |
|---|---|---|
| `kullanicilar`, `kullanici-arama`, `kullanici-bos`, `kullanici-sonuc` | `admin_users.list_page` | boş sonuçta "No users match" bloğu |
| `kullanici-form` (rol değiştir) | `admin_users.role_action` | rol seçimi satır içinde `<select name="role">` |
| `kullanici-pasif`, `kullanici-aktif` | `deactivate_action`, `activate_action` | |
| `kullanici-sil` | `delete_action` | şablonda `confirm()` onayı var |
| `kullanici-dogrulama` | — | organizatör doğrulama Ömer'in `organizers.admin_queue_page` sayfasında |
| `kategoriler`, `kategori-*` | `categories.*` | `kategori-kullanimda` = `can_delete` false |
| `mekanlar`, `mekan-*` | `venues.*` (Nagehan) | adres `/venues`, `/admin/venues` değil |
| `satin-al`, `biletlerim` | Nusret/Nagehan sayfaları | bu dosyanın kapsamı dışında |

## 6. Test sonuçları

Yerel PostgreSQL 16, ekip seed verisi (`python -m seed`) üzerinde:
`DATABASE_URL=postgresql://...@localhost/brotatos_test python -m pytest tests -q` → **29 passed** (DATABASE_URL yoksa hepsi skipped).

- `tests/test_admin_users_crud.py` (11): filtreler, sipariş sayısı, Türkçe ve `%` araması,
  rol kuralları, son admin, eşzamanlı iki admin (kilitsiz sürümde 5 denemede 2 kez
  başarısız olduğu doğrulandı), aktif/pasif/silme; silmede yetki kontrolü, hedef kilidi ve
  silme/pasifleştirme tek transaction'da: işlem sırasında düşürülen admin `forbidden`,
  o sırada admin yapılan hedef `admin_target` alır (kilit tutularak, zamanlamadan bağımsız test).
- `tests/test_admin_users_routes.py` (6): erişim (ziyaretçi 302, user/organizer 403,
  admin 200), filtre ve sayfalama, rol değişikliği akışı, bozuk form girdileri,
  pasifleştirilen kullanıcının oturumunun düşmesi, sil / pasifleştir mesajı.
- `tests/test_fr13_venues_admin.py` (4): admin her mekânı düzenler ve kullanılmayanı
  siler, kullanılan mekân silinmez, organizatör başkasının mekânını düzenleyemez.
- `tests/test_nfr07_indexes.py` (1): indeksler var, `init_db` iki kez çalışır, gereksiz
  `ticket_category(event_id)` indeksi yok (UNIQUE (event_id, name) zaten kapsıyor).
- `tests/test_perf_guard.py` (5): NFR-07 script'leri yerel olmayan veya adında `perf`
  geçmeyen veritabanında çalışmaz; ölçüm hata verse bile indeksler geri yüklenir.
- `tests/test_conftest_guard.py` (2): DATABASE_URL yokken testler atlanır; yerel olmayan
  (ör. Neon) bir adres verilirse test çalışmadan durur.
- NFR-07 ölçümü: `perf/NFR07_RESULTS.md` ve `perf/README.md`.

Testler `DATABASE_URL` yoksa atlanır; adres yerel değilse (Neon gibi) hiç çalışmaz, çünkü
kayıt ekleyip siler.

## 7. Bilinen eksikler

- CSRF koruması yok (uygulama genelinde).
- `/dev/switch-user` herkese açık (demo amaçlı, Ömer'in kodu).
- FR-01'in tam araması (anahtar kelime, kategori, tarih, fiyat) yok; Q-08 sayfası yalnızca
  şehir/ilçe filtreliyor.
- Admin görünümündeki satış paneli (`sales_dashboard(None)`) 10 kat veride ~1.800 ms;
  çözüm önerisi `perf/README.md` içinde (Nagehan'ın sorgusu).
- Kullanıcı aramasında ad Türkçe kurallarla karşılaştırılır: İngilizce klavyeyle yazılan
  büyük `I` küçük `ı` sayılır, bu yüzden "Ilker" araması "İlker"i bulmaz ("ilker" bulur).
- `templates/users/admin.html` görsel olarak sade; Figma `kullanicilar` çerçevesine
  göre yeniden yazılacak.

## 8. Git

- Dal: `furkan/admin-users-nfr07` (taban: `origin/main` @ `448a4cd`, PR #24 birleşmesi)
- Commit'ler: `git log --oneline origin/main..furkan/admin-users-nfr07`
- Yazar: `itu-itis-unutan23 <unutan23@itu.edu.tr>`
- Birleştirme sırası önerisi: önce bu dal, sonra `furkan/figma-integration` main'in
  üstüne alınır. Tek çakışma beklenen yer `templates/base.html`'deki `Users` linki:
  yeni menüye `url_for('admin_users.list_page')` olarak eklenmeli.
- Neon'da birleştirmeden sonra bir kez `python db.py` (veya `init_db()`) çalıştırılmalı;
  indeksler `IF NOT EXISTS` olduğu için tekrar çalıştırmak güvenli.
