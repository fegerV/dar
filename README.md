# Дарагент (DarAgent)

Сервис персональных видеопоздравлений: FastAPI + Celery backend, Next.js web-app и Android-клиент (Kotlin/Compose).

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

Основной путь — `POST /api/v1/generations/projects/{project_id}`. Провайдер видео настраивается в админке (`ai_providers`, тип `video`) или переменной `VIDEO_PROVIDER_NAME`. Без настроенного провайдера старт блокируется явной ошибкой. Тестовый адаптер включается только вне production флагом `ALLOW_TEST_VIDEO_ADAPTER=true`. Результат проходит проверку MP4 через `ffprobe`, хранятся ключи объектов, а подписанные ссылки обновляются при выдаче.

### ЮKassa

Webhook: `POST /api/v1/payments/webhook/yookassa`. Аутентификация по IP-разрешённому списку; перед изменением состояния платеж перепроверяется через API ЮKassa (id, сумма, валюта, статус). `X-Forwarded-For` учитывается только если источник входит в `TRUSTED_PROXY_IPS`.

## Локальная разработка

```bash
cd backend
pip install -e ".[dev]"
alembic upgrade head
python -m pytest -q
ruff check app tests
mypy app --ignore-missing-imports

cd ../web-app
npm ci
npm run typecheck
npm run build

cd ../android
./gradlew assembleDebug
```

OpenAPI генерируется приложением FastAPI: `GET /openapi.json` (Swagger UI — `/docs`). Это единственный источник контракта для web и Android; маршруты клиентов сверены с ним.

## Тесты, требующие внешних сервисов

- `tests/integration/` — PostgreSQL, Redis (testcontainers/Docker).
- Проверка реального видеопровайдера и playback в чистом браузере — требует учётных данных провайдера и запущенного стека.
- Webhook ЮKassa — требует тестового магазина и публичного URL.
