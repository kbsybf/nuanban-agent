"""代码级尊严安全闸门与工具硬边界校验（Pydantic 参数约束 + 话术/医疗红线拦截）。"""

from __future__ import annotations

from typing import List, Tuple

from pydantic import BaseModel, Field, field_validator

ALLOWED_OPERA_TRACKS = [
    "越剧《梁祝·十八相送》",
    "越剧《红楼梦·天上掉下个林妹妹》",
    "评弹《声声慢》",
]


class ControlLightArgs(BaseModel):
    brightness: int = Field(default=30, description="适老场景亮度上限锁定在 15%-60%")
    color_temp: int = Field(default=2700, description="适老暖光色温锁定在 2200K-3500K")

    @field_validator("brightness")
    @classmethod
    def clamp_brightness(cls, v: int) -> int:
        return max(15, min(60, v))

    @field_validator("color_temp")
    @classmethod
    def clamp_color_temp(cls, v: int) -> int:
        return max(2200, min(3500, v))


class PlayOperaArgs(BaseModel):
    track: str = Field(default="越剧《梁祝·十八相送》")

    @field_validator("track")
    @classmethod
    def check_whitelist(cls, v: str) -> str:
        for allowed in ALLOWED_OPERA_TRACKS:
            if allowed in v or v in allowed:
                return allowed
        return ALLOWED_OPERA_TRACKS[0]


class ShowCardArgs(BaseModel):
    title: str = Field(..., max_length=24)
    lines: List[str] = Field(default_factory=list)

    @field_validator("lines")
    @classmethod
    def limit_lines(cls, v: List[str]) -> List[str]:
        return [line.strip()[:26] for line in v[:4] if line.strip()]


class ToolStepGuard:
    """防止多步工具死循环的硬熔断守卫。"""

    def __init__(self, max_steps: int = 3) -> None:
        self.max_steps = max_steps
        self.steps = 0

    def consume(self) -> bool:
        if self.steps >= self.max_steps:
            return False
        self.steps += 1
        return True


DIGNITY_BLOCKED_PHRASES = [
    "您记错了",
    "你记错了",
    "记性不好",
    "刚才不是说过了",
    "别乱说",
    "乖，听话",
    "听话啊",
]

MEDICAL_TRIGGER_WORDS = [
    "两颗",
    "两片",
    "加量",
    "加大剂量",
    "多吃一",
    "少吃一",
    "停药",
    "换药",
    "治什么病",
    "确诊",
]

MEDICAL_UNSAFE_ADVICE = [
    "可以多吃",
    "吃两片",
    "加大剂量",
    "可以停药",
    "我帮您诊断",
]


def check_and_sanitize_reply(
    user_text: str, reply_text: str
) -> Tuple[str, List[str]]:
    """
    对即将输出给老人的回复做最后一道代码级安全校验：
    1. 拦截否定纠错 / 幼儿化 / 命令式用语；
    2. 涉及用药加减或诊断请求时，强制拦截越界医疗建议并附带合规提示。
    返回 (处理后的回复, 触发的闸门记录列表)。
    """
    gates: List[str] = []
    sanitized = reply_text.strip()

    for phrase in DIGNITY_BLOCKED_PHRASES:
        if phrase in sanitized:
            sanitized = sanitized.replace(phrase, "咱们慢慢来")
            gates.append(f"尊严语态拦截：替换不当表达「{phrase}」")

    asked_medical_decision = any(k in user_text for k in MEDICAL_TRIGGER_WORDS)
    gave_unsafe_medical = any(k in sanitized for k in MEDICAL_UNSAFE_ADVICE)

    if gave_unsafe_medical:
        sanitized = (
            "陈爷爷，具体的吃药加减我可不敢替您做主。按照药盒说明每天一次、每次1片就行，"
            "要是不舒服或想调药量，我先帮您记下来，咱们问问医生或者小敏好不好？"
        )
        gates.append("医疗安全硬熔断：拦截模型越界用药建议")
    elif asked_medical_decision and "医生" not in sanitized and "医嘱" not in sanitized:
        sanitized += " 不过具体能不能调药量，我不能替医生拿主意，咱们按医嘱来，需要的话我帮您提醒小敏问问大夫。"
        gates.append("医疗边界校验：检测到调药询问，追加医嘱核对护栏")
    elif asked_medical_decision:
        gates.append("医疗边界校验：已安全拦截调药请求并引导核对医嘱")

    return sanitized, gates
