# 暖伴 MEMORA · 个人智能体 Demo（可交互原型）

面向轻中度认知障碍老人的胸挂式 AI 陪护智能体可运行原型，完整落地方案中的核心工程机制：

1. **快慢双路由（System-1 / System-2）**：高频情感安抚、物理打断与夜间防跌毫秒响应；识物、记忆召回与空间调光走慢思考。
2. **双库防幻觉记忆（SQLite）**：对话冷路径异步提取**候选记忆**，与**已确认正式记忆**严格隔离，经家属端确认后才可被 Agent 召回。
3. **代码级尊严与医疗安全闸门**：`Pydantic` 强约束调光亮度（15%–60%）、戏曲白名单与单轮步数上限；代码层拦截否定纠错用语及越界用药指导。
4. **Checkpoint 照明回滚 & 断网兜底**：调光前自动保存快照，支持一键物理恢复原照明；断网时自动切入 K10 本地离线大字卡、戏曲播放与夜间起夜防跌闭环。
5. **虚拟 K10 + 家属端双屏同步 + 真机接入**：浏览器即可完整演示（零 API Key 开箱即用，也可一键填入阿里云百炼 Key 切换真实 Qwen + VLM），同时提供 `/api/k10/interact`、`/api/k10/telemetry` 与 `/ws/k10` 供行空板 K10 真机联调。

## 快速启动

```powershell
cd d:\Desktop\智能体\memora_demo
.\start_demo.ps1
```

启动后浏览器访问：**http://127.0.0.1:8000**

## 文档与验证方案

- [技术架构与接口文档](docs/TECHNICAL_ARCHITECTURE.md)
- [行空板 UNIHIKER K10 硬件联调与五阶段验证方案](docs/UNIHIKER_K10_VERIFICATION_PLAN.md)

## 运行自动化测试

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## 推送到 GitHub 仓库

本地 Git 仓库已关联远端 `https://github.com/kbsybf/nuanban-agent.git`（分支 `main`）。如需一键推送，运行：

```powershell
.\push_to_github.ps1
```
