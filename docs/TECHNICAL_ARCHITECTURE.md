# 暖伴 MEMORA 个人智能体 Demo 技术文档

> 本文档完整对应 `memora_demo` 当前可运行代码实现，涵盖系统架构、核心模块、Personal Agent 工程机制、通信协议以及大模型接入与测试方式。

---

## 1. 项目概述与适老设计原则

**暖伴 MEMORA** 是面向轻中度认知障碍独居老人的胸挂式 AI 陪护个人智能体（Personal Agent）原型系统。针对传统对话助手“关机即失忆、易产生幻觉、强行纠错伤自尊、断网即变砖”的痛点，系统在设计上坚持四项核心原则：

1. **情绪稳定优先于事实纠错**：遇到时空定向偏差或重复提问时顺势共情，绝不使用“您记错了”“记性不好”等否定表达或幼儿化/命令式语气。
2. **双库隔离防止记忆幻觉**：智能体对话只能读取**已确认正式记忆库**；对话中新提取的个人事实一律先进入**候选记忆隔离区**，必须经本人或获授权家属在手机端审核确认后方可转正生效。
3. **薄端厚网关，硬件可控**：行空板 UNIHIKER K10（ESP32-S3）只负责五官采集与即时感官反馈；状态黑板、记忆库、工具白名单、安全闸门均驻留在 FastAPI 智能体网关中。
4. **物理控制权与断网安全兜底**：照明等环境联动前自动保存 Checkpoint 快照，支持一键物理暂停、闭眼休眠及照明回滚；外网断开时自动切入 K10 本地大字时间/联络卡、TF 卡戏曲播报与夜间起夜防跌闭环。

---

## 2. 系统总体架构

```mermaid
flowchart TB
    subgraph Edge["贴身终端层 · 暖伴鹅卵石 (虚拟K10 / 实体行空板 K10)"]
        UI["2.8寸 TFT 屏 (拟态笑眼 / 大字定向卡)"]
        Ring["暖光呼吸灯环 & 物理打断/闭眼键"]
        CamMic["双麦拾音 / 200W 按需单帧相机"]
        Sensors["IMU 姿态 / 温湿度 / 环境光"]
    end

    subgraph Gateway["智能体网关中枢 · FastAPI (main.py)"]
        Router["快慢双路由 System-1 / System-2 (agent/brain.py)"]
        Blackboard["共享状态黑板 & Checkpoint 快照 (agent/blackboard.py)"]
        Safety["代码级安全与尊严闸门 (agent/safety.py)"]
        Memory["SQLite 双库记忆 & 规则表 (agent/memory.py)"]
        TTS["神经网络语音合成 & LRU 缓存 (services/tts.py)"]
    end

    subgraph Cloud["云端大模型与语音能力 (可热切换)"]
        LLM["Qwen-Plus / OpenAI 兼容对话模型"]
        VLM["Qwen-VL-Plus 第一视角视觉识物"]
        EdgeTTS["Edge Neural TTS 中文语音流"]
    end

    subgraph Family["家属守护端 · Web 控制台 (web/index.html)"]
        Approve["候选记忆审核 / 冲突提示 / 正式库管理"]
        FallAlert["两阶段跌倒告警确认 & 应答"]
        RoomSim["模拟适老卧室灯光 & 隐式情境调节"]
    end

    Edge <-->|"HTTP / WebSocket (/ws/k10)"| Gateway
    Router <--> Blackboard
    Router --> Safety
    Router <--> Memory
    Gateway <-->|"HTTPS API (可选，零Key自动本地仿真)"| Cloud
    Gateway <-->|"WebSocket (/ws/dashboard)"| Family
```

---

## 3. 代码目录与核心模块说明

```text
memora_demo/
├── main.py                              # FastAPI 网关入口，托管 Web 并暴露 K10 HTTP/WS 接口
├── requirements.txt                     # Python 依赖清单
├── .env.example                         # 云端模型与数据库路径配置模板
├── start_demo.ps1                       # Windows PowerShell 一键启动脚本
├── push_to_github.ps1                   # GitHub 推送辅助脚本
├── agent/
│   ├── __init__.py
│   ├── config.py                        # 运行时配置（支持 .env 加载与 Web 端热更新）
│   ├── memory.py                        # SQLite 分层记忆、候选审核隔离与规则演化存储
│   ├── blackboard.py                    # 共享状态黑板、照明快照回滚与夜间主动防跌
│   ├── safety.py                        # Pydantic 工具硬边界校验与尊严/医疗安全闸门
│   └── brain.py                         # 快慢双路由推演引擎 + 冷路径异步记忆蒸馏
├── services/
│   ├── __init__.py
│   └── tts.py                           # edge-tts 中文神经网络语音包与 LRU 音频缓存
├── web/
│   └── index.html                       # 零外部 CDN 依赖的三栏双屏控制台（虚拟 K10 + 中枢 + 家属端）
├── firmware_k10/
│   └── main.py                          # 行空板 UNIHIKER K10 MicroPython 联调客户端模板
├── docs/
│   ├── TECHNICAL_ARCHITECTURE.md        # 本文档
│   └── UNIHIKER_K10_VERIFICATION_PLAN.md# 行空板 K10 硬件联调与五阶段验证方案
└── tests/
    └── test_api.py                      # 端到端自动化验证测试套件（7 个核心用例）
```

