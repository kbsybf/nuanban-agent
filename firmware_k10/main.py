"""
行空板 UNIHIKER K10 (ESP32-S3) MicroPython 极简联调客户端模板
适用场景：将 K10 胸挂终端接入本项目的 FastAPI 网关（http://<你的电脑IP>:8000）

说明：
1. 行空板 K10 仅支持 2.4GHz Wi-Fi，请确保电脑和 K10 连在同一个 2.4G 路由器或手机热点下。
2. 在下面填写 WIFI_SSID / WIFI_PASS 和 GATEWAY_HOST 后，可用 Mind+ / Thonny 上传至 K10 运行。
3. 当网关不可达时，自动切入本地兜底（大字时间/紧急联络人/本地事件提示）。
"""

import time
import json

try:
    import network
    import urequests as requests
except ImportError:
    network = None
    requests = None

WIFI_SSID = "你的2.4G_WiFi名称"
WIFI_PASS = "你的WiFi密码"
GATEWAY_HOST = "http://192.168.1.100:8000"  # 改为你电脑局域网 IP
DEVICE_ID = "k10_pebble_01"


def connect_wifi(timeout_s=10):
    if network is None:
        return False
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if not wlan.isconnected():
        wlan.connect(WIFI_SSID, WIFI_PASS)
        start = time.time()
        while not wlan.isconnected():
            if time.time() - start > timeout_s:
                return False
            time.sleep(0.5)
    return True


def send_text_or_photo(text="", image_bytes=None):
    """调用网关 /api/k10/interact 接口，获取笑眼表情、大字卡与回复文本。"""
    if requests is None:
        return None
    url = f"{GATEWAY_HOST}/api/chat"
    payload = {"text": text, "source": DEVICE_ID}
    try:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json"},
            data=json.dumps(payload).encode("utf-8"),
        )
        data = resp.json()
        resp.close()
        bb = data.get("state", {}).get("blackboard", {})
        result = data.get("result", {})
        return {
            "reply_text": result.get("reply_text", ""),
            "face": bb.get("face", "happy"),
            "card_title": bb.get("card_title", ""),
            "card_lines": bb.get("card_lines", []),
        }
    except Exception:
        # 断网自动切本地兜底卡片
        return {
            "reply_text": "当前外网未连接，已切换离线守护模式。",
            "face": "idle",
            "card_title": "离线守护模式",
            "card_lines": ["紧急联系小敏：138-****-2026", "按住可播放本地戏曲"],
        }


def report_telemetry(temp=23.5, hum=52, lux=200, posture="静坐", imu_event=None):
    """周期上报板载温湿度、光照与 IMU 跌倒事件。"""
    if requests is None:
        return None
    url = f"{GATEWAY_HOST}/api/k10/telemetry"
    payload = {
        "device_id": DEVICE_ID,
        "temp": temp,
        "hum": hum,
        "lux": lux,
        "posture": posture,
        "imu_event": imu_event,
    }
    try:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json"},
            data=json.dumps(payload).encode("utf-8"),
        )
        data = resp.json()
        resp.close()
        return data
    except Exception:
        return None


if __name__ == "__main__":
    online = connect_wifi()
    print("Wi-Fi connected:" if online else "Offline fallback mode")
    res = send_text_or_photo("心里有点闷，想听段老戏")
    print("K10 UI Update:", res)
