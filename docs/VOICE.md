# 白总语音：复用网站登录，Azure 与 VM 分离

网站代码已经包含白总语音。用户登录原有网站后，从「工具 → 白总语音」进入。复用 `ADMIN_USERNAME` / `ADMIN_PASSWORD` 的原校验来源与默认行为，没有第二套用户口令。

代码默认打开白总语音：`VOICE_ENABLED` 未设置时启用。部署到 `https://littleredflower.azurewebsites.net` 后，未登录访问 `/api/voice/status` 应为 401「请先登录网站」。若要关闭，在 Azure App Service 应用设置里把 `VOICE_ENABLED` 设为 `0`。接通白总仍需 VM 上的 bridge 与常驻 worker，并把同一份 `VOICE_WORKER_SECRET` 配到 worker。真机麦克风和车载蓝牙须由部署方手工验收。

语音配置或存储验证失败时只禁用语音并记录原因，不拖垮金融网站。preload 后 fork 的进程返回 503。

## 拓扑与权限

Safari → 现有网站 HTTPS → FastAPI 持久任务队列 ← VM worker 出站 HTTPS → VM 上现有 loopback CLI bridge → OpenClaw main。

Azure App Service 和 OpenClaw VM 是两台机器。Azure 不执行 OpenClaw CLI，不保存 Gateway 凭据；VM 不保存网站用户名密码。worker 只拿独立机器凭据 `VOICE_WORKER_SECRET`，没有监听端口。bridge 仅监听 `127.0.0.1:8765`，使用本机独立机器口令文件。无需 VPN、公开 Gateway 或新增云资源。

主路径不再依赖浏览器 `webkitSpeechRecognition`。用户点击「开始聊天」后，页面用 `getUserMedia` 打开一次麦克风并在本轮对话中保持该音频流；`MediaRecorder` 按轮录音。说话后停顿约 1.3 秒，或用户点「说完了」，才会上传。未检测到说话的片段不会上传。单轮最长约 30 秒，连续约 12 秒无语音会重新听或停止。录音以原始音频 POST 到已登录的 `POST /api/voice/stt`，服务器用独立的 Azure OpenAI 转写资源（eastus2 的 `littleredflower-stt`，部署 `gpt-transcribe`）转写，`language=zh`。该调用不使用现有 westus 聊天资源的 `AZURE_OPENAI_ENDPOINT` / `AZURE_OPENAI_API_KEY`。返回文本再进入原来的 `POST /api/voice/jobs` 流程。播报期间暂停录音，播完稍等再听。页面在支持时设置 `navigator.audioSession.type = 'play-and-record'`，便于蓝牙耳机/车机同时播放和录音；网页不能强制改用汽车麦克风，路由仍由手机系统决定。

`POST /api/voice/stt` 与其他语音接口使用同一网站登录和 Origin/Host 校验。只接受 mp3 / mp4 / mpeg / mpga / m4a / wav / webm（含浏览器常见的 `audio/mp4`、`audio/webm`），上传上限 4 MB，每用户每分钟 12 次。音频只留在内存中转写，不写磁盘、不写日志，也不记录密钥。缺少 `VOICE_STT_ENDPOINT` 或 `VOICE_STT_API_KEY` 时，接口返回 503「语音识别尚未配置」，页面在浏览器仍支持时回退到 `webkitSpeechRecognition`。`VOICE_STT_DEPLOYMENT` 未设置时默认 `gpt-transcribe`。上游失败返回 502，不影响文字提问和播报。

回答播报默认走已登录的 `POST /api/voice/tts`：服务器用 `edge-tts` 调用微软 Edge 神经网络中文语音，返回 MP3。页面可选云希 / 云健 / 云扬 / 晓晓 / 晓伊，以及 `0.9x`–`1.2x` 语速。`edge-tts` 缺失、超时或上游失败时接口返回 502，页面自动回退到浏览器 `speechSynthesis`；也可手动选「浏览器本地语音」。该合成不需要 Azure Speech 密钥，但 Azure 应用需要能访问微软 Edge TTS 在线服务。

网站会话是 32 字节随机 opaque token，仅 HttpOnly / Secure / SameSite=Strict cookie，12 小时过期；数据库仅存 token SHA-256。`GET /api/session` 服务端检查，`POST /api/logout` 服务端撤销。每个语音请求重新检查网站会话。登录、退出、语音变更请求校验确切 Origin / Host；worker 接口单独验证 Bearer 凭据，网站 cookie 不授予 worker 权限。原项目其他金融接口的全面权限改造不在这次语音改动范围。

