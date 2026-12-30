"""Create .env, adding any missing secrets with fresh random values. Existing values are never changed."""

import secrets
from pathlib import Path

target = Path(__file__).resolve().parent.parent / ".env"
defaults = {
    "OWNER_DB_PASSWORD": secrets.token_hex(24),
    "APP_DB_PASSWORD": secrets.token_hex(24),
    "NEXUS_JWT_SECRET": secrets.token_hex(48),
    "SIM_TOKEN": secrets.token_hex(24),
    "SIM_DB_PASSWORD": secrets.token_hex(24),
    "SANDBOX_TOKEN": secrets.token_hex(24),
    "GRAFANA_PASSWORD": secrets.token_hex(16),
    "WEB_PORT": "3000",
    "API_PORT": "8000",
}
existing = target.read_text(encoding="utf-8") if target.exists() else ""
present = {line.split("=", 1)[0] for line in existing.splitlines() if "=" in line}
missing = {k: v for k, v in defaults.items() if k not in present}
if missing:
    if existing and not existing.endswith("\n"):
        existing += "\n"
    target.write_text(existing + "".join(f"{k}={v}\n" for k, v in missing.items()), encoding="utf-8")
    print(f"Added to .env: {', '.join(missing)}")
else:
    print(".env is complete; unchanged.")
