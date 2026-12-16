"""Payment policy for local development."""

import os


def development_payment_bypass_enabled() -> bool:
    if os.getenv("SKIP_PAYMENT", "").strip().lower() != "true":
        return False

    if os.getenv("RENDER") or os.getenv("RAILWAY_ENVIRONMENT"):
        return False

    environments = {
        os.getenv(name, "").strip().lower()
        for name in ("ALWRITY_RUNTIME_MODE", "ENVIRONMENT", "APP_ENV")
    }
    environments.discard("")
    return bool(environments) and environments <= {"local", "dev", "development"}
