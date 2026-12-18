import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env', interpolate=False)


def _require_env(name):
    value = os.environ.get(name)
    if value is None or not str(value).strip():
        raise ImproperlyConfigured(
            f"Missing required environment variable {name}. "
            "Set it in My_ERP/.env (see My_ERP/.env.example)."
        )
    return value.strip()


def _env_bool(name):
    value = _require_env(name).lower()
    if value in ('1', 'true', 'yes', 'on'):
        return True
    if value in ('0', 'false', 'no', 'off'):
        return False
    raise ImproperlyConfigured(
        f"Environment variable {name} must be a boolean "
        "(true/false/1/0/yes/no/on/off)."
    )


SECRET_KEY = _require_env('DJANGO_SECRET_KEY')
DEBUG = _env_bool('DEBUG')
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv('ALLOWED_HOSTS', '').split(',')
    if host.strip()
]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Third-party
    'rest_framework',
    'rest_framework_simplejwt',
    'corsheaders',
    # Local
    'apps.Users.apps.UsersConfig',
    'apps.Finance.apps.FinanceConfig',
    'apps.Payroll.apps.PayrollConfig',
    'apps.Assets.apps.AssetsConfig',
    'apps.AP.apps.APConfig',
    'apps.AR.apps.ARConfig',
    'apps.Inventory.apps.InventoryConfig',
    'apps.Orders.apps.OrdersConfig',
    'apps.Purchase.apps.PurchaseConfig',
    'apps.Reporting.apps.ReportingConfig',
    'apps.Billing.apps.BillingConfig',
    'apps.Contact.apps.ContactConfig',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',          # must be first
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'Backend.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'Backend.wsgi.application'

# ── PostgreSQL ─────────────────────────────────────────────────
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': _require_env('DB_NAME'),
        'USER': _require_env('DB_USER'),
        'PASSWORD': _require_env('DB_PASSWORD'),
        'HOST': _require_env('DB_HOST'),
        'PORT': _require_env('DB_PORT'),
    }
}

# ── DRF + JWT ──────────────────────────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'apps.Users.session.NexaJWTAuthentication',
    ),
    'DEFAULT_RENDERER_CLASSES': [
        'rest_framework.renderers.JSONRenderer',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 50,
    'EXCEPTION_HANDLER': 'apps.Users.exceptions.nexa_exception_handler',
    'DEFAULT_THROTTLE_RATES': {
        'contact': '5/hour',
    },
}

# ── CORS ───────────────────────────────────────────────────────
CORS_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:3001",
]

CORS_EXPOSE_HEADERS = [
    'X-Nexa-Auth-Phase',
    'Content-Disposition',
]

# Server-only. An empty secret keeps checkout unavailable and never reaches the browser.
PAYSTACK_SECRET_KEY = os.environ.get('PAYSTACK_SECRET_KEY', '').strip()
PAYSTACK_CALLBACK_URL = os.environ.get('PAYSTACK_CALLBACK_URL', 'http://localhost:3000/home').strip()
PAYSTACK_API_BASE = 'https://api.paystack.co'

# Server-only contact mail. Empty SMTP settings keep the form from claiming a message was sent.
def _optional_env(name, default=''):
    value = os.environ.get(name)
    if value is None:
        return default
    cleaned = str(value).strip()
    return cleaned or default


def _env_flag(name, default=True):
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in {'1', 'true', 'yes', 'on'}


def _env_port(name, default=587):
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        return default


EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = _optional_env('EMAIL_HOST')
EMAIL_PORT = _env_port('EMAIL_PORT')
EMAIL_HOST_USER = _optional_env('EMAIL_HOST_USER')
EMAIL_HOST_PASSWORD = _optional_env('EMAIL_HOST_PASSWORD')
EMAIL_USE_TLS = _env_flag('EMAIL_USE_TLS', True)
DEFAULT_FROM_EMAIL = _optional_env('DEFAULT_FROM_EMAIL', 'nexaerp.contact@gmail.com')
CONTACT_TO_EMAIL = _optional_env('CONTACT_TO_EMAIL', 'nexaerp.contact@gmail.com')

# ── Firebase Auth Backend ──────────────────────────────────────
AUTHENTICATION_BACKENDS = [
    'apps.Users.backends.FirebaseAuthBackend',
    'django.contrib.auth.backends.ModelBackend',
]

# ── Password Validation ────────────────────────────────────────
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Nairobi'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
