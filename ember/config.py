"""Process-wide settings, loaded once at startup. No secrets live here.

Values come from the environment (systemd loads ~/.config/ember/ember.env).
Every backend URL must be loopback; Ember never calls the internet.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

ALLOWED_BACKEND_HOSTS = frozenset({"127.0.0.1", "localhost"})
DEFAULT_MODEL = "qwen3.5:4b"  # more than twice as fast on the P1 as the 9B
DEFAULT_WORKER_MODEL = DEFAULT_MODEL  # 4 of 4 test edits right; llama3.2 0, qwen2.5-coder:7b 1
DEFAULT_GIT_REMOTE = "origin"
DEFAULT_PORT = 8600

# Hard caps (Power of 10 rule 3: nothing grows without a bound).
MAX_USERNAME = 32
MIN_PASSWORD = 10
MAX_PASSWORD = 256
MAX_DISPLAY_NAME = 80
MAX_EMAIL = 120
MAX_QUESTION = 120
MAX_ANSWER = 200
MIN_ANSWER = 2
MAX_TITLE = 120
MAX_MESSAGE_CHARS = 16_000
MAX_LONG_MESSAGE_CHARS = 280_000  # only with a context picked that is big enough (budget.message_chars)
MAX_CONVERSATION_CHARS = 5_000_000
MAX_REPLY_CHARS = 60_000
MAX_CONVERSATIONS_LIST = 300
MAX_MESSAGES_PER_CONVERSATION = 2_000
MAX_CONVERSATIONS_PER_USER = 5_000
MAX_SEARCH_CHARS = 100
MAX_USERS = 50
HISTORY_CHAR_BUDGET = 7_000
HISTORY_MAX_TURNS = 12
SESSION_HOURS = 24 * 7
MAX_SESSIONS_PER_USER = 10
OLLAMA_CONNECT_TIMEOUT_SEC = 30
OLLAMA_STREAM_IDLE_TIMEOUT_SEC = 300
OLLAMA_STREAM_WALL_TIMEOUT_SEC = 600
OLLAMA_SLOT_WAIT_SEC = 20
MODEL_LOAD_SEC = 300  # the 26B is read from disk in one to two minutes
OLLAMA_MAX_STREAM_LINES = 50_000
MAX_HTTP_BYTES = 2_000_000
STREAM_QUEUE_MAX = 32
STREAM_PUT_TIMEOUT_SEC = 30
STREAM_DISCONNECT_POLL_SEC = 0.4
STREAM_HEARTBEAT_SEC = 5
STREAM_WORKER_JOIN_SEC = 8
MIN_NOMAD_SCORE = 0.55
# Borderline Nomad hits below this need lexical overlap with the question.
BORDERLINE_NOMAD_SCORE = 0.72

# Phase 2 command execution limits.
COMMAND_TIMEOUT_SEC = 120
SLOW_COMMAND_SEC = 900  # installs, builds and flashing: cut off halfway they do harm
MAX_OUTPUT_READ = 50_000_000  # bytes; a command that prints more is ended
SSH_CONNECT_TIMEOUT_SEC = 10
MAX_COMMAND_CHARS = 2_000
MAX_OUTPUT_STORE = 8_000
MAX_OUTPUT_TO_MODEL = 2_500
MAX_TARGETS = 50
MAX_CREDENTIALS = 50
MAX_CONTEXT_CHARS = 24_000
# Tool and code work: the model recipes' loose sampling garbles commands.
MAX_LONG_TEXT_REPLY_TOKENS = 1_500  # a small model can start copying a long text and not stop
MAX_LLAMA_TOOL_TOKENS = 3_000  # these can repeat a blank line inside a hidden tool call without end
PASSAGES_HEAD = "Knowledge base passages (cite as [n]; do not invent sources):"
PRECISE_OPTIONS = {"temperature": 0.2, "presence_penalty": 0.0}

# Investigate: one JSON step at a time, then stop. Passwords are not stored.
INVEST_MAX_STEPS = 8
INVEST_TIMEOUT_INSPECT = 45
INVEST_TIMEOUT_NETWORK = 180
INVEST_TIMEOUT_OTHER = 120
INVEST_NOTE_CHARS = 800
INVEST_MAX_NOTES = 8
MAX_HELD_CHATS = 200


def require_loopback_url(url: str, name: str) -> str:
    """Accept only http://127.0.0.1[:port] origins with no credentials or path."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme != "http":
        raise ValueError(f"{name} must use http to loopback")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_BACKEND_HOSTS:
        raise ValueError(f"{name} must point at 127.0.0.1")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{name} must not contain credentials")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError(f"{name} must be an origin only")
    if parsed.port is None:
        return "http://127.0.0.1"
    return f"http://127.0.0.1:{parsed.port}"