---

## 4. Personal Agent 五大核心机制详解

### 4.1 快慢双路由（System-1 / System-2）
在 [agent/brain.py](file:///d:/Desktop/智能体/memora_demo/agent/brain.py) 中，`_classify_route()` 根据网络状态、是否包含第一视角图像以及语义关键词动态路由：
- **System-1 快脑 / 离线兜底**：处理高频情感寒暄、物理按键打断、夜间起身防跌触发，毫秒级返回安抚与状态更新。
- **System-2 慢思考**：处理第一视角识药/识物、跨天记忆检索、空间调光联动，并在执行后通过安全闸门统一校验。

### 4.2 双库防幻觉记忆与冷路径异步蒸馏
在 [agent/memory.py](file:///d:/Desktop/智能体/memora_demo/agent/memory.py) 中，SQLite 数据库包含 4 张核心表：

| 表名 | 职责 | 隔离与读写规则 |
| :--- | :--- | :--- |
| `confirmed_memories` | 已确认正式记忆库（含亲友、偏好、物品位置、禁忌） | 预置陈爷爷 4 条基线档案；**Agent 对话仅检索此表** |
| `candidate_memories` | 待审核候选记忆隔离区（含原话与冲突提示） | 对话结束后由 `_distill_after_turn()` 异步写入，**未确认前对 Agent 不可见** |
| `care_rules` | 个人照护规则与自演化行为准则 | 自动注入 System Prompt，支持通过负反馈自动追加规则 |
| `event_logs` | 系统黑板、安全拦截与跌倒全链路审计日志 | 记录每次路由、闸门拦截、记忆流转与告警事件 |

**冲突消解**：当候选记忆标题与已有正式记忆同名时，`add_candidate()` 会自动生成 `conflict_note`（例如提示将更新旧位置），家属审核通过后按标题原子覆盖更新。

### 4.3 状态黑板与照明 Checkpoint 回滚
在 [agent/blackboard.py](file:///d:/Desktop/智能体/memora_demo/agent/blackboard.py) 中，`BlackboardManager` 统一维护设备状态：
- **照明快照**：在执行 `control_light` 或夜间防跌亮灯前自动调用 `save_light_checkpoint()` 保存原始亮度和色温；一旦老人触发 `⏸ 一键暂停`、`😴 闭眼休眠` 或点击 `↺ 物理恢复原照明`，即刻调用 `rollback_light()` 精确还原。
- **主动关怀触发**：`evaluate_proactive_ambient()` 在 `time_slot == "深夜"`、`lux <= 15` 且 `posture == "起身"` 时，即使处于 `offline_mode == True`，也会立即开启 `20% / 2700K` 柔光并播报防跌提醒。

### 4.4 代码级安全与尊严闸门
不依赖大模型“自觉”，在 [agent/safety.py](file:///d:/Desktop/智能体/memora_demo/agent/safety.py) 中用代码层强制约束：
- **工具参数硬边界（Pydantic）**：
  - `ControlLightArgs`：亮度强制限制在 `15%–60%`，色温限制在 `2200K–3500K`。
  - `PlayOperaArgs`：仅允许播放本地白名单戏曲（越剧《梁祝·十八相送》、越剧《红楼梦·天上掉下个林妹妹》、评弹《声声慢》）。
  - `ShowCardArgs`：最多 4 行短句，适配老人屏幕大字阅读。
- **单轮步数硬熔断**：`ToolStepGuard(max_steps=3)` 防止多步工具死循环。
- **尊严与医疗红线校验**：`check_and_sanitize_reply()` 对回复做终审拦截——替换否定纠错/幼儿化短语；当用户询问“加量/吃两颗/停药/确诊”时强制追加或熔断为核对医嘱提示，并记录 `safety_gate` 事件。

### 4.5 神经网络语音包与断网降级
在 [services/tts.py](file:///d:/Desktop/智能体/memora_demo/services/tts.py) 中提供 5 款精选中文神经网络语音包（晓晓、晓伊、云希、晓北、云健）及三档适老语速调节（`-12%` / `-8%` / `+0%`），内置 64 条 LRU 音频缓存；当 `offline_mode=True` 时，`/api/tts` 返回 HTTP `503` fallback 信号，前端自动降级为浏览器本地语音合成，确保断网不失声。

---

## 5. REST API 与 WebSocket 通信协议规范

### 5.1 核心 REST 接口一览

| 方法与路径 | 说明 | 请求体 / 参数要点 |
| :--- | :--- | :--- |
| `GET /` | 托管三栏交互演示界面 | 返回 `web/index.html` |
| `GET /api/state` | 获取全局完整状态 | 返回 `config`、`blackboard`、两库记忆、规则与日志 |
| `POST /api/chat` | 主对话与多模态识图入口 | `{"text": "...", "image_base64": "...", "source": "..."}` |
| `POST /api/k10/interact` | 行空板 K10 multipart 接入点 | Form 字段：`device_id`, `text`, 可选 `image`/`audio` 文件 |
| `POST /api/k10/telemetry` | 行空板 K10 传感与 IMU 上报 | `{"device_id": "...", "temp": 23.5, "lux": 10, "posture": "起身", "imu_event": "fall_suspected"}` |
| `POST /api/interrupt` | 物理按键中断 / 闭眼休眠 / 报平安 | `{"mode": "stop" \| "sleep"}` |
| `POST /api/light/rollback` | 物理恢复键回滚照明快照 | 无请求体 |
| `POST /api/ambient/update` | 更新环境参数或切换模拟断网 | 可选 `temp`, `hum`, `lux`, `time_slot`, `posture`, `docked`, `offline_mode` |
| `POST /api/fall/trigger` | 启动疑似跌倒 15 秒倒计时 | `{"countdown_sec": 15}` |
| `POST /api/fall/cancel` | 老人按胸前键报平安取消 | 无请求体 |
| `POST /api/fall/ack` | 家属确认收到告警并恢复状态 | 无请求体 |
| `POST /api/memories/candidate/{id}/approve` | 家属审核候选记忆入正式库 | 可选 `{"title": "...", "content": "..."}` |
| `POST /api/memories/candidate/{id}/reject` | 忽略待审核候选记忆 | 无请求体 |
| `DELETE /api/memories/confirmed/{id}` | 删除正式记忆条目 | 无请求体 |
| `POST /api/config` | 热更新 API Key、模型及语音包 | 可选 `api_key`, `base_url`, `text_model`, `vision_model`, `voice_id`, `voice_rate` |
| `POST /api/tts` | 神经网络语音合成（返回 `audio/mpeg`） | `{"text": "...", "voice_id": "...", "rate": "-8%"}` |
| `POST /api/reset` | 重置所有状态与数据库至陈爷爷基线 | 无请求体 |

### 5.2 WebSocket 协议

1. **控制台实时同步 `/ws/dashboard`**
   - 连接后立即推送 `{"type": "init", "state": ...}`；
   - 后续状态变更推送 `state_update`、`candidate_added` 以及跌倒每秒倒计时 `{"type": "fall_tick", "remaining_sec": n, "status": "confirming"}`。
2. **行空板 K10 双向长连接 `/ws/k10?device_id=k10_01`**
   - **上行（K10 → 网关）**：
     - 心跳：`{"type": "ping"}`
     - 传图声明 + 二进制 JPEG 帧：`{"type": "image_meta"}` 后紧跟 Binary 帧
     - 对话请求：`{"type": "chat", "text": "..."}`（自动绑定上一帧图片）
     - 物理打断：`{"type": "interrupt", "mode": "stop" | "sleep"}`
     - 传感事件：`{"type": "telemetry", "imu_event": "fall_suspected"}`
   - **下行（网关 → K10）**：
     - 欢迎帧 `{"type": "welcome", ...}`、图片确认 `{"type": "image_ack", "bytes": ...}`、回复指令 `{"type": "reply", "reply_text": "...", "face": "...", "led": "...", "card_title": "...", "card_lines": [...], "opera_playing": bool}`。

---

## 6. 部署运行、大模型接入与自动化测试

### 6.1 启动与接入真实大模型
```powershell
cd d:\Desktop\智能体\memora_demo
.\start_demo.ps1
```
- **零配置仿真模式**：不配置 `.env` 或 API Key 即可启动运行全部核心交互与双库记忆流转。
- **切换真实云端模型**：访问 `http://127.0.0.1:8000`，点击右上角 **⚙️ API 配置**，填入阿里云百炼（DashScope）API Key（默认 Base URL `https://dashscope.aliyuncs.com/compatible-mode/v1`，文本 `qwen-plus`，视觉 `qwen-vl-plus`），或写入 `.env` 文件后重启生效。

### 6.2 自动化测试
```powershell
cd d:\Desktop\智能体\memora_demo
.\.venv\Scripts\python.exe -m pytest -v
```
[tests/test_api.py](file:///d:/Desktop/智能体/memora_demo/tests/test_api.py) 使用隔离临时 SQLite 数据库覆盖：基线状态、听戏调光与中断回滚、药盒识别与医疗安全闸门、候选/正式双库防幻觉隔离、断网夜间起夜柔光与跌倒取消、HTTP/WebSocket 终端协议及神经网络 TTS 合成与断网降级。
