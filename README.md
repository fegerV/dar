# Дарагент (DarAgent)

Сервис персональных видеопоздравлений: FastAPI + Celery backend, Next.js web-app и Android-клиент (Kotlin/Compose).
Цель первого релиза — один сквозной сценарий **Lite**: получатель → фото → сценарий → бесплатное право или оплата → воспроизводимый ролик ~6 сек → ссылка получателю без учётной записи.

## Стек

- **Backend**: Python 3.11, FastAPI, SQLAlchemy 2 (asyncpg), Alembic, Celery (Redis), MinIO/S3-совместимое хранилище, ffmpeg/ffprobe.
- **Web**: Next.js 14 (App Router), React 18, TypeScript.
- **Android**: Kotlin, Jetpack Compose, Retrofit + Moshi, Hilt, Gradle.
- **Инфраструктура**: PostgreSQL 16, Redis 7, MinIO.

## Быстрый старт

```bash
cp backend/.env.example .env              # переменные для интерполяции docker compose
cp backend/.env.example backend/.env      # переменные окружения бэкенда
# заполните в .env обязательные пароли и секреты
docker compose up --build -d
```

`docker compose up` сначала выполняет одноразовый сервис `migrate` (`alembic upgrade head`), затем поднимает API, воркер и beat. Проверка готовности: `curl http://localhost:8000/health/detailed`.

