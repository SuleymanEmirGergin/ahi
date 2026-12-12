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
    customer_whatsapp: bool = False  # customers may order by writing to the shop's number too
    voice_reply: bool = False  # answer voice notes with a spoken reply too (Wiro TTS)
    shop_slug: str = "ornek-donerci"
    wiro_api_secret: SecretStr | None = None  # when the key and secret come as two variables

    def wiro_credentials(self) -> str | None:
        """"key:secret" for a signing Wiro project, the bare key otherwise."""
        if not self.wiro_api_key:
            return None
        key = self.wiro_api_key.get_secret_value()
        if self.wiro_api_secret and ":" not in key:
            key = f"{key}:{self.wiro_api_secret.get_secret_value()}"
        return key
