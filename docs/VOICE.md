# 白总语音：复用网站登录，Azure 与 VM 分离

网站代码已经包含白总语音。用户登录原有网站后，从「工具 → 白总语音」进入。复用 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 的原校验来源与默认行为，没有第二套用户口令。

当前生产站点 `https://littleredflower.azurewebsites.net` 已提供 `/voice/index.html`，但 `/api/voice/status` 仍返回 `voice disabled`。这是因为默认 `VOICE_ENABLED` 不等于 `1`。启用需要 Azure 应用设置、单实例/单 worker、持久卷，以及 VM 上的 bridge 与常驻 worker。本文给出仓库内可完成的步骤；真实 Azure 改配、真机麦克风和车载蓝牙须由部署方手工验收。

语音配置或存储验证失败时只禁用语音并记录原因，不拖垮金融网站。preload 后 fork 的进程返回 503。

## 拓扑与权限

Safari → 现有网站 HTTPS → FastAPI 持久任务队列 ← VM worker 出站 HTTPS → VM 上现有 loopback CLI bridge → OpenClaw main。

Azure App Service 和 OpenClaw VM 是两台机器。Azure 不执行 OpenClaw CLI，不保存 Gateway 凭据；VM 不保存网站用户名密码。worker 只拿独立机器凭据 `VOICE_WORKER_SECRET`，没有监听端口。bridge 仅监听 `127.0.0.1:8765`，使用本机独立机器口令文件。无需 VPN、公开 Gateway、额外付费语音 provider 或新增云资源。

网站会话是 32 字节随机 opaque token，仅 HttpOnly / Secure / SameSite=Strict cookie，12 小时过期；数据库仅存 token SHA-256。`GET /api/session` 服务端检查，`POST /api/logout` 服务端撤销。每个语音请求重新检查网站会话。登录、退出、语音变更请求校验确切 Origin / Host；worker 接口单独验证 Bearer 凭据，网站 cookie 不授予 worker 权限。原项目其他金融接口的全面权限改造不在这次语音改动范围。

## 任务语义与限制

SQLite 持久化任务、session、限流；`BEGIN IMMEDIATE` 原子领取，任务绑定网站用户。提交 key 幂等、30 秒内请求时间戳校验、每用户每分钟 12 次、全局同时最多一个未结束任务。领取 lease 10 秒，start 只成功一次；运行窗口 130 秒。超时/进程重启绝不重新排队，不自动重试 agent 调用；worker 只重试结果回传。返回失败可能表示工具已经执行，因此 UI 明示先确认结果，不能承诺 exactly-once 外部副作用。

停止会立即停止收音/播报并请求取消当前任务；未 start 的任务不能再执行，已 start 的工具可能继续，不能承诺远程中断。后台/锁屏暂停收音播报，保留已提交任务。用户退出后不能再读取结果，但已授权提交的任务可能完成。lease、取消和结果回传的竞态由条件更新处理，取消/过期任务不能被结果复活。

任务正文完成、取消或过期后清除；回答最多保留 24 小时后在后续请求清理。OpenClaw 继续使用既有会话历史机制。本机默认 `agent:main:voice-car-prototype` 连续上下文，不自动复制飞书当前会话；如需严格共用飞书上下文，可在 bridge 进程设置既有 `VOICE_SESSION_KEY`，该选择须与 main 协调。

**当前只支持一个 App Service 实例、一个 Python worker、一个持久本地队列；不支持横向扩容或共享网络盘的分布式 SQLite。** 启动配置声明单实例，并通过 `flock` 拒绝同存储的第二进程；环境变量本身不能验证 Azure 平台的真实实例数。启用前必须查 Azure 实际 scale-out、启动命令和 `/home` 持久卷，不能只设置变量就宣称满足。默认 `VOICE_ENABLED` 不等于 `1` 时接口 404。

生产启动脚本是仓库根目录的 `startup.sh`：`uvicorn ... --workers 1`。不要改成 README 旧示例里的 `gunicorn -w 4`，否则语音会因多 worker 拒绝启用。

## 上线所需配置名（不含实际密钥）

网站保留现有 `ADMIN_USERNAME`、`ADMIN_PASSWORD`；确认生产密码已覆盖仓库既有默认值。新增：

