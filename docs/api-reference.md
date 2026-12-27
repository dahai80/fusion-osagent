---
doc_id: fusion-osagent/api-reference
product: fusion-osagent
class: app
entry: developer
doc_type: api-reference
title: { zh: "fusion-osagent API 参考", en: "fusion-osagent API reference" }
audience: engineer
status: draft
version: 1.1.4
updated: 2026-12-24
owner: "@dahai"
source_of_truth:
  - README.md
  - os_agent/api.py
  - os_agent/cli.py
---

# API 参考 / API Reference

## CLI（`fusion-osagent`）

| 命令 | 说明 |
|------|------|
| `preflight` | 离线软件自检（无需兄弟服务在线；额外实测 fusion-mlx health ping，停机的引擎会显式报 fail） |
| `screenshot --out frame.png` | 捕获一帧并写 PNG（stub 模式写 1x1 占位图；真实模式需 fusion-executor） |
| `click X Y` | 在逻辑坐标 (x, y) 点击 |
| `health` | 聚合探活：fusion-mlx + executor + browser |
| `serve-metrics --host 127.0.0.1 --port 11571` | 零依赖 stdlib HTTP 服务，暴露 `GET /metrics`（默认端口 11571，issue #6） |
| `code_debug` | fusion-code 视觉调试回路：patch → verify → feedback；写本地报告，可选 `--visual-feedback` CLI 钩子 |
| `benchmark run --tasks TASKS.json --repeats 3 --output REPORT.json` | 运行固定任务套件并输出脱敏结果与失败复现数据 |
| `benchmark compare --before OLD.json --after NEW.json --output DIFF.json` | 配对 A/B 比较；支持同模型换 runtime 与同 runtime 换模型；输出 release gate |

全局开关：`--stub` 强制 stub 模式（等价 `OSA_STUB_MODE=1` / `OsaConfig(stub_mode=True)`）。

## `DesktopAgent`（`os_agent.api`）

Computer-Use 对齐动作（全部 async）：

| 方法 | 说明 |
|------|------|
| `capabilities()` | 查询所选宿主或 VM 执行器的真实能力；缺失元数据返回 `None` 字段和 `ERR_CAPABILITIES_UNAVAILABLE`，不作乐观推断 |
| `screenshot()` | 捕获当前帧 |
| `observe(task_id="")` | 返回 schema 1.0 的 TTL 绑定 `Observation`，包含 driver、代次和逻辑点坐标空间；`browser:` 任务优先协议观测 |
| `click(x, y)` | 逻辑坐标点击；旧坐标仅获得同帧 point target，不能跨快照免检 |
| `click_by("OK")` | 双轨定位点击；执行前复核目标，陈旧时返回 `STALE_TARGET` 且不派发点击 |
| `click_target(target)` | 复核已有 `Target` 后点击，返回带类型的 `ActResult` |
| `click_humanlike(...)` | 授权、目标复核通过后，在统一 dispatch 内执行 Bezier move + click |
| `type_text("hello", request=...)` | 键入文本；无显式 `REVERSIBLE` 请求时按 `UNKNOWN` 拒绝 |
| `key("Return", modifiers=["command"])` | 按键（可带修饰键） |
| `scroll(...)` / `drag(...)` / `wait(...)` | 滚动 / 拖拽 / 等待 |
| `focus_app(app)` | 通过统一执行入口切换应用焦点；显式外部提交同样受策略约束 |
| `execute(request, target=None, approval=None)` | 统一授权、重新观测、目标校验、持久事务认领和动作派发 |
| `execute_declarative_plan(plan, allowed_verbs=..., approvals=...)` | 仅执行显式 allowlist 中的声明式 `ActRequest`；逐步共享 `execute()` 安全事务，首个非成功后停止 |
| `declarative_capabilities()` | 返回 file/network/process/arbitrary_exec 均为 false 的能力声明 |
| `assert_state(...)` | 动作后帧断言（像素 diff + VLM 验证） |
| `heal(...)` | 多定位器自愈：ax-label → ax-role → visual |
| `som_view(...)` | Set-of-Mark 编号标注视图 |
| `replay(script)` | 逐步回放语义化脚本，每步带帧断言 + 视觉守卫；AX/视觉守卫重新定位，point target 不跨快照免检；GUI 写共享持久事务与审批策略 |
| `close()` | 释放资源；如注册过集群则注销 |

所有直接 GUI 写共用 `ActionPolicy`。`READ` 和 `REVERSIBLE` 不需要审批；`UNKNOWN` 永远拒绝；`EXTERNAL_COMMIT` 要求 verb allowlist、L1/L2 目标和有效 HMAC `ApprovalToken`。缺 token 返回 `NEEDS_APPROVAL`，无效、过期或绑定不匹配返回 `DENIED`，L3 外部提交返回 `HANDOFF_REQUIRED`。审批绑定稳定目标身份和参数，执行前新鲜度独立复核；重新观测和目标校验后、事务认领前再次检查 deadline 和审批，过期请求不能派发。token 不是长期元素 ID，也不豁免陈旧检查。