## 任务语义与限制

SQLite 持久化任务、session、限流；`BEGIN IMMEDIATE` 原子领取，任务绑定网站用户。提交 key 幂等、30 秒内请求时间戳校验、每用户每分钟 12 次、全局同时最多一个未结束任务。领取 lease 10 秒，start 只成功一次；运行窗口 130 秒。超时/进程重启绝不重新排队，不自动重试 agent 调用；worker 只重试结果回传。返回失败可能表示工具已经执行，因此 UI 明示先确认结果，不能承诺 exactly-once 外部副作用。

停止会立即停止收音/播报并请求取消当前任务；未 start 的任务不能再执行，已 start 的工具可能继续，不能承诺远程中断。后台/锁屏暂停收音播报，保留已提交任务。用户退出后不能再读取结果，但已授权提交的任务可能完成。lease、取消和结果回传的竞态由条件更新处理，取消/过期任务不能被结果复活。

任务正文完成、取消或过期后清除；回答最多保留 24 小时后在后续请求清理。OpenClaw 继续使用既有会话历史机制。本机默认 `agent:main:voice-car-prototype` 连续上下文，不自动复制飞书当前会话；如需严格共用飞书上下文，可在 bridge 进程设置既有 `VOICE_SESSION_KEY`，该选择须与 main 协调。

**当前只支持一个 App Service 实例、一个 Python worker、一个持久本地队列；不支持横向扩容或共享网络盘的分布式 SQLite。** 未设置时按单实例、单 worker 处理，并通过 `flock` 拒绝同存储的第二进程；环境变量本身不能验证 Azure 平台的真实实例数。`VOICE_ENABLED=0` 时接口 404。

生产启动脚本是仓库根目录的 `startup.sh`：`uvicorn ... --workers 1`。不要改成 README 旧示例里的 `gunicorn -w 4`，否则语音会因多 worker 拒绝启用。

## 上线所需配置名（不含实际密钥）

网站保留现有 `ADMIN_USERNAME`、`ADMIN_PASSWORD`；确认生产密码已覆盖仓库既有默认值。下列变量均可省略；省略时使用默认值。显式设置会覆盖默认值。

| 名称 | 默认值 / 用途 |
| --- | --- |
| `VOICE_ENABLED` | 未设置时启用。设为 `1` 也启用。设为 `0` 关闭语音，金融网站其余功能不受影响 |
| `VOICE_PUBLIC_ORIGIN` | Azure 上默认 `https://littleredflower.azurewebsites.net`。若改用自定义域名，必须改成浏览器地址栏里的那个 origin，不含末尾 `/` |
| `AUTH_PUBLIC_ORIGIN` | 同一 origin；省略时继承 `VOICE_PUBLIC_ORIGIN`，Azure 上再回落到上述生产 origin |
| `VOICE_WORKER_SECRET` | 若已设置则使用该值。未设置时首次启动生成强随机密钥，写入持久目录，权限 `0600`。不要提交到 git，不要写进日志，也没有公开 HTTP 接口可读 |
| `VOICE_DB_PATH` | Azure 默认 `/home/data/storage/voice.sqlite3`；本机默认仓库 `storage/voice.sqlite3` |
| `AUTH_DB_PATH` | Azure 默认 `/home/data/storage/auth.sqlite3`；本机默认仓库 `storage/auth.sqlite3` |
| `VOICE_SINGLE_INSTANCE` | 未设置时视为 `1` |
| `VOICE_INSTANCE_COUNT` | 未设置时视为 `1`；不是 Azure 自动扩容控制项 |
| `WEB_CONCURRENCY` | 未设置时视为 `1`，与 `startup.sh` 的 `--workers 1` 一致 |
| `VOICE_STT_ENDPOINT` | 语音识别专用 Azure OpenAI endpoint，例如 `https://littleredflower-stt.openai.azure.com/`。不要填 westus 聊天资源的 `AZURE_OPENAI_ENDPOINT` |
| `VOICE_STT_API_KEY` | 上述识别资源的 API key。不要写入日志、文档或 git |
| `VOICE_STT_DEPLOYMENT` | 识别部署名。未设置时默认 `gpt-transcribe` |

