# SPEC.md: `amnezia-tunneling-by`

## 1. Цель проекта

**`amnezia-tunneling-by`** — детерминированный генератор списков раздельного туннелирования для клиентов **AmneziaVPN / AmneziaWG** (а также raw-списков для роутеров и Xray/sing-box), обеспечивающий прямой доступ (в обход VPN) к белорусскому сегменту интернета (`.by`, `.бел` и зарубежно-размещённым белорусским сервисам).

---

## 2. Архитектурные инварианты и приоритеты

Порядок приоритетов при любых конфликтах:
**`Precision (запрет ложного байпаса чужих сайтов) > Route Budget (<= 480) > CDN Freshness`**.

1. **Единый источник истины (No Dual-Truth):**
   - **Базовый слой (Tier 0):** агрегированные IPv4-блоки Беларуси (`ipverse`, fallback `ipdeny`).
   - **Слой исключений (Catalog):** YAML-каталог сервисов используется *только* для выявления белорусских ресурсов, чьи IP лежат вне Tier 0 (внешний хостинг или CDN).
2. **Точность важнее сжатия (No Auto-Supernetting):**
   - Запрещено расширять адресное множество (добавлять неразрешённые соседние IP через `/24–/20` эвристики); разрешена только точная безадресная агрегация без расширения покрытия (`ipaddress.collapse_addresses()`).
   - Все автоматически обнаруженные внешние хосты добавляются строго как `/32` (с лимитом `max_ips_per_domain: 4`).
   - Единственный способ добавить внешний CIDR шире `/32` — поле `extra_cidrs` в YAML после ручной проверки владельца, причём `asn.py` **запрещает** `extra_cidrs`, пересекающиеся с CDN/облачными ASN из `config/cdn_asn.yaml`.
3. **Платформенный сплит на этапе сериализации:**
   - Билдер рассчитывает **единый** набор маршрутов объёмом `<= 480` (порог, после которого в Windows-клиенте AmneziaVPN срабатывает баг `wcmSvc` / деградация >500 маршрутов).
   - На этапе экспорта этот набор сериализуется в два целевых формата: для Desktop/Android (`amnezia-by-desktop.json`) и для iOS 5.x (`amnezia-by-ios.json`, обход бага обрезки CIDR в поле `"hostname"`).
4. **Отказ от клиентского DNS-резолвинга в JSON:**
   - Из-за нестабильного резолвинга доменов при импорте JSON в AmneziaVPN основные JSON-артефакты содержат **только IP/CIDR**.
   - Файл доменов выпускается только как текстовый вспомогательный артефакт `dist/extra/by-domains.txt` (для Xray/sing-box/AdGuard).
5. **Политика чистого Git (Anti-Churn):**
   - Сгенерированные артефакты (`dist/`) и кэши (`.cache/`) **не коммитятся** в репозиторий и находятся в `.gitignore`.
   - Единственная точка публикации `dist/` — GitHub Release с тегом `latest`.
   - Кэш `iptoasn` и DNS-кэш сохраняются между запусками CI через `actions/cache`.

---

## 3. Схемы конфигураций и каталога

### 3.1. Каталог сервисов (`data/services/*.yaml`)
Файлы: `banks.yaml`, `gov.yaml`, `marketplaces.yaml`, `telecom.yaml`, `transport.yaml`, `media.yaml`, `other.yaml`.

Схема записи (`ServiceEntry` в Pydantic v2):
```yaml
- id: belarusbank              # обязательный уникальный slug [a-z0-9_-]+
  name: Беларусбанк            # обязательное человекочитаемое имя
  category: banks              # обязательная категория, совпадает с именем файла
  priority: high               # high | medium | low (default: medium)
  pin_cdn_ips: true            # true | false (default: true). При false IP из shared CDN не попадают в маршруты
  domains:                     # минимум 1 домен (поддерживается Unicode .бел -> Punycode xn--90ais)
    - belarusbank.by
    - ibank.belarusbank.by
  extra_cidrs: []              # опционально: вручную проверенные внешние CIDR (запрещены, если принадлежат CDN ASN)
  extra_ips: []                # опционально: вручную зафиксированные /32 IP (например, для GeoDNS из РБ)
  notes: "Государственный банк РБ"
```

