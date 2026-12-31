import os
import sys
from pathlib import Path

from modules.apphub.discovery import discover_django_apps


BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "unsafe-development-key")
DEBUG = os.getenv("DJANGO_DEBUG", "False").lower() == "true"
ALLOWED_HOSTS = [item.strip() for item in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if item.strip()]
CSRF_TRUSTED_ORIGINS = [
    item.strip()
    for item in os.getenv("DJANGO_CSRF_TRUSTED_ORIGINS", "http://localhost:8010,http://127.0.0.1:8010").split(",")
    if item.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "channels",
    "core.apps.CoreConfig",
    "modules.sales.apps.SalesConfig",
    "modules.organization.apps.OrganizationConfig",
    "modules.apphub.apps.AppHubConfig",
    "modules.approval_workflow.apps.ApprovalWorkflowConfig",
    "modules.inventory.apps.InventoryConfig",
    "modules.hr.apps.HRConfig",
    "modules.purchase.apps.PurchaseConfig",
    "modules.construction.apps.ConstructionConfig",
    "modules.finance.apps.FinanceConfig",
    "modules.crm.apps.CRMConfig",
    "modules.operations.apps.OperationsConfig",
    "modules.education.apps.EducationConfig",
    "modules.pos.apps.POSConfig",
    "modules.localization.apps.LocalizationConfig",
    "modules.database_manager.apps.DatabaseManagerConfig",
] + discover_django_apps()

# Manufacturing owns the gsshop_operations migration history while retaining
# the historical app label and table names for existing databases.
MIGRATION_MODULES = {
    "gsshop_operations": "addons.manufacturing.gs_manuf.migrations",
    # The add-on owns the implementation, but its models deliberately retain
    # the historical gsshop_operations app label. Do not load the same
    # migration package a second time under the physical add-on label.
    "gs_manuf": None,
}

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "modules.database_manager.middleware.DatabaseSelectionMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "modules.apphub.middleware.DeveloperImpersonationMiddleware",
    "modules.organization.middleware.OrganizationContextMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "erp_gsshop.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.navigation",
                "modules.organization.context_processors.organization_context",
            ],
        },
    },
]

WSGI_APPLICATION = "erp_gsshop.wsgi.application"
ASGI_APPLICATION = "erp_gsshop.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("POSTGRES_DB", "erp_gsshop"),
        "USER": os.getenv("POSTGRES_USER", "erp_gsshop"),
        "PASSWORD": os.getenv("POSTGRES_PASSWORD", "erp_gsshop"),
        "HOST": os.getenv("DATABASE_HOST", "db"),
        "PORT": os.getenv("DATABASE_PORT", "5432"),
        "CONN_MAX_AGE": 60,
    }
}
DATABASE_ROUTERS = ["modules.database_manager.runtime.SelectedDatabaseRouter"]

ERP_DATABASE_PREFIX = os.getenv("ERP_DATABASE_PREFIX", "erp_gsshop").strip().lower()
ERP_DATABASE_COOKIE = os.getenv("ERP_DATABASE_COOKIE", "erp_gsshop_database")
ERP_DATABASE_BACKUP_DIR = os.getenv("ERP_DATABASE_BACKUP_DIR", str(BASE_DIR / "backups"))
ERP_DATABASE_MANAGER_SESSION_SECONDS = int(os.getenv("ERP_DATABASE_MANAGER_SESSION_SECONDS", "900"))

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "id"
TIME_ZONE = "Asia/Jakarta"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if "test" in sys.argv
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
}
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "login"
# Start authenticated users in the native AI workspace.  The assistant view
# safely falls back to the dashboard when its app, permission, or company
# context is unavailable; explicit ?next= destinations still take priority.
LOGIN_REDIRECT_URL = "erpshop_moduleai_assistant:home"
LOGOUT_REDIRECT_URL = "login"

EMAIL_BACKEND = os.getenv(
    "EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend"
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "localhost")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "25"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "False").lower() == "true"
EMAIL_USE_SSL = os.getenv("EMAIL_USE_SSL", "False").lower() == "true"
EMAIL_TIMEOUT = int(os.getenv("EMAIL_TIMEOUT", "30"))
EMAIL_FILE_PATH = os.getenv("EMAIL_FILE_PATH", str(BASE_DIR / "mail_outbox"))
DEFAULT_FROM_EMAIL = os.getenv(
    "DEFAULT_FROM_EMAIL", "ERP GSSHOP <noreply@gsshop.local>"
)

CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://redis:6379/1")
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {"hosts": [os.getenv("CHANNEL_REDIS_URL", "redis://redis:6379/2")]},
    }
}
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 1800
CELERY_BEAT_SCHEDULE = {
    "ai-work-profile-refresh": {
        "task": "erpshop_ai_assistant.refresh_work_profiles",
        "schedule": 300.0,
    },
    "ai-digest-scheduler": {
        "task": "erpshop_ai_assistant.queue_due_digests",
        "schedule": 300.0,
    },
    "ai-coworker-due-crons": {
        "task": "ai_coworker.queue_due_crons",
        "schedule": 60.0,
    },
    "ai-coworker-due-heartbeats": {
        "task": "ai_coworker.queue_due_heartbeats",
        "schedule": 60.0,
    },
    "ai-coworker-due-schedules": {
        "task": "ai_coworker.queue_due_schedules",
        "schedule": 60.0,
    },
    "ai-coworker-expire-tool-approvals": {
        "task": "ai_coworker.expire_due_tool_approvals",
        "schedule": 60.0,
    },
    "ai-baileys-transcript-projection": {
        "task": "erpshop_ai_assistant.project_baileys_transcripts",
        "schedule": 30.0,
    },
    "ai-baileys-digest-queue": {
        "task": "erpshop_ai_assistant.queue_baileys_digests",
        "schedule": 300.0,
    },
    "ai-baileys-digest-worker": {
        "task": "erpshop_ai_assistant.process_baileys_digests",
        "schedule": 300.0,
    },
    "approval-workflow-runtime": {
        "task": "approval_workflow.scan_due_runtime",
        "schedule": 60.0,
    },
    "approval-workflow-outbox": {
        "task": "approval_workflow.drain_outbox",
        "schedule": 30.0,
    },
    "finance-due-asset-disposals": {
        "task": "finance.finalize_due_asset_disposals",
        "schedule": 900.0,
    },
    "finance-due-recurring-journals": {
        "task": "finance.run_due_recurring_journals",
        "schedule": 3600.0,
    },
    "sales-expire-quotations": {
        "task": "sales.expire_quotations",
        "schedule": 86400.0,
    },
    "purchase-expire-vendor-pricelists": {
        "task": "purchase.expire_vendor_pricelists",
        "schedule": 86400.0,
    },
    "purchase-recalculate-vendor-performance": {
        "task": "purchase.recalculate_vendor_performance",
        "schedule": 86400.0,
    },
    "purchase-refresh-vendor-legal-document-expiry": {
        "task": "purchase.refresh_vendor_legal_document_expiry",
        "schedule": 86400.0,
    },
    "hr-interview-notifications": {
        "task": "hr.process_interview_notifications",
        "schedule": 300.0,
    },
}

SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
