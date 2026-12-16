# 🇧🇾 Amnezia Tunneling BY — белорусские сайты в обход VPN

[![Daily Build](https://github.com/vibpm/amnezia-tunneling-by/actions/workflows/daily-build.yml/badge.svg)](https://github.com/vibpm/amnezia-tunneling-by/actions/workflows/daily-build.yml)
[![PR Validate](https://github.com/vibpm/amnezia-tunneling-by/actions/workflows/pr-validate.yml/badge.svg)](https://github.com/vibpm/amnezia-tunneling-by/actions/workflows/pr-validate.yml)
[![Updated](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fgithub.com%2Fvibpm%2Famnezia-tunneling-by%2Freleases%2Fdownload%2Flatest%2Fstats.json&query=%24.generated_at_utc&label=updated&color=brightgreen)](https://github.com/vibpm/amnezia-tunneling-by/releases/tag/latest)
[![Routes](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fgithub.com%2Fvibpm%2Famnezia-tunneling-by%2Freleases%2Fdownload%2Flatest%2Fstats.json&query=%24.final_routes&label=routes&suffix=%20%2F%20480&color=blue)](https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/stats.json)

Автоматически обновляемый, детерминированный список маршрутов для **раздельного туннелирования (split tunneling)** в **AmneziaVPN / AmneziaWG** (а также Xray, sing-box и роутеров): белорусские сайты (`.by`, `.бел`, банки, ЕРИП, госсервисы, маркетплейсы) работают напрямую через вашего провайдера, а весь остальной трафик идёт через VPN.

В отличие от огромного российского сегмента (**12 800+** подсетей) в [amnezia-tunneling-ru](https://github.com/lib4u/amnezia-tunneling-ru), весь белорусский IPv4-пул после агрегации занимает порядка **~110 базовых блоков** (Tier 0). Вместе с внешними/CDN `/32` из каталога итоговый список обычно около **~125–150 маршрутов** при жёстком потолке **`≤ 480`**. Поэтому один и тот же объём стабильно работает и на ПК, и на смартфонах (для iPhone/iPad нужен отдельный JSON-формат — см. ниже).

---

## 📥 Скачать

Готовые списки ежедневно (около **04:00 UTC**) собираются в GitHub Actions и публикуются в релизе [`latest`](https://github.com/vibpm/amnezia-tunneling-by/releases/tag/latest):

| Файл | Что внутри | Кому подходит | Ссылка |
|---|---|---|---|
| **`amnezia-by-desktop.json`** | Все BY GeoIP-подсети + `/32` IP внешних/CDN белорусских сервисов | **Windows, macOS, Linux, Android** *(основной вариант)* | [Скачать](https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/amnezia-by-desktop.json) |
| **`amnezia-by-ios.json`** | Тот же набор маршрутов в формате `by-XXXX.invalid` + поле `ip` | **iPhone / iPad (клиент AmneziaVPN 5.x)** — обход бага с обрезкой CIDR в `hostname` | [Скачать](https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/amnezia-by-ios.json) |
| **`amnezia-by-cidr-only.json`** | Только базовые белорусские IPv4-подсети (~110), без внешних CDN `/32` | Максимально «вечный» список без обновлений из‑за ротации CDN | [Скачать](https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/amnezia-by-cidr-only.json) |

### Вспомогательные списки (для роутеров, Xray, sing-box, AdGuard)

| Файл | Назначение | Ссылка |
|---|---|---|
| **`by-cidr.txt`** | Итоговые маршруты построчно, всегда с маской (`/32` и `/XX`) | [Скачать](https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/by-cidr.txt) |
| **`by-domains.txt`** | Домены каталога построчно (в Punycode, `.бел` → `xn--90ais`) | [Скачать](https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/by-domains.txt) |
| **`stats.json`** | Метрики последней сборки, счётчики тиров и SHA-256 файлов | [Открыть](https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/stats.json) |

**Постоянные прямые ссылки:**

```text
https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/amnezia-by-desktop.json
https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/amnezia-by-ios.json
https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/amnezia-by-cidr-only.json
```

> 💡 **Почему в JSON только IP/CIDR, а не домены:** в AmneziaVPN доменные правила из импортированного JSON резолвятся ненадёжно и не переобновляются автоматически. Списки на базе IPv4/CIDR работают предсказуемо и без сбоев DNS.
>
> ⚠️ **Про CDN и периодическое обновление:** если белорусский сайт стоит за Cloudflare / AWS / Fastly и т.п., его `/32` периодически ротируются. Релиз `latest` обновляется каждый день, но клиент AmneziaVPN **не** подтягивает JSON по ссылке сам — при сбое CDN-сайта скачайте свежий файл и переимпортируйте. Не хотите зависеть от ротации — берите `amnezia-by-cidr-only.json`.

---

## 🚀 Зачем это нужно?

Раздельное туннелирование делит интернет-трафик на два потока:

* **Зарубежные сервисы** (YouTube, соцсети, AI-инструменты, медиа) идут через зашифрованный туннель вашего VPN.
* **Белорусские сервисы** идут напрямую через домашнего или мобильного оператора, минуя VPN.

Что это даёт на практике:

* 🏦 **Банки и ЕРИП работают без сбоев** — меньше капч, «подозрительных входов» из другой страны и блокировок платежей.
* 🏛️ **Государственные порталы доступны сразу** — сайты `.gov.by` и сервисы с гео-ограничением видят ваш обычный белорусский адрес.
* ⚡ **Полная скорость на локальных ресурсах** — маркетплейсы, карты, доставка и стриминг без лишнего крюка через Европу или США.
* 💾 **Экономия трафика VPS** — локальный трафик не нагружает VPN-сервер.
* 🔕 **Включил и забыл** — не нужно постоянно включать/выключать VPN ради оплаты коммуналки или заказа доставки.

---

## 📦 Что внутри

В основе списка — **весь белорусский сегмент IPv4** (агрегированные GeoIP-блоки провайдеров вроде Белтелекома, МТС, А1, life:), beCloud, hoster.by и др. — порядка **~110** префиксов после `collapse_addresses()`). Сверху — кураторский каталог [`data/services/`](data/services/) только для ресурсов, чьи IP лежат **вне** Tier 0 (зарубежный хостинг или CDN):

| Категория | Примеры сервисов в каталоге |
|---|---|
| 🏦 **Банки и финансы** | Беларусбанк, Приорбанк, Альфа-Банк, МТБанк, Сбер Банк, ВТБ, Белинвестбанк, БНБ, Дабрабыт, bePaid, WebPay, НБРБ |
| 🏛️ **Государство и ЕРИП** | `gov.by`, `portal.gov.by`, ЕРИП (`raschet.by`), Налоговая (`nalog.gov.by`), `pravo.by`, Белпочта, Таможня, МВД, Минобразования |
| 🛒 **Маркетплейсы и доставка** | Onliner, Kufar, 21vek, Wildberries, Ozon, OZ.by, Е-доставка, Евроопт, Av.by, Realt.by, Rabota.by, 5 элемент, 7745 |
| 📱 **Телеком и хостинг** | Белтелеком, МТС, А1, life:), Космос Телеком, UNET, hoster.by, ActiveCloud |
| 🚆 **Транспорт и сервисы** | БЖД (`rw.by`, `pass.rw.by`), Белавиа, Минсктранс, Ticketpro, Kvitki, Relax.by, 103.by, Tabletka.by, Gismeteo.by |
| 📰 **СМИ и медиа** | БЕЛТА, СБ, ОНТ, СТВ, Белтелерадиокомпания (`tvr.by`), Smartpress, Tochka.by, Office Life, Myfin.by |

> ℹ️ В [`data/services/other.yaml`](data/services/other.yaml) также есть, например, `yandex.by`, `google.by`. Если какой‑то из них хотите **оставить внутри VPN**, уберите домен из каталога или добавьте в [`config/blacklist.yaml`](config/blacklist.yaml) и пересоберите / дождитесь daily release.

---

## 🛠️ Как подключить в Amnezia VPN (1 минута)

1. Скачайте подходящий файл:
   * для **Windows / macOS / Linux / Android** → [`amnezia-by-desktop.json`](https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/amnezia-by-desktop.json)
   * для **iPhone / iPad (AmneziaVPN 5.x)** → [`amnezia-by-ios.json`](https://github.com/vibpm/amnezia-tunneling-by/releases/download/latest/amnezia-by-ios.json)
2. Откройте **AmneziaVPN** и перейдите в **Настройки (⚙️) → Подключение**.
3. Откройте **Раздельное туннелирование сайтов** (*Site-based split tunneling*).
4. Выберите режим: **«Адреса из списка НЕ должны использовать VPN»** (*Addresses from the list should not be accessed via VPN*).
5. Нажмите **⋮** (три точки) в правом верхнем углу → **Импорт** → выберите скачанный JSON-файл.
6. Сохраните настройки и переподключитесь к VPN.

Готово: белорусские сайты открываются напрямую, весь остальной интернет идёт через VPN.

---

## 👨‍👩‍👧 Для администраторов: раздать настройки семье и друзьям

Не обязательно настраивать импорт на каждом телефоне и ноутбуке вручную:

1. Настройте раздельное туннелирование у себя по инструкции выше.
2. В настройках подключения выберите **Поделиться подключением** (*Share connection*).
3. Сгенерируйте `.vpn`-файл или QR-код — таблица раздельного туннелирования сохранится внутри конфига.

Для iPhone/iPad лучше раздавать профиль, собранный после импорта **`amnezia-by-ios.json`** (не desktop-формата).

---

## ⚙️ Как устроена сборка и почему это безопасно

Приоритеты проекта: **`Precision` (никакого ложного байпаса чужих сайтов) `> Route Budget (≤ 480) > CDN Freshness`**.

1. **Единый базовый слой (Tier 0):** ежедневно загружаются агрегированные BY IPv4-сети из [`ipverse/country-ip-blocks`](https://github.com/ipverse/country-ip-blocks) (fallback — `ipdeny.com`). Неглобальные адреса отбрасываются; исключения из `config/blacklist.yaml` вырезаются через `address_exclude()` (или целый блок снимается, если он полностью покрыт blacklist).
2. **Точечные исключения из каталога (Tier 1 и Tier 2):** домены из `data/services/*.yaml` резолвятся через публичные DNS (`1.1.1.1`, `8.8.8.8`, `9.9.9.9`). Всё, что уже покрыто Tier 0, отбрасывается (`filter_contained`) — без дублей.
3. **Защита от утечки CDN/облаков (`asn.py` + `config/cdn_asn.yaml`):** IP из shared CDN/облака (Cloudflare, AWS, Akamai, Fastly, Hetzner и др.) **никогда** не расширяются до `/24–/20` — в Tier 2 попадает строго `/32`, причём при `cache_ttl_days_cdn: 0` такие адреса **не** читаются и **не** пишутся в `.cache/dns_cache.json`. Для тяжёлых сайтов в каталоге можно задать `pin_cdn_ips: false`: CDN `/32` не займут бюджет, а домен останется в `by-domains.txt`.
4. **Контроль лимита для Windows (`≤ 480`):** клиент AmneziaVPN на Windows деградирует при **> 500** маршрутах (`wcmSvc`). Если после `collapse_addresses()` список > 480, выполняется детерминированное усечение: сначала кандидаты **Tier 2**, затем **Tier 1**, внутри тира — `priority: low → medium → high`. Внутри каждого бакета — **два прохода** (сначала удаления, которые реально уменьшают `len(collapsed)`, затем безусловные). **Tier 0 не усекается**.
5. **Формат экспорта:** в JSON одиночные хосты (`/32`) — без маски (`"104.21.45.12"`), сети — с маской (`"178.124.128.0/17"`). В `by-cidr.txt` маска всегда есть. Файл `amnezia-by-domains.json` **не создаётся**.

---

## 🧑‍💻 Локальная сборка (для разработчиков)

Требуется **Python 3.12+**:

```bash
pip install -e ".[dev]"
amnezia-by validate             # полная проверка каталога (скачает iptoasn при необходимости)
amnezia-by validate --skip-asn  # быстрая оффлайн-проверка YAML
amnezia-by build                # сборка всех артефактов в dist/
amnezia-by stats                # сводка из dist/stats.json
```

Полезные флаги `build`:

* `--strict` — ошибка вместо усечения при переполнении лимита `480`;
* `--resolvers 1.1.1.1 --resolvers 8.8.8.8` — переопределить DNS-резолверы;
* `--no-cache` — игнорировать и не обновлять `.cache/`;
* `--output-dir PATH` — каталог вывода (по умолчанию `dist`).

<details>
<summary>Структура выходных файлов и исходников</summary>

```text
dist/
├── amnezia-by-desktop.json
├── amnezia-by-ios.json
├── amnezia-by-cidr-only.json
├── stats.json
└── extra/
    ├── by-cidr.txt
    └── by-domains.txt
```

Файлы `dist/` и кэш `.cache/` в Git не коммитятся.

</details>

---

## 🤝 Как помочь проекту

Если белорусский сервис не открывается напрямую с включённым VPN (часто — зарубежный хостинг/CDN, которого ещё нет в каталоге):

1. Откройте **Pull Request** с доменом в нужном файле [`data/services/`](data/services/) — CI проверит схему, уникальность доменов и запрет `extra_cidrs` на CDN ASN.
2. Или создайте **Issue** со ссылкой на сервис.
3. Поставьте ⭐ репозиторию — так список проще найдут другие пользователи из Беларуси.

---

<sub>Ключевые слова: Amnezia VPN раздельное туннелирование Беларусь, split tunneling Amnezia BY, список белорусских сайтов для VPN, обход VPN Беларусь, ЕРИП Беларусбанк через VPN, AmneziaWG настройка BY, json список сайтов amnezia belarus, amnezia-by-ios.json.</sub>
