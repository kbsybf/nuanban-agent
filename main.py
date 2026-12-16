"""暖伴 MEMORA FastAPI 智能体网关：托管虚拟 K10 / 家属双屏 Web，并暴露真实 K10 HTTP & WebSocket 接口。"""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from agent.blackboard import BlackboardManager
from agent.brain import MemoraBrain
from agent.config import BASE_DIR, RuntimeConfig, config as global_config
from agent.memory import MemoryStore
from services.tts import synthesize_mp3


class ChatRequest(BaseModel):
    text: str = ""
    image_base64: Optional[str] = None
    source: str = "virtual_k10"


class InterruptRequest(BaseModel):
    mode: str = "stop"  # stop | sleep


class AmbientUpdateRequest(BaseModel):
    temp: Optional[float] = None
    hum: Optional[int] = None
    lux: Optional[int] = None
    time_slot: Optional[str] = None
    posture: Optional[str] = None
    docked: Optional[bool] = None
    offline_mode: Optional[bool] = None


class TelemetryRequest(BaseModel):
    device_id: str = "k10_01"
    temp: Optional[float] = None
    hum: Optional[int] = None
    lux: Optional[int] = None
    posture: Optional[str] = None
    docked: Optional[bool] = None
    imu_event: Optional[str] = None


class ApproveMemoryRequest(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None


class ConfigUpdateRequest(BaseModel):
    api_key: Optional[str] = None
    base_url: Optional[str] = None
    text_model: Optional[str] = None
    vision_model: Optional[str] = None
    voice_id: Optional[str] = None
    voice_rate: Optional[str] = None


class TTSRequest(BaseModel):
    text: str
    voice_id: Optional[str] = None
    rate: Optional[str] = None


class FallTriggerRequest(BaseModel):
    countdown_sec: int = 15


def create_app(cfg: Optional[RuntimeConfig] = None) -> FastAPI:
    active_cfg = cfg or global_config
    app = FastAPI(title="暖伴 MEMORA 智能体网关", version="1.0.0")

    memory = MemoryStore(active_cfg.db_path)
    blackboard = BlackboardManager()
    dashboard_clients: Set[WebSocket] = set()
    fall_task: Optional[asyncio.Task] = None

    async def broadcast(payload: Dict[str, Any]) -> None:
        if not dashboard_clients:
            return
        message = json.dumps(payload, ensure_ascii=False)
        stale: List[WebSocket] = []
        for ws in list(dashboard_clients):
            try:
                await ws.send_text(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            dashboard_clients.discard(ws)

    brain = MemoraBrain(active_cfg, memory, blackboard, broadcast=broadcast)

    def build_state_payload() -> Dict[str, Any]:
        return {
            "config": active_cfg.public_view(),
            "blackboard": blackboard.state.model_dump(),
            "confirmed_memories": memory.list_confirmed(),
            "candidate_memories": memory.list_candidates("pending"),
            "care_rules": memory.list_rules(active_only=True),
            "event_logs": memory.list_logs(limit=25),
        }

    def cancel_fall_task() -> None:
        nonlocal fall_task
        if fall_task and not fall_task.done():
            fall_task.cancel()
        fall_task = None

    async def run_fall_countdown(seconds: int) -> None:
        try:
            for remaining in range(seconds, 0, -1):
                blackboard.state.fall_state.remaining_sec = remaining
                await broadcast(
                    {
                        "type": "fall_tick",
                        "remaining_sec": remaining,
                        "status": blackboard.state.fall_state.status,
                    }
                )
                await asyncio.sleep(1.0)

            # 超时未应答 → 升级第二阶段亲情告警 + 点亮房间主照明
            blackboard.save_light_checkpoint()
            blackboard.state.room_light.on = True
            blackboard.state.room_light.brightness = 100
            blackboard.state.room_light.color_temp = 4000
            blackboard.state.face = "alert"
            blackboard.state.led = "amber_pulse"
            blackboard.state.fall_state.status = "alerted"
            blackboard.state.fall_state.remaining_sec = 0
            blackboard.state.fall_state.message = (
                "15秒现场问询无应答，已自动点亮室内主照明并向大侄女小敏发送高优告警"
            )
            blackboard.state.card_title = "已通知大侄女小敏"
            blackboard.state.card_lines = [
                "室内照明已全部打开",
                "别怕，家人正赶来联系您",
            ]
            blackboard.state.last_reply_text = (
                "陈爷爷别害怕，我已经把屋里灯全打开了，也通知大侄女小敏给您打电话过来。"
            )
            memory.log_event(
                "fall_alerted",
                "疑似跌倒超时未应答，已点亮主照明并升级推送家属高优告警",
                {"ambient": blackboard.state.ambient.model_dump()},
            )
            await broadcast({"type": "state_update", "fall_alerted": True})
        except asyncio.CancelledError:
            return

    async def start_fall_sequence(countdown_sec: int = 15) -> Dict[str, Any]:
        nonlocal fall_task
        cancel_fall_task()
        blackboard.state.opera_playing = False
        blackboard.state.face = "alert"
        blackboard.state.led = "amber_pulse"
        blackboard.state.fall_state.status = "confirming"
        blackboard.state.fall_state.remaining_sec = countdown_sec
        blackboard.state.fall_state.triggered_at = datetime.now().strftime("%H:%M:%S")
        blackboard.state.fall_state.message = "检测到躯干异常冲击，正在现场柔声确认（防误报）"
        blackboard.state.card_title = "陈爷爷您还好吗？"
        blackboard.state.card_lines = ["没事请按胸前圆环报平安", f"{countdown_sec}秒未应答将通知小敏"]
        blackboard.state.last_reply_text = (
            "陈爷爷，我刚才觉得您身子晃了一下，您还好吗？没事的话请按一下胸前的暖光圆环报个平安。"
        )
        memory.log_event("fall_suspected", "触发第一阶段疑似跌倒现场温和询问")
        await broadcast({"type": "state_update"})
        fall_task = asyncio.create_task(run_fall_countdown(max(1, countdown_sec)))
        return blackboard.state.fall_state.model_dump()

    @app.get("/", response_class=HTMLResponse)
    async def serve_dashboard() -> HTMLResponse:
        html_path = BASE_DIR / "web" / "index.html"
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))

    @app.get("/api/state")
    async def get_state() -> Dict[str, Any]:
        return build_state_payload()

    @app.post("/api/chat")
    async def api_chat(req: ChatRequest) -> Dict[str, Any]:
        if not req.text.strip() and not req.image_base64:
            raise HTTPException(status_code=400, detail="请至少输入一句话或提供图片")
        result = await brain.handle_turn(
            user_text=req.text, image_base64=req.image_base64, source=req.source
        )
        return {"result": result, "state": build_state_payload()}

    @app.post("/api/k10/interact")
    async def k10_interact(
        device_id: str = Form("k10_01"),
        text: str = Form(""),
        image: Optional[UploadFile] = File(None),
        audio: Optional[UploadFile] = File(None),
    ) -> Dict[str, Any]:
        """行空板 K10 极简 HTTP 联调接口：支持同时上传文本/图片/音频。"""
        image_b64: Optional[str] = None
        if image is not None:
            raw_bytes = await image.read()
            if raw_bytes:
                image_b64 = base64.b64encode(raw_bytes).decode("ascii")

        effective_text = text.strip()
        if audio is not None and not effective_text:
            _ = await audio.read()
            effective_text = "（收到行空板 K10 音频上传，请温柔回应陈爷爷）"

        result = await brain.handle_turn(
            user_text=effective_text, image_base64=image_b64, source=device_id
        )
        return {
            "reply_text": result["reply_text"],
            "face": blackboard.state.face,
            "led": blackboard.state.led,
            "card_title": blackboard.state.card_title,
            "card_lines": blackboard.state.card_lines,
            "opera_playing": blackboard.state.opera_playing,
            "opera_track": blackboard.state.opera_track,
        }

    @app.post("/api/k10/telemetry")
    async def k10_telemetry(req: TelemetryRequest) -> Dict[str, Any]:
        """接收行空板 K10 周期上报的温湿度、光照、姿态与 IMU 跌倒事件。"""
        amb = blackboard.state.ambient
        if req.temp is not None:
            amb.temp = req.temp
        if req.hum is not None:
            amb.hum = req.hum
        if req.lux is not None:
            amb.lux = req.lux
        if req.posture is not None:
            amb.posture = req.posture
        if req.docked is not None:
            amb.docked = req.docked

        triggered: List[str] = []
        proactive = blackboard.evaluate_proactive_ambient()
        if proactive:
            triggered.append(proactive)
            memory.log_event("proactive_care", f"[{req.device_id}] 触发夜间起夜柔光防跌闭环")

        if req.imu_event == "fall_suspected":
            await start_fall_sequence(15)
            triggered.append("fall_suspected")

        await broadcast({"type": "state_update"})
        return {"ok": True, "triggered": triggered, "blackboard": blackboard.state.model_dump()}

    @app.post("/api/interrupt")
    async def api_interrupt(req: InterruptRequest) -> Dict[str, Any]:
        # 若正在跌倒确认倒计时中，按胸前键即视为“报平安”
        if blackboard.state.fall_state.status == "confirming":
            cancel_fall_task()
            blackboard.state.fall_state.status = "normal"
            blackboard.state.fall_state.remaining_sec = 0
            blackboard.state.fall_state.message = ""
            blackboard.state.face = "happy"
            blackboard.state.led = "warm_breath"
            blackboard.state.card_title = "收到，陈爷爷平安"
            blackboard.state.card_lines = ["已取消告警提示", "您慢慢活动"]
            blackboard.state.last_reply_text = "收到啦，知道您平平安安我就放心了。"
            memory.log_event("fall_cancelled", "老人按键报平安，取消第一阶段疑似跌倒确认")
            await broadcast({"type": "state_update"})
            return {"status": "fall_cancelled", "state": build_state_payload()}

        outcome = blackboard.interrupt(mode=req.mode)
        if outcome == "opera_interrupted":
            memory.log_event("interrupt", "老人物理按键中途打断戏曲播放并恢复照明快照")
            new_rule = memory.add_rule(
                "尊重老人即时中断意愿，戏曲播报过程中随时响应单键瞬停与照明回滚",
                source="交互轨迹演化",
            )
            _ = new_rule
        else:
            memory.log_event(
                "interrupt",
                "老人切换至闭眼物理休眠态" if req.mode == "sleep" else "老人一键暂停当前交互",
            )
        await broadcast({"type": "state_update"})
        return {"status": outcome, "state": build_state_payload()}

    @app.post("/api/light/rollback")
    async def api_light_rollback() -> Dict[str, Any]:
        restored = blackboard.rollback_light()
        if restored:
            memory.log_event("light_rollback", "物理恢复键触发：已回滚场景前的房间照明状态")
        await broadcast({"type": "state_update"})
        return {"restored": restored, "state": build_state_payload()}

    @app.post("/api/ambient/update")
    async def api_ambient_update(req: AmbientUpdateRequest) -> Dict[str, Any]:
        amb = blackboard.state.ambient
        if req.temp is not None:
            amb.temp = req.temp
        if req.hum is not None:
            amb.hum = req.hum
        if req.lux is not None:
            amb.lux = req.lux
        if req.time_slot is not None:
            amb.time_slot = req.time_slot
        if req.posture is not None:
            amb.posture = req.posture
        if req.docked is not None:
            amb.docked = req.docked
        if req.offline_mode is not None:
            blackboard.state.offline_mode = req.offline_mode
            memory.log_event(
                "network_mode",
                "切换为【外网断开 · K10 本地离线兜底】"
                if req.offline_mode
                else "恢复云端联网协同模式",
            )

        proactive = blackboard.evaluate_proactive_ambient()
        if proactive == "proactive_nightlight":
            memory.log_event(
                "proactive_care",
                "深夜暗室起身检测：自动点亮 20% 2700K 起夜防跌柔光并温和提醒",
            )
        await broadcast({"type": "state_update"})
        return {"proactive": proactive, "state": build_state_payload()}

    @app.post("/api/fall/trigger")
    async def api_fall_trigger(req: FallTriggerRequest = FallTriggerRequest()) -> Dict[str, Any]:
        fall = await start_fall_sequence(req.countdown_sec)
        return {"fall_state": fall, "state": build_state_payload()}

    @app.post("/api/fall/cancel")
    async def api_fall_cancel() -> Dict[str, Any]:
        cancel_fall_task()
        blackboard.state.fall_state.status = "normal"
        blackboard.state.fall_state.remaining_sec = 0
        blackboard.state.fall_state.message = ""
        blackboard.state.face = "happy"
        blackboard.state.led = "warm_breath"
        blackboard.state.card_title = "已报平安"
        blackboard.state.card_lines = ["跌倒提示已安全取消", "暖伴持续守护中"]
        blackboard.state.last_reply_text = "好嘞，知道您平平安安的我就不打扰啦。"
        memory.log_event("fall_cancelled", "老人点击报平安，解除疑似跌倒状态")
        await broadcast({"type": "state_update"})
        return {"state": build_state_payload()}

    @app.post("/api/fall/ack")
    async def api_fall_ack() -> Dict[str, Any]:
        cancel_fall_task()
        blackboard.state.fall_state.status = "normal"
        blackboard.state.fall_state.remaining_sec = 0
        blackboard.state.fall_state.message = ""
        blackboard.rollback_light()
        blackboard.state.face = "happy"
        blackboard.state.led = "warm_breath"
        blackboard.state.card_title = "小敏已确认联系"
        blackboard.state.card_lines = ["家属已知悉情况", "照明已恢复正常"]
        memory.log_event("fall_acked", "家属端已确认收到告警并联系陈爷爷")
        await broadcast({"type": "state_update"})
        return {"state": build_state_payload()}

    @app.post("/api/memories/candidate/{candidate_id}/approve")
    async def api_approve_candidate(
        candidate_id: int, req: Optional[ApproveMemoryRequest] = None
    ) -> Dict[str, Any]:
        row = memory.approve_candidate(
            candidate_id,
            edited_title=req.title if req else None,
            edited_content=req.content if req else None,
        )
        if not row:
            raise HTTPException(status_code=404, detail="未找到该候选记忆")
        await broadcast({"type": "state_update"})
        return {"approved": row, "state": build_state_payload()}

    @app.post("/api/memories/candidate/{candidate_id}/reject")
    async def api_reject_candidate(candidate_id: int) -> Dict[str, Any]:
        ok = memory.reject_candidate(candidate_id)
        if not ok:
            raise HTTPException(status_code=404, detail="未找到待审核候选记忆")
        await broadcast({"type": "state_update"})
        return {"rejected": True, "state": build_state_payload()}

    @app.delete("/api/memories/confirmed/{memory_id}")
    async def api_delete_confirmed(memory_id: int) -> Dict[str, Any]:
        ok = memory.delete_confirmed(memory_id)
        if not ok:
            raise HTTPException(status_code=404, detail="未找到该正式记忆")
        await broadcast({"type": "state_update"})
        return {"deleted": True, "state": build_state_payload()}

    @app.post("/api/config")
    async def api_update_config(req: ConfigUpdateRequest) -> Dict[str, Any]:
        active_cfg.update(
            api_key=req.api_key,
            base_url=req.base_url,
            text_model=req.text_model,
            vision_model=req.vision_model,
            voice_id=req.voice_id,
            voice_rate=req.voice_rate,
        )
        only_voice_change = (
            req.api_key is None
            and req.base_url is None
            and req.text_model is None
            and req.vision_model is None
            and (req.voice_id is not None or req.voice_rate is not None)
        )
        if only_voice_change:
            memory.log_event(
                "voice_config",
                f"切换语音包为 {active_cfg.voice_id}（语速 {active_cfg.voice_rate}）",
            )
        else:
            memory.log_event(
                "config",
                "已切换为【云端大模型真实推理模式】"
                if active_cfg.is_cloud_enabled
                else "已切换为【零配置本地仿真模式】",
                {"model": active_cfg.text_model, "base_url": active_cfg.base_url},
            )
        await broadcast({"type": "state_update"})
        return {"config": active_cfg.public_view(), "state": build_state_payload()}

    @app.post("/api/tts")
    async def api_tts(req: TTSRequest) -> Response:
        if blackboard.state.offline_mode:
            raise HTTPException(
                status_code=503,
                detail={"fallback": "browser", "reason": "offline_mode"},
            )
        voice_id = req.voice_id or active_cfg.voice_id
        rate = req.rate or active_cfg.voice_rate
        try:
            mp3_bytes = await synthesize_mp3(req.text, voice_id=voice_id, rate=rate)
        except Exception as exc:
            raise HTTPException(
                status_code=503,
                detail={"fallback": "browser", "reason": exc.__class__.__name__},
            )
        if not mp3_bytes:
            raise HTTPException(status_code=400, detail="待合成文本为空")
        return Response(content=mp3_bytes, media_type="audio/mpeg")

    @app.post("/api/reset")
    async def api_reset() -> Dict[str, Any]:
        cancel_fall_task()
        blackboard.reset()
        memory.reset_to_baseline()
        await broadcast({"type": "state_update"})
        return {"reset": True, "state": build_state_payload()}

    @app.websocket("/ws/dashboard")
    async def ws_dashboard(ws: WebSocket) -> None:
        await ws.accept()
        dashboard_clients.add(ws)
        try:
            await ws.send_text(
                json.dumps({"type": "init", "state": build_state_payload()}, ensure_ascii=False)
            )
            while True:
                _ = await ws.receive_text()
        except WebSocketDisconnect:
            dashboard_clients.discard(ws)
        except Exception:
            dashboard_clients.discard(ws)

    @app.websocket("/ws/k10")
    async def ws_k10(ws: WebSocket) -> None:
        """真实行空板 K10 双向流式 WebSocket 接入点（支持 Text JSON 与 Binary 帧）。"""
        await ws.accept()
        device_id = ws.query_params.get("device_id", "k10_01")
        memory.log_event("k10_ws", f"硬件终端 {device_id} 已建立 WebSocket 长连接")
        pending_image_b64: Optional[str] = None
        expecting_image = False

        try:
            await ws.send_text(
                json.dumps(
                    {
                        "type": "welcome",
                        "device_id": device_id,
                        "face": blackboard.state.face,
                        "card_title": blackboard.state.card_title,
                    },
                    ensure_ascii=False,
                )
            )
            while True:
                msg = await ws.receive()
                if "bytes" in msg and msg["bytes"] is not None:
                    raw = msg["bytes"]
                    if expecting_image:
                        pending_image_b64 = base64.b64encode(raw).decode("ascii")
                        expecting_image = False
                        await ws.send_text(
                            json.dumps({"type": "image_ack", "bytes": len(raw)})
                        )
                    continue

                if "text" in msg and msg["text"] is not None:
                    data = json.loads(msg["text"])
                    msg_type = data.get("type", "")

                    if msg_type == "ping":
                        await ws.send_text(json.dumps({"type": "pong"}))
                    elif msg_type == "image_meta":
                        expecting_image = True
                    elif msg_type == "interrupt":
                        mode = data.get("mode", "stop")
                        blackboard.interrupt(mode=mode)
                        await broadcast({"type": "state_update"})
                        await ws.send_text(
                            json.dumps(
                                {
                                    "type": "ui",
                                    "face": blackboard.state.face,
                                    "card_title": blackboard.state.card_title,
                                    "card_lines": blackboard.state.card_lines,
                                },
                                ensure_ascii=False,
                            )
                        )
                    elif msg_type == "telemetry":
                        if data.get("imu_event") == "fall_suspected":
                            await start_fall_sequence(15)
                        await broadcast({"type": "state_update"})
                    elif msg_type == "chat":
                        result = await brain.handle_turn(
                            user_text=str(data.get("text", "")),
                            image_base64=pending_image_b64 or data.get("image_base64"),
                            source=device_id,
                        )
                        pending_image_b64 = None
                        await ws.send_text(
                            json.dumps(
                                {
                                    "type": "reply",
                                    "reply_text": result["reply_text"],
                                    "face": blackboard.state.face,
                                    "led": blackboard.state.led,
                                    "card_title": blackboard.state.card_title,
                                    "card_lines": blackboard.state.card_lines,
                                    "opera_playing": blackboard.state.opera_playing,
                                    "opera_track": blackboard.state.opera_track,
                                },
                                ensure_ascii=False,
                            )
                        )
        except WebSocketDisconnect:
            memory.log_event("k10_ws", f"硬件终端 {device_id} 已断开连接")
        except Exception:
            memory.log_event("k10_ws", f"硬件终端 {device_id} 连接异常关闭")

    return app


app = create_app()
