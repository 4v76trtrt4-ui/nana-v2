import os
from pathlib import Path


def env(name, default=""):
    """Читает настройку из переменных окружения (секреты не хранятся в коде)."""
    return os.environ.get(name, default).strip()


def data_dir():
    path = Path(env("DATA_DIR", "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path
