# 🗺️ DarAgent — Product & Tech Roadmap

> AI-сервис персональных видеопоздравлений  
> Last updated: 2026-12-23

---

## Обзор

DarAgent — не генератор видео, а **система создания персональных мини-фильмов**. Главная задача: получить от пользователя фотографию + смысл поздравления → превратить пользователя в героя → согласовать сценарий → сгенерировать видео → добавить голос, VFX и финальную надпись → выдать эмоциональный результат, который запомнят.

```
USER
  │
  ▼
Upload Photo
  │
  ▼
AI PHOTO ANALYSIS
  │
  ├─ BAD PHOTO → Fix/Reject
  │
  ▼
IMAGE GENERATION 1 — New Look / New Scene
  │
  ▼
MASTER FRAME PREVIEW
  │
  ├─ "✨ Удиви меня" → 3 cinematic concepts
  │
  ▼
USER CHOOSES CONCEPT
  │
  ▼
RECIPIENT / OCCASION / MOOD
  │
  ▼
AI VIDEO SCRIPT
  │
  ▼
VIDEO GENERATION 2 — Motion / Mimic / Camera / VFX
  │
  ▼
VOICE + TEXT OVERLAY + FINAL COMPOSITING
  │
  ▼
VIDEO QUALITY GATE
  │
  ├─ PASS → USER
  │
  ▼
FAIL → FAILURE ANALYZER
  │
  ▼
PROMPT REPAIR ENGINE
  │
  ▼
TARGETED REGENERATION
```

**Текущий статус:** Фазы 0–2.4, 3.1–3.3 и 5 выполнены. Закрытие пробелов из ДарАГЕНТ.txt. Добавлен Intelligence Core: Image Preflight, Video Recipes, Prompt Repair, Failure Analyzer, targeted regeneration. Границы MVP зафиксированы в [ТЗ_MVP.md](./ТЗ_MVP.md) — разделение на Lite Greeting (6 сек, вирусный, 3 бесплатно/мес) и Premium (cinematic mini-film c утверждением master frame).

**Релизный контур Lite (2026-12-23):** закрыты все P0/P1 пункты из [daragent-fix-prompt.md](./daragent-fix-prompt.md) — реальный видеоадаптер с валидацией MP4 и устойчивыми заданиями, единый checkout с Decimal/идемпотентностью и перепроверкой ЮKassa, подключение веб-экранов к API, сверка Android-контракта с OpenAPI, обновление зависимостей, production-сборка и зелёный CI/CD. Детали — в разделе «Релиз Lite» ниже и в [README.md](./README.md). Остаётся внешняя приёмка с реальными учётными данными видеопровайдера и ЮKassa.

**Ключевой принцип MVP:** Пользователь не создаёт контент с нуля. Он загружает фото → Дарагент превращает его в героя → выбирает готовый концепт/сцену → согласовывает сценарий → только после этого запускается дорогая видеогенерация.

---

## ✅ Релиз Lite: закрытие P0/P1 (2026-12-23)

Базовая точка ревью — `main` `815b6f6`. Все правки внесены небольшими проверяемыми коммитами (тест → исправление), сохранена совместимость с созданными проектами и начислениями. Текущий `main` — `94c0cbf`.

| Область | Что исправлено |
| :--- | :--- |
| **P0 · Генерация** | Реальный видеоадаптер (`video_adapter.py`) с таймаутами, ID задания провайдера и валидацией MP4 через `ffprobe`/парсинг боксов (`tkhd` v0/v1, `mvhd` v1). `completed` только после проверки видео, обязательных этапов и записи в хранилище; превью — после видео; обновление подписанных ссылок при выдаче. Устойчивое задание + резерв entitlement + идемпотентный ключ; восстановление после сбоя Redis/воркера и возврат резерва при окончательной ошибке. Тестовый адаптер — только вне production (`ALLOW_TEST_VIDEO_ADAPTER`). |
| **P0 · Оплата** | Единый checkout-сервис, суммы `Decimal`/копейки, `UniqueConstraint(user_id, idempotency_key)`, повторные ключи `{key}:attempt:{N}`, полная оплата бонусами без ЮKassa, `_credit_once()` только для пополнений, блокировка `FOR UPDATE`, ранг статусов (`"paid"` наивысший), проверка webhook по API ЮKassa (id/сумма/валюта/статус) и IP-списку, `X-Forwarded-For` только от `TRUSTED_PROXY_IPS`. |
| **P0 · Клиенты** | Веб-экраны `web-app/app/greeting/` получают проект/оплату/генерацию/доставку от backend и восстанавливают состояние после перезагрузки; убран `ReferenceError: location is not defined` при SSR. Публичная выдача: безопасный HTML/OG, пароль вне URL (POST `X-Requested-With`), обновление подписанных ссылок. Android `ApiInterfaces.kt`/DTO приведены к OpenAPI (`POST /api/v1/generations/projects/{project_id}`). |
| **P1 · Сборка и CI** | Next.js 14.2.35 + eslint-config-next, `ffmpeg`/`ffprobe` в `Dockerfile.production`, healthcheck на доступной команде, Redis с паролем, сервис `migrate` до API/воркера, `RATE_LIMIT_ENABLED`, Locust по реальным публичным GET, изоляция тестов от CI-переменных, `[tool.ruff.lint.per-file-ignores] "migrations/**"`. |

**Миграции релиза:** `036_generation_idempotency`, `037_payment_idempotency_unique`, `038_updated_at_results_ledger`, `039_orm_foreign_keys` (единственный head). `tests/test_schema_alignment.py` гарантирует соответствие ORM и PostgreSQL DDL (колонки, типы, nullable, FK, unique, длина revision).

**Проверки:** `pytest` — 217 passed / 1 skipped; `ruff check .`, `mypy app --ignore-missing-imports`, `npm run lint`/`typecheck`/`build`, `./gradlew assembleDebug` — чисто. Все 4 воркфлоу (`CI`, `CI/CD Pipeline`, `Android CI`, `Android Build`) зелёные, включая миграции на чистом PostgreSQL 16, интеграционные тесты и Locust.

