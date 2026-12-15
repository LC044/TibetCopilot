# TibetCopilot（行藏副驾 · G318 云边协同车载 AI 数字人领航系统）

[![License: MIT](https://img.shields.io/badge/License-MIT-emerald.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](backend/pyproject.toml)
[![Vue 3 + TypeScript](https://img.shields.io/badge/Frontend-Vue%203%20%2B%20Live2D-purple.svg)](frontend/package.json)
[![Offline First](https://img.shields.io/badge/Zero%20External%20CDN-100%25%20Offline%20Ready-amber.svg)](#架构与核心特性)

**TibetCopilot（行藏副驾）** 是一套面向 **长途高原自驾（G5 京昆高速 ➔ G318 川藏南线 ➔ 拉萨）** 场景设计的**车载边缘云边协同具身旅伴智能体（Embodied Co-driving Agent 2.0）**。

系统针对高原高山峡谷信号盲区、长隧道频繁断网、4000m+ 高海拔缺氧易困、冬季背阴弯道暗冰预警及行车全程“零触屏、零弹窗”安全准则深度打造，支持 **车载迷你主机（如 R7-6800H / 7840HS）+ 副驾全屏平板 OLED HUD** 双屏双声场无损部署，同时内置完整的 **`mock_g318` 桌面多场景轨迹仿真台**，无需外设即可在本地浏览器一键开箱体验。

---

## 架构与核心特性

```mermaid
flowchart LR
    subgraph Perception["端侧具身感知 (本地常驻)"]
        MIC["浏览器 Silero-VAD v5 / 领夹麦\nGTCRN 降噪 + 3D-Speaker 声纹锁"]
        GPS["USB 北斗串口 / 手机局域网直推\n或 mock_g318 仿真轨迹引擎"]
        CAM["多视角 UVC 车窗微摄阵列\n开口瞬间 t=0ms 预锁帧 (OnsetLatch)"]
    end

    subgraph Core["TibetCopilot Agent 2.0 主控内核 (FastAPI + WebSocket)"]
        BB["WorldStateBlackboard\n实时遥测热上下文 + 弯道驾驶负荷估算"]
        MEM[("四层跨天时空记忆库 (SQLite)\nL0 打断对齐 / L1 碎碎念胶囊\nL2 每日编年史 / L3 长期画像与共同梗")]
        FAST["System 1 快脑\n三态情境人格 + 垫词并发技能"]
        SLOW["System 2 慢脑 + P0/P1/P2 仲裁器\n后台记忆提炼 + 前方 150km 天气预囤"]
        ROUTER["通用多任务 LLM 路由器\nL1 满血云端 / L2 百字节弱网 / L3 纯离线 Ollama"]
    end

    subgraph HUD["副驾全离线 OLED 防眩光大屏 (Zero CDN)"]
        AVATAR["Live2D 数字人舞台 / MOSS 550W 形态\nWebAudio 0ms 频谱口型同步"]
        TELE["G318 实时海拔曲线 · 暗冰风险徽章\n拍立得随手记手账卡 · 8 项发车自检面板"]
    end

    MIC --> FAST
    MIC --> CAM
    GPS --> BB
    CAM --> MEM
    BB --> FAST
    BB --> SLOW
    SLOW <--> MEM
    FAST <--> MEM
    FAST <--> ROUTER
    FAST --> AVATAR
    BB --> TELE
```

### 1. 车规级全双工语音、回声判别与主驾声纹锁
- **零外部 CDN 离线语音活动检测**：前端内置打包 `@ricky0123/vad-web`（`Silero-VAD v5` ONNX + WASM），后端集成 `Silero-VAD` / `TEN-VAD` + `GTCRN` 神经网络语音降噪 + `SenseVoice-Small` 本地极速转写。
- **两段式声学增益调制打断（Two-Stage Barge-in）**：持续人声 `>250ms` 毫秒级打断播报；内置扬声器瞬态压音回声判别器与 TTS 参考声纹自回声护盾，支持平板外放免提直聊。
- **3D-Speaker 主驾声纹锁**：支持 4 秒录制锁定主驾声纹质心，自动过滤车机导航播报女声与音乐人声串音。

### 2. 高原弱网 / 无人区三级弹性认知降级（L1 / L2 / L3）
- **通用多任务模型路由（无单一厂商绑定）**：原生兼容任意 OpenAI `/v1` 接口（阿里百炼千问、火山方舟豆包、智谱 GLM、硅基流动、DeepSeek、Gemini、OpenRouter 等），支持按 **`chat`（日常对话） / `vision`（车窗看图） / `background`（后台记忆提炼） / `offline`（离线兜底）** 四个槽位独立混搭或一键复用全模态模型，可在 Web HUD 右上角设置面板热修改并一键测速。
- **三级无感熔断**：
  - **`L1` 满血在线**：云端主力大模型（含异步座舱 Function Calling）+ 多模态车窗识雪山 + 拟真流式神经语音。
  - **`L2` 极弱信号（1 格网）**：自动暂停上传图片并裁剪多跳工具循环，仅发送百字节精简文本保住云端高智商应答，TTS 秒切本地离线引擎。
  - **`L3` 无人区 / 长隧道断网**：首包超时自动熔断切换本机 `Ollama`（推荐统一多模态 `qwen3.5:9b` 或边缘主机 `qwen3.5:4b`）+ 本地确定性 G318 SQLite 路书检索 + 本地 `sherpa-onnx`（`Kokoro v1.0`）离线多音色语音。

### 3. 四层跨天时空记忆金字塔 & 开口瞬间锁帧「随手记」
- **四层本地持久化记忆**：
  - **`L0` 瞬时工作记忆**：结合前端 `sentence_ack` 播放回执实现**打断进度精确对齐**（绝不假装未播完的话已经说完）。
  - **`L1` 时空碎碎念胶囊**：主驾开口瞬间（`t=0ms`）自动冻结 `front / left / right` 多视角画面与精确海拔经纬度（解决车速 60km/h 说完话风景已闪过的痛点），写入 GPS 海拔 EXIF 归档原图、保留车主原味口语并支持导出 Markdown 行车手账。
  - **`L2` 跨天旅程编年史**：每日行程自动浓缩为 `~200 字` 共同经历摘要常驻上下文，7~10 天长途跨天不断片。
  - **`L3` 长期画像与共同梗库**：后台慢脑静默提炼车主偏好、高反体感基线与旅途专属梗。

### 4. 驾驶负荷感知的注意力仲裁器（`AttentionGatekeeper`）
- 基于车速、夜间时段与 **近 2 分钟航向角累计偏转度** 实时识别“连续盘山发卡弯（如怒江 72 拐 / 觉巴山）”高驾驶负荷状态：
  - **`P0` 安全保命预警**（极高危背阴暗冰垭口、30km+ 长下坡防刹车热衰减）：穿透放行；
  - **`P1` 生理与补给关怀**（30 分钟海拔跃升 `>600m`、连续驾驶疲劳）：急弯高负荷时自动挂起，待驶出弯道进入平直路面再温和提醒；
  - **`P2` 旅伴破冰与景观导游**：高负荷或静默模式下完全抑制，且在主驾未接话时按 `15m -> 30m -> 60m` 指数退避，懂分寸不打扰。
  - **特殊区域合规保护**：途经怒江大桥等禁拍路段地理围栏时，自动抑制相机抓拍并切换通行提醒。

---

## 快速开始（桌面仿真模式 · 零外设开箱即用）

### 环境要求
- **Python**: `3.11+`（推荐使用 [`uv`](https://docs.astral.sh/uv/) 管理虚拟环境）
- **Node.js**: `18+`（仅首次构建前端静态离线包需要）
- **操作系统**: Windows 10/11（提供 PowerShell 一键启动脚本；后端与前端代码本身跨平台兼容 Linux/macOS）

### 1. 一键构建并启动（Windows PowerShell）

无需连接物理 GPS/摄像头，也无需预先填写任何云端 API Key，克隆仓库后直接运行：

```powershell
git clone https://github.com/LC044/TibetCopilot.git
cd TibetCopilot
.\start_copilot.ps1
```

脚本将自动完成：
1. 基于 [`data/schema.sql`](data/schema.sql) 与 [`scripts/build_g318_roadbook.py`](scripts/build_g318_roadbook.py) 初始化本地 G5 + G318 全线离线路书 SQLite 数据库（含 42 个核心垭口/城镇地标、24 个加油/医疗/供氧补给站与高原冬季安全知识库）；
2. 编译零外部 CDN 的副驾前端大屏静态资源（`frontend/dist`）；
3. 启动 FastAPI 全双工主控服务（默认监听 `http://127.0.0.1:8000`）。

打开浏览器访问 `http://127.0.0.1:8000`：
- 点击右上角 **「⚙️ 设置 · 自检」** 可可视化配置大模型 API Key、切换本地/云端路由、测试延迟或查看 8 大模块发车就绪状态；
- 点击切换数字人形象（内置多套 Live2D 角色与 **MOSS 550W 量子计算核心** 科幻形态）、声音预设与搭档性格；
- 使用底部快捷胶囊或 **G318 仿真控制台** 一键模拟“翻越折多山 `4298m`”、“东达山 `5130m` 极寒垭口”、“长隧道断网秒切 `L3`”及跨天记忆召回。

### 2. 配置环境变量与完全离线模型包（实车 / 深度离线体验）

1. 复制环境变量模板（`.env` 已被 Git 严格忽略，不会上传任何密钥）：
   ```powershell
   Copy-Item .env.example .env
   ```
   按需在 `.env`（或直接在网页右上角可视化设置面板）填入云端大模型 API Key、高德开放平台 `AMAP_WEB_KEY`（用于慢脑有网预囤前方 150km 垭口实时天气）及可选的火山豆包流式 TTS 凭证。

2. 一键拉取本地离线统一多模态模型（`Ollama`）与 `sherpa-onnx` 全套离线语音/降噪/声纹模型：
   ```powershell
   # 默认拉取 qwen3.5:9b；8~16GB 内存车载迷你主机可先设: $env:OLLAMA_MODEL="qwen3.5:4b"
   .\scripts\setup_local_models.ps1

   # 运行发车前 8 大软硬件模块全栈体检
   uv run --project .\backend python .\scripts\hardware_check.py
   ```

3. **副驾平板局域网无线连接与真 GPS 接入**：
   - **开源软件后台直推（免 HTTPS）**：车载主机与手机/平板接入同一车内热点后，在手机开源软件 `GPSLogger` / `Traccar Client` 中填入自检面板自动生成的局域网 `http://<主机局域网IP>:8000/api/gps/push?...` 地址即可离线直推北斗/GPS 定位。
   - **平板浏览器网页端麦克风与内置定位（局域网 HTTPS）**：现代浏览器在非 `localhost` 局域网 IP 下调用麦克风（`getUserMedia`）与定位需安全上下文。将自签名局域网证书放入 `data/certs/lan_cert.pem` 与 `data/certs/lan_key.pem`（该目录已配置 Git 忽略隔离），`start_copilot.ps1` 会自动同时开启 `:8443` HTTPS 服务。

---

## 运行自动化测试

```powershell
uv run --project .\backend pytest .\backend\tests -v
```

测试套件完整覆盖：
- G318 离线路书 `<5ms` 空间检索、冬季暗冰等级与禁拍区围栏保护；
- `VK-162` NMEA-0183 串口语句解析、手机局域网 GPS 直推与峡谷海拔兜底；
- `t=0ms` 开口瞬间多视角锁帧（`OnsetLatch`）、GPS 海拔 EXIF 写入、原味碎碎念跨轮合并与 Markdown 手账导出；
- `L0` 工作记忆 `sentence_ack` 播报进度追踪与中途语音打断精确截断；
- 连续发卡弯高驾驶负荷估算与 `P0 / P1 / P2` 注意力仲裁及未回应指数退避；
- 通用多任务 LLM 路由器密钥脱敏、同源密钥共享与 `L1 / L2 / L3` 降级策略。

---

## 目录结构

```text
TibetCopilot/
├── backend/
│   ├── app/
│   │   ├── audio/          # 本地 Silero/TEN-VAD、GTCRN 降噪、3D-Speaker 声纹锁与 SenseVoice ASR
│   │   ├── blackboard/     # WorldStateBlackboard 实时遥测黑板与发卡弯驾驶负荷估算器
│   │   ├── brain/          # 快脑 System 1、慢脑 System 2、P0/P1/P2 仲裁器、多任务 LLM 路由与座舱工具
│   │   ├── memory/         # L0~L3 四层跨天时空记忆库、开口锁帧碎碎念胶囊与混合召回引擎
│   │   ├── roadbook/       # G318 离线路书 Haversine 检索引擎与高德实时气象/逆地理增强
│   │   ├── sensors/        # VK-162 串口/手机直推 GPS 服务、G318 多场景仿真器与多视角 UVC 相机阵列
│   │   ├── tts/            # 流式神经语音合成 + 本地 sherpa-onnx (Kokoro v1.0) 多级兜底路由
│   │   ├── diagnostics.py  # 8 大模块发车前自检与局域网 GPS 直推地址生成器
│   │   ├── mcp_g318.py     # 标准 MCP (Model Context Protocol) G318 路书与座舱工具服务封装
│   │   └── main.py         # FastAPI + /ws/hud 全双工音画/遥测/记忆协同网关
│   ├── tests/              # 核心闭环与 Agent 2.0 架构自动化测试套件
│   └── pyproject.toml
├── frontend/
│   ├── public/
│   │   ├── lib/            # 全离线打包 Live2D Cubism Core 与 Silero-VAD v5 ONNX/WASM 运行时
│   │   └── models/         # 本地内置数字人模型资源（断网秒开，零外部 CDN）
│   └── src/
│       ├── components/     # Live2D 舞台、MOSS 550W 核心舞台、海拔遥测 HUD、路书卡、自检与模型路由抽屉
│       └── composables/    # WebSocket 音画口型同步总线、两段式防回声免提 VAD、平板 GPS 与屏幕常亮锁
├── scripts/
│   ├── build_g318_roadbook.py  # G5 + G318 川藏南线离线路书 SQLite 构建脚本
│   ├── setup_local_models.ps1  # Ollama 与 sherpa-onnx 全套车载离线模型一键拉取脚本
│   ├── hardware_check.py       # 发车前命令行全栈硬件与模型就绪度自检
│   └── live_e2e_verify.py      # 本机真模型 TTS -> ASR -> Ollama 端到端闭环验证脚本
├── data/
│   ├── schema.sql          # 路书与四层记忆库表结构规范
│   ├── certs/              # 本地自签名局域网 HTTPS 证书目录 (Git 已忽略隔离)
│   ├── models/             # 本地 ONNX / GGUF 离线模型存放目录 (Git 已忽略隔离)
│   └── trips/              # 运行期抓拍 EXIF 照片、声纹、动态路由配置与手账目录 (Git 已忽略隔离)
├── .env.example            # 环境变量脱敏配置模板
└── start_copilot.ps1       # 一键初始化路书、编译前端并拉起主控服务脚本
```

---

## 隐私隔离与安全说明

- **密钥与配置隔离**：`.env`、`data/trips/llm_routing.json`（Web 界面热保存的脱敏密钥文件）及 `data/certs/` 下的局域网 TLS 私钥均已通过 [`.gitignore`](.gitignore) 严格隔离，前端设置接口仅回显掩码（如 `sk-a****9f2c`）。
- **个人行程与生物特征隔离**：运行期自动生成的 `data/g318_roadbook.db`（含对话记录与记忆胶囊）、`data/trips/`（车窗实拍带 GPS 坐标照片、原声切片与 `driver_voiceprint.json` 声纹向量）全部仅保存在本地磁盘，不纳入版本控制。
- **第三方资源声明**：`frontend/public/lib/live2dcubismcore.min.js` 及内置示例 Live2D 模型遵循 Live2D Cubism SDK / Free Material License 相关条款，仅供学习与非商业个人项目演示使用；商业用途请替换为自有版权模型并遵循官方授权协议。

## License

本项目核心源码基于 [MIT License](LICENSE) 开源。