### 3.2. Семантика `pin_cdn_ips` и `priority`
* **`pin_cdn_ips: true` (по умолчанию):** если резолвленный IP принадлежит ASN из `config/cdn_asn.yaml`, его `/32` добавляется в `Tier 2`.
* **`pin_cdn_ips: false`:** если резолвленный IP принадлежит ASN из `config/cdn_asn.yaml`, он **не добавляется** в IP-маршруты (используется для тяжёлых сайтов с частой ротацией CDN, чтобы не тратить бюджет; домен остаётся в `dist/extra/by-domains.txt`). IP, не принадлежащие CDN ASN, по-прежнему попадают в `Tier 1`.
* **`priority`:** определяет порядок отсечения маршрутов при превышении бюджета `480` (см. §4.4).

### 3.3. Поведение `config/blacklist.yaml`
`blacklist.yaml` содержит `domains` (исключаются из резолвинга каталога) и `cidrs` (bogon-сети + пользовательские IP/подсети, которые должны идти через VPN):
* **Внешние IP (из DNS или `extra_ips`/`extra_cidrs`):** любое пересечение с `blacklist.cidrs` немедленно отбрасывается.
* **Пересечение с Tier 0 (Base BY CIDRs):**
  * При обработке пары `(by_net, bl_net)`, где `by_net.overlaps(bl_net)`:
    1. `by_net == bl_net` или `by_net.subnet_of(bl_net)` → `by_net` полностью исключается.
    2. `bl_net.subnet_of(by_net)` → из `by_net` вырезается подсеть через `list(by_net.address_exclude(bl_net))`.
    3. Иной частичный overlap (математически невозможный для валидных IPv4 CIDR) → явный `raise ValueError(...)` как защитный инвариант валидатора.
  * Полученные фрагменты остаются в `Tier 0` и учитываются в лимите `480` (если дробление выводит `Tier 0` за `480`, сборка завершается ошибкой с пояснением).

---

## 4. Пайплайн сборки (5 этапов)

### Этап 1. Загрузка Tier 0 (Base BY GeoIP)
* Основной URL: `https://raw.githubusercontent.com/ipverse/country-ip-blocks/master/country/by/ipv4-aggregated.txt`
* Fallback URL: `https://www.ipdeny.com/ipblocks/data/aggregated/by-aggregated.zone` (используется при сетевой ошибке основного источника или при числе префиксов `< 50`).
* Парсинг в `IPv4Network`, применение `blacklist.cidrs` (включая ветки overlap из §3.3), первичная агрегация `collapse_addresses()`.
* Проверка инварианта: если `len(tier0_networks) > max_routes (480)` — немедленный fail сборки.

### Этап 2. Загрузка каталога и ASN-базы
* Чтение всех `data/services/*.yaml`, валидация Pydantic-схемой, проверка глобальной уникальности `id` и доменов (после Punycode-нормализации `.бел` → `xn--90ais`).
* Исключение доменов из `blacklist.domains`.
* Загрузка `ip2asn-v4-u32.tsv.gz` в `.cache/` (TTL кэша 24 ч), построение индекса для `O(log N)` бинарного поиска (`bisect_right`).
* Валидация всех `extra_cidrs` из YAML через `asn.lookup()`: если `extra_cidrs` пересекает любой ASN из `config/cdn_asn.yaml` — **fail validation**.

### Этап 3. DNS-резолвинг и кэширование
* Параллельный опрос публичных резолверов (`1.1.1.1`, `8.8.8.8`, `9.9.9.9`) для `A`-записей каждого домена.
* Кэширование `.cache/dns_cache.json` разделяется по результатам `asn.lookup(ip)`:
  * Для IP вне `shared_cloud_or_cdn` (потенциальный `Tier 1`): применяется `cache_ttl_days_dedicated: 7` (защита от временных сбоев DNS). Слияние свежих ответов с кэшем; записи старше TTL удаляются.
  * Для IP внутри `shared_cloud_or_cdn` (потенциальный `Tier 2` CDN): применяется `cache_ttl_days_cdn: 0`. При `cache_ttl_days_cdn: 0` CDN-IP **запрещено читать и писать** в `.cache/dns_cache.json` — используется только свежий DNS текущего прогона (чтобы не тащить вчерашние CDN IP на чужие сайты). Допустимый максимум `cache_ttl_days_cdn` в конфиге: `<= 1`.
