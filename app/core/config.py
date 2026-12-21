from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Ops Platform"
    app_version: str = "0.1.0"
    debug: bool = True
    database_url: str = "mysql+pymysql://ops:ops@127.0.0.1:3306/ops?charset=utf8mb4"
    secret_key: str = "dev-only-change-me"
    secret_keys: str = ""
    access_token_expire_minutes: int = 1440
    dingtalk_webhook: str = ""
    wecom_webhook: str = ""
    webhook_timeout_seconds: float = 10.0
    scheduler_enabled: bool = True

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