| 名称 | 用途 |
| --- | --- |
| `VOICE_ENABLED=1` | 审核后启用中继 |
| `VOICE_PUBLIC_ORIGIN` | 手机访问的网站确切 HTTPS origin，不含末尾 `/`。当前生产为 `https://littleredflower.azurewebsites.net`；若改用自定义域名，必须改成浏览器地址栏里的那个 origin |
| `AUTH_PUBLIC_ORIGIN` | 同一 origin；省略时继承 `VOICE_PUBLIC_ORIGIN` |
| `VOICE_WORKER_SECRET` | 独立随机机器密钥，至少 32 字符，仅 Azure 和 VM worker。生成示例：`python3 -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `VOICE_DB_PATH` | 现有持久本地卷的绝对路径，如 `/home/data/redflower-voice.sqlite3` |
| `AUTH_DB_PATH` | 会话持久卷绝对路径，如 `/home/data/redflower-auth.sqlite3`；不可依赖部署目录默认路径 |
| `VOICE_SINGLE_INSTANCE=1` | 已核实单实例的声明 |
| `VOICE_INSTANCE_COUNT=1` | 同上；不是 Azure 自动扩容控制项 |
| `WEB_CONCURRENCY=1` | 一个 Python worker。Azure 可能按 CPU 核数注入更大的值，必须在应用设置里显式写成 `1` |

VM worker：`VOICE_RELAY_ORIGIN`（同一网站 origin）、`VOICE_WORKER_SECRET`、`VOICE_BRIDGE_CODE_FILE`（原型现有 `.local/access-code` 文件的绝对路径）；可选 `VOICE_BRIDGE_ORIGIN`（默认 `http://127.0.0.1:8765`）。示例见 `voice/worker.env.example`。不要把网站密码、Gateway token 放这些变量中。

仅本机测试可设置 `VOICE_LOCAL_TEST=1`，允许 127.0.0.1 HTTP 与非 Secure cookie；生产不得设置。`VOICE_MOCK_AGENT=1` 仅模拟 agent，生产不得设置。没有 `VOICE_ACCESS_HASH` 或用户语音密码。

## 启用步骤（由部署方执行；本仓库改动不会自动改 Azure 或 VM）

先确认手机实际打开的是哪一个 App Service。`main` 上有两个 workflow：`littleredflower` 与 `LittleFlowerBriefing`。当前已核对的生产语音页在 `littleredflower`。不要在未确认时把未审查提交推到 `main`，因为 push `main` 会部署这两个目标。

### 1. Azure App Service（littleredflower）

1. 确认实例数为 1，关闭自动扩容。
2. 确认启动命令仍是 `startup.sh` 或等价的单 worker uvicorn，而不是多 worker gunicorn。
3. 打开 Always On 和 HTTPS Only，避免空闲休眠导致 worker 领取失败。
4. 在持久目录创建数据文件夹，例如 `/home/data`。不要把 SQLite 放在每次部署会被替换的 `wwwroot`。
5. 写入应用设置（值用自己的密钥，不要提交到 git）：

```text
VOICE_ENABLED=1
VOICE_PUBLIC_ORIGIN=https://littleredflower.azurewebsites.net
AUTH_PUBLIC_ORIGIN=https://littleredflower.azurewebsites.net
VOICE_WORKER_SECRET=<独立随机密钥，至少 32 字符>
VOICE_DB_PATH=/home/data/redflower-voice.sqlite3
AUTH_DB_PATH=/home/data/redflower-auth.sqlite3
VOICE_SINGLE_INSTANCE=1
VOICE_INSTANCE_COUNT=1
WEB_CONCURRENCY=1
```

6. 确认 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 已是生产口令。
7. 重启应用。未登录访问 `/api/voice/status` 应变为 401「请先登录网站」，而不是 404 `voice disabled`。若仍是 404，查看 App Service 日志中的 `Voice disabled:` 原因。
8. 登录网站后打开「工具 → 白总语音」。此时页面应显示已通过认证；在 VM worker 尚未运行时，发问会在约 30 秒后超时，这是预期现象。

可用 Azure CLI 的部署方自行替换资源组和密钥，不要把密钥写进命令历史以外的仓库文件：

```sh
az webapp config appsettings set -g <resource-group> -n littleredflower --settings \
  VOICE_ENABLED=1 \
  VOICE_PUBLIC_ORIGIN=https://littleredflower.azurewebsites.net \
  AUTH_PUBLIC_ORIGIN=https://littleredflower.azurewebsites.net \
  VOICE_WORKER_SECRET=<secret> \
  VOICE_DB_PATH=/home/data/redflower-voice.sqlite3 \
  AUTH_DB_PATH=/home/data/redflower-auth.sqlite3 \
  VOICE_SINGLE_INSTANCE=1 \
  VOICE_INSTANCE_COUNT=1 \
  WEB_CONCURRENCY=1
```