**Требует внешних сервисов (не в репозитории):** живой прогон Lite с реальным видеопровайдером и воспроизведением в чистом браузере; тестовый магазин ЮKassa и публичный URL для webhook.

---

## Архитектура генерации: 2 этапа

Вместо одного shot-in-the-dark video generation:

1. **Image Generation 1** — создаём **master frame** (идеальный ключевой кадр): новый образ пользователя + новая сцена + кинематографический свет.
2. **Video Generation 2** — оживляем master frame: движение, мимика, жесты, камера, спецэффекты, речь, финальная надпись.

Плюс отдельные ингредиенты:
- **TTS** — голос
- **VFX engine** — частицы, искры, сияние, конфетти
- **Compositor** — финальная надпись/титры

Финал: `IMAGE → VIDEO → VOICE → VFX → TEXT OVERLAY → FINAL RENDER`

## Онбординг и сценарий создания

- **Splash → Welcome → Auth (phone/SMS) → About Me (gender/age) → Photos → Quality Check → Home**
- **Home:** нижняя навигация Главная / История / Фото / Профиль
- **Новое поздравление (wizard):**
  1. Кого поздравляем?
  2. Профиль получателя (имя, возраст, прозвище)
  3. Повод
  4. Отношения + черты характера (теги)
  5. Интересы + заметки
  6. Настроение (До слёз / До смеха / Вау! / Стильно / Как кино / Необычно)
  7. **✨ Удиви меня** — Дарагент предлагает 3 готовых cinematic concepts на основе данных пользователя/получателя
  8. Текст поздравления (редактировать/перегенерировать/оставить)
  9. Шаблон/визуальный концепт
  10. Финальный обзор
  11. Оплата/бонусы
  12. Генерация (прогресс)
  13. Результат + Share
  14. Рейтинг/отзыв

## Отдельная воронка: «Примерить образ»

Кнопка на главном экране: **✨ Примерить образ**.
Бесплатно/дёшево делает Image Generation 1, не создавая полного поздравления.
После получения master frame:
- **Оживить этот образ** → переход в полноценный wizard поздравления.
Самостоятельная воронка продаж.

---

## Фаза 0: Фундамент и Инфраструктура ✅

*Цель: Подготовить среду, где можно безопасно разрабатывать и тестировать.*

| Задача | Статус | Детали |
| :--- | :--- | :--- |
| Docker Compose + Nginx | ✅ | Postgres, Redis, MinIO, Backend, Worker |
| SQLAlchemy Models (Full Schema) | ✅ | 20+ таблиц, связи, индексы, JSONB |
| Alembic Migrations | ✅ | Async engine, начальная миграция 001 |
| Auth System (JWT) | ✅ | Register, Login, Refresh, /me |
| Email/Password Registration | ✅ | Full registration with password validation, unique email, IntegrityError handling |
| Registration Completeness | ✅ | Wallet, UserPreferences, ReferralCode, EmailVerification, AuditLog, Analytics event on register |
| Webhook System | ✅ | WebhookEndpoint model, dispatch on `user.registered` event with HMAC-SHA256 signature |
| Unique Email Constraint | ✅ | DB-level unique index, race-safe via IntegrityError catch |
| Core Config & Exceptions | ✅ | Pydantic Settings, Unified Error Format |
| Celery Setup | ✅ | Redis broker, autodiscover |
| Seed Script | ✅ | Templates, Holidays, Relationships |
| Storage Integration (MinIO) | ✅ | Presigned URLs, upload/download |
| Payment Integration (YooKassa) | ✅ | Создание платежа, webhook, wallet, entitlements |
| Grok AI Client | ✅ | Базовая интеграция, промпт-тесты |

---

## Фаза 1: MVP Core — «От Фото до Скрипта» (4–6 недель)

*Цель: Пользователь может загрузить фото, получить master frame и персонализированный текстовый сценарий.*

### 1.1 Управление Получателями (Recipients)

- [x] CRUD API для получателей (`/api/v1/recipients`)
  - [x] `POST /recipients` — создание
  - [x] `GET /recipients` — список с фильтрацией и пагинацией
  - [x] `GET /recipients/{id}` — детали
  - [x] `PATCH /recipients/{id}` — обновление
  - [x] `DELETE /recipients/{id}` — мягкое удаление (archive)
- [x] Валидация данных (имя обязательно, дата рождения опциональна)
- [x] Загрузка фото получателя (связь с Assets через `recipient_assets`)
  - [x] `POST /recipients/{id}/photo/upload-url` — presigned URL
  - [x] `POST /recipients/{id}/photo/confirm-upload` — asset creation + linking
- [x] Поиск и фильтрация по имени, дате рождения, тегам
- [ ] Импорт контактов (CSV/JSON) — *опционально для MVP*

### 1.2 AI Photo Analysis & Image Generation 1

- [x] Preflight анализ фото
  - [x] Quality score, face count, pose, sharpness
  - [x] Recommend models/templates
- [x] Image Generation 1 — master frame
  - [x] Новый образ пользователя (новый look)
  - [x] Новая сцена (фон, атмосфера, свет)
  - [x] Провайдеры: OpenAI DALL-E 3, Flux, Stable Diffusion
- [x] Master Frame Preview
  - [x] Пользователь утверждает кадр перед дорогой видеогенерацией
  - [x] **✨ Удиви меня** — 3 готовых cinematic concepts

### 1.3 Creative Brief Wizard

- [x] API создания/обновления брифа (`/api/v1/projects/{id}/brief`)
  - [x] `PUT /projects/{id}/brief` — создание/обновление
  - [x] `GET /projects/{id}/brief` — получение текущего состояния
  - [x] `POST /projects/{id}/brief/complete` — завершение заполнения
- [x] Пошаговая валидация (state machine: `draft → in_progress → completed`)
- [x] Динамические вопросы на основе `relationship_type` и `occasion`
  - [x] `GET /projects/{id}/brief/questions?relationship=...&occasion_code=...`
- [x] Сохранение черновиков (autosave — `last_autosave_at` на брифе)
- [x] Предпросмотр заполненного брифа перед отправкой на генерацию
  - [x] `GET /projects/{id}/brief/summary` — completion %, filled/всего полей

### 1.4 AI Script Generation (Grok Integration)

