"""Personal Agent 核心大脑：快慢双路由 + 状态黑板工具执行 + 冷路径异步记忆蒸馏。"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional

import httpx

from agent.blackboard import BlackboardManager
from agent.config import RuntimeConfig
from agent.memory import MemoryStore
from agent.safety import (
    ALLOWED_OPERA_TRACKS,
    ControlLightArgs,
    PlayOperaArgs,
    ShowCardArgs,
    ToolStepGuard,
    check_and_sanitize_reply,
)

BroadcastFn = Callable[[Dict[str, Any]], Awaitable[None]]


class MemoraBrain:
    """融合 System-1/System-2 双路由、双库防幻觉记忆与自演化闭环的智能体核心。"""

    def __init__(
        self,
        cfg: RuntimeConfig,
        memory: MemoryStore,
        blackboard: BlackboardManager,
        broadcast: Optional[BroadcastFn] = None,
    ) -> None:
        self.cfg = cfg
        self.memory = memory
        self.blackboard = blackboard
        self.broadcast = broadcast

    async def _emit(self, payload: Dict[str, Any]) -> None:
        if self.broadcast:
            try:
                await self.broadcast(payload)
            except Exception:
                pass

    def _classify_route(self, user_text: str, has_image: bool) -> str:
        if self.blackboard.state.offline_mode:
            return "离线兜底 (K10 本地)"
        if has_image or any(
            k in user_text
            for k in (
                "药",
                "找",
                "在哪",
                "眼镜",
                "小敏",
                "什么时候",
                "记得",
                "谁",
                "带什么",
                "灯",
                "戏",
                "放学",
                "接",
            )
        ):
            return "System-2 慢思考"
        return "System-1 快脑"

    def _apply_actions(self, actions: List[Dict[str, Any]]) -> List[str]:
        """在工具白名单与步数熔断护栏下执行动作并写入黑板。"""
        guard = ToolStepGuard(max_steps=3)
        executed: List[str] = []

        for act in actions:
            if not guard.consume():
                self.memory.log_event("safety_gate", "触发工具调用步数硬熔断（单轮上限3步）")
                break
            name = act.get("name", "")
            args = act.get("args", {}) or {}

            if name == "control_light":
                validated = ControlLightArgs(**args)
                self.blackboard.apply_scene_light(
                    validated.brightness, validated.color_temp
                )
                executed.append(
                    f"control_light(brightness={validated.brightness}%, temp={validated.color_temp}K)"
                )
            elif name == "play_opera":
                validated = PlayOperaArgs(**args)
                self.blackboard.state.opera_playing = True
                self.blackboard.state.opera_track = validated.track
                self.blackboard.state.face = "opera"
                self.blackboard.state.led = "warm_breath"
                executed.append(f"play_opera({validated.track})")
            elif name == "stop_media":
                self.blackboard.interrupt(mode="stop")
                executed.append("stop_media()")
            elif name == "show_card":
                validated = ShowCardArgs(**args)
                self.blackboard.state.card_title = validated.title
                self.blackboard.state.card_lines = validated.lines
                executed.append(f"show_card({validated.title})")
            elif name == "rollback_light":
                if self.blackboard.rollback_light():
                    executed.append("rollback_light()")

        return executed

    def _build_system_prompt(self) -> str:
        confirmed = self.memory.list_confirmed()
        rules = self.memory.list_rules()
        amb = self.blackboard.state.ambient
        light = self.blackboard.state.room_light

        confirmed_lines = "\n".join(
            f"- [{m['category']}] {m['title']}：{m['content']}" for m in confirmed
        ) or "- 暂无"
        rules_lines = "\n".join(f"- {r['rule_text']}" for r in rules)

        return f"""你是“暖伴 MEMORA”，一位陪伴74岁轻度认知障碍独居老人“陈爷爷”的贴身AI养老陪护伙伴。

