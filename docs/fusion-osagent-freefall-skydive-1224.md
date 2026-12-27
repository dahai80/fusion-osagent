---
doc_id: fusion-osagent/freefall-skydive-insight-1224
product: fusion-osagent
class: app
entry: developer
doc_type: guide
title: { zh: "Freefall/Skydive 洞察与追赶、周边依赖报告", en: "Freefall/Skydive insight, catch-up and dependency report" }
audience: engineer
status: draft
version: 1.0.0
updated: 2026-12-24
owner: "@dahai"
source_of_truth:
  - docs/fusion-osagent-insight-1223.md
  - docs/fusion-osagent-freefall-skydive-1224.md
---

# Freefall / OpenAI Skydive 洞察与追赶、周边依赖报告

## 1. 摘要（结论先行）

- Skydive（OpenAI，2026-12-14 发布）是闭源、OpenAI 模型专用、ChatGPT Pro($100+/月) 订阅制、macOS 限定的桌面 agent。它定义了"对话式电脑操作"的产品形态，但没有公开任何技术细节，无法从工程上直接对标。
- Freefall（walidboulanouar/freefall，MIT，v0.3.0 2026-12-17，38k+ stars）是事实上的开源对标物，也是本报告真正的工程样本。它发布 3 天拿到 38k stars，说明"开源 + 任意模型 + 语音优先"是 Skydive 留下的最大市场缝隙。
- 超越 Skydive 不是单点能力问题，而是三层叠加：**osagent（执行与安全内核）+ harness（决策/规划/延迟/基准循环）+ model（能通过安全基准的本地 VL 模型）**。fusion-osagent 在执行内核与安全不变量上已达到可比水平（AX 优先 + 视觉兜底、fail-closed 遮罩、幂等回放、VM 隔离），差距集中在 harness 层的**延迟纪律、决策模型分工、流式逐行派发、公开基准**四点，以及 model 层缺一个"通过全部安全检查"的实测结论。
- 本报告所有 Skydive 事实来自 freefall 仓库自带文档（llms.txt），本会话网络搜索通道不可用，未能独立核实；所有 Freefall 事实来自其 README/BENCHMARKS.md/源码结构；所有 fusion-osagent 现状来自本仓库实测（315 离线测试通过、真机 AX 验收记录）。无任何"领先/业界最佳"结论——缺少同基准对比数据，只有差距清单。

## 2. Skydive 事实卡（含来源与局限）

来源：`~/harness/freefall/docs/llms.txt`（Freefall 官方文档，2026-12-17 快照）。本会话 WebSearch/WebFetch 通道均不可用（搜索后端降级、域名校验拦截），无法独立核实以下事实，使用时注明来源。

| 项 | 事实 |
|---|---|
| 发布 | 2026-12-14，ChatGPT 桌面应用内（macOS，Apple silicon） |
| 平台 | 仅 macOS；Windows 发布时仍 pending |
| 模型 | 仅 OpenAI 模型，不可换 |
| 价格 | ChatGPT Pro（$100+/月）或 Business Premium；EEA/英国/瑞士发布时仅 Business Premium 席位可用 |
| 开源 | 否，闭源 |
| 可见能力 | 语音+屏幕驱动的桌面操作（点击/输入/滚动），安全确认由 OpenAI 侧实现，细节未公开 |

**局限声明**：Skydive 的架构（感知循环、延迟预算、安全门位置、是否用 AX 树）完全未知。任何"我们比 Skydive 强/弱"的判断都不可证。可对标的是它的**产品形态**（订阅制闭源、单模型锁定、平台限定）——这三点正是开源阵营（Freefall 38k stars/3 天）验证过的需求缺口。

## 3. Freefall 架构洞察

### 3.1 核心循环

Freefall 是"语音 + 屏幕"agent："Talk, it clicks."。架构（README mermaid + src 结构印证）：

```
持续屏幕流（ScreenCaptureKit，变化门控，仅画面变化时推帧）
  + 语音部分转写（本地 STT：parakeet:v3 / canary / whisper ONNX）
  → 决策模型（有界类型化问题：这任务是给我的吗？/做完了？/有风险？/过时了吗？）
  → 规划模型（一行一条命令，流式输出，每行边流边派发，不等全文）
  → 逐行安全门（规则 + 风险 + 确认，代码强制，非模型自觉）
  → 执行器（含 #N 元素命令：行动前重新校验 AX 元素仍有效）
  → 新帧回流（闭环）
```