- [x] Доработка `GrokClient`: промпт-инжиниринг для сценариев
  - [x] System prompt для разных типов поздравлений
  - [x] Structured output (JSON schema enforcement)
  - [x] Temperature tuning для креативности vs консистентности
- [x] Сервис `ScriptGenerationService`:
  - [x] Вход: brief + recipient + template config
  - [x] Генерация 3 вариантов сценария
  - [x] Парсинг ответа Grok в структурированный JSON
  - [x] Валидация длины и содержания
- [x] Celery task `generate_script_task`
  - [x] Retry logic (max 3 attempts, exponential backoff)
  - [x] Timeout handling (60s max per request)
  - [x] Result storage в `generations.output_json`
- [x] API получения результатов (`/api/v1/generations/{id}`)
- [x] Механизм fallback при ошибке AI (кэшированные шаблоны)
  - [x] `ScriptGenerationService` с fallback на `PromptTemplate` по occasion/relationship
  - [x] Circuit breaker integration (`GrokTextProvider` + `CircuitBreaker`)
  - [x] `POST /api/v1/generations/{id}/script` — trigger script generation with fallback
- [x] Integration tests for script generation fallback (6 tests)

### 1.5 Recommendations Engine (v1)

- [x] Простой scoring algorithm:
  - [x] Match по `occasion_code`
  - [x] Match по `relationship_type`
  - [x] Match по `desired_mood`
  - [x] Weighted score → rank
- [x] API `/api/v1/projects/{id}/recommendations`
  - [x] `GET` — список рекомендаций с объяснениями
  - [x] `POST /select` — выбор шаблона пользователем
- [x] Сохранение выбора в `projects.selected_template_version_id`

### 🎯 Критерий приёмки Фазы 1

> Пользователь регистрируется → создаёт получателя → заполняет бриф → получает 3 варианта сценария → выбирает лучший.

---

## Фаза 2: Video Pipeline — «От Скрипта до Видео» (6–8 недель)

*Цель: Автоматическая генерация видео по выбранному сценарию.*

### 2.1 Image Generation 1 — Master Frame

- [x] AI Photo Analysis (preflight)
  - [x] Quality score, face count, pose, sharpness
  - [x] Recommend models/templates
- [x] Image Generation 1
  - [x] Новый образ пользователя (новый look)
  - [x] Новая сцена (фон, атмосфера, свет)
  - [x] Master frame — идеальный ключевой кадр
  - [x] Провайдеры: OpenAI DALL-E 3, Flux, Stable Diffusion
- [x] Master Frame Preview
  - [x] Пользователь утверждает кадр перед дорогой видеогенерацией
  - [x] **✨ Удиви меня** — 3 готовых cinematic concepts
- [x] Asset Management System
  - [x] Storage abstraction layer
  - [x] Upload API с presigned URLs
  - [x] Проверка файлов
  - [x] CDN-friendly URL generation

### 2.2 Video Generation 2 — Motion & VFX

- [x] Оркестратор пайплайна (Celery canvas / chain):
  ```
  master_frame_approved
    → video_generation (motion/mimic/camera)
    → voice_synthesis (TTS)
    → vfx_engine (частицы/искры/сияние/конфетти)
    → compositor (текст/титры/финальная надпись)
    → final_render
    → upload_final
  ```
- [x] Интеграция с Video AI
  - [x] HeyGen API (primary)
  - [x] D-ID API (fallback)
  - [x] SadTalker self-hosted (cost optimization)
- [x] TTS
  - [x] Yandex SpeechKit (primary)
  - [x] ElevenLabs (fallback/premium)
- [x] VFX engine
  - [x] Particles, sparks, glow, confetti
  - [x] Text overlay / final title
- [x] Progress tracking через `generation_steps`
  - [x] Real-time status updates
  - [x] ETA calculation
- [x] WebSocket/SSE endpoint для real-time прогресса в UI
  - [x] `GET /api/v1/generations/{id}/stream`

### 2.3 Template Rendering Engine

- [x] Парсинг `template_versions.render_config`
- [x] Подстановка переменных в сцены (`scene_variables`)
  - [x] Text replacement
  - [x] Image/video insertion (asset URL resolution via `RenderedAsset`)
  - [x] Audio overlay (from `render_config.audio` or `scene_config.audio`)
- [x] Валидация длительности и контента
- [ ] Preview generation (low-res для быстрого просмотра)
  - [ ] 360p preview within 30 seconds
  - [ ] Watermarked

### 2.4 Quality Gate

- [x] Автоматическая проверка:
  - [x] Техническая проверка: длительность, разрешение, fps, audio, codec
  - [x] Визуальная проверка: лица, деформации, артефакты, landmarks, blink
  - [x] Семантическая проверка: prompt adherence, scene classifier
  - [x] Video Critic: identity/motion/face_quality/prompt_adherence/artifact scores
- [x] Ручная модерация финального видео
  - [x] Admin panel для ревью
  - [x] Approve / Reject с комментарием
- [x] Статусы: `rendering → reviewing → approved → rejected`
- [x] Auto-retry при технических ошибках (не при контентных)
  - [x] До 3 попыток перед показом пользователю

### 2.5 Intelligence Core — «Ядро Дарагента»

- [x] Image Preflight
  - [x] Проверка разрешения, лица, размера лица, резкости, позы
  - [x] Определение проблем: закрытые глаза, профиль, несколько людей, освещение
  - [x] Рекомендация моделей и шаблонов на основе входного фото
  - [x] `POST /api/v1/intelligence/preflight`
- [x] Video Recipes
  - [x] База проверенных сценариев: template + model + prompt + negative strategy
  - [x] Учёт success rate, avg_generations, cost_estimate
  - [x] Known failures per recipe с рекомендациями по исправлению
  - [x] `GET /api/v1/intelligence/recipes/{code}`
- [x] Prompt Repair Engine
  - [x] Mapping: failure_code → targeted prompt/negative repair
  - [x] Целенаправленная регенерация вместо случайного ретрая
  - [x] Снижение среднего количества генераций с 3–5 до 1.15–1.4
- [x] Failure Analyzer
  - [x] Анализ critic scores + quality checks → failure_codes
  - [x] `GET /api/v1/intelligence/generations/{id}/failure`
