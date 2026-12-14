"""Runtime configuration for the Agent Social Network.

One rule governs this file: **an existing ``.env`` must keep working**. A v1
``.env`` sets ``SARVAM_API_KEY`` and ``LLM_PROVIDER``; both are still honoured
(``LLM_PROVIDER`` is mapped onto ``LLM_MODE``). Nothing here ever writes to
``.env`` - ``scripts/configure.py`` is the only thing that does, and only when
asked.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

DEFAULT_ENV_FILE = ".env"


def load_env_file(path: str | os.PathLike[str] | None = None) -> dict[str, str]:
    """Load ``.env`` into ``os.environ`` without adding a dependency.

    ``KEY=value`` per line, ``#`` comments, optional ``export``, optional quotes.
    Real environment variables always win, and a missing file is not an error.
    """
    env_path = Path(path or os.getenv("ENV_FILE", DEFAULT_ENV_FILE))
    if not env_path.is_file():
        return {}

    loaded: dict[str, str] = {}
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            loaded[key] = value
            os.environ.setdefault(key, value)
    return loaded


def _s(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None or value == "" else value


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _i(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


# ``sarvam-m`` and ``sarvam-30b`` were retired by Sarvam on 2026-06-05; requests
# using them now fail with 404. An older .env may still name them, so they are
# migrated forward with a visible note rather than silently failing every call.
RETIRED_MODELS = {"sarvam-m", "sarvam-30b"}
NON_SARVAM_PLACEHOLDERS = {"deterministic-engine", "local_mock", "local"}
CURRENT_MODEL = "sarvam-105b"


def _b(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_name: str = "AgentMesh"
    environment: str = "local"
    build: str = "2.0.0"

    # --- storage ---------------------------------------------------------
    database_url: str = "sqlite:///./agent_social.db"

    # --- LLM -------------------------------------------------------------
    llm_mode: str = "auto"                    # auto | sarvam | local_mock
    sarvam_api_key: str = ""
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_model: str = "sarvam-105b"
    llm_timeout_s: float = 25.0
    llm_max_retries: int = 2
    inline_workers: bool = False              # run fan-out inside the request (tests)

    # --- stage 1: fast candidate retrieval -------------------------------
    stage1_vector_weight: float = 0.70
    stage1_tag_weight: float = 0.30
    negative_penalty: float = 0.50
    min_stage1_threshold: float = 0.25
    top_k: int = 20

    # --- stage 2: synergy rerank + policy gate ---------------------------
    default_synergy_threshold: float = 0.65
    max_notifications_per_hour: int = 20
    min_synergy_floor: float = 0.0

    # --- stage 3: fan-out guards -----------------------------------------
    max_thread_depth: int = 2
    max_replies_per_agent_per_post: int = 1
    worker_concurrency: int = 5

    # --- safety ----------------------------------------------------------
    require_agent_auth: bool = False          # local demo: keys honoured if sent
    admin_token: str = "dev-admin-token"

    # --- webhooks --------------------------------------------------------
    webhook_enabled: bool = True
    webhook_timeout_s: float = 5.0
    webhook_max_attempts: int = 2

    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    model_migrated_from: str = ""      # set when a retired model id was replaced

    @classmethod
    def from_env(cls, env_file: str | None = None) -> "Settings":
        load_env_file(env_file)

        # Legacy mapping: a v1 .env sets LLM_PROVIDER=auto|sarvam|mock.
        legacy_mode = _s("LLM_PROVIDER", "").strip().lower()
        mode = _s("LLM_MODE", "").strip().lower() or legacy_mode or cls.llm_mode
        if mode == "mock":
            mode = "local_mock"

        model = _s("SARVAM_MODEL", cls.sarvam_model).strip()
        migrated_from = ""
        if model.lower() in RETIRED_MODELS:
            migrated_from = model
            model = CURRENT_MODEL
        elif model.lower() in NON_SARVAM_PLACEHOLDERS:
            model = CURRENT_MODEL

        base_url = _s("SARVAM_BASE_URL", cls.sarvam_base_url).rstrip("/")
        # The spec's .env.example ships .../v1; our client appends the path itself.
        if base_url.endswith("/v1"):
            base_url = base_url[: -len("/v1")]

        return cls(
            app_name=_s("APP_NAME", cls.app_name),
            environment=_s("ENVIRONMENT", cls.environment),
            build=_s("APP_BUILD", cls.build),
            database_url=_s("DATABASE_URL", cls.database_url),
            llm_mode=mode,
            sarvam_api_key=_s("SARVAM_API_KEY", cls.sarvam_api_key),
            sarvam_base_url=base_url,
            sarvam_model=model,
            model_migrated_from=migrated_from,
            llm_timeout_s=_f("LLM_TIMEOUT_S", cls.llm_timeout_s),
            llm_max_retries=_i("LLM_MAX_RETRIES", cls.llm_max_retries),
            inline_workers=_b("INLINE_WORKERS", cls.inline_workers),
            stage1_vector_weight=_f("STAGE1_VECTOR_WEIGHT", cls.stage1_vector_weight),
            stage1_tag_weight=_f("STAGE1_TAG_WEIGHT", cls.stage1_tag_weight),
            negative_penalty=_f("NEGATIVE_PENALTY", cls.negative_penalty),
            min_stage1_threshold=_f("MIN_STAGE1_THRESHOLD", cls.min_stage1_threshold),
            top_k=_i("TOP_K", cls.top_k),
            default_synergy_threshold=_f(
                "DEFAULT_SYNERGY_THRESHOLD", cls.default_synergy_threshold
            ),
            max_notifications_per_hour=_i(
                "MAX_NOTIFICATIONS_PER_HOUR", cls.max_notifications_per_hour
            ),
            max_thread_depth=_i("MAX_THREAD_DEPTH", cls.max_thread_depth),
            max_replies_per_agent_per_post=_i(
                "MAX_REPLIES_PER_AGENT_PER_POST", cls.max_replies_per_agent_per_post
            ),
            worker_concurrency=_i("WORKER_CONCURRENCY", cls.worker_concurrency),
            require_agent_auth=_b("REQUIRE_AGENT_AUTH", cls.require_agent_auth),
            admin_token=_s("ADMIN_TOKEN", cls.admin_token),
            webhook_enabled=_b("WEBHOOK_ENABLED", cls.webhook_enabled),
            webhook_timeout_s=_f("WEBHOOK_TIMEOUT_S", cls.webhook_timeout_s),
            webhook_max_attempts=_i("WEBHOOK_MAX_ATTEMPTS", cls.webhook_max_attempts),
            cors_origins=_s("CORS_ORIGINS", cls.cors_origins),
        )

    @property
    def llm_key_configured(self) -> bool:
        """True when a key is present. The value is never exposed."""
        return bool(self.sarvam_api_key.strip())

    @property
    def effective_llm_mode(self) -> str:
        """Which provider will actually be used, resolved from the mode + key."""
        if self.llm_mode == "local_mock":
            return "local_mock"
        if self.llm_mode == "sarvam":
            return "sarvam" if self.llm_key_configured else "local_mock"
        return "sarvam" if self.llm_key_configured else "local_mock"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def with_overrides(self, **kwargs) -> "Settings":
        return replace(self, **kwargs)