* Ограничение числа IP на один домен: `max_ips_per_domain: 4` (сортировка по свежести `last_seen_utc` DESC, затем по IP ASC).

### Этап 4. Классификация, фильтрация вложенности и Hard Cap Policy
Для каждого внешнего IP (из DNS, `extra_ips`) и `extra_cidrs`:
1. Фильтр валидности (`ip.is_global` и отсутствие пересечений с `blacklist.cidrs`).
2. **Явный `filter_contained()`:** если IP/подсеть уже является подсетью (`subnet_of`) любого CIDR из `Tier 0` — **пропустить** (уже покрыто базовым BY CIDR).
3. **ASN-классификация (`asn.py`):**
   * `asn in shared_cloud_or_cdn`:
     * если `pin_cdn_ips == False` → **DROP** (`stats.dropped_cdn_unpinned += 1`);
     * если `pin_cdn_ips == True` → добавить `/32` в **`Tier 2`**.
   * `asn not in shared_cloud_or_cdn`:
     * если `country == "BY"` → добавить `/32` в **`Tier 1`**, логировать `WARNING` (BY-сеть отсутствует в GeoIP-источнике), увеличить `stats.by_missing_geoip += 1`;
     * иначе → добавить `/32` в **`Tier 1`** (`stats.external_dedicated += 1`).
4. При конфликте одного IP между несколькими сервисами разных тиров/приоритетов сохраняется **наивысший** тир и наивысший приоритет (`Tier 1 > Tier 2`, `high > medium > low`).
5. **Hard Cap Policy (`max_routes = 480`):**
   * До финального сжатия поддерживаются раздельные неагрегированные множества источников с метаданными:
     * `tier0_nets`: `set[IPv4Network]` (неприкосновенный слой);
     * `tier1_items`: список `RouteItem(network, priority, service_id)` (`non-CDN /32` и `extra_cidrs`);
     * `tier2_items`: список `RouteItem(network, priority, service_id)` (`CDN /32`).
   * Начальная проверка: `collapsed = list(collapse_addresses([*tier0_nets, *(x.network for x in tier1_items), *(x.network for x in tier2_items)]))`.
   * Если `len(collapsed) > 480`:
     * При `--strict` → немедленный fail сборки.
     * Иначе выполняется детерминированный цикл усечения. Порядок бакетов удаления:
       1) сначала кандидаты из `tier2_items` в порядке `priority: low → medium → high`;
       2) затем (если всё ещё > 480) кандидаты из `tier1_items` в порядке `priority: low → medium → high`.
       Внутри одной пары `(tier, priority)` порядок кандидатов детерминирован: по `(service_id, int(network.network_address))` ASC; удаление с конца отсортированного списка.
     * **Политика коммита удаления (внутри бакета):** два прохода:
       1. Сначала пробовать кандидатов, для которых после пробного удаления `new_len < old_len` — коммитить такие удаления.
       2. Если после прохода по бакету всё ещё `len(collapsed) > 480` и в бакете остались кандидаты — **безусловно** удалять следующих кандидатов того же бакета (даже если `new_len > old_len`), чтобы не застрять на граничном кейсе смешения Tier 1/Tier 2 в одном агрегате и не перескакивать преждевременно на более высокий приоритет / Tier 1.
     * После каждого закоммиченного удаления заново: `collapsed = list(collapse_addresses(tier0_nets + остаток_tier1 + остаток_tier2))` до `len(collapsed) <= 480`. `tier0_nets` не усекается никогда. Сходимость гарантирована, т.к. `len(collapse(tier0_nets)) <= 480`.
   * В `stats.json` фиксируются `truncated: true`, `trimmed_count` и список усечённых `(service_id, cidr)`.
6. **Финальная проверка инвариантов:**
   * Финальный вызов `filter_contained()` + `collapse_addresses()`.
   * Assert: в итоговом списке нет ни одной пары `(a, b)`, где `a != b` и `a.subnet_of(b)`.
   * Assert: `len(final_routes) <= 480`.

