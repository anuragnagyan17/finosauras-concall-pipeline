"""
Configuration loading module for Finosauras pipeline.
Loads settings from environment variables and .env file with pydantic-settings.
"""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    GEMINI_API_KEY: str = Field(default="", description="Google Gemini API Key")
    DATABASE_URL: str = Field(default="sqlite:///./data/finosauras.db", description="Database connection string")
    POLL_INTERVAL_SECONDS: int = Field(default=300, description="Watcher polling interval in seconds")
    COMPANY_WATCHLIST: str = Field(default="HDFCBANK,MARUTI,SUNPHARMA,INFY,HINDUNILVR", description="Comma-separated company symbols")
    SERVER_HOST: str = Field(default="0.0.0.0", description="FastAPI host")
    SERVER_PORT: int = Field(default=8000, description="FastAPI port")
    
    # Watcher friction and backoff settings
    REQUEST_DELAY_SECONDS: float = Field(default=1.5, description="Sleep between external exchange API requests")
    MAX_RETRIES: int = Field(default=3, description="Maximum retry attempts on network error/timeout")
    BACKOFF_FACTOR: float = Field(default=2.0, description="Exponential backoff factor for retries")
    DATA_RAW_DIR: str = Field(default="./data/raw", description="Directory for raw downloaded PDFs")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @property
    def watchlist_symbols(self) -> list[str]:
        return [sym.strip() for sym in self.COMPANY_WATCHLIST.split(",") if sym.strip()]

    @property
    def raw_data_path(self) -> Path:
        p = Path(self.DATA_RAW_DIR)
        p.mkdir(parents=True, exist_ok=True)
        return p


settings = Settings()