### 2. OpenClaw VM：bridge + 常驻 worker

bridge 不在本仓库。继续使用已经审查的原型：

```sh
# 路径按 VM 实际情况修改
sudo mkdir -p /home/azureuser/.config/littleredflower
sudo chown azureuser:azureuser /home/azureuser/.config/littleredflower
```

把本仓库 clone 到 VM，例如 `/home/azureuser/LittleRedFlower`。复制并填写环境文件：

```sh
cp voice/worker.env.example /home/azureuser/.config/littleredflower/voice-worker.env
chmod 600 /home/azureuser/.config/littleredflower/voice-worker.env
# 编辑该文件：写入与 Azure 相同的 VOICE_WORKER_SECRET，以及真实 access-code 路径
```

bridge 的 `VOICE_PUBLIC_ORIGIN` 保持未设置/loopback，不能继承 Azure 的同名网站变量，否则 loopback worker Origin 会不匹配。网站公开 origin 在 worker 使用 `VOICE_RELAY_ORIGIN`。

安装 systemd 单元前，按 VM 实际用户、仓库路径和 `node` 路径修改：

- `voice/systemd/littleredflower-voice-bridge.service`
- `voice/systemd/littleredflower-voice-worker.service`

```sh
sudo cp voice/systemd/littleredflower-voice-bridge.service /etc/systemd/system/
sudo cp voice/systemd/littleredflower-voice-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now littleredflower-voice-bridge.service
sudo systemctl enable --now littleredflower-voice-worker.service
sudo systemctl status littleredflower-voice-bridge.service littleredflower-voice-worker.service
```

worker 日志应出现 `Voice worker: loopback bridge, outbound relay`。它只出站访问网站，不监听端口。

若暂时不用 systemd，可在 VM 前台运行，但进程退出后语音会再次超时：

```sh
cd /home/azureuser/.openclaw/workspace/voice-car-prototype
node server.mjs
# 另一个终端，先导出 worker 环境
cd /home/azureuser/LittleRedFlower
./voice/run-worker.sh
```

### 3. 部署方手工验收（本仓库无法代做）

- 登录后 `/api/voice/status` 返回 relay 状态。
- 文字后备能问到白总并显示回答。
- iPhone Safari 真机麦克风、播报、保持前台亮屏。
- 车载蓝牙路由下的收音和播放。
- worker 或 bridge 停止后，金融网站其他页面仍可用；语音任务超时并提示先确认结果。

iPhone Safari 真机、真实麦克风/TTS、车载蓝牙此前未验收。识别依赖 Safari/Apple 支持和权限；播报后重新启动可能需用户手势。锁屏、后台、来电均可能暂停，PWA 不能保证后台语音；页面明确提示保持前台亮屏，支持文字/键盘听写和手动重播。无语音打断能力。

## 验证命令与证据边界

```sh
PYTHONPATH=. python3 -m unittest discover -s tests -p 'test_*.py' -v
node voice/worker.test.mjs
npm ci --prefix web
npm run build --prefix web
PYTHONPATH=. python3 voice/smoke.py
```

`smoke.py` 启动随机 loopback 端口和临时数据库，动态生成测试凭据，不输出密钥，退出关闭进程/锁。默认两轮 HTTP relay → worker → MOCK agent → SQLite 答案验证；不调用真实 Gateway。

可选 `TEST_BRIDGE_MODULE=file:///.../voice-car-prototype/server.mjs` 加测原 bridge（agent 显式注入模拟）。可选 `TEST_PLAYWRIGHT_MODULE=file:///.../playwright-core/index.mjs` 和 `TEST_CHROMIUM=/.../chrome` 加测 390px UI；识别和 TTS 明确模拟，校验播报后再听、停止、文字后备、真实 React 登录→语音 iframe、刷新保持登录、退出撤销语音授权。前提先 build 前端。金融报告列表使用空列表测试 fixture；认证/语音接口全部走真实 HTTP 后端。

`TEST_REAL_AGENT=1` 会调用真实 main、使用既有模型额度并记录专用会话，只在明确授权后运行。不能将其描述为 Azure 生产部署或真机音频已验证。

## 部署风险核对

`.github/workflows/main_littleflowerbriefing.yml` 和 `main_littleredflower.yml` 都由 main push 触发，分别部署 `LittleFlowerBriefing` / `littleredflower`，且两个构建使用不同 Python/Node 版本。此次没有更改 workflow。**push main 会影响两个目标**。上线前需确认真正手机访问的 App Service、对应 secret/持久卷/单实例设置，以及另一个应用是否应部署。
