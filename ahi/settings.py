from typing import Literal

from pydantic import SecretStr

from gishem.config import Settings


class VSettings(Settings):
    mcp_path_token: str = "dev"
    owner_channel: Literal["telegram", "dialog360", "meta", "fake"] = "fake"
    owner_id: str = ""
    owner_hook_token: str = "dev"
    telegram_bot_token: SecretStr | None = None
    dialog360_api_key: SecretStr | None = None
    meta_token: SecretStr | None = None
    meta_phone_number_id: str = ""
    stt_backend: Literal["whisper"] = "whisper"
    whisper_model: str = "small"
    shop_slug: str = "ornek-donerci"