Azure 持久目录与站点其余数据相同：存在 `/home/site` 时使用 `/home/data/storage`。生成的 worker 密钥默认在该目录的 `voice-worker.secret`；若设置了 `VOICE_DB_PATH`，密钥写在该数据库文件的同一目录。

VM worker：`VOICE_RELAY_ORIGIN`（同一网站 origin）、`VOICE_WORKER_SECRET`、`VOICE_BRIDGE_CODE_FILE`（原型现有 `.local/access-code` 文件的绝对路径）；可选 `VOICE_BRIDGE_ORIGIN`（默认 `http://127.0.0.1:8765`）。示例见 `voice/worker.env.example`。不要把网站密码、Gateway token 放这些变量中。

仅本机测试可设置 `VOICE_LOCAL_TEST=1`，允许 127.0.0.1 HTTP 与非 Secure cookie；生产不得设置。`VOICE_MOCK_AGENT=1` 仅模拟 agent，生产不得设置。没有 `VOICE_ACCESS_HASH` 或用户语音密码。

## 启用步骤（由部署方执行；合并到 main 会部署，但不会自动改 VM）

先确认手机实际打开的是哪一个 App Service。`main` 上有两个 workflow：`littleredflower` 与 `LittleFlowerBriefing`。当前已核对的生产语音页在 `littleredflower`。不要在未确认时把未审查提交推到 `main`，因为 push `main` 会部署这两个目标。

代码默认启用语音后，Azure 应用设置不再是打开中继的前提。仍建议确认：实例数为 1、启动命令仍是 `startup.sh`、Always On 与 HTTPS Only 已打开。若以后要关闭语音：

```sh
az webapp config appsettings set -g <resource-group> -n littleredflower --settings VOICE_ENABLED=0
```

关闭后未登录访问 `/api/voice/status` 回到 404 `voice disabled`。重新打开可删除该设置，或设为 `VOICE_ENABLED=1`。

### 1. 读取生成的 worker 密钥

若 Azure 未设置 `VOICE_WORKER_SECRET`，应用首次启动会把密钥写到持久存储。用 App Service SSH、Kudu 控制台（`https://littleredflower.scm.azurewebsites.net`）或等效方式读取，不要通过网站接口获取：

```sh
cat /home/data/storage/voice-worker.secret
```

把读到的值配到 VM worker 的 `VOICE_WORKER_SECRET`。该文件权限为 `0600`，重启和重新部署后保持不变。若已经在应用设置里配置了 `VOICE_WORKER_SECRET`，继续使用该配置值，不会改写环境变量。

部署后未登录访问 `/api/voice/status` 应为 401「请先登录网站」，而不是 404 `voice disabled`。若仍是 404，查看 App Service 日志中的 `Voice disabled:` 原因。登录网站后打开「工具 → 白总语音」。在 VM worker 尚未运行时，发问会在约 30 秒后超时，这是预期现象。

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
# 编辑该文件：写入与 Azure 相同的 VOICE_WORKER_SECRET（未配置应用设置时可从 /home/data/storage/voice-worker.secret 读取），以及真实 access-code 路径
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
- iPhone Safari 真机麦克风、服务器识别、Edge 神经网络播报与浏览器回退、保持前台亮屏。确认连续两轮都能识别。
- 车载蓝牙路由下的收音和播放。网页只能请求 `play-and-record`，不能指定汽车麦克风。
- Azure 应用设置已配置 `VOICE_STT_ENDPOINT`、`VOICE_STT_API_KEY`，以及可选的 `VOICE_STT_DEPLOYMENT`（默认 `gpt-transcribe`）。
- worker 或 bridge 停止后，金融网站其他页面仍可用；语音任务超时并提示先确认结果。

iPhone Safari 真机、真实麦克风/TTS、车载蓝牙此前未验收。主路径依赖本页麦克风权限、`MediaRecorder` 和服务器 `gpt-transcribe`；仅在浏览器不能录音时回退到 `webkitSpeechRecognition`。麦克风被拒绝时，页面会提示在浏览器或内嵌页中允许本站麦克风后刷新。锁屏、后台、来电均可能暂停，PWA 不能保证后台语音；页面明确提示保持前台亮屏，支持文字/键盘听写和手动重播。无语音打断能力。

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
