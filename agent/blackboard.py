"""共享状态黑板（Blackboard）：统一维护设备表情、灯光快照回滚、环境传感与跌倒状态。"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class RoomLightState(BaseModel):
    on: bool = True
    brightness: int = Field(default=70, ge=0, le=100)
    color_temp: int = Field(default=4000, ge=2200, le=5500)


class AmbientContext(BaseModel):
    temp: float = 23.5
    hum: int = 52
    lux: int = 240
    time_slot: str = "黄昏"  # 清晨 / 白天 / 黄昏 / 深夜
    posture: str = "静坐"    # 静坐 / 行走 / 起身 / 卧床
    docked: bool = False


class FallState(BaseModel):
    status: str = "normal"  # normal / confirming / alerted
    remaining_sec: int = 0
    triggered_at: Optional[str] = None
    message: str = ""


class BlackboardState(BaseModel):
    face: str = "idle"  # idle / listen / think / happy / opera / sleep / alert
    led: str = "warm_breath"  # off / warm_breath / amber_pulse / soft_night
    card_title: str = "陈爷爷，今天心情不错"
    card_lines: List[str] = Field(
        default_factory=lambda: ["点击暖光灯环即可对话", "老花镜常在客厅小茶几"]
    )
    room_light: RoomLightState = Field(default_factory=RoomLightState)
    light_checkpoint: Optional[RoomLightState] = None
    opera_playing: bool = False
    opera_track: str = ""
    volume: int = Field(default=50, ge=10, le=70)
    ambient: AmbientContext = Field(default_factory=AmbientContext)
    offline_mode: bool = False
    fall_state: FallState = Field(default_factory=FallState)
    last_reply_text: str = "陈爷爷，我在呢。想聊天、听段戏或者找东西，按一下我胸前的暖光圆环就行。"
    last_route: str = "System-1 快脑"
    last_latency_ms: int = 120


class BlackboardManager:
    def __init__(self) -> None:
        self.state = BlackboardState()

    def reset(self) -> None:
        self.state = BlackboardState()

    def save_light_checkpoint(self) -> None:
        """进入场景调光前保存原照明快照，以便物理一键回滚。"""
        if self.state.light_checkpoint is None:
            self.state.light_checkpoint = self.state.room_light.model_copy(deep=True)

    def apply_scene_light(self, brightness: int, color_temp: int) -> None:
        self.save_light_checkpoint()
        self.state.room_light.on = True
        self.state.room_light.brightness = max(15, min(60, brightness))
        self.state.room_light.color_temp = max(2200, min(3500, color_temp))

    def rollback_light(self) -> bool:
        """恢复场景前的照明状态。"""
        if self.state.light_checkpoint is not None:
            self.state.room_light = self.state.light_checkpoint.model_copy(deep=True)
            self.state.light_checkpoint = None
            return True
        return False

    def interrupt(self, mode: str = "stop") -> str:
        """物理键打断：立即停播、恢复照明快照，可选切入闭眼休眠。"""
        was_playing = self.state.opera_playing
        self.state.opera_playing = False
        self.state.opera_track = ""
        self.rollback_light()
        if mode == "sleep":
            self.state.face = "sleep"
            self.state.led = "off"
            self.state.card_title = "已闭眼休眠"
            self.state.card_lines = ["摄像头与语音已物理静默", "随时轻按即可唤醒我"]
            self.state.last_reply_text = "好的，我先闭眼休息啦，有需要随时再按我。"
        else:
            self.state.face = "idle"
            self.state.led = "warm_breath"
            self.state.card_title = "已暂停当前服务"
            self.state.card_lines = ["照明已恢复原样", "一切由您做主"]
            self.state.last_reply_text = "好嘞，已经帮您停下来了，屋里灯也恢复原样了。"
        return "opera_interrupted" if was_playing else "stopped"

    def evaluate_proactive_ambient(self) -> Optional[str]:
        """
        评估隐式环境上下文触发的主动关怀（断网本地亦可100%闭环生效）。
        返回触发的事件描述（如有）。
        """
        amb = self.state.ambient
        if amb.docked:
            self.state.face = "sleep"
            self.state.led = "soft_night"
            self.state.card_title = "床头伴眠模式"
            self.state.card_lines = [
                datetime.now().strftime("%H:%M · 充电中"),
                "夜间起身将自动点亮柔光",
            ]
            return None

        # 场景二：夜间暗室起身防跌微具身闭环
        if amb.time_slot == "深夜" and amb.lux <= 15 and amb.posture == "起身":
            self.save_light_checkpoint()
            self.state.room_light.on = True
            self.state.room_light.brightness = 20
            self.state.room_light.color_temp = 2700
            self.state.face = "happy"
            self.state.led = "soft_night"
            self.state.card_title = "夜间起夜柔光已亮"
            self.state.card_lines = ["慢点起身，先坐几秒再走", "走廊 20% 柔光已为您开启"]
            self.state.last_reply_text = (
                "陈爷爷，夜里起夜慢点起身，先在床边坐几秒钟再走，地脚柔光灯我已经帮您亮好啦。"
            )
            self.state.last_route = (
                "本地离线闭环 (无外网生效)" if self.state.offline_mode else "System-1 主动防跌"
            )
            return "proactive_nightlight"
        return None
