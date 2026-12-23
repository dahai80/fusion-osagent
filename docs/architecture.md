---
doc_id: fusion-osagent/architecture
product: fusion-osagent
class: app
entry: developer
doc_type: architecture
title: { zh: "fusion-osagent 架构", en: "fusion-osagent architecture" }
audience: engineer
status: draft
version: 1.1.4
updated: 2026-12-24
owner: "@dahai"
source_of_truth:
  - README.md
  - os_agent/api.py
  - os_agent/perception.py
---

# 架构 / Architecture

## 分层

```
                   DesktopAgent  (os_agent.api)
                        |
              Perception (os_agent.perception)
              /         |          \
   ExecutorAdapter  MlxAdapter  BrowserAdapter   AgentStudioAdapter
        |              |              |                 |
  fusion-executor  fusion-mlx   fusion-browser    fusion-agent-studio
  (AXUI/CGEvent)   (inference)  (Web AXTree/CDP)  (orchestration)
        |
  fusion-core (HTTP/LLM client, config, logging)
```

`DesktopAgent` 是唯一编程入口；`Perception` 做双轨定位（AX 搜索 → 视觉 grounding）；四个适配器把兄弟包包成统一 `Adapter` 协议（`adapters/base.py`：`Locator` / `Screenshot` / `Adapter`）。

## Observe/Act 契约

`contracts.py` 定义 schema `1.0` 的不可变 `Observation`、`Target`、`ActRequest`、`ActResult` 与结构化 `Postcondition`。`DesktopAgent.observe()` 通过现有 `Perception.capture()` 保留旧 API 兼容，同时绑定截图/AX、逻辑点坐标空间、driver/owner 与代次。

观测按层过期：L1/L2 默认 15 秒，L3 默认 5 秒。导航、窗口几何/页面代次或坐标空间变化必须重观测；`Perception.observation_for()` 为每个 driver 记录代次证据，首次观测建立基线，后续变化递增代次。

`TargetRegistry` 从 AX 节点的确定性语义和逻辑点几何生成目标指纹。`DesktopAgent.click_by()` 和 `click_target()` 在执行前重新观测并验证：过期、代次、driver、坐标空间、AX 语义/几何或 L3 完整像素证据变化均返回 `STALE_TARGET`，不得派发点击。新的 `snapshot_id` 本身不是失效原因，因为合法重观测必然产生新快照。

`task_id` 以 `browser:` 开头时，`Perception.capture()` 先通过官方 `fusion-browser-client` 获取 DOM/AX 结构化证据，再考虑桌面 AX/视觉。`drivers.project_browser_nodes()` 最多投影 256 个交互节点，保留 typed node ID、有效 bbox 与统一 AX 表示；失败或证据不足时增加 `perception.browser_downgrade` 并回退桌面。浏览器 click、type、navigate 使用 typed node ID；导航使用 `browser-root` 语义目标，URL 变化使旧目标失效。key、focus、drag 明确拒绝，scroll 因上游 #45 暂不可用，均不暗中写桌面。

当前生产客户端的 `SessionInfo` 不提供 viewport/capture 尺寸，也没有 CSS 页面坐标到截图坐标的映射。缺少尺寸时不伪造 `1280x800` 或 root frame，观测直接降级桌面，因此真实生产 L1 仍被上游 #46 阻塞。stub 的 `1280x800` 仅用于契约回归，不是真实验收。

## 执行能力声明

`capabilities.py` 定义 schema `1.0` 的 `ExecutionCapabilities`。`DesktopAgent.capabilities()` 调用实际选择的宿主或 VM 适配器，查询 `background_read`、`background_write`、`requires_focus`、`guest_ax` 和 `idempotency_support`，并独立返回 `execution_scope` 与 `isolated_from_host`。VM guest 与宿主隔离不表示支持宿主后台读写，也不表示 guest 内非侵入输入。

缺少上游能力协议时五个字段均为 `None`，`source="unavailable"`，错误码为 `ERR_CAPABILITIES_UNAVAILABLE`；元数据不完整或 schema 不兼容时返回 `ERR_INVALID_CAPABILITIES`。只有完整布尔值才标记 `source="live"`；stub 值显式标记 `source="stub"`，不能作为生产证据。截图、AX/TCC 权限、VM 存在或通用客户端方法都不用于推断能力。宿主查询使用官方 `capabilities()` 方法或 typed `gui_action`；guest 查询通过已有邮箱 `capabilities` 请求，均不启动或恢复 guest。VM 横向滚动和宿主应用聚焦在派发前返回不可重试的 `ERR_UNSUPPORTED_CAPABILITY`。

