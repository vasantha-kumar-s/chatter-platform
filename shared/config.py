from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path

# Path to the .env file in the root directory
ENV_FILE_PATH = Path(__file__).resolve().parent.parent / ".env"

class Settings(BaseSettings):
    environment: str = "development"
    port: int = 8000
    
    # PostgreSQL
    postgres_user: str = "postgres"
    postgres_password: str = "postgres"
    postgres_db: str = "chat_db"
    postgres_host: str = "postgres"
    postgres_port: str = "5432"

    @property
    def postgres_url(self) -> str:
        return f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"

    # MongoDB
    mongo_uri: str = "mongodb://mongo:27017"
    mongo_db: str = "chat_db"

    # Redis
    redis_url: str = "redis://redis:6379"

    # Kafka
    kafka_bootstrap_servers: str = "kafka:29092"

    # Security
    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    # Email (optional external integration for OTP delivery)
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    sender_email: str = ""

    # Supabase (optional external integration for file uploads)
    supabase_url: str = ""
    supabase_key: str = ""
    supabase_bucket: str = "chat"

    model_config = SettingsConfigDict(env_file=str(ENV_FILE_PATH), extra="ignore")

settings = Settings()