Порты PostgreSQL, Redis, MinIO, Prometheus, Grafana и cAdvisor привязаны только к `127.0.0.1`. Пароли обязательны (синтаксис `${VAR:?}`): `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `MINIO_SECRET_KEY`, `GRAFANA_ADMIN_PASSWORD`.

Переменные, обязательные для production: `APP_SECRET_KEY`, `JWT_SECRET_KEY`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `YOOKASSA_SHOP_ID`, `YOOKASSA_SECRET_KEY`, `DATABASE_URL`.

### Генерация видео

Основной путь — `POST /api/v1/generations/projects/{project_id}`. Провайдер видео настраивается в админке (`ai_providers`, тип `video`) или переменной `VIDEO_PROVIDER_NAME`. Без настроенного провайдера старт блокируется явной ошибкой. Тестовый адаптер включается только вне production флагом `ALLOW_TEST_VIDEO_ADAPTER=true`.

Создание задания, резерв права на генерацию и идемпотентный ключ (`idempotency_key`) привязаны к одной операции: повторный запрос и повторная доставка задачи переиспользуют результат, а сбой Redis после коммита оставляет восстанавливаемое задание. `completed` выставляется только после валидации воспроизводимого MP4 через `ffprobe`, обязательных этапов и записи в хранилище; превью формируется после появления видео. Ключи объектов сохраняются, подписанные ссылки обновляются при выдаче. Отмена и окончательная ошибка возвращают резерв по правилам продукта.

### Оплата, бонусы и ЮKassa

Checkout сведён в один сервис: суммы хранятся через `Decimal`/копейки, повторные запросы привязаны к стабильному ключу операции (`UniqueConstraint(user_id, idempotency_key)`), полная оплата бонусами проходит без обращения к ЮKassa. Конкурентные уведомления и повторы дают один финансовый эффект; событие с более ранним статусом не откатывает успешную оплату (`"paid"` — наивысший ранг).

Webhook: `POST /api/v1/payments/webhook/yookassa`. Источник определяется по IP-разрешённому списку (`YOOKASSA_WEBHOOK_ENFORCE_IP`, `YOOKASSA_WEBHOOK_ALLOWED_IPS`); перед изменением состояния платёж перепроверяется через API ЮKassa (id, сумма, валюта, статус). `X-Forwarded-For` учитывается только если источник входит в `TRUSTED_PROXY_IPS`.

### Выдача результата

Экран результата и отправки получают состояние и ссылку доставки от backend (`web-app/app/greeting/`). Публичная ссылка открывается без учётной записи; для HTML/Open Graph применяется безопасное шаблонирование и проверка URL, пароль защищённой ссылки передаётся POST-формой с `X-Requested-With`, а не в URL. Подписанные ссылки на файл обновляются при выдаче.

### Новые и важные настройки

| Переменная | Назначение |
| :--- | :--- |
| `VIDEO_PROVIDER_NAME`, `VIDEO_MODEL` | Активный видеопровайдер и модель для Lite |
| `VIDEO_REQUEST_TIMEOUT_SECONDS`, `VIDEO_POLL_TIMEOUT_SECONDS` | Таймауты запроса и ожидания провайдера |
| `ALLOW_TEST_VIDEO_ADAPTER` | Тестовый адаптер; **не включать в production** |
| `MAX_REGENERATIONS` | Лимит финальных генераций на оплаченный проект |
| `RATE_LIMIT_ENABLED` | Отключение rate limiter только для контролируемых нагрузочных тестов |
| `TRUSTED_PROXY_IPS` | CIDR доверенных прокси, которым разрешён `X-Forwarded-For` |
| `YOOKASSA_VERIFY_VIA_API` | Перепроверка webhook через API ЮKassa |
| `YOOKASSA_WEBHOOK_ENFORCE_IP`, `YOOKASSA_WEBHOOK_ALLOWED_IPS` | Аутентификация webhook по IP-списку ЮKassa |
| `STORAGE_SIGNED_URL_TTL_SECONDS` | Срок жизни подписанных ссылок на файлы |

Полный список — в [backend/.env.example](./backend/.env.example) и `app/core/config.py`.

## Миграции и целостность схемы

Цепочка миграций: `001_initial_schema` … `039_orm_foreign_keys` (единственный head). Ключевые последние миграции:

- `036_generation_idempotency` — устойчивый ключ идемпотентности генераций.
- `037_payment_idempotency_unique` — дедупликация и уникальный индекс `(user_id, idempotency_key)`.
- `038_updated_at_results_ledger` — недостающие `updated_at` в `ab_test_results` и `ledger_transactions`.
- `039_orm_foreign_keys` —FK `recipient_assets.asset_id → assets.id` и `lab_photos.scenario_code → lab_scenarios.code` с очисткой висячих ссылок.

`tests/test_schema_alignment.py` сверяет ORM-метаданные с оффлайн-DDL `alembic upgrade head --sql`: наличие и типы колонок, `nullable`, внешние ключи, уникальные ограничения/индексы и длину `revision` (≤32, колонка `alembic_version.version_num`).

## CI

Четыре воркфлоу на `main`: `CI`, `CI/CD Pipeline`, `Android CI`, `Android Build`. Пайплайн прогоняет `ruff`, `mypy`, `npm run lint`/`typecheck`/`build`, `pytest`, миграции на чистом PostgreSQL 16 + интеграционные тесты, Locust load test, сборку и публикацию Docker-образов и сборку Android (debug APK / release AAB).

## Локальная разработка

```bash
cd backend
pip install -e ".[dev]"
alembic upgrade head
python -m pytest -q
ruff check .
mypy app --ignore-missing-imports

cd ../web-app
npm ci
npm run lint
npm run typecheck
npm run build

cd ../android
./gradlew assembleDebug
```

OpenAPI генерируется приложением FastAPI: `GET /openapi.json` (Swagger UI — `/docs`). Это единственный источник контракта для web и Android; маршруты клиентов сверены с ним.

## Приёмка

Итоговые результаты проверок, перечень миграций, новых настроек, команд развёртывания и отдельный список проверок с внешними сервисами — в [ACCEPTANCE_REPORT.md](./ACCEPTANCE_REPORT.md).

## Тесты, требующие внешних сервисов

- `tests/integration/` — PostgreSQL, Redis (testcontainers/Docker).
- Проверка реального видеопровайдера и playback в чистом браузере — требует учётных данных провайдера и запущенного стека.
- Webhook ЮKassa — требует тестового магазина и публичного URL.
- Контрольный прогон сквозного сценария с реальным видеопровайдером и ЮKassa относится к приёмке релиза: учётные данные в репозиторий не включаются.
