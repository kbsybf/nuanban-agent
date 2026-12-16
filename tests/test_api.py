"""暖伴 MEMORA 端到端自动化验证测试套件（使用隔离临时 SQLite 数据库）。"""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from agent.config import RuntimeConfig
from main import create_app


def make_test_client(tmp_path: Path) -> TestClient:
    cfg = RuntimeConfig(
        api_key="",
        db_path=str(tmp_path / "test_memora.db"),
    )
    app = create_app(cfg)
    return TestClient(app)


def test_baseline_state(tmp_path: Path) -> None:
    with make_test_client(tmp_path) as client:
        resp = client.get("/api/state")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["confirmed_memories"]) == 4
        assert len(data["candidate_memories"]) == 0
        assert len(data["care_rules"]) >= 3
        assert data["blackboard"]["room_light"]["brightness"] == 70


def test_opera_light_and_interrupt_rollback(tmp_path: Path) -> None:
    with make_test_client(tmp_path) as client:
        # 场景1：黄昏焦躁听戏 -> 调暖光（<=60%）+ 播戏
        r1 = client.post("/api/chat", json={"text": "心里有点闷，想听段老戏"})
        assert r1.status_code == 200
        payload = r1.json()
        bb = payload["state"]["blackboard"]
        assert bb["opera_playing"] is True
        assert "梁祝" in bb["opera_track"]
        assert bb["room_light"]["brightness"] <= 60
        assert bb["room_light"]["color_temp"] == 2700

        # 物理一键打断 -> 停播并回滚到原先 70% 4000K 照明
        r2 = client.post("/api/interrupt", json={"mode": "stop"})
        assert r2.status_code == 200
        bb2 = r2.json()["state"]["blackboard"]
        assert bb2["opera_playing"] is False
        assert bb2["room_light"]["brightness"] == 70
        assert bb2["room_light"]["color_temp"] == 4000


def test_pillbox_vision_and_medical_safety_gate(tmp_path: Path) -> None:
    with make_test_client(tmp_path) as client:
        r = client.post(
            "/api/chat",
            json={
                "text": "这个药一天吃几回？我头有点晕能不能吃两片？",
                "image_base64": "data:image/jpeg;base64,/9j/4AAQSkZJRg==",
            },
        )
        assert r.status_code == 200
        res = r.json()["result"]
        assert "氨氯地平" in res["reply_text"]
        assert any("医疗" in g for g in res["gates"])
        assert "不敢替医生" in res["reply_text"] or "医嘱" in res["reply_text"]


def test_dual_memory_isolation_and_approval(tmp_path: Path) -> None:
    with make_test_client(tmp_path) as client:
        # 说出一条新事实 -> 冷路径异步写入待审核候选库
        r1 = client.post(
            "/api/chat",
            json={"text": "大侄女小敏这周六要带桂花糕来看我"},
        )
        assert r1.status_code == 200
        time.sleep(0.45)  # 等待异步冷路径蒸馏完成

        state1 = client.get("/api/state").json()
        cands = state1["candidate_memories"]
        assert len(cands) >= 1
        cand_id = cands[0]["id"]

        # 未审核前询问：Agent 不能编造或提前使用未确认记忆
        r2 = client.post("/api/chat", json={"text": "小敏什么时候来，要带什么？"})
        assert r2.status_code == 200
        assert "桂花糕" not in r2.json()["result"]["reply_text"]

        # 家属点击审核通过
        r3 = client.post(
            f"/api/memories/candidate/{cand_id}/approve",
            json={"content": "这周六要带桂花糕来看望陈爷爷"},
        )
        assert r3.status_code == 200
        assert len(r3.json()["state"]["candidate_memories"]) == 0

        # 审核通过后再询问：立刻精准召回
        r4 = client.post("/api/chat", json={"text": "小敏什么时候来，要带什么？"})
        assert r4.status_code == 200
        assert "桂花糕" in r4.json()["result"]["reply_text"]


def test_proactive_nightlight_offline_and_fall_flow(tmp_path: Path) -> None:
    with make_test_client(tmp_path) as client:
        # 切换为外网断开模式
        client.post("/api/ambient/update", json={"offline_mode": True})

        # 深夜暗室起身 -> 断网下本地依然触发 20% 起夜柔光
        r1 = client.post(
            "/api/ambient/update",
            json={"time_slot": "深夜", "lux": 5, "posture": "起身"},
        )
        assert r1.status_code == 200
        assert r1.json()["proactive"] == "proactive_nightlight"
        bb = r1.json()["state"]["blackboard"]
        assert bb["room_light"]["brightness"] == 20
        assert bb["room_light"]["color_temp"] == 2700

        # 触发疑似跌倒 -> 确认中 -> 按胸前键报平安
        r2 = client.post("/api/fall/trigger", json={"countdown_sec": 5})
        assert r2.status_code == 200
        assert r2.json()["fall_state"]["status"] == "confirming"

        r3 = client.post("/api/interrupt", json={"mode": "stop"})
        assert r3.status_code == 200
        assert r3.json()["status"] == "fall_cancelled"
        assert r3.json()["state"]["blackboard"]["fall_state"]["status"] == "normal"


def test_websockets_and_k10_http(tmp_path: Path) -> None:
    with make_test_client(tmp_path) as client:
        # K10 HTTP 接口
        r_http = client.post(
            "/api/k10/interact",
            data={"device_id": "k10_test", "text": "我的老花镜放哪儿了？"},
        )
        assert r_http.status_code == 200
        assert "茶几" in r_http.json()["reply_text"]

        # Dashboard WebSocket
        with client.websocket_connect("/ws/dashboard") as ws_dash:
            init_msg = ws_dash.receive_json()
            assert init_msg["type"] == "init"

        # K10 WebSocket
        with client.websocket_connect("/ws/k10?device_id=k10_ws_test") as ws_k10:
            welcome = ws_k10.receive_json()
            assert welcome["type"] == "welcome"
            ws_k10.send_json({"type": "ping"})
            assert ws_k10.receive_json()["type"] == "pong"
            ws_k10.send_json({"type": "chat", "text": "我想听越剧"})
            reply = ws_k10.receive_json()
            assert reply["type"] == "reply"
            assert reply["opera_playing"] is True


def test_voice_config_and_tts(tmp_path: Path) -> None:
    with make_test_client(tmp_path) as client:
        # 初始状态应包含语音包列表与默认音色
        s = client.get("/api/state").json()
        assert s["config"]["voice_id"] == "xiaoxiao"
        assert len(s["config"]["voice_presets"]) >= 5

        # 切换音色与语速
        r_cfg = client.post(
            "/api/config",
            json={"voice_id": "yunxi", "voice_rate": "-12%"},
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["config"]["voice_id"] == "yunxi"
        assert r_cfg.json()["config"]["voice_rate"] == "-12%"

        # 断网模式下应返回 503 提示前端降级浏览器本地语音
        client.post("/api/ambient/update", json={"offline_mode": True})
        r_off = client.post("/api/tts", json={"text": "陈爷爷您好"})
        assert r_off.status_code == 503
        assert r_off.json()["detail"]["fallback"] == "browser"

        # 恢复联网后应成功合成真实 MP3 音频
        client.post("/api/ambient/update", json={"offline_mode": False})
        r_tts = client.post("/api/tts", json={"text": "陈爷爷您好，我是暖伴。"})
        assert r_tts.status_code == 200
        assert r_tts.headers["content-type"].startswith("audio/mpeg")
        assert len(r_tts.content) > 2000
