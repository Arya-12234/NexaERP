import os
from pathlib import Path

from django.apps import AppConfig
from django.core.exceptions import ImproperlyConfigured


def firebase_service_account_path():
    raw = os.environ.get('FIREBASE_SERVICE_ACCOUNT_PATH')
    if raw is None or not str(raw).strip():
        raise ImproperlyConfigured(
            'Missing required environment variable FIREBASE_SERVICE_ACCOUNT_PATH. '
            'Set it in My_ERP/.env to the service-account JSON outside the repository.'
        )
    cleaned = str(raw).strip().strip('"').strip("'")
    path = Path(cleaned).expanduser()
    if not path.is_absolute():
        raise ImproperlyConfigured(
            'FIREBASE_SERVICE_ACCOUNT_PATH must be an absolute path.'
        )
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise ImproperlyConfigured(
            'FIREBASE_SERVICE_ACCOUNT_PATH does not point to an existing file.'
        ) from exc
    except OSError as exc:
        raise ImproperlyConfigured(
            'FIREBASE_SERVICE_ACCOUNT_PATH could not be resolved.'
        ) from exc
    if not resolved.is_file():
        raise ImproperlyConfigured(
            'FIREBASE_SERVICE_ACCOUNT_PATH does not point to a file.'
        )
    return resolved


class UsersConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.Users'

    def ready(self):
        import firebase_admin
        from firebase_admin import credentials

        if firebase_admin._apps:
            return
        account_path = firebase_service_account_path()
        firebase_admin.initialize_app(credentials.Certificate(os.fspath(account_path)))