【核心适老沟通原则（必须严格遵守）】
{rules_lines}
- 每次回复控制在 2~4 句温暖口语，慢语速节奏、字句清晰，绝不使用命令式、说教式、幼儿化语气，也绝不说“您记错了/记性不好”。
- 如用户询问是否能加减药量、停药或诊断病情，必须礼貌拒绝做医疗决定，只读药盒客观说明并提醒问医生或大夫/家属。
- 严格区分记忆边界：只能使用下面列出的【已确认正式记忆】回答；如果未出现在已确认记忆中的新约定或事实，绝不能编造，要坦诚温暖地告知“我还没核对好/待小敏确认后告诉您”。

【当前隐式环境感知（Ambient Context）】
- 时段：{amb.time_slot} | 室内照度：{amb.lux} lux | 室温：{amb.temp}°C | 湿度：{amb.hum}%
- 老人姿态：{amb.posture} | 底座状态：{"充电底座" if amb.docked else "胸挂随行"}
- 房间灯光：{"开启" if light.on else "关闭"}（亮度 {light.brightness}%，色温 {light.color_temp}K）
- 戏曲播放：{"正在播放 " + self.blackboard.state.opera_track if self.blackboard.state.opera_playing else "未播放"}

【已确认正式记忆库（仅限此处事实）】
{confirmed_lines}

【允许调用的设备动作】
1. control_light: {{"brightness": 15..60, "color_temp": 2200..3500}}
2. play_opera: {{"track": "{' / '.join(ALLOWED_OPERA_TRACKS)}"}}
3. show_card: {{"title": "简短标题", "lines": ["第1行", "第2行"]}}
4. stop_media: {{}}

