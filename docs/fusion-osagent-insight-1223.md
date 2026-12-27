---
doc_id: fusion-osagent/cua-insight-1223
product: fusion-osagent
class: app
entry: developer
doc_type: guide
title: { zh: "CUA 业界洞察与追赶报告", en: "CUA industry insight and catch-up report" }
audience: engineer
status: draft
version: 1.0.0
updated: 2026-12-23
owner: "@dahai"
source_of_truth:
  - docs/fusion-osagent-insight-1223.md
---

类似我们fusion-osagent，anthropic和openai都有做，他们分别是什么产品，google对应的是什么产品，有哪些开源的软件吗

三大厂商在 OS/浏览器操作 Agent（业界通称 Computer Use Agent，CUA）上的布局高度趋同：2025–2026 年间，各自早期的独立演示产品大多被折叠进主力应用和开发者 API 中，演变为“底层视觉操作模型 + 工具协议 + 宿主应用集成”的形态。   
Presenc AI

一、 三大厂商对应产品一览
厂商	终端产品形态	底层模型与开发者接口	核心特点与现状
Anthropic	Claude Cowork、Claude Desktop 与 Claude Code 内置桌面操控功能	Claude Computer Use（Messages API 中的 computer / browser 工具集）	最早开放桌面级截屏+键鼠操控 API；2026 年已覆盖 macOS/Windows 本地授权桌面操作，并向 Team/Enterprise 开放管理员管控 Beta，同时支持云端运行模式。
OpenAI	ChatGPT Agent（已吸收原独立产品 Operator）、Agent 浏览器 ChatGPT Atlas	CUA（Computer-Using Agent） 模型，通过 API 的 computer-use 工具与 OpenAI Agents SDK 开放	2025 年初曾推出独立网页操作代理 Operator，同年 8 月下线独立入口并整合进 ChatGPT Agent，将深度研究与浏览器操作合一。
Google	Gemini Agent、Chrome 浏览器集成能力及搜索 AI Mode（已吸收原 Project Mariner）	Gemini Computer Use（早期为专门的 Gemini 2.5 Computer Use 预览模型，通过 Gemini API computer_use 工具暴露；2026 年下半年整合进新一代 Gemini 模型如 Gemini 3.8 Flash）	2024 年底推出浏览器多任务代理原型 Project Mariner，2026 年 5 月关闭独立入口并将其核心自动化能力并入 Gemini 与 Chrome 生态；底层模型主要针对浏览器与移动端 UI 交互优化。
二、 主流开源软件与框架（按架构分层）   
GitHub
如果从自研和工程落地角度对标 fusion-osagent，开源生态主要分为全桌面 OS Agent、浏览器专用 Agent 和 GUI 视觉定位组件三类：   
GitHub

