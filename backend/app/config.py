"""Configurações lidas de variáveis de ambiente."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value if value else default


MODEL = _env("ENGENHEAIRO_MODEL", "claude-opus-5-5")
EFFORT = _env("ENGENHEAIRO_EFFORT", "high")
USE_FALLBACKS = _env("ENGENHEAIRO_FALLBACKS", "1") == "1"
DB_URL = _env("ENGENHEAIRO_DB", f"sqlite:///{ROOT / 'data' / 'engenheairo.db'}")
UPLOADS_DIR = Path(_env("ENGENHEAIRO_UPLOADS", str(ROOT / "data" / "uploads")))
MODELS_DIR = ROOT / "data" / "modelos"
FRONTEND_DIR = ROOT / "frontend"

# Limite da API para PDFs enviados como documento (32 MB por requisição).
MAX_PDF_BYTES = 30 * 1024 * 1024