- [x] User Feedback Loop
  - [x] Сбор rating/reason/comment после просмотра
  - [x] `POST /api/v1/intelligence/feedback`
- [x] Model Selector
  - [x] Выбор модели на основе recipe + input metadata
  - [x] Fallback стратегия при отсутствии recipe
- [x] Targeted Regeneration
  - [x] При FAIL → Prompt Repair → Regeneration с исправленным prompt
  - [x] Сохранение GenerationFailure с repaired_prompt/negative/model

### 2.6 Video Generation Lab (experimental)

- [x] Структура БД и админки для лаборатории
- [x] 15 сценариев (portrait, product, food, nature, urban, abstract)
- [x] API: CRUD для scenarios, photos, benchmarks, proposals
- [x] Автоматический запуск: POST /benchmarks/run-all → создаёт 60 бенчмарков
- [x] Автоматические оценки: cost, quality, success_rate, avg_generations
- [ ] Формирование Recipe/Model Profile → production (approve + apply)
- [ ] Загрузка тестовых фотографий (20–50 шт.) — требует ручного добавления
- [ ] Интеграция с внешними API генерации видео (Runway, Kling, Pika)

### 🎯 Критерий приёмки Фазы 2

> Пользователь выбирает сценарий → запускает генерацию → видит прогресс → получает готовое видео → смотрит превью.

---

## Фаза 3: Монетизация и Доставка (4–5 недель)

*Цель: Превратить сервис в бизнес — оплата, доставка, шеринг.*

### 3.1 Payment System (YooKassa)

- [x] Создание платежа
  - [x] `POST /api/v1/payments/create`
  - [x] Idempotency key генерация и проверка
  - [x] Расчёт итоговой суммы (price - bonus - promo)
- [x] Webhook обработка
  - [x] `POST /api/v1/payments/webhook/yookassa`
  - [x] Signature verification
  - [x] Idempotent processing
  - [x] Status update + entitlement grant
- [x] Бонусная система
  - [x] Начисление бонусов за покупки (5% cashback)
  - [x] Списывание бонусов (max 30% от суммы)
  - [x] История транзакций
- [x] История платежей
  - [x] `GET /api/v1/payments` — список
  - [x] `GET /api/v1/payments/{id}` — детали

### 3.2 Delivery System

- [x] Генерация защищённых ссылок
  - [x] Cryptographically secure token
  - [x] Expiration (default 7 days)
  - [x] Max views limit
  - [x] Optional password protection
- [x] Email delivery
  - [x] SMTP integration
  - [x] HTML email templates
  - [x] Tracking pixel
- [x] Telegram Bot delivery
  - [x] Bot API integration
  - [x] Inline keyboard with actions
  - [x] Video as document (no compression)
- [x] Scheduled delivery
  - [x] Отложенная отправка к указанной дате/времени
  - [x] Timezone-aware scheduling
  - [x] Cancel/reschedule

### 3.3 Воронка продаж: «Примерить образ»

- [x] Image Generation 1 как отдельная услуга
  - [x] Бесплатно/дёшево master frame без полного поздравления
  - [x] Кнопка «Оживить этот образ» → переход в wizard
- [x] Финальная надпись как отдельный объект
  - [x] Не полагаемся на video-model для текста
  - [x] Compositor накладывает титры после генерации

### 3.4 Sharing & Virality

- [x] Share links с аналитикой просмотров
  - [x] Unique link per share
  - [x] View count tracking
  - [x] Referral attribution
- [x] Referral program
  - [x] Unique referral code per user
  - [x] Bonus for referrer + referee
  - [x] Fraud prevention
- [x] Social media sharing
  - [x] Open Graph tags generation
  - [x] Twitter Card metadata
  - [x] Direct share buttons
- [x] Public gallery (opt-in)
  - [x] User consent required
  - [x] Moderation before publish
  - [x] Attribution to creator

### 3.4 Pricing Engine

- [x] Расчёт цены
  - [x] Base price from template
  - [x] Duration multiplier
  - [x] Personalization premium
  - [x] HD/4K surcharge
- [x] Промокоды
  - [x] Fixed amount / percentage discount
  - [x] Usage limits (per user, total)
  - [x] Expiration date
- [x] Пакетные предложения
  - [x] Bundle: 3 greetings = 15% off
  - [ ] Subscription model (future)

### 🎯 Критерий приёмки Фазы 3

> Пользователь оплачивает → получает видео → отправляет получателю → получатель смотрит по ссылке.

---

## Фаза 4: UX Polish & Mobile (4–6 недель)

*Цель: Продукт, которым приятно пользоваться.*

- [x] Responsive Web App (PWA-ready)
  - [x] Mobile-first design
  - [x] Service worker для offline
  - [x] Install prompt
- [x] Onboarding flow
  - [x] Splash / Welcome / Auth (phone+SMS)
  - [x] About Me (gender/age)
  - [x] Photo upload + quality check
  - [x] Home with bottom nav (Главная/История/Фото/Профиль)
- [x] Новое поздравление (wizard)
  - [x] Кого? / Получатель / Повод / Отношения / Интересы / Настроение
  - [x] **✨ Удиви меня** — 3 AI cinematic concepts
  - [x] Текст (редактировать/перегенерировать)
  - [x] Шаблон/визуальный концепт
  - [x] Финальный обзор / Оплата / Генерация / Результат / Share / Рейтинг
- [x] **✨ Примерить образ** (воронка продаж)
  - [x] Image Generation 1 master frame без полного поздравления
  - [x] Кнопка «Оживить этот образ» → переход в wizard
- [x] Dashboard
  - [x] Мои проекты (active, completed, archived)
  - [x] История покупок
  - [x] Избранные получатели
  - [x] Quick actions
- [x] Редактор сценария
  - [x] Post-generation text editing
  - [x] Regenerate specific sections
  - [x] Version history
- [x] Push-уведомления
  - [x] Web Push API
  - [x] Telegram notifications
  - [x] Email digest (weekly)
- [x] Accessibility (a11y)
  - [x] WCAG 2.1 AA compliance
  - [x] Screen reader support
  - [x] Keyboard navigation
