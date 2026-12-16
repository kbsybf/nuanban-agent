"""高自然度中文神经网络语音合成服务（基于 edge-tts + 内存 LRU 缓存）。"""

from __future__ import annotations

import re
from collections import OrderedDict
from typing import Dict, List

import edge_tts

VOICE_PRESETS: List[Dict[str, str]] = [
    {
        "id": "xiaoxiao",
        "voice": "zh-CN-XiaoxiaoNeural",
        "label": "晓晓 · 温暖亲切女声（推荐）",
    },
    {
        "id": "xiaoyi",
        "voice": "zh-CN-XiaoyiNeural",
        "label": "晓伊 · 轻柔甜美女声",
    },
    {
        "id": "yunxi",
        "voice": "zh-CN-YunxiNeural",
        "label": "云希 · 温和耐心男声",
    },
    {
        "id": "xiaobei",
        "voice": "zh-CN-liaoning-XiaobeiNeural",
        "label": "晓北 · 亲切东北暖心声",
    },
    {
        "id": "yunjian",
        "voice": "zh-CN-YunjianNeural",
        "label": "云健 · 沉稳播音男声",
    },
]

_VOICE_MAP: Dict[str, str] = {item["id"]: item["voice"] for item in VOICE_PRESETS}
_AUDIO_CACHE: "OrderedDict[tuple[str, str, str], bytes]" = OrderedDict()
_MAX_CACHE_ITEMS = 64


def resolve_voice_name(voice_id: str) -> str:
    return _VOICE_MAP.get(voice_id, _VOICE_MAP["xiaoxiao"])


def sanitize_tts_text(text: str) -> str:
    # 剔除 emoji、星号、多余符号，保留中文标点让停顿更自然
    cleaned = re.sub(r"[#*`~_<>|]", "", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _normalize_rate(rate: str) -> str:
    r = (rate or "-8%").strip()
    if not r.endswith("%"):
        return "-8%"
    if not (r.startswith("+") or r.startswith("-")):
        return f"+{r}"
    return r


async def synthesize_mp3(
    text: str, voice_id: str = "xiaoxiao", rate: str = "-8%"
) -> bytes:
    """将中文文本合成为 MP3 音频流（带缓存，重复短句毫秒级返回）。"""
    clean_text = sanitize_tts_text(text)
    if not clean_text:
        return b""

    edge_voice = resolve_voice_name(voice_id)
    norm_rate = _normalize_rate(rate)
    cache_key = (edge_voice, norm_rate, clean_text)

    if cache_key in _AUDIO_CACHE:
        _AUDIO_CACHE.move_to_end(cache_key)
        return _AUDIO_CACHE[cache_key]

    communicate = edge_tts.Communicate(
        text=clean_text,
        voice=edge_voice,
        rate=norm_rate,
    )
    buf = bytearray()
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            buf.extend(chunk["data"])

    audio_bytes = bytes(buf)
    if audio_bytes:
        _AUDIO_CACHE[cache_key] = audio_bytes
        if len(_AUDIO_CACHE) > _MAX_CACHE_ITEMS:
            _AUDIO_CACHE.popitem(last=False)
    return audio_bytes