`ActRequest.postconditions` 支持 AX 值/存在性、顶层浏览器 URL、document/page_state 标量路径、结构化视觉证据及显式像素变化回退。`EXTERNAL_COMMIT` 必须声明至少一个适用非像素业务条件（`url_equals`、`document_equals`、`ax_equals`、`ax_exists`）且至少一个通过；缺失时返回 `ERR_BUSINESS_POSTCONDITION_REQUIRED`。所有条件共享同一份写后观测；不满足条件会在 `Postcondition.timeout_s` 和请求 deadline 的共同上限内重新观测，超时结果为 `FAILED`。像素变化不能覆盖业务条件失败，错误证据 fail closed。可能写操作的超时、响应丢失或写后观测失败返回不可盲重试的 `UNKNOWN_OUTCOME`；明确适配器失败默认 retryable，除非适配器显式返回 `retryable=False`；不支持动词返回 `ERR_UNSUPPORTED_ACTION` 且不可重试。旧 `ActionResult.ok` 仅投影 `SUCCEEDED`，并保留实测 `latency_ms`。非 READ 成功结果的 `next_observation` 是写后观测；READ 保留派发前观测，UNKNOWN 写后观测失败时该字段为空。策略不会把密钥、token 签名、输入文本或敏感参数写入日志或审计。

`TransactionJournal` 持久结果中的 observed effect、evidence refs 和业务后置条件使用共享保守脱敏，原始业务 evidence 只保存 `redacted` 标记；恢复要求相同请求摘要和已校验目标上下文，不匹配时抛出 `ERR_TRANSACTION_ID_CONFLICT` 并保留中断记录。

`task_id="browser:..."` 路由到浏览器协议观测。`execute()` 支持浏览器 `navigate`（`text` 为 URL）、typed-target `click` 和 `type`，并复用 URL/AX 后置条件；无目标的 navigate 使用 `browser-root` 语义目标。其他写操作要求元素目标，key、focus、drag 明确返回 `ERR_UNSUPPORTED_BROWSER_ACTION`；scroll 在上游 #45 前也不可用。真实客户端缺 viewport/capture 尺寸与 CSS 映射（#46）时协议观测降级桌面，不把 stub 尺寸当成生产能力。

能力元数据由 `os_agent.capabilities.ExecutionCapabilities` 返回：五个能力字段是 `bool | None`，另有 `execution_scope`、`isolated_from_host`、`source`、`schema_version` 和 `error_code`。只有完整布尔元数据标记为 `live`；stub 是显式合成值。VM 隔离不等于宿主后台执行。VM 横向滚动与宿主应用聚焦拒绝派发，返回 `retryable=False` 和 `ERR_UNSUPPORTED_CAPABILITY`。真实能力协议由上游 `fusion-executor` #82 和 `fusion-autotest` #69 跟踪。

声明式计划要求 `plan.schema_version == "1.0"` 和非空 `operations`。每项只能是 `{"request": ActRequest(...)}`；调用方 allowlist 只能收敛到 `click/type/key/scroll/focus/drag/navigate`，不能让 file/network/process/arbitrary_exec 获得能力。外部提交审批仍通过 `approvals` 绑定对应操作，目标复核、事务账本、幂等与后置条件不因计划入口而放宽。

## 周边模块（编程接口）

| 模块 | 接口 |
|------|------|
| `os_agent.config.OsaConfig` | env 驱动配置；点↔像素换算 |
| `os_agent.ax_tree` | `parse` / `find_by_label` / `find_by_role` / `collect_interactive` / `collect_sensitive` / `guess_role` / `strip_sensitive_labels` |
| `os_agent.recorder` / `translator` / `replayer` | 事件录制（`ManualEventSource` / `CGEventTapSource`）→ 语义化脚本 → 断言回放 |
| `os_agent.loops.code_debug` / `loops.autotest` | fusion-code 视觉调试回路；fusion-autotest 验收回路（osagent 执行、autotest 断言） |

## 适配器契约（兄弟包复用）

| 适配器 | 上游 | 契约 |
|--------|------|------|
| `adapters/executor.py` | fusion-executor | `gui_action(dict) -> GuiResult`，18 种 GuiAction |
| `adapters/mlx.py` | fusion-mlx | 多模态 chat（`localhost:11434`） |
| `adapters/browser.py` | fusion-browser | 官方 `fusion-browser-client`，带认证 UDS JSON-RPC；同步调用经 `asyncio.to_thread` 和锁串行化 |
| `adapters/agent_studio.py` | fusion-agent-studio | HTTP API |

`/metrics` 端点与 SLO 的对应关系见 [SLO.md](SLO.md)。