- [x] i18n подготовка
  - [x] String extraction
  - [x] EN/RU translation
  - [ ] RTL support (future)

---

## Фаза 4.7: Android Native App (6–8 недель)

*Цель: Нативное Android-приложение с Conversational UI, полным циклом поздравлений.*

### Архитектура

- [x] Стек: **Kotlin + Jetpack Compose**
- [x] Принцип: Android — клиент, не AI-оркестратор
- [x] Backend — единая точка интеграции
- [x] Android **не общается** напрямую с нейросетями, YooKassa, worker'ами

### Backend API для Android

- [x] Auth API (JWT)
- [x] User API
- [x] People API
- [x] Conversation API
- [x] Creative Brief API
- [x] Media API (загрузка фото/видео)
- [x] Image Analysis API
- [x] Image Generation API
- [x] Video Generation API (Lite + Premium)
- [x] Generation API (статус, прогресс)
- [x] Payment API
- [x] Wallet API
- [x] Referral API
- [x] Notification API
- [x] Feedback API

### Структура проекта

- [x] `core/network/` — Retrofit, OkHttp, авторизация
- [x] `core/database/` — Room, кэш
- [x] `core/storage/` — файловое хранилище
- [x] `core/analytics/` — события, метрики
- [x] `core/notifications/` — FCM
- [x] `core/security/` — шифрование, key storage
- [x] `data/` — repository для каждого домена
- [x] `domain/` — use cases, бизнес-логика
- [x] `presentation/` — экраны Compose
- [x] `mascot/` — MascotView, MascotController
- [x] `navigation/` — Navigation Compose

### Navigation

- [x] Splash
- [x] Onboarding (знакомство с Лисёнком)
- [x] Auth (выбор провайдера: Яндекс, VK, логин/пароль)
- [x] Login (email + пароль)
- [x] Register (имя, email, пароль)
- [x] Home (Conversational UI)
- [x] Conversation
- [x] People
- [x] Person
- [x] CreativeBrief
- [x] PhotoPicker
- [x] MasterFrame
- [x] Generation
- [x] GenerationResult
- [x] Payment
- [x] Profile
- [x] Settings

### Conversational UI

- [x] AgentConversationScreen
- [x] Типизированные сообщения: TEXT, QUESTION, CHOICE, IMAGE, IMAGE_CAROUSEL, VIDEO, BRIEF, GENERATION, PAYMENT, PERSON, SYSTEM
- [x] Текстовый ввод
- [x] Voice input (кнопка микрофона)
- [x] Quick chips (быстрые действия)
- [x] Suggestion cards
- [x] Photo/Video cards
- [x] Generation progress cards

### Доменные экраны

- [x] Onboarding: знакомство с Дарагентом, сбор имени, возраста
- [x] Home: диалог с Лисёнком, напоминания, быстрые действия
- [x] People: карточки получателей, добавление нового
- [x] CreativeBrief: предложение концепции, редактирование текста
- [x] PhotoPicker: камера/галерея, анализ качества
- [x] MasterFrame: выбор образа (Premium)
- [x] Generation: прогресс, статус
- [x] GenerationResult: видео плеер, Share Sheet
- [x] Payment: ЮKassa форма
- [x] Profile: баланс, настройки, история

### Фоновые операции

- [x] Очередь на backend (Redis + Workers)
- [x] FCM для уведомлений
- [x] Синхронизация при открытии приложения
- [x] Возобновление загрузки при сбое
- [x] Локальный кэш состояния генерации

### Wallet и платежи

- [x] Серверный ledger (immutable)
- [x] Android только отображает баланс
- [x] ЮKassa через backend (без секретов в приложении)
- [x] Entitlement проверяется на backend

### FCM

- [x] Напоминания о праздниках
- [x] Готовность видео
- [x] Ошибки генерации
- [x] Referral уведомления
- [x] Feedback запросы

### Оффлайн / плохой интернет

- [x] Локальный кэш диалога
- [x] Сохранение незавершённых drafts
- [x] Возобновление загрузки
- [x] Отображение последнего известного состояния

### Окружения

- [x] development: api.dev.daragent.ru
- [x] staging: api.stage.daragent.ru
- [x] production: api.daragent.ru
- [x] Build variants: debug, staging, release

### CI/CD

- [x] GitHub Actions: lint, unit tests, build
- [x] Подпись AAB
- [x] Secrets: KEYSTORE, API_BASE_URL, SENTRY_DSN

### MVP Android

- [x] Авторизация (Яндекс, VK, email+пароль)
- [x] Account Linking (привязка нескольких провайдеров)
- [x] Onboarding
- [x] Лисёнок
- [x] Conversational UI
- [x] Текстовый ввод
- [x] Voice input
- [x] Мои люди
- [x] Загрузка фото
- [x] Анализ качества фото
- [x] Creative Brief
- [x] Предложение текста
- [x] Редактирование текста
- [x] Lite Generation
- [x] Generation Progress
- [x] Video Player
- [x] Share Sheet
- [x] FCM
- [x] Referral
- [x] Wallet
- [x] ЮKassa
- [x] Feedback
- [x] Generation History
- [x] Generation Status Center

### Что НЕ в MVP Android

❌ полноценный Premium cinematic editor
❌ песни
❌ рэп
❌ voice cloning
❌ сложный видеоредактор
❌ AR
❌ ручной монтаж сцен
❌ сложный календарь
❌ десятки параметров генерации

---

## Архитектура авторизации

### Провайдеры

- [x] Email + пароль
- [x] Яндекс OAuth (LoginSDK)
- [x] VK OAuth

### Account Linking

```
users
 └── id = 123

user_auth_identities
 ├── user_id = 123, provider = password
 ├── user_id = 123, provider = yandex, provider_user_id = yandex:xxx
 └── user_id = 123, provider = vk, provider_user_id = vk:yyy
```

### Backend API

- [x] `POST /api/v1/auth/login` — email + пароль
- [x] `POST /api/v1/auth/oauth/login` — OAuth (Яндекс, VK)
- [x] `POST /api/v1/auth/oauth/link` — привязка провайдера к текущему аккаунту
- [x] `GET /api/v1/auth/me/providers` — список привязанных провайдеров

