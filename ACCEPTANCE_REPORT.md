# Отчёт приёмки — релиз Lite (P0/P1)

> Дата: 2026-12-23 · Базовая точка ревью: `main` `815b6f6` · Проверенный коммит: `eef06d5`
> Источник требований: [daragent-fix-prompt.md](./daragent-fix-prompt.md)
> Все воркфлоу на `eef06d5` зелёные: `CI` #255, `CI/CD Pipeline` #116, `Android CI` #121, `Android Build` #204.

---

## 1. Результаты проверок

| Проверка | Команда | Результат | Где выполнено |
| :--- | :--- | :--- | :--- |
| Backend unit-тесты | `python -m pytest -q` | **217 passed, 1 skipped** (24 файла, 217 собрано) | локально + CI `CI` #255, `CI/CD Pipeline` #116 (`Test Backend`) |
| Ruff | `ruff check app` / `ruff check .` | **All checks passed!** | локально + CI (`lint` / `Lint Backend`) |
| Mypy | `mypy app --ignore-missing-imports` | **Success: no issues found in 212 source files** | локально + CI (`Lint Backend`) |
| Web typecheck | `npm run typecheck` (`tsc --noEmit`) | **exit 0** | локально + CI (`Lint Frontend`) |
| Web build | `npm run build` (Next.js 14.2.35) | **exit 0**, все маршруты `/greeting/*` и админка собраны, без `ReferenceError: location is not defined` при SSR | локально + CI (`Build Web App`) |
| Web lint | `npm run lint` | **успешно** | CI (`Lint Frontend`) |
| Android debug APK | `./gradlew assembleDebug --no-daemon` | **успешно** (артефакт `android-debug-apk`, 20.3 MB) | CI `CI/CD Pipeline` #116 (`Build Android Debug`), `Android CI` #121, `Android Build` #204 |
| Android release AAB | `./gradlew bundleRelease --no-daemon` | **успешно** | CI `Android CI` #121, `Android Build` #204 |
| Миграции на чистом PostgreSQL 16 | `alembic upgrade head` | **успешно**, единственный head `039_orm_foreign_keys` | CI `test-integration`, `load-test` |
| Интеграционные тесты | `pytest tests/integration/ -m integration` | **успешно** | CI `test-integration` |
| Нагрузочное тестирование | Locust по публичным GET | **успешно** (артефакт `load-test-report`, 305 KB; p99-проверка пройдена) | CI `load-test` |
| Схема ORM ↔ DDL | `tests/test_schema_alignment.py` | **5 passed** (колонки, типы, nullable, FK, unique, длина revision) | локально + CI |
| Конфигурация репозитория | `tests/test_repo_config.py` | **7 passed** | локально + CI |

> Локально `./gradlew assembleDebug` не запускался: в окружении нет JDK (`java` не найден). Команда выполнена и прошла в трёх CI-воркфлоу на том же коммите `eef06d5`.

---

## 2. Миграции

Полная цепочка: `001_initial_schema` … `039_orm_foreign_keys` (39 миграций, единственный head).

Миграции, добавленные в рамках закрытия P0/P1:

| Миграция | Назначение |
| :--- | :--- |
| `036_generation_idempotency` | Устойчивый ключ идемпотентности генераций (`GenerationJob`) |
| `037_payment_idempotency_unique` | Дедупликация существующих записей и уникальный индекс `(user_id, idempotency_key)` |
| `038_updated_at_results_ledger` | Недостающие `updated_at` в `ab_test_results` и `ledger_transactions` (модели наследуют `TimestampMixin`) |
| `039_orm_foreign_keys` | FK `recipient_assets.asset_id → assets.id (ON DELETE CASCADE)` и `lab_photos.scenario_code → lab_scenarios.code (ON DELETE SET NULL)` с предварительной очисткой висячих ссылок |

Целостность схемы защищена регрессионным тестом `backend/tests/test_schema_alignment.py`: сверяет ORM-метаданные с оффлайн-DDL `alembic upgrade head --sql` (наличие/типы колонок, `nullable`, FK, уникальные ограничения и индексы, длина revision ≤ 32 под `alembic_version.version_num`).

---

## 3. Новые настройки

Добавлены в `backend/app/core/config.py` и задокументированы в [backend/.env.example](./backend/.env.example):