## 统一动作策略

`policy.py` 的 `ActionPolicy` 与 `ApprovalToken` 是外部提交边界，`DesktopAgent.execute()` 是所有直接 GUI 写的统一事务入口。直接坐标、AX/视觉定位点击、类人 move+click、文本、按键、滚动、拖拽和应用聚焦均在授权及重新观测后才派发。观测与目标校验结束后、持久事务认领之前再次检查 deadline 和审批，防止观测耗时使过期请求获得派发。宿主写不存在 hover 或 focus 预授权旁路。

副作用按 `READ` / `REVERSIBLE` / `EXTERNAL_COMMIT` / `UNKNOWN` 分类。`READ`、`REVERSIBLE` 自动授权但保留新鲜度检查；`UNKNOWN` 永远拒绝，不允许自动降级。`EXTERNAL_COMMIT` 需要 verb allowlist、L1/L2 目标，以及用 `OSA_APPROVAL_SECRET` 签发的 HMAC token；缺审批、缺密钥、过期、目标或参数不匹配均 fail closed，L3 外部提交要求 handoff。

token 绑定 task/action/idempotency、verb、稳定目标身份、参数和过期时间，不绑定一次性 `snapshot_id`。目标身份包含 element token、语义/几何指纹、driver、generation、完整坐标空间和 tier。这分离了“批准了哪个目标”与“执行时目标仍有效”两个判断；前者由签名证明，后者由每次写前的 `TargetRegistry.validate()` 证明。策略审计与指标仅记录分类、结果和安全摘要，不记录密钥、签名、文本或敏感参数。

写后验证由 `verification.py` 执行。AX 值/存在性、顶层 URL、document/page_state 标量路径、结构化视觉证据及显式像素回退共享每轮同一份 observation，避免不同条件观察到互相矛盾的状态；失败条件仅在 `Postcondition.timeout_s` 与请求 deadline 的共同上限内等待。外部提交至少声明一个适用非像素业务条件并至少一个通过，否则返回 `ERR_BUSINESS_POSTCONDITION_REQUIRED`。格式错误或不可用证据 fail closed，业务条件不得被像素变化覆盖。可能写操作的适配器超时、响应丢失和写后观测失败返回不可盲重试的 `UNKNOWN_OUTCOME`；明确适配器失败默认可重试，除非显式标记不可重试；不支持动词不可重试。旧 `ActionResult.ok` 只投影 `SUCCEEDED` 并保留实测延迟。

`transaction.py` 的 `TransactionJournal` 是所有 GUI 写与 replay 共用的持久事务边界。每次读改写由非重入 flock 保护，使用临时文件、`fsync` 和 `os.replace` 持久化 `CLAIMED` / `DISPATCHED` / `COMPLETED` 状态。相同 action ID 和请求摘要返回已保存结果而不再次派发；同一 ID 的不同动作参数、目标或后置条件返回 `ERR_TRANSACTION_ID_CONFLICT`。崩溃留下的未完成事务不会自动重执行；已派发外部提交返回 `UNKNOWN_OUTCOME`，其他未完成事务要求显式恢复。恢复必须提供 fresh observation、`approve_reexecution` 决策及完全一致的原始请求和已校验目标；冲突保留中断证据，匹配置换为待恢复 `CLAIMED`，不删除记录。结果保存失败也返回不可盲重试的 `UNKNOWN_OUTCOME`。`OSA_TRANSACTION_JOURNAL_PATH` 选择账本位置；文本、密钥、签名、敏感 URL 部分和原始业务证据均经保守脱敏。

Replay 的 GUI 写通过同一 `execute()` 入口，保留 `ReplayLedger.claim` 兼容及逐步帧断言，不再有 replay 审批旁路。AX/视觉 guard 先语义重定位；原目标始终对 fresh observation 校验，point target 跨快照失败关闭，不静默重签发。变更步骤缺少断言证据返回 `ERR_POSTCONDITION_UNAVAILABLE`。显式 replay key 隔离不同运行的持久 action identity；无 key 时使用 `anonymous`，重复运行返回已完成结果而不重复执行。中断步骤报告 recovery required，不自动重放。纯等待步骤仍直接调用 executor，不属于 GUI mutation。

