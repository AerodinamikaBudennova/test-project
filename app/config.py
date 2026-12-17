from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_PROMPT_CACHE_SECONDS = 15 * 60


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", str_strip_whitespace=True)

    database_path: Path = Path("hintwise.sqlite3")
    prompt_cache_seconds: int = Field(default=DEFAULT_PROMPT_CACHE_SECONDS, ge=0)
    mock_llm: bool = False
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = ""
    request_timeout: float = Field(default=30, gt=0, allow_inf_nan=False)
    max_attempts: int = Field(default=3, ge=1, le=3)
    initial_retry_delay: float = Field(default=0.5, gt=0, allow_inf_nan=False)
    max_retry_delay: float = Field(default=5, gt=0, allow_inf_nan=False)
    generation_deadline: float = Field(default=30, gt=0, allow_inf_nan=False)