1. 跨平台桌面 OS Agent 与沙盒基建（最贴近 OS Agent）
Cua ([github.com/trycua/cua](https://github.com/trycua/cua))：Rust + Python 构建的开源 Computer-Use 基础设施。提供跨 macOS / Windows / Linux 的 Cua Driver（支持 CLI 与 MCP 接入，支持后台虚拟光标操作而不抢占宿主机物理鼠标），并原生提供 Apple Silicon macOS/Linux 虚拟机沙盒（Lume / Cua Spaces）和评估套件 Cua-Bench。   
GitHub

Agent S ([github.com/simular-ai/Agent-S](https://github.com/simular-ai/Agent-S))：Simular 开源的桌面级 Computer-Use 框架，已演进至 Agent S3 / S4。支持 macOS、Windows 和 Linux，提供全本地私有化模式（可对接 Ollama 本地模型与本机沙盒），将 GUI 操作与原生代码执行结合，并引入并行扩展择优机制（bBoN），在 OSWorld 基准上表现领先。   
腾讯新闻

UI-TARS / UI-TARS-desktop ([github.com/bytedance/UI-TARS](https://github.com/bytedance/UI-TARS))：字节跳动开源的端到端 GUI 视觉交互模型与本地桌面客户端，直接通过视觉坐标完成点击、拖拽、快捷键和办公软件操作，适合作为本地部署的纯视觉操作底座。   
GitHub

Microsoft UFO / UFO² / UFO³ Galaxy ([github.com/microsoft/UFO](https://github.com/microsoft/UFO))：微软开源的 Windows 深度桌面 AgentOS。采用 HostAgent + AppAgent 双层架构，融合 Windows UIA/Win32/COM 原生控件与视觉感知（混合 GUI + API 执行）；最新演进的 UFO³ Galaxy 支持基于 DAG 的跨设备（Windows/Linux/Android）多端协同编排。   
GitHub

2. 浏览器专用自动化 Agent（网页采集与表单操作更稳）   
Chico's Tech Blog
Browser Use ([github.com/browser-use/browser-use](https://github.com/browser-use/browser-use))：目前星标数和部署量最靠前的开源浏览器 Agent（MIT 协议）。基于原生 CDP（Chrome DevTools Protocol）、Accessibility Tree 节点解析与持久化 Python REPL 驱动任意大模型，支持强类型结构化输出、域名白名单和执行后裁判（Judge，可检测 Prompt 注入与验证码拦截）。

open-browser-use ([github.com/open-browser-use/open-browser-use](https://github.com/open-browser-use/open-browser-use))：MIT 开源，通过轻量 Chrome 扩展 + MCP Server 直接操控本机已登录的浏览器会话，免去重新登录和 Cookie 迁移，适合本地私有化复用现有会话。

Midscene.js ([github.com/web-infra-dev/midscene](https://github.com/web-infra-dev/midscene))：纯视觉驱动的跨平台 UI 自动化框架（MIT 协议），一套自然语言指令即可覆盖浏览器（Puppeteer/CDP/Chrome Bridge）、桌面（macOS/Windows/Linux）以及 Android/iOS/HarmonyOS，支持接入 Qwen-VL、Gemini 等多种视觉模型。


GitHub
+ 1
3. 视觉解析与 Grounding 组件（常作为自研 Agent 的感知模块）
Microsoft OmniParser ([github.com/microsoft/OmniParser](https://github.com/microsoft/OmniParser))：纯视觉屏幕解析工具（已迭代至 v2，并发布 MIT 协议的 YOLOv9-E 交互区域检测权重），能把任意桌面/网页截屏解析为结构化的可交互元素边界框与图标语义说明，配合内置的 OmniTool 即可让任意多模态大模型精准定位 UI 控件。


GitHub
三、 对自研 fusion-osagent 的架构借鉴
从大厂产品收敛路径和头部开源项目的演进看，有两个非常明确的工程共识：   
GitHub

底层驱动解耦 + MCP 化：像 trycua/cua 的 cua-driver 和 open-browser-use 那样，把 OS 截图、Accessibility Tree 抓取、键鼠/CDP 注入封装成独立的无状态 MCP/CLI 驱动层，上层规划和业务编排与底层执行彻底解耦。   
iT 邦幫忙::一起幫忙解決難題，拯救IT 人的一天 - iThome
+ 1

混合执行优于纯像素点击：纯截图点坐标在长流程中成功率衰减极快；browser-use（DOM/AXTree + CDP）、UFO²（UIA + 原生 API）以及 Agent S3（GUI + 代码执行混合）都证明，能读控件树/跑代码/调协议就绝不盲点像素，视觉只做兜底和页面异常校验。   
GitHub

请深入对比开源项目 trycua/cua、simular-ai/Agent-S 和 browser-use 在感知方式（AXTree/DOM/视觉）、执行驱动和沙盒隔离上的架构差异，以及哪些设计值得直接借鉴到自研 OS Agent 中。

这三个开源项目代表了当前 Computer-Use Agent（CUA）的三条截然不同的架构路线：trycua/cua 做的是操作系统级驱动与虚拟化沙盒底座；simular-ai/Agent-S 做的是纯视觉定位与代码混合的通用桌面规划引擎；browser-use（特别是 2026 年 11 月发布的 1.0 架构）走的是协议直连、单 REPL 编程驱动的浏览器专精路线。   
Orgo - Cloud computers for AI agents

一、 核心架构全景对比
架构维度	trycua/cua (cua-driver + cua-vmm)	simular-ai/Agent-S (Agent S3 / S4)	browser-use (v1.0 + browser-harness)
系统定位	执行与沙盒基建（不绑定特定 Agent 大脑，供任意模型/MCP 客户端调用）	端到端桌面 Agent 框架（自带反思、规划、视觉定位与代码执行循环）	浏览器专用 Agent 引擎（基于 Pydantic AI 与持久化 Python REPL）
主感知方式	无障碍树（AXTree）窄查询优先 + 快照绑定句柄 + 按需局部截屏	纯视觉截屏 + 专用 Grounding VLM（如 UI-TARS-1.5-7B）+ Tesseract OCR	原始 CDP AXTree 进程内编程过滤 + DOM/JS 提取 + 视觉仅作兜底与存证
底层执行驱动	Rust 原生驱动（UniFFI 导出 Python/TS SDK），支持 后台非侵入投递、stdio MCP 与 UDS gRPC Daemon	OSWorldACI 输出原始 pyautogui 字符串并直接 exec() + LocalEnv 跑 Python/Bash	持久化 Python REPL 子进程直接调用原始 CDP 协议与 browser-harness 辅助函数
焦点干扰	极低：支持在不移动物理鼠标、不切前台窗口的情况下后台操作支持无障碍树的 App	极高：独占物理键鼠与焦点，框架明确限定单显示器（Single Monitor）环境	极低：后台多标签页运行，聚焦敏感页用 CDP 焦点模拟，不强弹浏览器窗口
沙盒与权限隔离	强硬隔离：cua-vmm 统一编排 Lume（macOS VM）、QEMU 及 OCI/gVisor 容器	SDK 本体无硬隔离：默认以宿主机当前用户权限执行代码；桌面端提供 Linux VM 沙盒或依赖外部云 VM	应用层软隔离：REPL 独立进程组超时强杀、多 Agent 标签页归属隔离与渠道脱敏，非 OS 级硬沙盒
最大工程短板	复杂自绘界面/无 AXTree 应用仍需退回视觉坐标；本地依赖 OS 级 TCC 授权配置	单步点击耗时高（2–4 次模型调用）、exec() 安全风险大、分辨率映射易漂移	仅限浏览器域，无法操控本地原生桌面软件或操作系统级弹窗
二、 三大核心维度深度拆解
1. 感知方式：结构化控件树 vs 纯视觉 Grounding vs 代码过滤
三者在“如何把屏幕状态喂给模型”上发生了明显的路线分化：   
AI for Automation

trycua/cua：有界无障碍树 + 快照绑定令牌
cua-driver 明确反对每步倾倒全屏截图或全量 DOM——它甚至不提供独立的裸截屏工具，而是通过 get_window_state({pid, window_id, query}) 执行定向检索（例如按 query: "Save" 读取约 2K 字符，对比全窗口树约 42K 字符），并用 max_elements、max_depth 与 since: "latest" 控制上下文膨胀。最核心的工程设计是快照绑定句柄（element_token，格式如 s0000002a:11）：新快照会主动在 invalidated_snapshot_ids 中作废旧令牌，彻底杜绝 Agent 基于过期 UI 状态盲点；只有当目标处于无障碍树盲区（如画布）时，才使用 get_desktop_state 或 zoom 裁剪局部像素。   
Google AI Studio
+ 1

simular-ai/Agent-S：放弃无障碍树，押注双模型纯视觉 + 接口演化
早期 Agent S1 曾通过 pyatspi 线性化 Linux AT-SPI2 无障碍树，但 Agent S3 的 OSWorldACI 彻底移除了无障碍树依赖，改为每步全屏截屏：主推理模型生成自然语言动作描述，再由专用 Grounding 模型（默认推荐 UI-TARS-1.5-7B）预测像素坐标，并按 width / grounding_width 缩放回真实屏幕。这样换来了极强的跨平台泛化能力（不依赖应用是否规范实现无障碍接口），但也带来显著生产成本：一次点击往往触发“反思模型 + 规划模型 + Grounding 模型”2–4 次串行推理，且对屏幕分辨率和坐标空间配置极其敏感。其最新研究版本 Agent S4 则进一步探索根据任务经验动态演化工具接口，以提升开源小模型在复杂环境下的成功率。   
GitHub

browser-use 1.0：彻底抛弃全量 DOM 注入，改为“REPL 内先过滤再输出”
0.x 版本依赖 DomService 抽取整页 DOM/AXTree 并打高亮框送进 Prompt；1.0 版本直接砍掉了这种静态上下文倾倒。Agent 在持久化 Python REPL 里直接调用 cdp("Accessibility.getFullAXTree")["nodes"]，在 Python 进程内完成节点过滤后再打印给模型，接着通过 cdp("DOM.getBoxModel", backendNodeId=n) 算出视口几何中心点击，并用轻量 js(...) 或 page_info() 断言结果。仅当 AXTree 缺失元素（Canvas/怪异组件）时回退读取 HTML，仅在需要判断视觉布局或输出人工审批凭证（Proof of Work）时调用 capture_screenshot()。   
GitHub
+ 1

2. 执行驱动：底层契约、后台投递与“单 REPL 取代工具菜单”   
Browser Use
trycua/cua 的驱动解耦与非侵入执行：
采用 Rust 契约优先架构，通过版本化 C ABI 和 UniFFI 生成 Python/TypeScript SDK，同时支持内嵌模式与守护进程模式（cua-daemon 监听 UDS ~/.cua/cua.sock 并以单端口同时提供原生 gRPC 和 gRPC-Web）。其后台投递（Background Delivery）机制让 Agent 能在不抢占宿主机物理指针和窗口焦点的前提下驱动支持无障碍树的原生应用与浏览器，并把权限边界写进硬规则：前台强控必须显式授权，且应用内部展示的文本永远无权授权敏感动作。   
GitHub

simular-ai/Agent-S 的“GUI + 代码旁路 + 并行择优”：
GUI 执行层较为原始——直接生成并 exec() pyautogui 字符串。但真正把它推过 OSWorld 人类基线（72.6%）的是两个上层设计：一是移除了 S2 繁重的 Manager-Worker 层级，引入 Native Code Agent（call_code_agent），遇到数据处理、文件批处理或配置修改时直接跑 Python/Bash，不再傻点 GUI；二是 Behavior Best-of-N (bBoN)，并行跑多条 Rollout 轨迹并由裁判模型择优（将单路约 66% 的基准成绩推升至 72.6%，代价是推理算力成倍增长）。   
Orgo - Cloud computers for AI agents
+ 1

browser-use 1.0 的极简协议哲学：
在 2025 年从 Playwright 切到原始 CDP 后，1.0 版本在 2026 年 11 月又做了一次激进重构——删掉 13.6 万行代码，把 24 个离散浏览器动作合并成唯一核心工具 python（持久化 REPL，预载 browser-harness 与裸 cdp()）。实测中模型不仅得分跳升 14–33 分，还能自行组合调用 40 多种底层 CDP 命令解开卡死页面。同时，browser-harness 设计了清晰的多 Agent 并发标签页协议：通过 BH_OWNER 隔离各自标签页（you / None / taken），用 Emulation.setFocusEmulationEnabled 在后台欺骗需要焦点的页面，并用 mark_tab(tab, "deliverable" | "handoff") 区分最终产物页与等待人工介入的页面。   
GitHub
+ 1

3. 沙盒隔离与权限边界   
GitHub
trycua/cua（生产级真沙盒）：cua-vmm 把本地与云端运行时统一为一套抽象：macOS 上用 Lume（基于 Apple Virtualization Framework，还提供 metal-capability-shim 让 macOS VM 内的本地模型推理达到接近裸机 95%+ 的 GPU 性能），跨平台支持 QEMU 以及 Docker/Podman + gVisor runsc 容器，并支持与主沙盒共享网络命名空间的 Sidecar 容器。更关键的是，本地沙盒和云端环境暴露完全一致的 cua-driver MCP Schema，调试完的流程可直接切换隔离环境运行。   
Google AI Studio
+ 1

simular-ai/Agent-S（研究框架优先，隔离外置）：gui-agents 本身直接以当前用户权限运行任意 Python 与 30 秒超时 Bash，没有内建硬沙盒。实际安全运行依赖外部虚拟机（如 OSWorld / AWS VM / Orgo），或使用 Simular 桌面端内置的 Linux VM 沙盒模式。   
Verdent AI
+ 1

browser-use 1.0（进程树超时 + 应用层约束）：REPL Worker 运行在独立进程组，单格代码超时会直接杀掉整棵子进程树并重启（保留浏览器会话与磁盘文件，重置 Python 内存态）。对于凭据安全，官方明确声明 sensitive_data 仅在日志/模型通道做脱敏（redacted）而非操作系统级沙盒隔离；在反风控与多任务隔离上主要依赖独立 Browser Profile、代理与域名白名单策略，高危场景仍需外包 Docker 或独立云浏览器。   
GitHub

三、 值得直接借鉴到自研 fusion-osagent 中的核心设计
结合前文讨论的外包线索采集、多阶段状态机和双通道（只读探针 + 受控写操作）落地需求，建议不要全盘照搬某一个项目，而是做“Cua 的底座 + Browser Use 1.0 的浏览器协议层 + Agent S3 的降级旁路”三合一剪裁：   
Browser Use

1. 借鉴 trycua/cua：Rust 契约驱动 + 快照令牌 + 真正的多运行时沙盒
快照绑定句柄防误操作：在 fusion-osagent 的协议层引入 `<snapshot_id>:<element_idx>` 令牌与 invalidated_snapshot_ids 机制。只要页面跳转、弹窗弹出或发生 DOM 刷新，旧令牌在驱动层直接报错拒绝执行，配合前文的 Outbox 幂等校验，能彻底杜绝状态漂移导致的误点“提交”或“确认付款”。

后台投递与零焦点干扰：将核心执行驱动下沉为独立的 Rust 进程/守护服务（通过 UDS 或 stdio MCP 对接），优先采用系统原生无障碍 API 后台投递，避免 Agent 在开发机上工作时抢占键鼠焦点。

统一的跨平台沙盒抽象：在 macOS 上直接复用或对标 Lume（Apple Virtualization Framework）隔离独立浏览器环境，在 Ubuntu Linux 上采用 OCI 容器 + gVisor runsc 承载高风险探针或代码执行，对外暴露完全一致的驱动接口。


GitHub
+ 2
2. 借鉴 browser-use 1.0：原始 CDP + 进程内过滤 REPL + handoff 人工接管语义   
GitHub
用 CDP 编程过滤替代全量 DOM 倾倒：外包平台采集和填单绝大多数发生在浏览器内。直接通过 CDP 读取 Accessibility.getFullAXTree，在本地 Worker 进程中先用确定性代码筛出项目列表、预算、按钮节点，再计算 DOM.getBoxModel 中心点或提取文本。这能把每次页面巡检的 Token 消耗和延迟压缩一个数量级，同时绕开脆弱的 CSS/XPath 选择器维护。   
GitHub

多 Agent 标签页所有权与 handoff 协议：直接复用 BH_OWNER（隔离只读探针池与人工操作标签页）和 Emulation.setFocusEmulationEnabled（后台模拟前台焦点，防页面挂起）；把 mark_tab(tab, "handoff") 机制与你的 Gate 1–3 审批和验证码熔断对接——一旦命中风控或待审批节点，自动冻结该标签页并高亮移交人工，审批完无需重走整条流程。   
GitHub
+ 1

收拢工具面，避免“动作菜单爆炸”：不要为每个网站按钮写几十个专用 Tool，而是提供少量强校验原语 + 受限脚本执行能力，让同一套断言逻辑直接完成“点击 → 等待网络/DOM 稳定 → 验证提交回执”的闭环。

3. 借鉴 Agent-S：三级感知降级链与“代码旁路”，避开其生产陷阱
建立三级确定性感知降级链：绝不把纯视觉 Grounding 当作默认主路径（延迟与算力成本过高），而是按性价比严格分层：   
AI Agents List

L1 协议/代码直连（官方 API / CDP 节点查询 / 本地 Shell 脚本）——最快、零视觉开销；

L2 有界无障碍树（query 窄检索 + element_token 句柄）——适配原生桌面软件与跨应用流程；   
GitHub

L3 局部视觉 Grounding 兜底（仅在无障碍树为空、遇到 Canvas 控件或检测异常弹窗时，裁剪局部截图调用本地轻量视觉模型如 UI-TARS）。   
GitHub

显式解耦坐标空间：吸收 Agent S3 的坐标映射教训，在协议中强制携带 viewport_size、physical_screen_size、dpi_scale 与 grounding_resolution 四个字段并加单元测试，防止跨 macOS Retina 屏与 Linux 1080p 虚拟机时出现点击偏移。   
Orgo - Cloud computers for AI agents

两条必须规避的反模式：

严禁裸 exec(pyautogui_str)：所有带副作用的操作必须经过类型化 Action Schema、权限白名单和审计日志，不可执行模型自由拼装的宿主键鼠代码。

严禁把 bBoN 多路 Rollout 用于外部写操作：并行多路试错在只读检索或离线代码生成沙盒里极有价值，但在外包平台投标、发信等不可逆写操作上绝对禁用，否则会直接引发重复扣费与风控封号。

请为自研的 fusion-osagent 设计完整的三级感知降级链（CDP/API -

fusion-osagent 的感知层采用“协议直连优先、无障碍树兜底、局部视觉压轴”的三级确定性降级架构，并通过强绑定的 element_token 与单调递增的 snapshot_id 将“感知到的 UI 状态”与“即将执行的动作”做事务级耦合，彻底根除 DOM 漂移与过期坐标误点。

一、 三级感知降级链（L1 → L2 → L3）
每一级都有明确的适用域、上下文预算和准出条件；系统默认始终从最高性价比的可用层级切入，仅在满足确定性失败条件时才向下一级降级。

层级	感知引擎与数据源	典型延迟	Token 成本	适用场景	触发降级的硬条件
L1：协议与代码直连	原始 CDP（Accessibility.getFullAXTree + DOM.getBoxModel）、官方 REST API / MCP	10–50 ms	极低（进程内过滤后小于 1K tokens）	浏览器网页采集、表单填写、带公开 API 的外包平台	目标不在浏览器内；CDP 节点缺失或 box_model 面积为 0；处于封闭 Canvas / WebGL / 跨域 iframe
L2：有界无障碍树	Rust 原生驱动调用 macOS AXUIElement / Ubuntu AT-SPI2 / Windows UIA	30–120 ms	低（窄查询过滤后约 1–3K tokens）	原生桌面客户端、系统文件选择弹窗、无 CDP 暴露的 Electron 应用	query 检索返回 0 节点；节点缺少可交互角色/边界框；后台投递返回 ERR_NOT_SUPPORTED
L3：局部视觉 Grounding	按 ROI 裁剪局部图像 + 本地轻量视觉模型（如 MLX 量化版 UI-TARS 或 OmniParser）	300–1200 ms	中高（仅裁剪区域，禁全屏高频轮询）	自绘 UI、Canvas 控件、异常弹窗识别、风控/验证码画面存证	置信度低于阈值（如 0.85）；连续 2 次定位后置断言失败 → 直接熔断转人工 HANDOFF
降级与安全执行流程
1
执行风控与环境前置扫描
每次感知先跑廉价风控探针，命中即中止降级
在任何层级抽取元素前，驱动层先检查当前窗口标题、URL 与页面特征指纹（如 Cloudflare 质询页、滑块弹窗、登录重定向）。一旦命中风控信号，严禁降级到 L3 尝试自动过码，立即发出 RISK_SIGNAL_DETECTED 并冻结标签页/窗口进入 HANDOFF 状态。

2
L1 协议直连检索
浏览器域默认入口 · 进程内完成节点裁剪
在本地 Worker 进程内调用 CDP Accessibility.getFullAXTree，按 role、name_regex 和视口可见性完成过滤，只返回命中元素及其 DOM.getBoxModel 几何中心，并签发 l1 级 element_token。若目标非浏览器或节点未命中，记录 fallback_reason 后转入 L2。

3
L2 有界无障碍树窄查询
原生桌面兜底 · 强制有界查询防上下文爆炸
调用 Rust 原生驱动执行带 pid、window_id、query、max_depth（默认 8）和 max_elements（默认 40）的窄查询。若命中目标且支持无障碍动作（如 AXPress），优先通过后台非侵入方式投递，不抢占宿主机物理鼠标焦点。若无障碍树为空或控件为自绘区域，则转入 L3。

4
L3 局部视觉 Grounding 兜底
先裁剪 ROI 再推理 · 写操作受置信度与权限双重约束
根据已知父容器或目标区域裁剪高分辨率 ROI 局部截图，连同精确的 CoordinateSpace 元数据送入本地视觉模型定位。定位结果换算为物理/逻辑坐标并签发短 TTL 的 l3 级 element_token。若置信度不足或涉及高危写操作，拒绝自动点击并升级告警。

5
原子执行与后置状态校验
执行前复核指纹 · 执行后断言页面变化
执行 act(element_token) 时，驱动层先校验 snapshot_id 是否仍然有效且目标实时指纹未漂移；执行完毕后立即作废当前快照，并运行调用方传入的声明式 postcondition（例如检查 DOM 变更、URL 跳转或成功回执节点），未达预期则原样返回失败诊断，由上层状态机决定是否重采。

二、 element_token 编码规范与快照失效机制
1. Token 结构设计
每个可交互元素在返回给上层规划模型时，不直接暴露裸坐标或易变的 CSS Path，而是统一签发不可伪造的 element_token：

Plaintext
`tok_<tier>_<snapshot_id>_<node_seq>_<fp8>`
示例：tok_l1_s00004a2c_0017_9f3a1c8e
tier：l1 / l2 / l3，驱动层据此执行差异化的风险门禁策略。

snapshot_id：按 target_id（浏览器 Tab ID 或 OS Window ID）维护的单调递增十六进制代际号（如 s00004a2c）。

node_seq：当前快照内的元素顺序号，对应驱动层内存映射表中的底层句柄（CDP backendNodeId、AXUIElementRef 路径或 L3 边界框）。

fp8：8 位语义指纹哈希，计算公式为 sha256(role + "|" + normalized_name + "|" + quantized_bbox_16px)[:8]。即使页面重排导致索引复用，只要按钮文案或位置发生显著偏移，执行前复核即可拦截误点。

2. 强快照失效规则（Strict Snapshot Invalidation）
驱动层为每个 target_id 维护当前唯一有效的 active_snapshot_id 以及最近失效集合 invalidated_snapshot_ids（环形缓冲，保留最近 32 个），并在以下 6 种事件发生时立即触发旧快照失效：

任何写操作执行完毕：click、type、key、scroll、submit 执行后立刻推进代际号，迫使下一步动作基于新状态决策。

导航与顶层文档变更：CDP 捕获 Page.frameNavigated / Page.navigatedWithinDocument，或窗口焦点切换至新模态弹窗。

关键 DOM 结构剧变：目标元素被卸载（backendNodeId 失效）或页面发生超过阈值的布局重排。

几何与显示环境变更：窗口缩放、位置移动或跨显示器拖拽导致 dpi_scale 变化。

显式新感知调用：下一次 observe() 生成新快照时，自动把前一次 snapshot_id 写入响应的 invalidated_snapshot_ids。

TTL 超时过期：L1/L2 快照默认 TTL 为 15 秒；L3 视觉快照因缺乏实时节点句柄绑定，默认 TTL 严格收紧为 5 秒。

三、 核心 JSON 协议规范（Rust serde / Pydantic 可直接映射）
1. 感知请求（ObserveRequest）
支持按需限定最大降级深度（例如只读探针禁止走到昂贵的 L3，或指定强制 ROI 裁剪）。

JSON

Tree

Code

{

Copy path
request_id
:
"req_01jfa92k8m"

Copy path

target
:
{

Copy path
kind
:
"browser_tab"

Copy path
target_id
:
"tab_upw_scout_01"

Copy path
owner_id
:
"scout_pool_worker_2"

Copy path

query
:
{

Copy path
intent
:
"Find the submit proposal button and bid amount input"

Copy path

roles
:
[

Copy path
0
:
"button"

Copy path
1
:
"textbox"

Copy path

text_patterns
:
[

Copy path
0
:
"Submit"

Copy path
1
:
"Bid"

Copy path
2
:
"Hourly Rate"

Copy path
max_depth
:
8

Copy path
max_elements
:
30

Copy path
viewport_only
:
true

Copy path

policy
:
{

Copy path
min_tier
:
"l1"

Copy path
max_tier
:
"l3"

Copy path
since_snapshot_id
:
"s00004a2b"

Copy path

l3_roi_hint
:
{

Copy path
x
:
640

Copy path
y
:
400

Copy path
w
:
600

Copy path
h
:
480

Copy path
l3_min_confidence
:
0.85

Copy path
capture_proof_screenshot
:
false

Copy path
2. 感知响应（ObserveResponse）
强制携带解耦的四维坐标空间（coordinate_space），彻底消除 macOS Retina（dpi_scale: 2.0）与 Ubuntu 1080p 虚拟屏（dpi_scale: 1.0）混跑时的坐标换算错误。

JSON

Tree

Code

{

Copy path
request_id
:
"req_01jfa92k8m"

Copy path
snapshot_id
:
"s00004a2c"

Copy path

invalidated_snapshot_ids
:
[

Copy path
0
:
"s00004a2b"

Copy path
expires_at_utc
:
"2026-12-23T11:32:15Z"

Copy path
tier_used
:
"l1"

Copy path

fallback_trace
:
[

Copy path

0
:
{

Copy path
tier
:
"l1"

Copy path
status
:
"ok"

Copy path
latency_ms
:
24

Copy path
matched_count
:
2

Copy path

risk_signals
:
{

Copy path
captcha_detected
:
false

Copy path
auth_redirect
:
false

Copy path
modal_blocking
:
false

Copy path
handoff_required
:
false

Copy path

coordinate_space
:
{

Copy path

viewport_css
:
{

Copy path
w
:
1440

Copy path
h
:
900

Copy path

window_logical
:
{

Copy path
x
:
0

Copy path
y
:
25

Copy path
w
:
1440

Copy path
h
:
900

Copy path

physical_screen
:
{

Copy path
w
:
2880

Copy path
h
:
1800

Copy path
dpi_scale
:
2

Copy path
grounding_input_size
:
null

Copy path

roi_offset_logical
:
{

Copy path
x
:
0

Copy path
y
:
0

Copy path

elements
:
[

Copy path

0
:
{

Copy path
element_token
:
"tok_l1_s00004a2c_0001_4b12e8a0"

Copy path
tier
:
"l1"

Copy path
role
:
"textbox"

Copy path
name
:
"Bid Amount"

Copy path
value_preview
:
""

Copy path
enabled
:
true

Copy path

bbox_logical
:
{ … }
4 keys

Copy path
confidence
:
1

Copy path

action_hints
:
[ … ]
2 items

Copy path
safety_class
:
"mutating_form"

Copy path

1
:
{

Copy path
element_token
:
"tok_l1_s00004a2c_0002_9f3a1c8e"

Copy path
tier
:
"l1"

Copy path
role
:
"button"

Copy path
name
:
"Submit Proposal"

Copy path
enabled
:
true

Copy path

bbox_logical
:
{ … }
4 keys

Copy path
confidence
:
1

Copy path

action_hints
:
[ … ]
1 item

Copy path
safety_class
:
"irreversible_commit"

Copy path
3. 动作执行请求与回执（ActRequest / ActResponse）
动作请求与前文的状态机 Outbox 对接：携带 idempotency_key、人工审批令牌 gate_token（高危写操作必填）和声明式后置断言 postcondition。

JSON

Tree

Code

{

Copy path
idempotency_key
:
"outbox_bid_upw_187104922810_v1"

Copy path
target_id
:
"tab_upw_scout_01"

Copy path
element_token
:
"tok_l1_s00004a2c_0002_9f3a1c8e"

Copy path

action
:
{

Copy path
kind
:
"click"

Copy path
delivery_mode
:
"background_preferred"

Copy path
params
:
{}

Copy path

safety
:
{

Copy path
required_max_tier
:
"l2"

Copy path
require_live_fingerprint_match
:
true

Copy path
gate_token
:
"gate1_signed_jwt_or_hmac"

Copy path

postcondition
:
{

Copy path
timeout_ms
:
5000

Copy path

expect_any
:
[

Copy path

0
:
{ … }
2 keys

Copy path

1
:
{ … }
2 keys

Copy path
当快照过期、页面发生漂移或 L3 试图执行高危提交时，驱动层拒绝执行并返回结构化错误码：

JSON

Tree

Code
{
  "idempotency_key": "outbox_bid_upw_187104922810_v1",
  "status": "rejected",
  "error_code": "ERR_STALE_SNAPSHOT",
  "active_snapshot_id": "s00004a2d",
  "provided_snapshot_id": "s00004a2c",
  "invalidation_reason": "dom_layout_shift_detected",
  "side_effect_guaranteed_none": true,
  "recommended_recovery": "re_observe"
}
四、 高危操作分层权限门禁与错误码契约
不同感知层级的可靠性差异极大，绝不能允许 L3 视觉坐标和 L1 协议句柄拥有同等的写操作权限：

操作风险等级	典型动作	允许的最高感知层级	强制前置校验
Read-Only（只读）	翻页、滚动、展开列表、抓取文本	L1 / L2 / L3	无额外门禁，优先走 L1 降低延迟
Reversible Write（可逆写）	填写表单草稿、上传本地附件草稿、筛选条件切换	L1 / L2 / L3（置信度大于等于 0.90）	校验 snapshot_id 有效 + 实时指纹匹配
Irreversible Commit（不可逆提交）	点击提交投标、确认 Offer、提交交付验收单、发送外部私信	仅限 L1 或 L2（硬性禁止 L3）	校验 snapshot_id + 实时指纹 + 有效 gate_token + Outbox 幂等预检
标准错误码与上层状态机恢复策略
错误码	含义	是否产生外部副作用	上层状态机标准动作
ERR_STALE_SNAPSHOT	snapshot_id 已失效或超出 TTL	确定无副作用	立即重新调用 observe() 后重试
ERR_FINGERPRINT_DRIFT	句柄仍在但文本或位置发生漂移	确定无副作用	拒绝点击，重采并交由规划器重新确认目标
ERR_TIER_POLICY_DENIED	试图用 L3 令牌执行不可逆写操作	确定无副作用	阻断执行，降级为人工确认接管
ERR_RISK_HANDOFF	命中验证码、风控盾或异常登录弹窗	确定无副作用	冻结对应平台熔断器并发送 P0 人工告警
ERR_POSTCONDITION_TIMEOUT	动作已发出但未在窗口期内观察到预期回执	副作用未知	严禁自动重试，状态机切入 *_MANUAL_VERIFY 人工核对
五、 面向 Apple Silicon macOS 与 Ubuntu 的驱动层实现建议
在代码组织上，建议将感知引擎下沉为一个独立的 Rust 核心守护进程（fusion-osagent-driver），通过 UDS 或 stdio MCP 对外提供 observe 与 act 两个核心原语，内部通过统一 PerceptionBackend Trait 挂载四个驱动插件：

CdpBackend（跨平台主力）：直接使用异步 Rust WebSocket（tokio-tungstenite）直连 Chromium 远程调试端口，在 Rust 内存中完成 AXTree 剪枝与指纹哈希计算，单次页面解析控制在 15–30 ms 以内，完全不经过 Python 解释器瓶颈。

MacOsAxBackend（M5 Max 本机）：封装 ApplicationServices 的 AXUIElement API 与 CGWindowListCopyWindowInfo，支持按 PID 隔离查询与后台 AXUIElementPerformAction，配合 CoordinateSpace 自动处理 Retina 2x 缩放。

LinuxAtSpiBackend（Ubuntu 机器）：通过 zbus 直连 D-Bus org.a11y.atspi 接口，在无头 Xvfb/Wayland 虚拟显示环境中同样支持有界树检索。

LocalVisionBackend（L3 按需挂载）：仅在收到 ROI 裁剪指令时通过本地 UDS/HTTP 调用推理网关（fusion-gateway / MLX 本地服务）运行视觉 Grounding 模型，并将输出坐标按 roi_offset_logical 与 dpi_scale 反向映射回统一逻辑坐标系，确保驻留内存开销可控，不影响主力推理与训练任务的统一内存租约。
