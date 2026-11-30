"""Server configuration, read from environment variables."""
import os
from dataclasses import dataclass


def _bool(name, default):
    v = os.getenv(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    data_dir: str                  # where uploads, outputs and job state are stored
    max_upload_mb: int
    max_jobs_kept: int
    cors_origins: tuple
    use_gpu_if_available: bool = True

    @staticmethod
    def from_env():
        return Settings(
            data_dir=os.getenv("DATA_DIR", os.path.join(os.getcwd(), "data")),
            max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "25")),
            max_jobs_kept=int(os.getenv("MAX_JOBS_KEPT", "500")),
            cors_origins=tuple(o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()),
            use_gpu_if_available=_bool("USE_GPU", True),
        )
