"""运行时配置管理，支持从 .env 加载并在 Web 控制台热更新。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from pydantic import BaseModel

from services.tts import VOICE_PRESETS

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class RuntimeConfig(BaseModel):
    api_key: str = os.getenv("MEMORA_API_KEY", "").strip()
    base_url: str = os.getenv(
        "MEMORA_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    ).strip()
    text_model: str = os.getenv("MEMORA_TEXT_MODEL", "qwen-plus").strip()
    vision_model: str = os.getenv("MEMORA_VISION_MODEL", "qwen-vl-plus").strip()
    db_path: str = os.getenv("MEMORA_DB_PATH", str(BASE_DIR / "memora.db")).strip()
    voice_id: str = os.getenv("MEMORA_VOICE_ID", "xiaoxiao").strip()
    voice_rate: str = os.getenv("MEMORA_VOICE_RATE", "-8%").strip()

    @property
    def is_cloud_enabled(self) -> bool:
        return bool(self.api_key)

    def public_view(self) -> dict:
        masked = ""
        if self.api_key:
            if len(self.api_key) > 8:
                masked = f"{self.api_key[:4]}****{self.api_key[-4:]}"
            else:
                masked = "****"
        return {
            "cloud_enabled": self.is_cloud_enabled,
            "api_key_masked": masked,
            "base_url": self.base_url,
            "text_model": self.text_model,
            "vision_model": self.vision_model,
            "voice_id": self.voice_id,
            "voice_rate": self.voice_rate,
            "voice_presets": VOICE_PRESETS,
        }

    def update(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        text_model: Optional[str] = None,
        vision_model: Optional[str] = None,
        voice_id: Optional[str] = None,
        voice_rate: Optional[str] = None,
    ) -> None:
        if api_key is not None:
            self.api_key = api_key.strip()
        if base_url is not None and base_url.strip():
            self.base_url = base_url.strip().rstrip("/")
        if text_model is not None and text_model.strip():
            self.text_model = text_model.strip()
        if vision_model is not None and vision_model.strip():
            self.vision_model = vision_model.strip()
        if voice_id is not None and voice_id.strip():
            self.voice_id = voice_id.strip()
        if voice_rate is not None and voice_rate.strip():
            self.voice_rate = voice_rate.strip()


config = RuntimeConfig()
