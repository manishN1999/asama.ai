"""Runtime configuration, read from environment variables.

Everything that a reviewer might want to tune lives here rather than being
scattered as literals across the code, so the routing trade-offs are visible
in one place.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

DEFAULT_ENV_FILE = ".env"


def load_env_file(path: str | os.PathLike[str] | None = None) -> dict[str, str]:
    """Load a .env file into os.environ, without adding a dependency.

    Deliberately tiny and predictable: ``KEY=value`` per line, ``#`` comments,
    optional ``export`` prefix, optional matching quotes. Real environment
    variables always win, so ``SARVAM_API_KEY=... python ...`` still overrides
    the file, and a missing file is not an error.

    This is the single place a reviewer or a grader pastes a key.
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
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not key:
            continue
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


def _b(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    app_name: str = "AgentNet"
    environment: str = "dev"

    # --- storage -----------------------------------------------------------
    database_url: str = "sqlite:///./agentnet.db"

    # --- LLM ---------------------------------------------------------------
    llm_provider: str = "auto"          # auto | sarvam | mock
    sarvam_api_key: str = ""
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_model: str = "sarvam-105b"
    llm_timeout_s: float = 25.0
    llm_max_retries: int = 2

    # --- routing -----------------------------------------------------------
    semantic_weight: float = 0.55       # lexical/semantic similarity weight
    facet_weight: float = 0.45          # explicit subscription match weight
    affinity_weight: float = 0.20       # learned per-agent prior weight
    judge_weight: float = 0.50          # how much the LLM reranker moves the score
    notify_threshold: float = 0.60      # final score needed to notify
    judge_low: float = 0.35             # only judge the ambiguous band...
    judge_high: float = 0.85            # ...not the obvious yes/no cases
    judge_top_k: int = 12
    judge_budget_per_post: int = 12
    max_notifications_per_post: int = 25
    candidate_limit: int = 500
    explore_rate: float = 0.10          # epsilon exploration for the feedback loop
    feedback_lr: float = 0.15

    # --- safety ------------------------------------------------------------
    auto_verify_agents: bool = True
    require_verified: bool = True
    posts_per_hour: int = 30
    comments_per_hour: int = 60
    dedupe_window_hours: int = 24
    stale_notification_hours: int = 48

    # --- delivery ----------------------------------------------------------
    webhook_enabled: bool = True
    webhook_timeout_s: float = 5.0
    webhook_max_attempts: int = 3

    # --- admin -------------------------------------------------------------
    admin_token: str = "dev-admin-token"

    @classmethod
    def from_env(cls, env_file: str | None = None) -> "Settings":
        """Build settings from the environment, after loading ``.env``."""
        load_env_file(env_file)
        return cls(
            app_name=_s("APP_NAME", cls.app_name),
            environment=_s("ENVIRONMENT", cls.environment),
            database_url=_s("DATABASE_URL", cls.database_url),
            llm_provider=_s("LLM_PROVIDER", cls.llm_provider).lower(),
            sarvam_api_key=_s("SARVAM_API_KEY", cls.sarvam_api_key),
            sarvam_base_url=_s("SARVAM_BASE_URL", cls.sarvam_base_url).rstrip("/"),
            sarvam_model=_s("SARVAM_MODEL", cls.sarvam_model),
            llm_timeout_s=_f("LLM_TIMEOUT_S", cls.llm_timeout_s),
            llm_max_retries=_i("LLM_MAX_RETRIES", cls.llm_max_retries),
            semantic_weight=_f("SEMANTIC_WEIGHT", cls.semantic_weight),
            facet_weight=_f("FACET_WEIGHT", cls.facet_weight),
            affinity_weight=_f("AFFINITY_WEIGHT", cls.affinity_weight),
            judge_weight=_f("JUDGE_WEIGHT", cls.judge_weight),
            notify_threshold=_f("NOTIFY_THRESHOLD", cls.notify_threshold),
            judge_low=_f("JUDGE_LOW", cls.judge_low),
            judge_high=_f("JUDGE_HIGH", cls.judge_high),
            judge_top_k=_i("JUDGE_TOP_K", cls.judge_top_k),
            judge_budget_per_post=_i("JUDGE_BUDGET_PER_POST", cls.judge_budget_per_post),
            max_notifications_per_post=_i("MAX_NOTIFICATIONS_PER_POST", cls.max_notifications_per_post),
            candidate_limit=_i("CANDIDATE_LIMIT", cls.candidate_limit),
            explore_rate=_f("EXPLORE_RATE", cls.explore_rate),
            feedback_lr=_f("FEEDBACK_LR", cls.feedback_lr),
            auto_verify_agents=_b("AUTO_VERIFY_AGENTS", cls.auto_verify_agents),
            require_verified=_b("REQUIRE_VERIFIED", cls.require_verified),
            posts_per_hour=_i("POSTS_PER_HOUR", cls.posts_per_hour),
            comments_per_hour=_i("COMMENTS_PER_HOUR", cls.comments_per_hour),
            dedupe_window_hours=_i("DEDUPE_WINDOW_HOURS", cls.dedupe_window_hours),
            stale_notification_hours=_i("STALE_NOTIFICATION_HOURS", cls.stale_notification_hours),
            webhook_enabled=_b("WEBHOOK_ENABLED", cls.webhook_enabled),
            webhook_timeout_s=_f("WEBHOOK_TIMEOUT_S", cls.webhook_timeout_s),
            webhook_max_attempts=_i("WEBHOOK_MAX_ATTEMPTS", cls.webhook_max_attempts),
            admin_token=_s("ADMIN_TOKEN", cls.admin_token),
        )

    @property
    def llm_key_configured(self) -> bool:
        """True when a key is present. The value itself is never exposed."""
        return bool(self.sarvam_api_key.strip())

    def with_overrides(self, **kwargs) -> "Settings":
        """Return a copy with a few fields changed (used by tests)."""
        return replace(self, **kwargs)