### Безопасность

- [x] Никакие секреты провайдеров не хранятся в Android
- [x] Android отправляет access_token провайдера на backend
- [x] Backend верифицирует токен и создаёт/находит пользователя

---

## Фаза 5: Аналитика и Growth ✅

*Цель: Data-driven развитие продукта.*

- [x] Analytics pipeline
  - [x] Event collection (`analytics_events` table)
  - [x] ETL to ClickHouse / PostHog
  - [x] Real-time dashboards
- [x] Funnel tracking
  - [x] Visit → Register → Create Project → Complete Brief → Pay → Deliver
  - [x] Drop-off analysis at each step
  - [x] Cohort retention
- [x] A/B testing framework
  - [x] Feature flags
  - [x] Template variants testing
  - [x] Pricing experiments
- [x] Admin dashboard
  - [x] Metabase / Grafana setup
  - [x] Key metrics: DAU, conversion, ARPU, LTV
  - [x] Alerting on anomalies
- [x] Feedback collection
  - [x] In-app NPS survey
  - [x] CSAT after delivery
  - [x] Feature request voting

## Фаза 4.5: Admin — Operational Center (2–3 недели)

*Цель: Управление продуктом как фабрикой поздравлений, а не CRUD.*

- [x] RBAC + Admin Users
  - [x] `is_admin` на `User`
  - [x] Роли: Owner, Admin, Content Manager, Support, AI Operator, Analyst, Moderator
  - [x] Аудит действий
- [x] Dashboard
  - [x] Users / Orders / Generations / Revenue / AI Cost / Profit
  - [x] Running / Queued / Failed jobs
  - [x] GPU / Workers heartbeat
- [x] Orders
  - [x] Таблица заказов с фильтрами
  - [x] Карточка заказа: input, prompt, generation, output, timeline, margin
- [x] Generations
  - [x] Все попытки генерации
  - [x] Model / Workflow / Prompt version / Seed / Cost / Duration
- [x] Queue
  - [x] Running / Pending / Failed
  - [x] Pause / Retry / Cancel / Priority controls
- [x] Users + Wallet
  - [x] Сегменты
  - [x] Ledger operations (только ledger, не прямой edit баланса)
  - [x] Impersonate с audit log
- [x] Templates + Content
  - [x] Template editor с scenes / variables / conditions
  - [x] Prompt Library
- [x] Payments
  - [x] Платежи + Ledger
  - [x] Webhooks
- [x] AI / Workers
  - [x] Workers heartbeat
  - [x] GPU / VRAM / Jobs
- [x] System
  - [x] Logs / Audit / Settings
  - [x] Help & Info page (system health, metrics reference, admin guide)
  - [x] i18n descriptions for all system setting fields (feature_flags, generation, payments, notifications)
  - [x] Sidebar i18n translations (RU/EN)

---

## 🕳️ Пробелы из ДарАГЕНТ.txt

*Ниже — расширение Roadmap до полного соответствия технической спецификации.*

### Backend / Domain

- [x] Calendar Engine — календарь праздников, профессиональных дней, персональных событий + automatic Today Pack
- [x] Relationship Context — расширенные типы отношений, subtypes, grupos/circles, inside jokes, shared memories
- [x] Prompt Compiler — детерминированный компилятор `Template + Creative Brief + Scene → provider prompt`
- [x] Template Conditions — IF/ELSE по `recipient.age`, `relationship`, `occasion` и другим полям
- [x] Template Versioning & QA — версии, статусы `draft/testing/published/paused/archived`, обязательный QA-чеклист
- [ ] 40 начальных шаблонов — каталог по категориям с карточками, себестоимостью и метриками
- [x] First Generation Free — `welcome_generation_credit`, отдельный entitlement type
- [x] Bonus System Details — пятничный бонус, бонусы за действия, expiry, конфигурируемые через Admin
- [x] Detailed Admin Panel — Users, Projects, Generations, Payments, Templates, Referrals, Audit
- [x] Security Events & Audit Log — `audit_logs` + `admin_users` + actions (AuditMiddleware → DB)
- [x] Backup Strategy — daily full backup, WAL/PITR, offsite, retention
- [x] Production Security — Cloudflare, firewall, SSH, non-root Docker, secrets management
- [x] Disaster Recovery — RTO/RPO, recovery runbook, tested restore
- [x] Health/Disk Monitoring — Prometheus + alerts on disk/CPU/memory/queue depth
- [x] Account Deletion — GDPR export, hard delete, anonymization

### Product / Growth

- [x] Contact Import — локальная обработка контактов, явный выбор, privacy-first
- [x] Scheduled Delivery — отложенная отправка к дате/времени, timezone-aware
- [x] Referral Program — `referral_codes`, `referrals`, бонусы за invite/registration
- [x] Telegram Bot — acquisition/распространение через Telegram, deep links, Mini App-ready backend
- [ ] Android App — Kotlin/Jetpack Compose, Clean Architecture, основное клиентское приложение
- [x] Feedback Loop — пост-просмотровые реакции (`🔥/❤️/😂/😭/😐`), детали негатива
- [x] A/B Testing Framework — варианты шаблонов/цен/скриптов, сравнительные метрики
- [x] Mascot Engine — интерактивный маскот (Rive State Machine) для onboarding, brief, generation, feedback

---

## Mascot Engine Technical Specification (ТЗ)

### 1. Архитектура

Дарагент — это персонаж с состояниями, а не набор анимационных файлов.

```
                  USER / SYSTEM
                       ↓
                  MascotEvent
                       ↓
                MascotController
                       ↓
                 MascotState
                       ↓
               Rive State Machine
                       ↓
                  Animation
                       ↓
              Dynamic UI / Bubble
```

### 2. Технологии

| Задача | Формат/технология |
|--------|-------------------|
| Лисёнок | Rive (.riv) |
| State Machine | Rive State Machine |
| UI effects | Lottie JSON |
| Иконки | SVG / Android Vector Drawable |
| Статические изображения | WebP |
| Фотографии | JPEG + WebP |
| Видео | MP4 H.264/H.265 |
| Музыка | AAC |
| Голос | AAC/Opus |

