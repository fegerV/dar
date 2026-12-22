from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    APP_ENV: str = "development"
    APP_DEBUG: bool = True
    APP_SECRET_KEY: str = "change-me"
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000

    DATABASE_URL: str = "postgresql+asyncpg://daragent:daragent@localhost:5432/daragent"

    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_RATE_LIMIT_URL: str = "redis://localhost:6379/1"
    # Disable only for controlled load tests; production keeps rate limiting on.
    RATE_LIMIT_ENABLED: bool = True

    JWT_SECRET_KEY: str = "change-me-jwt"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    JWT_ALGORITHM: str = "HS256"

    STORAGE_PROVIDER: str = "minio"
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_BUCKET: str = "daragent"
    MINIO_SECURE: bool = False

    YANDEX_DISK_OAUTH_TOKEN: str = ""
    YANDEX_DISK_BASE_PATH: str = "/daragent"

    YOOKASSA_SHOP_ID: str = ""
    YOOKASSA_SECRET_KEY: str = ""
    # YooKassa does NOT sign notifications with HMAC. Authenticity is verified by
    # checking the source IP against the official allowlist (see
    # https://yookassa.ru/developers/using-api/webhooks#notification-authentication).
    # YOOKASSA_WEBHOOK_SECRET is kept for backwards compatibility only: when set,
    # an additional HMAC check on the body is performed.
    YOOKASSA_WEBHOOK_SECRET: str = ""
    YOOKASSA_WEBHOOK_ENFORCE_IP: bool = True
    YOOKASSA_WEBHOOK_ALLOWED_IPS: str = (
        "185.71.76.0/27,"
        "185.71.77.0/27,"
        "77.75.153.0/25,"
        "77.75.156.11,"
        "77.75.156.35,"
        "77.75.154.128/25,"
        "2a02:5180::/32"
    )
    YOOKASSA_RETURN_URL: str = "http://localhost:8000/api/v1/payments/callback"
    # Before applying a webhook, re-fetch the payment from YooKassa and compare
    # id, amount, currency and status. Disable only in isolated test runs.
    YOOKASSA_VERIFY_VIA_API: bool = True
    # Comma-separated CIDRs allowed to set X-Forwarded-For. Empty = trust only
    # the direct socket peer.
    TRUSTED_PROXY_IPS: str = ""

    # One-time token guarding POST /admin/setup (first-admin bootstrap).
    # When empty, the endpoint is allowed only outside production.
    ADMIN_BOOTSTRAP_TOKEN: str = ""

    GROK_API_KEY: str = ""
    GROK_MODEL: str = "grok-2-latest"

    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = "noreply@daragent.ru"
    SMTP_USE_TLS: bool = True

    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_PROXY: str | None = None

    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:8080"]

    # Preview generation settings
    PREVIEW_RESOLUTION: str = "640x360"
    PREVIEW_BITRATE: str = "800k"
    PREVIEW_CRF: int = 28
    PREVIEW_WATERMARK_TEXT: str = "DarAgent"
    PREVIEW_WATERMARK_POSITION: str = "bottom-right"
    PREVIEW_WATERMARK_OPACITY: float = 0.5
    PREVIEW_WATERMARK_PADDING: int = 10
    FFMPEG_PATH: str = "ffmpeg"
    FFPROBE_PATH: str = "ffprobe"

    # Lite video generation. A named provider from ai_providers is used; when
    # empty, the highest-priority enabled video provider is selected. Without
    # a configured provider generation start is blocked with a clear status.
    VIDEO_PROVIDER_NAME: str = ""
    VIDEO_MODEL: str = ""
    VIDEO_REQUEST_TIMEOUT_SECONDS: float = 30.0
    VIDEO_POLL_TIMEOUT_SECONDS: float = 900.0
    VIDEO_POLL_INTERVAL_SECONDS: float = 5.0
    VIDEO_MAX_DOWNLOAD_BYTES: int = 100 * 1024 * 1024
    VIDEO_DURATION_TOLERANCE_SEC: float = 0.75
    LITE_DURATION_SEC: int = 6
    LITE_WIDTH: int = 720
    LITE_HEIGHT: int = 1280
    LITE_FPS: int = 30
    STORAGE_SIGNED_URL_TTL_SECONDS: int = 3600
    # Maximum number of final generations (including regenerations) per paid
    # project. Counted by project, so a new idempotency_key cannot bypass it.
    MAX_REGENERATIONS: int = 3
    # Never honoured in production. Explicit opt-in for local/test runs only.
    ALLOW_TEST_VIDEO_ADAPTER: bool = False

    model_config = {"env_file": ".env", "extra": "ignore"}

    def validate_production(self) -> None:
        if self.APP_ENV == "production":
            required = [
                ("APP_SECRET_KEY", self.APP_SECRET_KEY),
                ("JWT_SECRET_KEY", self.JWT_SECRET_KEY),
                ("MINIO_ACCESS_KEY", self.MINIO_ACCESS_KEY),
                ("MINIO_SECRET_KEY", self.MINIO_SECRET_KEY),
                ("YOOKASSA_SHOP_ID", self.YOOKASSA_SHOP_ID),
                ("YOOKASSA_SECRET_KEY", self.YOOKASSA_SECRET_KEY),
                ("DATABASE_URL", self.DATABASE_URL),
            ]
            for name, value in required:
                if not value or value in ("change-me", "change-me-jwt", "minioadmin"):
                    raise RuntimeError(
                        f"Missing required secret: {name}. "
                        f"Set it in the environment or .env file for production."
                    )


settings = Settings()

if settings.APP_ENV == "production":
    settings.validate_production()