### Этап 5. Экспорт артефактов (`dist/`)
Все записи сортируются детерминированно по `(int(network.network_address), network.prefixlen)`.

**Жёсткое правило форматирования одиночного IP в JSON:**
* Если `prefixlen == 32`: строка **без маски** (например, `"104.21.45.12"`).
* Если `prefixlen < 32`: строка **в CIDR-нотации** (например, `"178.124.128.0/17"`).

Выходные файлы:
1. `dist/amnezia-by-desktop.json` *(Desktop / Android)*:
   ```json
   [
     {"hostname": "104.21.45.12", "ip": ""},
     {"hostname": "178.124.128.0/17", "ip": ""}
   ]
   ```
2. `dist/amnezia-by-ios.json` *(iOS 5.x workaround)*:
   ```json
   [
     {"hostname": "by-0001.invalid", "ip": "104.21.45.12"},
     {"hostname": "by-0002.invalid", "ip": "178.124.128.0/17"}
   ]
   ```
3. `dist/amnezia-by-cidr-only.json` *(только Tier 0 в Desktop-формате — максимально стабильный список без CDN)*.
4. `dist/extra/by-cidr.txt` *(итоговые маршруты построчно, всегда с маской `/XX` и `/32`)*.
5. `dist/extra/by-domains.txt` *(все нормализованные домены из каталога построчно, в Punycode)*.
6. `dist/stats.json` *(дата UTC, счётчики Tier 0/1/2, `by_missing_geoip`, `dropped_cdn_unpinned`, `truncated`, итоговое число маршрутов, SHA-256 файлов артефактов кроме самого `stats.json`)*.

---

## 5. Структура репозитория

```text
amnezia-tunneling-by/
├── .cursor/rules/
│   ├── 00-project.mdc
│   ├── 10-data-and-config.mdc
│   └── 20-tests.mdc
├── .gitignore                    # игнорирует .cache/, dist/, .venv/
├── SPEC.md
├── pyproject.toml
├── README.md
├── config/
│   ├── settings.yaml
│   ├── cdn_asn.yaml
│   └── blacklist.yaml
├── data/
│   └── services/
│       ├── banks.yaml
│       ├── gov.yaml
│       ├── marketplaces.yaml
│       ├── telecom.yaml
│       ├── transport.yaml
│       ├── media.yaml
│       └── other.yaml
├── src/amnezia_by/
│   ├── __init__.py
│   ├── models.py
│   ├── config.py
│   ├── geoip.py
│   ├── catalog.py
│   ├── asn.py
│   ├── resolver.py
│   ├── builder.py
│   ├── exporter.py
│   └── cli.py                    # команды: validate, build, stats
├── tests/
│   ├── test_catalog.py
│   ├── test_asn.py
│   ├── test_builder.py
│   └── test_exporter.py
└── .github/workflows/
    ├── pr-validate.yml           # ruff, pytest, amnezia-by validate
    └── daily-build.yml           # cron 04:00 UTC -> build -> GitHub Release `latest` (без коммитов в main)
```

---

## 6. Стек технологий

* Язык: Python 3.12+
* Управление зависимостями: `uv` (или pip + `pyproject.toml`)
* Библиотеки: `httpx`, `dnspython`, `pyyaml`, `pydantic` v2, `typer`
* Качество: `ruff`, `pytest` (оффлайн-моки DNS/HTTP)

Ключевые настройки кэша в `config/settings.yaml`:
```yaml
dns:
  resolvers:
    - "1.1.1.1"
    - "8.8.8.8"
    - "9.9.9.9"
  max_ips_per_domain: 4
  cache_ttl_days_dedicated: 7
  cache_ttl_days_cdn: 0          # 0 = запрет read/write CDN IP в dns_cache; максимум <= 1
cache:
  dir: ".cache"
  dns_cache_file: ".cache/dns_cache.json"
  iptoasn_file: ".cache/ip2asn-v4-u32.tsv.gz"
  iptoasn_ttl_hours: 24
limits:
  max_routes: 480
  strict_limit: false
```

---

## 7. Начальное наполнение каталога (Seed Data)

В первой версии каталога `data/services/` предусмотреть минимум 50–70 ключевых белорусских сервисов (в первую очередь для отлова внешних CDN):

