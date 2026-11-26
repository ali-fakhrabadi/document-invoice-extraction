"""Test settings, applied before the application reads its configuration.

Unit tests need no services. Integration tests (tests/integration) use a real PostgreSQL; its
connection comes from EXTRACT_DB_* variables set by the test runner (the ``devtools`` Compose
service or the CI job).
"""

from __future__ import annotations

import os
import tempfile

TEST_ENV = {
    "EXTRACT_ENVIRONMENT": "test",
    "EXTRACT_JWT_SECRET": "test-jwt-secret-" + "x" * 32,
    "EXTRACT_LLM_PROVIDER": "fixture",
    "EXTRACT_RATE_LIMIT_LOGIN_PER_MINUTE": "1000",
    "EXTRACT_RATE_LIMIT_UPLOAD_PER_MINUTE": "1000",
    "EXTRACT_STORAGE_DIR": tempfile.mkdtemp(prefix="extract-test-storage-"),
    "EXTRACT_DERIVED_DIR": tempfile.mkdtemp(prefix="extract-test-derived-"),
    "EXTRACT_WORKER_HEARTBEAT_FILE": os.path.join(tempfile.gettempdir(), "extract-test-heartbeat"),
    "EXTRACT_WORKER_BACKOFF_BASE_S": "0.1",
}
for key, value in TEST_ENV.items():
    os.environ.setdefault(key, value)