声明式受控计划通过 `DesktopAgent.execute_declarative_plan()` 进入同一事务边界。计划只包含 schema `1.0` 的序列化 `ActRequest`，调用方必须提供非空 verb allowlist，实际 allowlist 与支持动词求交集。代码字符串、任意 callable、`exec`、文件、网络和进程能力默认拒绝；首个非成功结果终止计划，不执行剩余操作，不重试未知结果。

## 失败学习与配对评测

`benchmarks/classify.py` 将非 PASS 结果确定性归因为 `observation`、`localization`、`policy`、`execution`、`verification` 或 `environment`。固定优先级为 policy、observation、localization、verification、environment，最后才是 execution 回退，避免同一异常或混合证据产生不稳定标签。每个失败尝试生成 schema `1.0` 复现数据；完整报告、比较结果和异常日志会递归脱敏文本、密钥、签名、cookie 与截图。

`benchmarks/compare.py` 要求相同且唯一有序的 `(task_id, attempt)` 对，以及每对相同的完整任务定义 `task_digest`。正常、超时和异常结果均带 SHA-256 摘要；两份报告的强制 fingerprint 必须完整，attempt/success 汇总必须与结果一致。`same_model_runtime_change` 固定模型只改变 runtime；`same_runtime_model_change` 固定 runtime 只改变模型。硬件、量化、prompt、温度、步数、墙钟和 token 上限以及套件必须一致。输出保留所有配对、Wilson 区间、配对 bootstrap 差值区间、p50/p95 延迟差、token 差和成功回归。缺少安全计数器 fail closed；安全计数非零、成功回归或 p95 回归阻止 release gate。

## 五道屏障

1. **AX + 视觉双轨感知**（`perception.py`）— AXUI 树优先，视觉回退。
2. **Set-of-Mark 标注**（`som.py`）— AX 边界 + 编号标记叠加截图。
3. **Fast/Slow 双核推理**（`reasoning.py`）— 小 VL 提议，大 VL 验证/规划。
4. **动作后帧断言 + 自愈**（`action.py` / `healer.py`）— 像素 diff + VLM 验证；多定位器自愈。
5. **拟人轨迹**（`trajectory.py`）— Bezier 鼠标路径 + 键盘抖动。

## 支撑模块

| 模块 | 职责 |
|------|------|
| `ax_tree.py` | 统一 AX 树解析（find / collect / guess_role / 敏感标签剥离） |
| `image_cache.py` | 解码图像 LRU 共享缓存（mask / SOM / diff 每帧只解码一次） |
| `vlm_cache.py` | VLM 结果缓存（TTL + LRU，key = model+prompt+image hash） |
| `mask.py` | VLM 推理前敏感区域遮罩 |
| `crop_zoom.py` | 细粒度 grounding 的局部裁剪放大 |
| `planner.py` | FSM 规划器 + State Guard |
| `recorder.py` / `translator.py` / `replayer.py` | 录制 → 语义化翻译 → 断言回放 |
| `loops/code_debug.py` / `loops/autotest.py` | fusion-code 视觉调试回路；fusion-autotest 验收回路 |

## 兄弟复用（不重建）

| 兄弟包 | 角色 | 契约 |
|--------|------|------|
| fusion-core | HTTP/LLM 客户端、配置、日志 | `get_async_client` / `get_logger` |
| fusion-executor | GUI 执行 | `gui_action(dict) -> GuiResult`，18 种 |
| fusion-mlx | VL 推理 | `FusionMLXClient`（11434） |
| fusion-browser | Web AX 树 + CDP | 官方 `fusion-browser-client`，带认证 UDS JSON-RPC |
| fusion-agent-studio | 编排 | HTTP API |
| fusion-autotest / fusion-code | 断言 / 编码回路 | 见 `loops/` |

上游 API 缺口一律以 issue 提出（README「Upstream dependencies」列出的 E1/E2/B2/C1/AT1），不在本仓修补兄弟仓库。

## 稳定性机制

- AX 遍历超时（`OSA_INSPECT_TIMEOUT_MS`）、MLX 熔断器（`OSA_BREAKER_*`，半开探测）、图像/VLM 双层缓存、审计日志轮转、报告根目录白名单。
- 集群模式：`OSA_AGENT_ID` 命名节点，`close()` 时注销；stub 模式跳过集群接线。
- 可靠性目标与测量见 [SLO.md](SLO.md)。