* **Государственные и ЕРИП:** `gov.by`, `portal.gov.by`, `nalog.gov.by`, `pravo.by`, `raschet.by`, `belpost.by`, `customs.gov.by`, `mvd.gov.by`, `edu.by`, `president.gov.by`.
* **Банки и финансы:** `belarusbank.by`, `priorbank.by`, `alfabank.by`, `mtbank.by`, `sber-bank.by`, `vtb.by`, `belinvestbank.by`, `bnb.by`, `dabrabyt.by`, `paritetbank.by`, `belveb.by`, `bsb.by`, `bepaid.by`, `webpay.by`, `nbrb.by`.
* **Маркетплейсы / классифайды:** `onliner.by`, `kufar.by`, `21vek.by`, `wildberries.by`, `ozon.by`, `oz.by`, `e-dostavka.by`, `edostavka.by`, `evroopt.by`, `deal.by`, `av.by`, `realt.by`, `rabota.by`, `7745.by`, `5element.by`, `sila.by`, `amd.by`.
* **Телеком:** `beltelecom.by`, `mts.by`, `a1.by`, `life.com.by`, `cosmos-telecom.by`, `unet.by`, `hoster.by`, `active.by`.
* **Транспорт / сервисы:** `rw.by`, `pass.rw.by`, `belavia.by`, `minsktrans.by`, `ticketpro.by`, `kvitki.by`, `relax.by`, `103.by`, `tabletka.by`, `gismeteo.by`.
* **СМИ:** `belta.by`, `sb.by`, `ont.by`, `ctv.by`, `tvr.by`, `smartpress.by`, `tochka.by`, `office-life.media`, `myfin.by`.

Многие из этих сайтов уже лежат внутри белорусских IP-блоков; пайплайн отсеет дубликаты и добавит сверх Tier 0 только внешние/CDN адреса.

---

## 8. Критерии приёмки (Definition of Done)

1. `amnezia-by validate` проверяет все `data/services/*.yaml`, находит дубликаты доменов (включая `.бел` / `xn--90ais` коллизии) и отклоняет `extra_cidrs`, попадающие в `cdn_asn.yaml`.
2. `amnezia-by build` генерирует все 6 артефактов в `dist/` детерминированно (повторный запуск на неизменных входных данных даёт побайтно идентичные JSON/TXT-файлы, кроме timestamp в `stats.json`).
3. Во всех JSON-артефактах отсутствуют пары `(a, b)`, где одна сеть является подсетью другой (`filter_contained()` + `collapse_addresses()`).
4. Итоговое число маршрутов в `amnezia-by-desktop.json` и `amnezia-by-ios.json` строго `<= 480` (проверено тестом на синтетическом переполнении `> 500` с отсечением по `Tier 2 → Tier 1` и `low → medium → high`).
5. Обязательный тест: при смежных `/32` из `Tier 1` и `Tier 2`, образующих один агрегат, усечение снимает именно `Tier 2`, а не «слитый блок» как атом; граничный кейс с временным ростом `len(collapsed)` после удаления одного Tier 2 всё равно дожимается безусловным проходом бакета.
6. Для IP из `blacklist.yaml`, лежащего внутри Tier 0, `address_exclude()` корректно вырезает дыру в родительском BY CIDR (проверено юнит-тестом).
7. Формат одиночных `/32` строго соблюдён: без `/32` в JSON, с `/32` в `dist/extra/by-cidr.txt`.
8. При `cache_ttl_days_cdn: 0` CDN-IP не читаются и не пишутся в `.cache/dns_cache.json` (проверено юнит-тестом resolver/cache).
9. Все тесты (`pytest`) и линтер (`ruff check`) проходят полностью оффлайн.

---

## 9. Порядок реализации в Cursor

1. Каркас: структура проекта, `pyproject.toml`, `config/`, Pydantic-модели, seed `data/services/*.yaml`, `.gitignore`, `.cursor/rules/`.
2. Ядро: `geoip.py`, `catalog.py`, `resolver.py`, `asn.py`, `builder.py` + оффлайн-тесты (включая смежные Tier 1/2 и CDN cache TTL=0).
3. Экспорт/CI: `exporter.py`, `cli.py`, `README.md`, `.github/workflows/pr-validate.yml`, `daily-build.yml`.