### 3. Android проект структура

```text
presentation/
└── mascot/
    ├── MascotView.kt
    ├── MascotController.kt
    ├── MascotState.kt
    ├── MascotEvent.kt
    ├── MascotStateMachine.kt
    ├── MascotBubble.kt
    └── MascotRepository.kt

assets/
└── mascot/
    ├── daragent_fox.riv
    ├── effects/
    │   ├── sparkle.json
    │   ├── confetti.json
    │   └── magic.json
    └── sounds/
        ├── notebook_open.mp3
        ├── writing.mp3
        ├── success.mp3
        └── magic.mp3
```

### 4. Состояния маскота (MVP)

| State ID | Состояние | Назначение |
|---|---|---|
| `idle` | Спокойное | обычное состояние |
| `hello` | Приветствие | первый запуск |
| `listen` | Слушает | пользователь вводит ответ |
| `think` | Думает | обработка ответа |
| `write` | Пишет | запись в блокнот |
| `read` | Читает | смотрит записи |
| `look_up` | Поднимает взгляд | переход к следующему вопросу |
| `happy` | Радуется | хороший ответ |
| `surprised` | Удивление | интересный факт |
| `wink` | Подмигивает | шутка/игривость |
| `point` | Показывает | подсказка/выбор |
| `celebrate` | Празднует | готовое поздравление |
| `working` | Работает | генерация |
| `success` | Успех | успешное завершение |
| `error` | Ошибка | ошибка генерации/системы |
| `sorry` | Извиняется | проблема |
| `goodbye` | Прощание | выход/завершение |

### 5. Базовая мимика — компоненты персонажа

**Глаза:** blink, look left/right/down/up, surprised, happy
**Брови:** neutral, raised, worried, happy
**Рот:** neutral, smile, happy, surprised, sad, talking/expressive
**Голова:** neutral, nod, shake, tilt left/right
**Тело:** idle/breathing, lean forward/back, excited
**Руки:** wave, write, hold notebook, point, celebrate, thinking, surprise

### 6. Блокнот (Notebook)

Блокнот — часть Rive-сцены. Текст накладывается Android-интерфейсом (не зашит в анимацию).

Состояния:
- `notebook_closed` → `notebook_open` → `write` → `look_up` → `happy`

### 7. Системные события (MascotEvent)

```
SHOW_HELLO, USER_TYPING, USER_FINISHED_TYPING, ANSWER_RECEIVED,
SAVE_STARTED, SAVE_COMPLETED, INTERESTING_FACT, GENERATION_STARTED,
GENERATION_COMPLETED, GENERATION_FAILED, USER_SELECTED_TEMPLATE,
USER_SELECTED_PREMIUM, SHARE_COMPLETED, REFERRAL_COMPLETED
```

### 8. Слои анимации

- **Loop:** idle, listen, working, thinking
- **One Shot:** hello, write, wink, celebrate, success, goodbye
- После One Shot автоматически возвращается в idle

### 9. Переходы между состояниями

Плавные переходы (не резкие переключения):
- idle → listen → think → write → happy → idle

### 10. Asset Storage Архитектура

```
Android → FastAPI → Object Storage → MinIO/S3
```

**PostgreSQL** (метаданные): `photo_id`, `user_id`, `storage_key`, `mime_type`, `width`, `height`, `size`, `quality_score`, `created_at`

**Object Storage** (сами файлы):
- `/user/{user_id}/photos/`
- `/user/{user_id}/avatars/`
- `/generation/{generation_id}/input/intermediate/output/`
- `/templates/`, `/mascot/`, `/effects/`, `/sounds/`

### 11. Creative Brief хранение

PostgreSQL relational + JSONB:

**Реляционные таблицы:** `users`, `user_profiles`, `user_photos`, `recipients`, `recipient_interests`, `greeting`, `brief_sessions`, `brief_messages`

**JSONB поля:** `personality`, `interests`, `creative_preferences`, `conversation_context`

AI metadata для фото: `quality_score`, `face_detected`, `frontal_score`, `lighting_score`, `identity_score`

### 12. Onboarding сценарий

```
State 1: hello → "Привет! Меня зовут Дарагент..."
State 2: listen → пользователь вводит имя
State 3: think → обработка ответа
State 4: write → открывает блокнот, записывает имя
State 5: happy → "Очень приятно, Виктор!"
State 6: look_up → "А кого будем поздравлять?"
```

### 13. Анимация должна быть лёгкой

- Минимальный размер `.riv`-файла
- Векторная графика
- 30 FPS достаточно
- Работает на недорогих Android-смартфонах

---

## Фаза 6: Масштабирование и Безопасность (Параллельно)

### Security

- [x] Rate limiting (per IP, per user) — Redis-backed with in-memory fallback
- [x] Input sanitization (XSS, SQL injection)
- [x] Audit logs для критических действий — AuditMiddleware writes to DB
- [x] GDPR compliance (data export, deletion)
- [ ] Penetration testing
- [ ] Secrets management (Vault / AWS Secrets Manager)

### Performance

- [ ] DB query optimization (EXPLAIN ANALYZE)
- [ ] Caching strategy (Redis: sessions, templates, recommendations)
- [ ] CDN for static assets and videos
- [ ] Connection pooling tuning (PgBouncer)
- [ ] Horizontal scaling (K8s / Docker Swarm)

### Reliability

- [x] Health checks для всех сервисов
- [x] Graceful degradation (AI down → cached templates)
- [x] Circuit breakers для внешних API
- [x] Backup strategy (daily DB, hourly WAL)
- [x] Disaster recovery plan
- [x] Chaos engineering tests

### DevOps

- [x] CI/CD pipeline (GitHub Actions: `CI`, `CI/CD Pipeline`, `Android CI`, `Android Build`)
  - [x] Lint + Test on PR/push
  - [x] Build + Push image on merge
  - [x] Deploy to staging automatically
  - [x] Manual deploy to production
- [ ] Staging environment (mirror of prod)
- [ ] Monitoring stack
  - [x] Prometheus + Grafana
  - [ ] Loki for logs
  - [ ] Alertmanager + PagerDuty
- [ ] Infrastructure as Code (Terraform / Pulumi)