| Переменная | Значение по умолчанию | Назначение |
| :--- | :--- | :--- |
| `VIDEO_PROVIDER_NAME`, `VIDEO_MODEL` | `""` | Активный video-адаптер в `ai_providers` и модель для Lite; без настройки старт блокируется |
| `VIDEO_REQUEST_TIMEOUT_SECONDS`, `VIDEO_POLL_TIMEOUT_SECONDS`, `VIDEO_POLL_INTERVAL_SECONDS` | `30` / `900` / `5` | Таймауты запроса и ожидания провайдера |
| `LITE_DURATION_SEC`, `LITE_WIDTH`, `LITE_HEIGHT`, `LITE_FPS` | `6` / `720` / `1280` / `30` | Параметры Lite-ролика |
| `FFMPEG_PATH`, `FFPROBE_PATH` | `/usr/bin/ffmpeg`, `/usr/bin/ffprobe` | Валидация воспроизводимого MP4 |
| `MAX_REGENERATIONS` | `3` | Лимит финальных генераций на оплаченный проект |
| `ALLOW_TEST_VIDEO_ADAPTER` | `false` | Тестовый адаптер; **запрещено в production** |
| `RATE_LIMIT_ENABLED` | `true` | Отключение rate limiter только для контролируемых нагрузочных тестов |
| `TRUSTED_PROXY_IPS` | `""` | CIDR доверенных прокси для `X-Forwarded-For` (пусто = только прямой peer) |
| `YOOKASSA_VERIFY_VIA_API` | `true` | Перепроверка webhook через API ЮKassa (id, сумма, валюта, статус) |
| `YOOKASSA_WEBHOOK_ENFORCE_IP` | `true` | Аутентификация webhook по IP-списку ЮKassa |
| `YOOKASSA_WEBHOOK_ALLOWED_IPS` | Официальные CIDR ЮKassa | Разрешённые источники уведомлений |
| `STORAGE_SIGNED_URL_TTL_SECONDS` | `3600` | Срок жизни подписанных ссылок на файлы |

Обязательные для production: `APP_SECRET_KEY`, `JWT_SECRET_KEY`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `YOOKASSA_SHOP_ID`, `YOOKASSA_SECRET_KEY`, `DATABASE_URL`. Обязательные пароли compose (`${VAR:?}`): `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `MINIO_SECRET_KEY`, `GRAFANA_ADMIN_PASSWORD`.

---

## 4. Команды развёртывания

```bash
# Подготовка .env
cp backend/.env.example .env
cp backend/.env.example backend/.env
# заполнить обязательные пароли и секреты

# Полный стек (одноразовый сервис migrate применяет alembic upgrade head
# до старта API, воркера и beat; готовность: curl http://localhost:8000/health/detailed)
docker compose up --build -d
```

Миграции вручную (при локальной разработке): `cd backend && alembic upgrade head`.
Проверки разработки: `pytest -q`, `ruff check .`, `mypy app --ignore-missing-imports`, `npm ci && npm run typecheck && npm run build`, `./gradlew assembleDebug`.
Источник OpenAPI для web и Android: `GET /openapi.json` (Swagger UI — `/docs`).

---

## 5. Проверки, требующие доступа к внешним сервисам

Эти проверки **не выполнялись** в рамках автоматизированной приёмки — в репозитории нет учётных данных, и они требуют живого окружения:

1. **Реальный видеопровайдер + воспроизведение в чистом браузере** (пункт 2 приёмки): бесплатный Lite и платный Lite дают воспроизводимый ролик ~6 сек; получатель открывает ссылку без учётной записи; обновление временной подписанной ссылки, истечение срока и отзыв. Требует настроенного провайдера в `ai_providers` / `VIDEO_PROVIDER_NAME` и запущенного стека. Тестовый адаптер (`ALLOW_TEST_VIDEO_ADAPTER`) включён только вне production и живой приёмкой не является.
2. **ЮKassa webhook на тестовом магазине**: успешная оплата, повтор webhook, отмена и возврат с публичным URL и реальным API. Требует `YOOKASSA_SHOP_ID`/`YOOKASSA_SECRET_KEY` и доступного извне URL; локально покрыто моками и тестами на PostgreSQL в CI.
3. **Конкурентные операции и восстановление после сбоя на PostgreSQL + Redis** в боевом контуре: в CI проверены на сервисах PostgreSQL 16 / Redis (`test-integration`, `load-test`), но без реального провайдера и платёжного шлюза.
4. **Диагностика MCP/OAuth** («Неизвестный OAuth-клиент» на daragent.ru) — промптом отнесена к другому этапу: в проверенном `main` нет маршрутов `/mcp` и `/oauth/*`; требуется сначала установить репозиторий/коммит/upstream, реально обслуживающие эти маршруты.

---

## 6. Итог

Все автоматизируемые требования P0/P1 из `daragent-fix-prompt.md` выполнены и подтверждены локально и в CI на коммите `eef06d5`. Статус живой внешней приёмки (п. 1–2 раздела 5) — **ожидает учётных данных видеопровайдера и тестового магазина ЮKassa**.
