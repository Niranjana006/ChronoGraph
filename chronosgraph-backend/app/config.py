from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    neo4j_uri: str
    neo4j_user: str
    neo4j_password: str
    postgres_dsn: str
    redis_url: str
    jwt_secret: str
    
    # Optional / phase 2 variables mapped with default values or Optional
    llm_provider: str = "groq"
    llm_api_key: str | None = None
    llm_model: str = "llama3-8b-8192"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    auto_resolve_confidence_threshold: float = 0.78
    conflict_auto_resolve_threshold: float = 0.80
    full_sweep_cron: str = "0 2 * * *"

    # --- Optional experiment flags. Defaults preserve existing behaviour. ---
    # Redis prompt cache on/off (evaluation sets this to False).
    llm_cache_enabled: bool = True
    # Artificial sleep (seconds) before each outgoing LLM request (was hard-coded 2.0).
    llm_throttle_seconds: float = 2.0
    # None = keep the OpenAI SDK default (2 internal retries); 0 makes retries visible to tenacity.
    llm_max_retries: int | None = None
    # Enables app.instrumentation recording (still requires a Recorder to be active).
    chronos_metrics: bool = False

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

settings = Settings()
