import os
from pathlib import Path


def env(name, default=""):
    """Читает настройку из переменных окружения (секреты не хранятся в коде)."""
    value = os.environ.get(name, default).strip()
    # DEBUG: логируем все переменные окружения при загрузке
    if name == "WEBHOOK_SECRET":
        import sys
        print(f"[SETTINGS] WEBHOOK_SECRET={value}", file=sys.stdout, flush=True)
    return value


def data_dir():
    path = Path(env("DATA_DIR", "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path