def keep_alive(raw: str) -> str | int:
    """How long Ollama keeps a chat model loaded: "30m", "2h", seconds, or -1 for always."""
    raw = raw.strip()
    if re.fullmatch(r"-?\d+", raw):
        return int(raw)
    return raw if re.fullmatch(r"-?(\d+(\.\d+)?(ms|s|m|h))+", raw) else "30m"


OLLAMA_KEEP_ALIVE = keep_alive(os.environ.get("EMBER_KEEP_ALIVE", ""))
# Off on a computer whose card is not the P1's: Ollama then places every model itself.
FILL_CARD = os.environ.get("EMBER_FILL_CARD", "1").strip() != "0"


def _env(name: str, default: str) -> str:
    value = os.environ.get(name, "").strip()
    return value or default


def _env_int(name: str, default: int, low: int, high: int) -> int:
    raw = _env(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if value < low or value > high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


# Raise on a faster machine or a better model; no code change needed.
MAX_TOOL_STEPS = _env_int("EMBER_MAX_TOOL_STEPS", 8, 1, 32)
MAX_BAD_TOOL_CALLS = 2
OUTPUT_PREVIEW_CHARS = 400


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    ollama_url: str
    qdrant_url: str
    default_model: str
    host: str
    port: int
    secure_cookies: bool
    secret_key_file: Path
    kiwix_url: str = ""  # empty: only the Qdrant index is searched
    uploads_dir: Path = Path("/opt/project-nomad/storage/kb_uploads")  # the PDFs in the index
    nomad_url: str = "http://127.0.0.1:8080"  # takes new documents for the index
    shelf_dir: Path = Path.home() / "nomad-manuals"  # Ember's own copies of them, with where each came from

    @property
    def db_path(self) -> Path:
        return self.data_dir / "ember.db"


def load_settings() -> Settings:
    data_dir = Path(_env("EMBER_DATA_DIR", str(Path.home() / ".local/share/ember")))
    return Settings(
        data_dir=data_dir.expanduser().resolve(),
        ollama_url=require_loopback_url(_env("EMBER_OLLAMA_URL", "http://127.0.0.1:11434"), "EMBER_OLLAMA_URL"),
        qdrant_url=require_loopback_url(_env("EMBER_QDRANT_URL", "http://127.0.0.1:6333"), "EMBER_QDRANT_URL"),
        kiwix_url=require_loopback_url(_env("EMBER_KIWIX_URL", "http://127.0.0.1:8090"), "EMBER_KIWIX_URL"),
        nomad_url=require_loopback_url(_env("EMBER_NOMAD_URL", "http://127.0.0.1:8080"), "EMBER_NOMAD_URL"),
        shelf_dir=Path(_env("EMBER_SHELF_DIR", str(Path.home() / "nomad-manuals"))).expanduser(),
        default_model=_env("EMBER_DEFAULT_MODEL", DEFAULT_MODEL),
        host=_env("EMBER_HOST", "127.0.0.1"),
        port=_env_int("EMBER_PORT", DEFAULT_PORT, 1024, 65535),
        secure_cookies=_env("EMBER_SECURE_COOKIES", "1") == "1",
        secret_key_file=Path(_env("EMBER_SECRET_KEY_FILE", str(Path.home() / ".config/ember/secret.key")))
        .expanduser()
        .resolve(),
    )
