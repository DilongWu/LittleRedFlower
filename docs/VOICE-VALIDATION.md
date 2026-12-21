# 白总语音验证记录

代码已在 `main`（`da6f3d9`、`dcbe946`，2026-11-09）。生产页 `https://littleredflower.azurewebsites.net/voice/index.html` 返回 200；`/api/voice/status` 在 2026-12-21 仍返回 404 `{"detail":"voice disabled"}`。金融首页和 `/api/reports` 返回 200，`/api/session` 未登录返回 401。语音功能尚未在 Azure 打开。

本记录覆盖仓库内复查，不代替 Azure 改配、真机或真实 OpenClaw bridge 验收。

## 本次仓库内已完成

- `PYTHONPATH=. python3 -m unittest discover -s tests -p 'test_*.py' -v`：原 11 项语音测试 + 6 项登录测试通过。
- `node voice/worker.test.mjs`：来源/密钥验证、不重试 agent、只重试结果、陈旧 dispatch 不执行，通过。
- `PYTHONPATH=. python3 voice/smoke.py`：HTTP relay → worker → MOCK agent → 持久化答案，连续两轮通过。
- 390px Chromium，语音 API 显式模拟：网站会话认证、开始、识别文本、播报后自动再听、停止、文字后备、无识别 API 降级，通过；实际 React 登录 UI 验证登录→语音 iframe→刷新保留登录→退出撤销语音授权。只有金融报告列表返回空列表 fixture，auth/voice 请求使用真实 HTTP 服务。
- 生产只读核对：语音静态页可访问，语音 API 关闭，金融站点可用。
- 本机临时服务在 `VOICE_ENABLED` 关闭时：`/api/voice/status` 仍为 404，`/voice/index.html` 仍可打开，页面脚本包含“尚未在服务器启用”提示。
- `npm ci --prefix web` 起始报告 21 项漏洞（1 low、9 moderate、9 high、2 critical）。随后执行了不带 `--force` 的 `npm audit fix`，并把 Vite 从 5.4.21 升到 6.4.6（`@vitejs/plugin-react` 4.7.0 支持该版本）。`npm run build --prefix web` 成功：1489 modules，入口 `index-Bl4flHbN.js`。升级后 `npm audit` 剩余 5 项 moderate，全部来自 ESLint 8 工具链；继续修复需要升到 ESLint 10，属于破坏性升级，未做。这些剩余项不影响已构建的生产静态文件。

原分支记录中的 loopback bridge MOCK 加测和真实 Gateway/main 两轮上下文测试，本次没有可调用的 `voice-car-prototype` 与 Gateway，因此未重跑。

## 原 11 项后端测试涵盖

1. 并发两个 worker 只有一个取得任务、preload 后 fork 拒绝、语音错误配置安全降级。
2. 拒绝旧固定 token、错误 Origin/Host、网页 cookie 不能调用 worker。
3. 退出后已捕获的 cookie 无法重放，使用既有 ADMIN 凭据来源。
4. 默认语音关闭、短密钥、多个实例/worker、非 HTTPS/相对数据库路径、重复持锁进程拒绝。
5. 过期提交、过期领取不能 start、不重新排队。
6. 相同提交 key 幂等、冲突拒绝、start 只能一次、结果回传幂等、用户隔离、正文清除。
7. 登录限流与请求体上限。
8. 文本上限、语音提交限流、worker Bearer 不能代替网站用户 session。
9. 持久队列重启恢复、运行中的任务不重新领取、迟到结果拒绝。
10. 运行中取消后结果不能复活，非法 lease 格式拒绝。
11. 网站 session 过期后 session/voice 均拒绝，领取后取消不能执行。

本次另外确认：配置失败时日志写出具体原因，例如 worker 密钥过短。

## 仍未验证 / 须手工完成

- 没有在真实 Azure App Service 写入应用设置、确认实例数、Always On、`/home` 持久卷或重启后的 `/api/voice/status`。
- 没有 iPhone Safari 实机麦克风/TTS。
- 没有车载蓝牙实测。
- 没有在 OpenClaw VM 安装或启动 systemd bridge/worker。
- 没有调用真实 Gateway/main。
- 外部 `voice-car-prototype/server.mjs` 不在本仓库，bridge 行为只能在 VM 上复查。

上线配置名和逐步操作见 [VOICE.md](VOICE.md)。两个 main push workflow 都仍存在，目标分别是 `LittleFlowerBriefing` 与 `littleredflower`，未改动。

## 依赖

前端依赖漏洞以本次 `npm audit` 结果为准。未执行 `npm audit fix --force`，也未把 ESLint 升到 10。