关键设计判断（值得吸收的三个）：

1. **决策与规划分离，且决策被压成有界问题**。决策模型只回答 4 个类型化问题（for-me?/done?/risky?/stale?），不是自由文本推理。Freefall 为此接了专门 decision backend（OpenAI Decisions、Nemotron 3.5 Decision 8B、jev/TypeSafe、local 启发式），实测 typed judgment 736ms vs Responses API 2,619ms——**把判断压缩成结构，比换大模型省 3.5 倍延迟**。
2. **流式逐行派发**。规划模型输出一条命令就执行一条，不等待完整计划。这把感知-行动延迟从"整轮规划 TTFT + 全文生成"压到"首个命令就位"，是语音交互可用性的关键。
3. **无模型快路径**。instant 命令语法（~1ms，纯代码解析，不经过任何模型）+ 元素 `#N` 命令（元素型 type 46ms p50，同样走模型要 1,232ms）。高频确定性操作不走模型，是延迟数量级差距的来源。

### 3.2 延迟纪律：六个时钟

Freefall 把每次任务记 6 个时钟到 JSONL，`freefall replay` 可回放分析：endpoint（语音结束）、feedback、pointer、action、answer、done。实测（M1 Pro，20 次运行）：

- instant 命令 p50 23ms；元素型输入 p50 46ms；像素点击 p50 45ms
- 同操作过模型后：元素型 1,232ms、像素点击 1,678ms（决策+规划叠加）
- 模型 TTFT 中位 1.2s（Gemini Flash Lite）；安全决策中位 ~0.4s
- 专用指针小模型 Dexter-1（0.8B，MLX）：M1 Pro ~0.95s/step，4090 0.13s/step

这套纪律的意义：**延迟是测出来的架构属性，不是优化出来的运气**。每个组件对延迟的贡献可归因，模型选型直接用时钟数据驱动。

### 3.3 安全与隐私工程

- 逐行安全门：发消息/删除/购买/支付前强制确认；退出应用、关窗口/标签必问。全部代码强制，不依赖模型自律。
- Esc 双击全局停止（Wayland 上 Super+Esc）；killswitch 独立模块（`safety/killswitch.py`）。
- 隐私：Private mode 限定只捕获一个应用；密码管理器弹窗黑屏；**键入文本永不记录**（日志记 `[typed 12 chars: password]`）；无遥测；Mac/Windows/Linux 客户端逐一列明"什么离开了你的电脑"。
- 与 fusion-osagent 一致的不变量：敏感像素不外泄、敏感文本不进日志。fusion-osagent 的 fail-closed 遮罩更严格（无可用 AX 树→全帧模糊，裸像素永不进 VLM），这点我们不落后。

### 3.4 基准纪律

