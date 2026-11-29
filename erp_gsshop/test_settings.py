"""Fast isolated settings for focused application tests.

The production migration chain is validated separately. Focused model/service
tests build the current schema directly so unrelated historical migrations do
not dominate every implementation loop.
"""

from .settings import *  # noqa: F403


FAST_TEST_SCHEMA = True
TEST_RUNNER = "erp_gsshop.test_runner.FastSchemaDiscoverRunner"


DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": "erp_gsshop_test",
        "TEST": {"NAME": ":memory:"},
    }
}


class DisableMigrations(dict):
    def __contains__(self, item):
        return True

    def __getitem__(self, item):
        return None

    def get(self, key, default=None):
        return None


MIGRATION_MODULES = DisableMigrations()
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