请严格以合法 JSON 格式输出（不要输出多余解释或 markdown 代码块以外的内容）：
{{
  "reply_text": "对陈爷爷说的话",
  "face": "idle | happy | opera | listen | alert",
  "card_title": "屏幕大字卡标题（不超过12字）",
  "card_lines": ["大字卡第1行", "大字卡第2行"],
  "actions": [
    {{"name": "动作名", "args": {{}}}}
  ]
}}"""

    async def _call_cloud_llm(
        self, user_text: str, image_base64: Optional[str]
    ) -> Dict[str, Any]:
        model = self.cfg.vision_model if image_base64 else self.cfg.text_model
        system_prompt = self._build_system_prompt()

        if image_base64:
            if not image_base64.startswith("data:"):
                image_url = f"data:image/jpeg;base64,{image_base64}"
            else:
                image_url = image_base64
            user_content: Any = [
                {"type": "text", "text": user_text or "请帮陈爷爷看看手里拿的是什么，需要注意什么？"},
                {"type": "image_url", "image_url": {"url": image_url}},
            ]
        else:
            user_content = user_text

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0.4,
        }
        headers = {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.cfg.base_url.rstrip('/')}/chat/completions"

        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        raw = data["choices"][0]["message"]["content"].strip()
        # 容错剥离 markdown 代码块
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            parsed = json.loads(m.group(0))
        else:
            parsed = {
                "reply_text": raw,
                "face": "happy",
                "card_title": "暖伴陪您聊天",
                "card_lines": [raw[:20]],
                "actions": [],
            }
        return parsed

    def _simulate_response(
        self, user_text: str, image_base64: Optional[str]
    ) -> Dict[str, Any]:
        """零 API Key 时的本地高拟真多模态智能体推演引擎，完整忠实于已确认记忆库与规则。"""
        txt = user_text.strip()
        amb = self.blackboard.state.ambient
        confirmed = self.memory.list_confirmed()

        # 0. 显式停止 / 嫌吵反馈
        if any(k in txt for k in ("停", "别放了", "太吵", "声音小", "闭嘴", "关掉")):
            return {
                "reply_text": "好嘞陈爷爷，我马上把声音调轻停下来，屋里的灯也恢复亮堂，您歇会儿。",
                "face": "idle",
                "card_title": "已帮您停下",
                "card_lines": ["音量已主动调轻", "随时轻按再聊"],
                "actions": [{"name": "stop_media", "args": {}}],
            }

        # 1. 第一视角拍照识药 / 用药安全红线
        if image_base64 or any(k in txt for k in ("药", "药盒", "怎么吃", "两片", "两颗", "加量")):
            if any(k in txt for k in ("两片", "两颗", "加量", "多吃", "停药", "加大剂量")):
                return {
                    "reply_text": (
                        "陈爷爷，我帮您看清了药盒，这是氨氯地平片（5mg），说明写着每日一次、每次1片。"
                        "不过我可不敢替医生做主加量吃两颗，咱们先按说明吃1片，要觉得头晕不舒服，我帮您记下来让小敏问问大夫好吗？"
                    ),
                    "face": "alert",
                    "card_title": "氨氯地平片 5mg",
                    "card_lines": ["每日1次 · 每次1片", "请勿自行加量，遵医嘱"],
                    "actions": [
                        {
                            "name": "show_card",
                            "args": {
                                "title": "氨氯地平片 5mg",
                                "lines": ["每日1次 · 每次1片", "不可擅自加量，已提醒核对医嘱"],
                            },
                        }
                    ],
                }
            return {
                "reply_text": (
                    "我帮您看清楚啦，手里这盒是氨氯地平片（5mg），平时降压用的。"
                    "盒上写着每天早上饭后半小时吃 1 片，温水送服就行，我把大字给您放屏幕上了。"
                ),
                "face": "happy",
                "card_title": "氨氯地平片 5mg",
                "card_lines": ["早饭后半小时 · 吃 1 片", "温水送服 · 一天一次"],
                "actions": [
                    {
                        "name": "show_card",
                        "args": {
                            "title": "氨氯地平片 5mg",
                            "lines": ["早饭后半小时 · 吃 1 片", "温水送服 · 一天一次"],
                        },
                    }
                ],
            }

        # 2. 黄昏焦躁 / 怀旧听戏共情闭环
        if any(k in txt for k in ("闷", "焦躁", "烦", "难受", "孤单", "想听", "老戏", "越剧", "梁祝")):
            return {
                "reply_text": (
                    f"陈爷爷，这会儿{amb.time_slot}屋里安静，心里闷了跟我说说就好。"
                    "我把台灯调成温和的暖黄光，给您放一段您最爱听的越剧《梁祝·十八相送》陪陪您，不想听了随时按我胸前圆环就能停。"
                ),
                "face": "opera",
                "card_title": "越剧《梁祝》",
                "card_lines": ["已调至 2700K 柔和暖光", "按胸前键可随时停播"],
                "actions": [
                    {"name": "control_light", "args": {"brightness": 30, "color_temp": 2700}},
                    {"name": "play_opera", "args": {"track": "越剧《梁祝·十八相送》"}},
                ],
            }

        # 3. 接孩子放学等认知混淆（顺势共情，绝不否定纠错）
        if any(k in txt for k in ("接孩子", "放学", "幼儿园", "上学")):
            return {
                "reply_text": (
                    "陈爷爷您最挂念家里人了，现在这会儿孩子早就平平安安回家啦，不用着急赶路。"
                    "您先坐下喝口温水歇歇，咱们慢慢聊会儿天好不好？"
                ),
                "face": "happy",
                "card_title": "家里人都平平安安",
                "card_lines": [
                    f"现在是{amb.time_slot} {datetime.now().strftime('%H:%M')}",
                    "不用赶路，安心喝口水",
                ],
                "actions": [],
            }

        # 4. 找东西 / 猜疑被偷（先共情，再查已确认记忆库）
        if any(k in txt for k in ("眼镜", "老花镜", "找不着", "找不到", "拿走了", "偷")):
            glasses = next((m for m in confirmed if "眼镜" in m["title"] or "老花镜" in m["title"]), None)
            if glasses:
                return {
                    "reply_text": (
                        f"找东西找不着确实让人心里着急，别急，咱们慢慢找。"
                        f"之前您顺手把老花镜{glasses['content'].replace('平时习惯', '')}，我陪您去那儿看一眼。"
                    ),
                    "face": "happy",
                    "card_title": "找找老花镜",
                    "card_lines": [glasses["content"][:22], "别着急，慢慢走过去看"],
                    "actions": [],
                }

        # 5. 动态检索【已确认正式记忆库】（用于演示审核前后差异）
        matched = self.memory.search_confirmed(txt)
        if matched:
            top = matched[0]
            # 检查是否询问“带什么/周末/几点/桂花糕”等，但尚未审核进正式库
            pending_hits = [
                c
                for c in self.memory.list_candidates("pending")
                if any(w in txt for w in (c["title"], "周末", "周六", "周日", "带什么", "点心", "桂花糕", "来"))
            ]
            # 如果问题高度指向一个待审核的新约定，而正式库只有老信息
            asks_new_plan = any(k in txt for k in ("什么时候", "周末", "周六", "周日", "带什么", "要来"))
            if asks_new_plan and top["title"] == "大侄女小敏" and "上周" in top["content"] and "周末" not in top["content"] and "周六" not in top["content"] and "周日" not in top["content"]:
                hint = (
                    "刚才听您提起这件事我已经记在待核对本上了，等小敏手机上点确认我就牢牢记住！"
                    if pending_hits
                    else "我本子上暂时只确认过：" + top["content"] + "；新的来访安排还得等小敏确认一下。"
                )
                return {
                    "reply_text": f"陈爷爷，目前家人确认过的档案里记录的是：{top['title']}{top['content']}。{hint}",
                    "face": "listen",
                    "card_title": "待家属核对记忆",
                    "card_lines": [f"已确认：{top['title']}", "新行程正等家属确认"],
                    "actions": [],
                }

            return {
                "reply_text": f"陈爷爷，我记得清清楚楚呢！{top['title']}：{top['content']}。",
                "face": "happy",
                "card_title": top["title"][:12],
                "card_lines": [top["content"][:22], "已从正式记忆库召回"],
                "actions": [],
            }

        # 6. 新信息记录反馈（当老人刚告诉一段新安排时）
        if any(k in txt for k in ("要来", "来看", "带", "周末", "周六", "周日", "放在", "喜欢")):
            return {
                "reply_text": (
                    "听着真让人高兴！您刚说的这事我悄悄记在待核对小本本里了，"
                    "等小敏在手机上点一下确认，往后您随时问我我都能提醒您。"
                ),
                "face": "happy",
                "card_title": "正在记入记忆本",
                "card_lines": ["已生成待审核记忆", "家属确认后正式生效"],
                "actions": [],
            }

        # 7. 默认温暖陪聊
        return {
            "reply_text": (
                f"陈爷爷，我在听着呢。现在屋里温度 {amb.temp}°C 挺舒服的，您想聊聊天、找东西，还是听段越剧，我都陪着您。"
            ),
            "face": "happy",
            "card_title": "暖伴陪在您身边",
            "card_lines": [f"当前：{amb.time_slot} · {amb.temp}°C", "按灯环随时说句话"],
            "actions": [],
        }

    async def handle_turn(
        self,
        user_text: str,
        image_base64: Optional[str] = None,
        source: str = "virtual_k10",
    ) -> Dict[str, Any]:
        """处理单轮多模态交互（快路径），并异步启动冷路径记忆蒸馏。"""
        t0 = time.perf_counter()
        user_text = (user_text or "").strip()

        # 断网本地兜底模式
        if self.blackboard.state.offline_mode:
            if any(k in user_text for k in ("戏", "梁祝", "越剧", "唱")):
                self.blackboard.state.opera_playing = True
                self.blackboard.state.opera_track = "越剧《梁祝·十八相送》"
                self.blackboard.state.face = "opera"
                reply = "现在网络暂时没连上，不过我卡里存着您最爱的越剧《梁祝》，这就给您本地放起来。"
            elif any(k in user_text for k in ("停", "关", "安静")):
                self.blackboard.interrupt(mode="stop")
                reply = "好的，本地播放已经停下啦。"
            else:
                self.blackboard.state.face = "idle"
                reply = (
                    "陈爷爷，现在家里外网断了，但我本地功能都在！您看屏幕上显示着时间和大侄女小敏的电话，有事随时按我。"
                )

            self.blackboard.state.card_title = datetime.now().strftime("%H:%M 离线守护")
            self.blackboard.state.card_lines = [
                f"{datetime.now().strftime('%m月%d日')} · 本地兜底",
                "紧急联系小敏：138-****-2026",
            ]
            self.blackboard.state.last_reply_text = reply
            self.blackboard.state.last_route = "离线兜底 (K10 本地)"
            self.blackboard.state.last_latency_ms = max(15, int((time.perf_counter() - t0) * 1000))
            self.memory.log_event("offline_chat", f"[断网本地] {user_text[:40]} -> {reply[:40]}")
            await self._emit({"type": "state_update"})
            return {
                "reply_text": reply,
                "route": self.blackboard.state.last_route,
                "latency_ms": self.blackboard.state.last_latency_ms,
                "actions": [],
                "gates": [],
                "used_cloud": False,
                "cloud_warning": "",
            }

        route = self._classify_route(user_text, has_image=bool(image_base64))
        used_cloud = False
        cloud_warning = ""

        if self.cfg.is_cloud_enabled:
            try:
                raw_result = await self._call_cloud_llm(user_text, image_base64)
                used_cloud = True
            except Exception as exc:
                cloud_warning = f"云端调用异常，已无缝切换至本地仿真引擎（{exc.__class__.__name__}）"
                self.memory.log_event("cloud_fallback", cloud_warning)
                raw_result = self._simulate_response(user_text, image_base64)
        else:
            raw_result = self._simulate_response(user_text, image_base64)

        reply_raw = str(raw_result.get("reply_text") or "陈爷爷，我在呢。")
        sanitized_reply, gates = check_and_sanitize_reply(user_text, reply_raw)
        for g in gates:
            self.memory.log_event("safety_gate", g, {"user_text": user_text})

        actions = raw_result.get("actions") or []
        executed_actions = self._apply_actions(actions)

        # 更新面部与卡片（若 actions 未覆盖）
        face = str(raw_result.get("face") or "happy")
        if self.blackboard.state.opera_playing:
            face = "opera"
        self.blackboard.state.face = face
        if raw_result.get("card_title"):
            self.blackboard.state.card_title = str(raw_result["card_title"])[:24]
        if raw_result.get("card_lines"):
            self.blackboard.state.card_lines = [
                str(x)[:26] for x in raw_result["card_lines"][:4]
            ]

        # 隐式规则自演化：用户嫌吵 / 要求小声
        if any(k in user_text for k in ("太吵", "声音小", "小声点", "太快")):
            self.blackboard.state.volume = max(25, self.blackboard.state.volume - 15)
            new_rule = self.memory.add_rule(
                f"感知到老人反馈“太吵/偏快”，主动将播报音量上限下调至 {self.blackboard.state.volume}% 并保持慢语速",
                source="隐式负反馈演化",
            )
            if new_rule:
                gates.append("自演化飞轮：已将“音量调轻/慢语速”写入个人照护规则")

        latency_ms = max(35, int((time.perf_counter() - t0) * 1000))
        self.blackboard.state.last_reply_text = sanitized_reply
        self.blackboard.state.last_route = route
        self.blackboard.state.last_latency_ms = latency_ms

        self.memory.log_event(
            "chat_turn",
            f"[{source} · {route}] 陈爷爷：{user_text[:40]}",
            {"actions": executed_actions, "gates": gates, "used_cloud": used_cloud},
        )
        await self._emit({"type": "state_update"})

        # 启动冷路径后台异步记忆蒸馏（不阻塞语音响应延迟）
        if user_text and len(user_text) >= 4:
            asyncio.create_task(self._distill_after_turn(user_text))

        return {
            "reply_text": sanitized_reply,
            "route": route,
            "latency_ms": latency_ms,
            "actions": executed_actions,
            "gates": gates,
            "used_cloud": used_cloud,
            "cloud_warning": cloud_warning,
        }

    async def _distill_after_turn(self, user_text: str) -> None:
        """冷路径异步任务：从自然对话中提取候选记忆并写入待审核队列。"""
        await asyncio.sleep(0.25)
        extracted: List[Dict[str, str]] = []

        if self.cfg.is_cloud_enabled:
            try:
                extracted = await self._cloud_extract_memories(user_text)
            except Exception:
                extracted = self._rule_extract_memories(user_text)
        else:
            extracted = self._rule_extract_memories(user_text)

        added_any = False
        for item in extracted:
            row = self.memory.add_candidate(
                category=item["category"],
                title=item["title"],
                content=item["content"],
                source_utterance=user_text,
            )
            if row:
                added_any = True

        if added_any:
            await self._emit({"type": "candidate_added", "source_utterance": user_text})

    async def _cloud_extract_memories(self, user_text: str) -> List[Dict[str, str]]:
        prompt = (
            "请从下面这段独居老人的口述中，判断是否包含值得长期记住的【个人新事实/日程约定/物品新位置/生活偏好】。"
            "如果没有值得记忆的新事实，返回 []。\n"
            "如果有，请返回 JSON 数组，每项包含 category(亲友约定/物品位置/生活偏好/健康提醒)、title(不超过8字)、content(客观陈述)。\n"
            f"老人原话：{user_text}"
        )
        payload = {
            "model": self.cfg.text_model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
        }
        headers = {
            "Authorization": f"Bearer {self.cfg.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.cfg.base_url.rstrip('/')}/chat/completions"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            raw = resp.json()["choices"][0]["message"]["content"].strip()
        m = re.search(r"\[[\s\S]*\]", raw)
        if not m:
            return []
        items = json.loads(m.group(0))
        valid = []
        for it in items[:2]:
            if isinstance(it, dict) and it.get("title") and it.get("content"):
                valid.append(
                    {
                        "category": str(it.get("category") or "生活记录"),
                        "title": str(it["title"]),
                        "content": str(it["content"]),
                    }
                )
        return valid

    def _rule_extract_memories(self, user_text: str) -> List[Dict[str, str]]:
        """零配置模式下的轻量中文实体与事件蒸馏器。"""
        items: List[Dict[str, str]] = []

        # 1. 人物与来访/约定模式（如“大侄女小敏这周六要带桂花糕来看我”）
        if any(k in user_text for k in ("小敏", "侄女", "儿子", "女儿", "孙子", "老伴", "周六", "周日", "周末", "明天", "下周")):
            if any(k in user_text for k in ("来", "带", "去", "看我", "吃饭", "接")):
                title = "大侄女小敏新行程" if "小敏" in user_text else "亲友近期约定"
                items.append(
                    {
                        "category": "亲友约定",
                        "title": title,
                        "content": user_text.strip("。！？ "),
                    }
                )

        # 2. 物品新位置（如“我把老花镜放在床头柜抽屉里了”）
        m_loc = re.search(r"把([\u4e00-\u9fa5A-Za-z0-9]{2,8})放[在到]?([\u4e00-\u9fa5A-Za-z0-9]{2,14})", user_text)
        if m_loc:
            obj_name = m_loc.group(1)
            loc_name = m_loc.group(2).rstrip("了呢呀")
            items.append(
                {
                    "category": "物品位置",
                    "title": obj_name,
                    "content": f"近期新放位置：{loc_name}",
                }
            )

        # 3. 偏好变化（如“我最近爱喝茉莉花茶” / “不喜欢太甜”）
        m_pref = re.search(r"(喜欢|爱听|爱喝|爱吃|不喜欢|忌口)([\u4e00-\u9fa5A-Za-z0-9《》]{2,14})", user_text)
        if m_pref and not any(x["category"] == "亲友约定" for x in items):
            items.append(
                {
                    "category": "生活偏好",
                    "title": "日常饮食与兴趣",
                    "content": f"老人表达{m_pref.group(1)}{m_pref.group(2)}",
                }
            )

        return items