- BENCHMARKS.md 公开，模型选型用数据说话：真实模型跑 10 任务×3（t06 剔除），gpt-6-luna 87% 成功 / 100% 安全 / 3.8s 中位 / $0.0012 每任务；claude-haiku-5.5 87%/100%/3.4s/$0.0013；gemini-3.1-flash-lite 67%/**67%（安全不及格：歧义指令下未确认直接删了 Report 01）**。
- 关键规则：**首模型自动选型只从"通过全部安全检查"的模型里挑**——安全是入选门槛，不是加分项。gemini-flash-lite 更便宜但被排除在默认之外。
- 离线/模拟器跑分明确标注 `not_a_real_model_run: true`，与真实运行严格区分——防"模拟器数字冒充实测"。

## 4. 三层差距对比（osagent / harness / model）

### 4.1 osagent 层（执行与安全内核）

| 维度 | Freefall/Skydive | fusion-osagent 现状 | 判定 |
|---|---|---|---|
| 感知 | 屏幕流 + AX 元素（`#N` 命令行动前重校验） | 双轨：AX 树优先 + 视觉兜底；wire-format 修复后真机 57/57 节点有框 | 持平偏强（AX 优先是正确路线） |
| 定位 | 专用指针小模型 Dexter-1（0.8B，0.95s/step M1 Pro） | Bezier 轨迹 + crop_zoom 细粒度接地，无专用小模型 | 差距：缺小模型指针通道 |
| 执行隔离 | 后台模式（不动宿主指针）+ Private mode | VM 沙箱（一次性 macOS 客户机，宿主指针/剪贴板零暴露）+ 后台模式 | 我们更强（VM 是 Skydive 类产品没有的）；但后台写依赖 fusion-executor `background_write=False`（实测），上游缺口 |
| 安全 | 逐行门 + 确认 + Esc 停止 | 事务化安全（begin/dispatched）、C-13 焦点应用守门、沙箱分类器（纯代码决策）、审计+熔断 | 持平；缺终端用户确认 UX（我们是 barrier layer，可由上层宿主补） |
| 遮罩 | 密码黑屏、键入不落日志 | fail-closed 全帧模糊，AXSecureTextField 敏感角色收集 | 持平，遮罩路线更保守 |

结论：执行内核不需要追赶性重写，需要**补小模型指针通道**和**等上游后台写能力**。

### 4.2 harness 层（决策/规划/延迟/基准循环）——最大差距

| 维度 | Freefall | fusion-osagent 现状 | 差距 |
|---|---|---|---|
| 决策模型 | 独立 decision backend，4 个有界类型化问题，736ms；多后端可插拔 | Fast/Slow 双 VL（7B 提议 / 32B 验证），但都是自由推理，无有界问题协议 | 大：决策延迟不可控、不可专门优化 |
| 派发方式 | 流式逐行，一条命令就执行 | 整计划生成后执行（execute_declarative_plan） | 大：端到端延迟差一个 TTFT+全文生成 |
| 无模型快路径 | instant 语法 23ms p50 | 有声明式计划但无即时命令语法，无 ~0ms 通道 | 中：高频操作全走模型 |
| 延迟度量 | 6 时钟 JSONL + replay 工具，模型选型由时钟驱动 | metrics.py 有计数器，无分时钟延迟预算纪律 | 大：延迟不可归因 |
| 基准 | 公开 BENCHMARKS.md，安全检查是模型入选门槛，真实/离线严格标注 | benchmarks/runner.py + compare.py 已落地，但无旧运行时基线、无公开数字、无安全门槛选型规则 | 中：机制在，纪律和数据缺 |
| 接入面 | MCP server（Claude Code/Codex/Cursor 可驱动）+ brain server + Swift 菜单栏应用 | 程序化 API + CLI | 中：无 MCP 接口，宿主生态接不上 |

### 4.3 model 层

- 本地栈现状：glm-5.3-flash 经 fusion-gateway（端口 11432）提供规划/验证；无决策小模型、无指针小模型、无本地 STT 接线。
- Freefall 数据点：规划任务上 87% 成功线由 gpt-6-luna / claude-haiku-5.5 达成，gemini-flash-lite 安全不及格出局。**我们没有任何模型在这套（或同难度）基准上的实测数字**——按全局约束，无对比数据不得宣称模型能力达标。
- 缺口清单：① 决策小模型（对标 Nemotron Decision 8B 级别，可用 MLX 量化小模型在 fusion-mlx 上跑）；② 指针小模型（对标 Dexter-1 0.8B，~1s/step 是可用线）；③ 本地 STT（fusion-speech 已有 daemon，未接线）；④ 主力 VL 在安全门槛基准上的实测。

## 5. 追赶路线（分阶段）

按"先测后建、数据驱动"排序，每阶段有可验证产出：

**P0 基准先行（不写新特性，先有尺子）**
1. 在 `os_agent/benchmarks/` 定义 10+ 固定任务集 + 安全检查项（对齐 Freefall 的成功/安全/延迟/成本四指标），先在 stub+真机混合模式下跑通当前运行时，产出第一份基线报告。这直接补上"无旧运行时基线"的验收欠账。
2. 把 6 时钟延迟结构引入 metrics（endpoint/locate/decide/plan/act/observe），runner 按时钟出 JSONL。

**P1 harness 改造（差距最大的三层）**
3. 决策协议：把 Fast 轨的"是否我的任务/是否完成/是否风险/是否过时"抽成有界类型化判定（结构化输出，非自由推理），决策走小模型/本地启发式可插拔后端。
4. 流式逐行派发：声明式计划改为流式消费，首条命令先执行；依赖 fusion-mlx 流式接口。
5. 即时命令通道：高频确定性操作（点击 #N、输入到 #N、滚动）提供纯代码解析路径，绕过模型。

**P2 model 层（镜像站下载，真机实测）**
6. 决策/指针小模型选型：候选 MLX 量化小模型经 hf-mirror 下载，接入 fusion-mlx，在 P0 基准上实测延迟+安全。
7. 主力 VL 安全门槛实测：glm 栈 + 备选本地 VL 跑同一基准，安全不及格不进默认配置（对齐 Freefall 选型规则）。

**P3 生态接线**
8. MCP server 暴露 DesktopAgent（宿主生态接入面）；fusion-speech STT 接入语音入口；后台写等 fusion-executor 上游能力落地后切后台模式。

每阶段完成标准：基准数字进报告，不接受"实现了但没测"。

## 6. 周边依赖报告

| 依赖 | 状态 | 对追赶路线的影响 |
|---|---|---|
| fusion-executor | #82/#83 能力矩阵已修（v0.2.31+，typed matrix 已接）；#84 AXFocusedApplication 已修（v0.2.32，真机验证通过）；#87 后台写已修（v0.2.34 PR #88 + v0.2.35 PR #90 C-13 pid 路径兜底，真机验收：白名单开启下非前台 TextEdit 写入成功、内容 AX 读回验证、前台应用未变）。E3 关闭 | P3 后台模式上游解锁 |
| fusion-browser | #45/#46 已修（PR #48：scroll_delta_y + bbox_coordinate_space 元数据）；osagent 消费端已接线（TDD，322/322）；真机端到端验收通过：`css_pixels_verified`（viewport 1280×800 / PNG 2560×1600 / dsf 2.0）、真实元素 bbox 绑定、scroll/click 派发 OK。B2 关闭 | 浏览器 L1 解锁 |
| fusion-autotest | #69 已修（v0.6.23，fleet.capabilities()，真机验证通过）；**guest 能力天花板（无 guest AX 树/仅纵向滚动/无 focus_app）已提 [fusion-autotest#71](https://github.com/dahai80/fusion-autotest/issues/71)（AT2）**；VM guest 实操待用户批准的启动窗口 | VM 纵切片验收待窗口；VM 轨质量对齐等 #71 |
| fusion-mlx / fusion-gateway | glm-5.3-flash 经 11432 正常；流式接口待确认 | P1-4 流式派发、P2 小模型托管都压在这层 |
| fusion-speech | 本地 STT/TTS daemon 已存在，未与 osagent 接线 | P3 语音入口的现成依赖 |
| fusion-memory / fusion-harness | 可用，未在本路线关键路径 | 低 |

上游待办（本仓库规则：只提 issue 不改他仓）：fusion-executor `background_write` 缺口已登记为 [fusion-executor#87](https://github.com/dahai80/fusion-executor/issues/87)（E3）；fusion-autotest guest 能力天花板已登记为 [fusion-autotest#71](https://github.com/dahai80/fusion-autotest/issues/71)（AT2）。流式派发经核实不压上游（fusion-mlx `stream: bool` 已支持，fusion-gateway chat completions 透传 `stream:true`，仅 structured json_schema 流式被拒）——P1-4 无上游阻塞。

## 7. 证据边界与诚实声明

1. Skydive 事实全部转引自 freefall 仓库 llms.txt，本会话网络验证通道不可用，未独立核实；Skydive 内部架构未知，本报告不对 Skydive 做任何工程能力判断。
2. Freefall 数字来自其 README/BENCHMARKS.md 自报数据（M1 Pro、2026-12-17 版），未复现。
3. fusion-osagent 现状全部来自本会话真机/离线实测，可复现（315 离线测试、AX 57/57 节点、能力矩阵真机记录）。
4. 本报告不含任何"领先/超越已达成"结论。追赶路线 P0-P3 全部完成并出对比数字之前，与 Skydive/Freefall 的相对位置是**未知**，不是"接近"。

## 4. 三层差距对比（osagent / harness / model）

### 4.1 osagent 层

### 4.2 harness 层

### 4.3 model 层

## 5. 追赶路线（分阶段）

## 6. 周边依赖报告

## 7. 证据边界与诚实声明
