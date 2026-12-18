"""Runtime configuration, loaded from environment (VGET_* / backend/.env)."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="VGET_", extra="ignore"
    )

    # --- Auth ---
    dev_auth_bypass: bool = False
    google_client_ids: str = ""
    allowlist: str = ""
    jwt_secret: str = "dev-insecure-change-me"
    jwt_ttl_seconds: int = 3600

    # --- Reverse proxy ---
    # Public path prefix that the reverse proxy strips before forwarding, e.g.
    # "/vget" when served at https://api.bitrail.com/vget/. Empty = served at /.
    # Passed to FastAPI as root_path so /docs, /redoc and the OpenAPI "servers"
    # entry point at the public URLs. Routes themselves stay unprefixed.
    root_path: str = ""

    # --- CORS ---
    cors_origins: str = "*"

    # --- Downloads ---
    work_dir: str = "/tmp/vget"
    # Finished and failed jobs (files + in-memory record) are deleted this many
    # seconds after they finished. Job dirs left behind by a previous run are
    # deleted too. 0 or less disables cleanup.
    job_ttl_seconds: int = 3600
    # How often the background cleanup runs. 0 = min(60, ttl / 2) seconds.
    cleanup_interval_seconds: int = 0
    max_filesize_mb: int = 2048
    # Cap on the total bytes stored in work_dir (all job dirs together).
    # Before a new job starts, if the work dir holds this many bytes or more,
    # finished/failed job dirs are evicted oldest first until it is under the
    # cap. If it is still at or over the cap (active downloads hold the space),
    # POST /jobs answers 507 Insufficient Storage. 0 disables the cap.
    max_work_bytes: int = 8589934592  # 8 GiB

    @property
    def normalized_root_path(self) -> str:
        p = self.root_path.strip().strip("/")
        return f"/{p}" if p else ""

    @property
    def allowed_emails(self) -> set[str]:
        return {e.strip().lower() for e in self.allowlist.split(",") if e.strip()}

    @property
    def accepted_client_ids(self) -> list[str]:
        return [c.strip() for c in self.google_client_ids.split(",") if c.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()] or ["*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