### Testing

- [x] Unit tests (pytest + pytest-asyncio; 217 passed / 1 skipped)
  - [x] pytest + pytest-asyncio
  - [ ] Factory boy для fixtures
- [x] Integration tests
  - [x] Testcontainers для Postgres/Redis (CI `test-integration`)
  - [ ] API contract testing
- [ ] E2E tests
  - [ ] Playwright
  - [ ] Critical user journeys
- [x] Load testing
  - [x] Locust scripts (CI `load-test`, публичные GET)
  - [ ] Target: 100 RPS, p99 < 500ms на полном сценарии

---

## 📅 Ориентировочные сроки

| Фаза | Длительность | Команда | Зависимости |
| :--- | :--- | :--- | :--- |
| Фаза 0 | ✅ Done | 1 backend | — |
| Фаза 1 | 4–6 недель | 1 backend + 1 frontend | Фаза 0 |
| Фаза 2 | 6–8 недель | 2 backend + 1 ML/AI + 1 frontend | Фаза 1 |
| Фаза 3 | 4–5 недель | 1 backend + 1 frontend | Фаза 2 |
| Фаза 4 | 4–6 недель | 1 frontend + 1 designer | Фаза 3 |
| Фаза 5 | 3–4 недели | 1 data + 1 backend | Фаза 3 |
| **Итого до Launch** | **~5–7 месяцев** | **3–5 человек** | |

---

## ⚠️ Ключевые риски и митигация

| Риск | Вероятность | Impact | Митигация |
| :--- | :--- | :--- | :--- |
| Качество AI-видео недостаточно | Высокая | Critical | Hybrid approach: AI + stock footage + human QA; A/B test провайдеров; early user testing |
| Grok API нестабилен / дорог | Средняя | High | Fallback на GPT-4o / Claude; кэширование похожих запросов; batch processing; cost monitoring |
| Низкая конверсия в оплату | Средняя | High | Freemium модель; бесплатные превью; A/B pricing; user interviews; funnel optimization |
| Права на контент / deepfake abuse | Высокая | Critical | Mandatory moderation; watermarking; ToS + content policy; age verification; takedown process |
| Долгая генерация (>5 мин) | Средняя | Medium | Queue with ETA; progressive preview; notification on complete; caching popular templates |
| Конкуренты (HeyGen, D-ID) | Высокая | Medium | Нишевая фокусировка (поздравления); superior UX; RU market first; personalization depth |
| Регуляторные изменения (AI law) | Средняя | High | Monitor legislation; flexible architecture; legal consultation; compliance buffer |

---

## 🎯 Следующие шаги (Sprint 2)

1. **Фаза 1.1: Recipients — Upload Photo** (1 неделя)
   - [x] Photo upload API with asset linking (`recipient_assets` FK)
   - [ ] CSV/JSON contact import
   - [x] Integration tests for upload + linking flow (8 tests)

2. **Фаза 1.3: Creative Brief Wizard — доработка** (1 неделя)
   - [x] State machine validation: `draft → in_progress → completed`
   - [x] Dynamic questions based on `relationship_type` + `occasion`
   - [x] Autosave (every 30s)
   - [x] Brief summary preview
   - [x] 13 integration tests

3. **Фаза 1.4: Script Generation — Fallback** (1 неделя)
   - [x] AI fallback to cached templates on provider error
   - [x] Circuit breaker integration
   - [x] 6 integration tests

4. **Фаза 2.3: Template Rendering — Image/Video insertion** (1 неделя)
   - [x] Image/video asset insertion into scenes
   - [x] Audio overlay support
   - [x] 7 integration tests

5. **Фаза 2.3: Template Rendering — Low-res preview** (1 неделя)
   - [ ] 360p preview generation within 30s
   - [ ] Watermark overlay on preview

6. **Фаза 2.6: Video Generation Lab** (2 недели)
   - [ ] DB schema for lab experiments
   - [ ] Photo upload for batch testing
   - [ ] Benchmark runner (15 scenarios × 3–4 models)
   - [ ] Recipe auto-generation from results

7. **Фаза 3.1: Payment — Transaction History** (1 неделя)
   - [x] Ledger transaction listing API
   - [x] Admin UI for transaction history
   - [x] Integration tests for ledger transactions (7 tests)

8. **Фаза 4: Onboarding Flow — реализация в веб** (2 недели)
   - [x] About Me page (gender/age collection)
   - [x] Photos page with quality check
   - [x] Home page with bottom nav

9. **Фаза 6: Security — GDPR compliance** (1 неделя)
   - [x] Account deletion endpoint (soft delete + scheduled deletion + hard delete admin)
   - [x] GDPR data export endpoint (JSON + CSV)
   - [x] 13 integration tests for GDPR compliance

10. **Фаза 6: Testing Infrastructure** (2 недели)
    - [x] Increased backend test coverage (57% → 58%, 96 → 111 tests)
    - [x] Added admin endpoint tests (13 tests)
    - [x] Added script generation API endpoint tests (2 tests)
    - [x] Testcontainers for Postgres/Redis integration tests (CI `test-integration`)
    - [ ] API contract testing (Pact)
    - [ ] Playwright E2E for critical user journeys
    - [x] Load testing (Locust — public GET scenarios in CI `load-test`; 100 RPS / p99 < 500 ms target for full scenario)

---

## 📚 Полезные ссылки

- [Техническое задание](./ДарАГЕНТ.txt)
- [MVP Specification — границы Lite / Premium](./ТЗ_MVP.md)
- [P0/P1 Fix Prompt](./daragent-fix-prompt.md)
- [README — запуск, настройки, миграции](./README.md)
- [Отчёт приёмки — проверки, миграции, настройки, деплой](./ACCEPTANCE_REPORT.md)
- [API Documentation](./docs/API_SPECIFICATION.md) · OpenAPI: `GET /openapi.json`
- [Architecture Decision Records](./docs/adr/) *(TODO)*
- [Figma Designs](https://figma.com/file/xxx) *(TODO)*
- [Notion Board](https://notion.so/xxx) *(TODO)*

---

*Этот документ является живым и обновляется по мере развития проекта. Последнее обновление: 2026-12-23.*
