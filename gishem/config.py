from decimal import Decimal
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

DEMO_SITE_URL = "https://gishem.com"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://postgres:postgres@127.0.0.1:55434/gishem"
    test_database_url: str = "postgresql://postgres:postgres@127.0.0.1:55434/gishem_test"
    llm_monthly_cap_usd: float = 20.0
    llm_backend: Literal["wiro", "fake"] = "wiro"
    wiro_base_url: str = "https://llm.wiro.ai/v1"
    # "key:secret" for a Wiro project that signs requests; unwrap only where the backend is built
    wiro_api_key: SecretStr | None = None
    # which backend each tier calls; the model ids stay explicit per provider (no translation)
    llm_small_provider: Literal["wiro", "openai"] = "wiro"
    llm_mid_provider: Literal["wiro", "openai"] = "wiro"
    openai_api_key: SecretStr | None = None  # plain bearer key, not "key:secret"
    openai_base_url: str = "https://api.openai.com/v1"
    llm_model_small: str = "openai/gpt-5-4-nano"
    llm_model_mid: str = "claude/sonnet-5"
    # USD per million tokens
    llm_price_in_small: float = 0.20
    llm_price_out_small: float = 1.25
    llm_price_in_mid: float = 2.00
    llm_price_out_mid: float = 10.00
    quote_ttl_min: int = 30
    handoff_silence_h: int = 24
    customer_hash_salt: str = Field(min_length=1)
    kill_file: str = "control/KILL"
    # Bearer token for GET /admin/applications; unset closes the endpoint
    api_admin_token: SecretStr | None = None
    demo_max_per_session: int = 20
    demo_max_per_ip_hour: int = 60
    demo_max_chars: int = 500
    form_max_per_ip_hour: int = 5
    demo_retention_days: int = 30
    # landing applications are kept this long (the privacy notice promises 12 months)
    application_retention_days: int = 365
    # the site whose /bilet sample ticket page the demo venues link to (read by seed-demo)
    demo_site_url: str = DEMO_SITE_URL
    # seconds between outbox sweeps of the background worker
    worker_interval_s: float = Field(default=5.0, gt=0)
    # seconds serve waits for a running sweep at shutdown before cancelling it
    worker_stop_timeout_s: float = Field(default=10.0, gt=0)
    # Katip writes yesterday's report once the venue's local clock passes katip_hour
    katip_hour: int = Field(default=7, ge=0, le=23)
    # seconds between Katip's sweeps in serve
    katip_interval_s: float = Field(default=600.0, gt=0)
    # staff handoff emails; without SMTP_HOST they are only logged
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True
    # the site whose /panel links go into staff emails
    public_site_url: str = DEMO_SITE_URL
    # hours a venue panel login lasts (panel/auth.py)
    panel_session_h: int = Field(default=12, gt=0)
    # WhatsApp through Twilio; without the SID serve sends no WhatsApp rows
    twilio_account_sid: str | None = None
    twilio_auth_token: SecretStr | None = None
    twilio_api_base: str = "https://api.twilio.com"
    # the URL Twilio calls and signs; default {public_site_url}/api/hooks/twilio
    twilio_webhook_url: str | None = None
    # WhatsApp cost estimate in USD, unverified and display only (no cap); override by env
    wa_twilio_fee_usd: Decimal = Decimal("0.005")  # every inbound and outbound message
    wa_meta_service_usd: Decimal = Decimal("0.0009")  # template-less outbound past the free quota
    wa_meta_utility_usd: Decimal = Decimal("0.0009")  # outbound sent as a template
    wa_free_service_per_month: int = 1000
    wa_max_chars: int = 1000  # a longer inbound WhatsApp text is cut here, before the model
    wa_max_per_customer_hour: int = 30
    staff_reply_per_min: int = 10  # panel inbox replies per user
