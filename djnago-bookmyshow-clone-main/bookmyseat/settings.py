"""
Django settings for bookmyseat project.
"""

from pathlib import Path
import os
import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Core / security
# ---------------------------------------------------------------------------
# SECURITY: never hardcode secrets. Set these via environment variables
# (a `.env` file + `python-dotenv`, your host's dashboard, systemd
# EnvironmentFile, Docker secrets, etc). Sensible local-dev fallbacks are
# provided below so `runserver` still works out of the box.
SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-local-dev-key-change-me",
)

DEBUG = os.environ.get("DJANGO_DEBUG", "True") == "True"

ALLOWED_HOSTS = os.environ.get(
    "DJANGO_ALLOWED_HOSTS", ".vercel.app,127.0.0.1,localhost"
).split(",")

CSRF_TRUSTED_ORIGINS = [
    o for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o
]

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',

    'users',
    'movies',
    'payments',
    'notifications',
    'dashboard',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

AUTH_USER_MODEL = 'auth.User'

ROOT_URLCONF = 'bookmyseat.urls'
LOGIN_URL = '/login/'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': ['templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'bookmyseat.wsgi.application'

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
# Defaults to local sqlite for development. In production, set the
# DATABASE_URL environment variable, e.g.:
#   postgresql://USER:PASSWORD@HOST:PORT/DBNAME
# NOTE: a previous version of this file had a *live* Postgres connection
# string (including its password) committed in plaintext. That credential
# must be treated as compromised -- rotate/revoke it on the DB provider and
# never commit real credentials to source control again.
DATABASES = {
    'default': dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = os.environ.get("DJANGO_TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static'] if (BASE_DIR / 'static').exists() else []
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ---------------------------------------------------------------------------
# Caching (Feature 6: analytics dashboard caching)
# ---------------------------------------------------------------------------
# LocMemCache works out of the box for local dev / a single process.
# For a real multi-process deployment, swap this for Redis by installing
# `django-redis` and setting:
#   CACHES = {"default": {"BACKEND": "django_redis.cache.RedisCache",
#                          "LOCATION": os.environ["REDIS_URL"]}}
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "bookmyseat-locmem",
    }
}
ANALYTICS_CACHE_TTL_SECONDS = int(os.environ.get("ANALYTICS_CACHE_TTL_SECONDS", 300))

# ---------------------------------------------------------------------------
# Email (Feature 2: booking confirmation emails)
# ---------------------------------------------------------------------------
# Defaults to the console backend so nothing breaks without SMTP creds.
# For real delivery, set DJANGO_EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
# and the EMAIL_* variables, or point at a transactional provider
# (SendGrid/Mailgun/SES) via their SMTP relay.
EMAIL_BACKEND = os.environ.get(
    "DJANGO_EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", 587))
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "True") == "True"
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")  # use an app password, never your real password
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "BookMySeat <no-reply@bookmyseat.local>")

# background email queue (see notifications app) -- max retry attempts and backoff
EMAIL_QUEUE_MAX_RETRIES = int(os.environ.get("EMAIL_QUEUE_MAX_RETRIES", 5))
EMAIL_QUEUE_BASE_BACKOFF_SECONDS = int(os.environ.get("EMAIL_QUEUE_BASE_BACKOFF_SECONDS", 30))

# ---------------------------------------------------------------------------
# Seat locking (Feature 5)
# ---------------------------------------------------------------------------
SEAT_LOCK_DURATION_SECONDS = int(os.environ.get("SEAT_LOCK_DURATION_SECONDS", 120))  # 2 minutes

# ---------------------------------------------------------------------------
# Payments (Feature 4) -- Razorpay by default (test mode keys go here)
# ---------------------------------------------------------------------------
RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "")
RAZORPAY_WEBHOOK_SECRET = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
# When no keys are configured the app runs in a "mock gateway" mode so the
# whole booking flow (including webhook + idempotency logic) is still
# exercisable locally without a real Razorpay account.
PAYMENTS_MOCK_MODE = not (RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET)

# ---------------------------------------------------------------------------
# Logging (Feature 2 & 4: failed email / payment monitoring)
# ---------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "verbose"},
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": os.path.join(BASE_DIR, "app.log"),
            "maxBytes": 5 * 1024 * 1024,
            "backupCount": 3,
            "formatter": "verbose",
        },
    },
    "loggers": {
        "notifications": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "payments": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "movies": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "dashboard": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
        "django": {"handlers": ["console"], "level": "WARNING", "propagate": False},
    },
}

# ---------------------------------------------------------------------------
# Production security hardening (only enforced when DEBUG=False)
# ---------------------------------------------------------------------------
if not DEBUG:
    SECURE_SSL_REDIRECT = os.environ.get("DJANGO_SECURE_SSL_REDIRECT", "True") == "True"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_BROWSER_XSS_FILTER = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
