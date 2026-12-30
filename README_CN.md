---
doc_id: fusion-osagent/readme-cn
product: fusion-osagent
class: app
entry: developer
doc_type: readme
title: { zh: "fusion-osagent 中文自述", en: "fusion-osagent readme (Chinese)" }
audience: engineer
status: draft
version: 1.1.4
updated: 2026-12-24
owner: "@dahai"
source_of_truth:
  - README_CN.md
---

# fusion-osagent

> 桌面具身智能 —— Apple Silicon 上的像素级 OS Agent 壁垒层。

`fusion-osagent` 是 `fusion-robot` 的桌面具身对应物：`fusion-robot` 驱动体素级物理机器人，
`fusion-osagent` 驱动像素级桌面 GUI 自动化。它复用同源 fusion 包作为原语而非重建，
并加上把原始 GUI 访问变成可靠 Agent 的五道壁垒：

1. **AX + 视觉双轨感知** —— 先 AXUI 树，视觉定位兜底。
2. **Set-of-Mark (SOM) 标注** —— 在截图 + AX 树上叠加编号标记。
3. **快/慢双核推理** —— 小 VL 模型提议，大 VL 模型校验/规划。
4. **动作后帧断言 + 自愈** —— 断言状态变化，定位失败则重定位。
5. **类人轨迹** —— 贝塞尔鼠标路径、敏感区域遮罩、录制/回放。

API 对齐 Claude Computer Use 的 `computer` 工具
（`screenshot` / `click` / `type` / `key` / `scroll` / `drag` / `wait`），
并扩展 `assert` / `heal` / `som_view` / `replay`。

## 架构

```
                   DesktopAgent  (os_agent.api)
                        |
              Perception (os_agent.perception)
              /         |          \
   ExecutorAdapter  MlxAdapter  BrowserAdapter   AgentStudioAdapter
        |              |              |                 |
  fusion-executor  fusion-mlx   fusion-browser    fusion-agent-studio
  (AXUI/CGEvent)   (推理)       (Web AXTree/CDP)  (编排)
        |
  fusion-core (HTTP/LLM 客户端, 配置, 日志)
```

- `os_agent/config.py` —— 环境变量驱动的 `OsaConfig`，点↔像素转换。
- `os_agent/ax_tree.py` —— 统一 AX 树解析器（parse / find_by_label / find_by_role / collect_interactive / collect_sensitive / guess_role / strip_sensitive_labels）。
- `os_agent/image_cache.py` —— 共享解码图像 LRU 缓存（mask / SOM / diff 复用同一帧的单次解码）。
- `os_agent/vlm_cache.py` —— VLM 结果缓存（TTL+LRU，键为 model+prompt+图像哈希；相同输入跳过重复推理）。
- `os_agent/capabilities.py` —— 带类型、失败关闭的执行能力元数据。
- `os_agent/adapters/base.py` —— `Locator`、`Screenshot`、`Adapter` 协议。
- `os_agent/adapters/executor.py` —— 封装 `fusion-executor` 的 `gui_action`（18 种 GuiAction）。
- `os_agent/adapters/mlx.py` —— 封装 `fusion-mlx` 多模态对话。
- `os_agent/adapters/browser.py` —— 经官方 `fusion-browser-client` 连接带认证的 UDS JSON-RPC。
- `os_agent/adapters/agent_studio.py` —— 经 HTTP 连接 `fusion-agent-studio`。
- `os_agent/perception.py` —— 双轨定位（AX 搜索 → 视觉定位）。
- `os_agent/api.py` —— `DesktopAgent`，唯一入口。
- `os_agent/som.py` —— Set-of-Mark 标注（AX 边界、编号标记）。
- `os_agent/action.py` —— 动作后帧断言（像素差分 + VLM 校验）。
- `os_agent/healer.py` —— 多定位自愈（ax-label → ax-role → 视觉）。
- `os_agent/planner.py` —— FSM 规划器 + State Guard。
- `os_agent/mask.py` —— 推理前敏感区域打码。
- `os_agent/reasoning.py` —— 快/慢双核调度（Phase 2.1）。
- `os_agent/trajectory.py` —— 类人 Bezier 鼠标轨迹 + 按键抖动（Phase 2.2）。
- `os_agent/crop_zoom.py` —— Patch 级裁剪放大，精细定位（Phase 2.3）。
- `os_agent/loops/code_debug.py` —— fusion-code 视觉调试闭环：改码→验证→回喂（F5.2）。
- `os_agent/loops/autotest.py` —— fusion-autotest 验收闭环：osagent 执行，autotest 断言（F5.3）。
- `os_agent/recorder.py` —— GUI 轨迹录制：事件+截图上下文→结构化 Step（F4.1）。
- `os_agent/translator.py` —— 固定坐标 Step→自然语言脚本+Semantic Guard（F4.2）。
- `os_agent/replayer.py` —— 经 DesktopAgent 逐步回放，每步过帧断言（F4.3）。
- `os_agent/cli.py` —— `fusion-osagent` CLI（preflight / screenshot / click / health）。

### 自动测试验收失败关闭

`AutotestLoop.verify()` 调用 `fusion-autotest vlm <截图> --prd <路径> --output <目录>`，只接受包含 `schema_version: "1.0"` 和合法 `status` 的 `vlm_result.json`。仅显式 `PASS`、无缺陷、`requirements_count` 为正整数且退出码为 0 时，`DefectVerdict.ok` 和 `.match` 才为真。`FAIL`、`ERROR`、`UNKNOWN` 保留独立状态且均不成功，对应 CLI 退出码为 1、2、3。旧 `{"defects": []}`、格式错误、状态与缺陷不一致、缺失产物、退出码与状态不匹配均归为 `ERROR`。退出码不匹配时，原产物状态保留在 `raw.artifact_status`。`DefectVerdict` 拒绝构造 `ok` 与 `status` 矛盾的结果。

## 同源复用（不重建）

| 同源包 | 角色 | 契约 |
|--------|------|------|
| `fusion-core` | HTTP/LLM 客户端、配置、日志 | `get_async_client`、`get_logger` |
| `fusion-executor` | GUI 执行 | `FusionSandboxExecutor.gui_action(dict) -> GuiResult`，18 种 |
| `fusion-mlx` | VL 推理 | `FusionMLXClient`，`localhost:11434` |
| `fusion-browser` | 网页 AX 树 + CDP | 官方 `fusion-browser-client`，带认证 UDS JSON-RPC |
| `fusion-agent-studio` | 编排 | HTTP API，37 内置工具 / 11 NodeType |
| `fusion-autotest` | 断言 | 动作后帧断言（Phase 1） |
| `fusion-code` | 编码闭环 | 软件工程任务的视觉调试（Phase 2） |

同源 API 的缺口以 issue 形式上报，不在本仓内修补
（见 `architecture/fusion-osagent-prd-0904.md`）。

## 安装

```bash
cd /Users/dahai/fusion
source .venv/bin/activate
pip install -e fusion-osagent         # 运行时
pip install -e "fusion-osagent[test]" # 带测试依赖
```

## 用法

```bash
# 离线软件自检（无需启动同源服务）
fusion-osagent preflight

# 抓一帧（stub 模式写 1x1 占位图）
fusion-osagent --stub screenshot --out frame.png
fusion-osagent screenshot --out frame.png   # 真实模式需 fusion-executor

# 在逻辑点 (x, y) 点击
fusion-osagent --stub click 100 200

# 探测 fusion-mlx
fusion-osagent --stub health

# 运行可复现的离线基准（确定性测试，不是真实 GUI 成功率）
fusion-osagent benchmark run \
  --tasks benchmarks/tasks/stub_core.json \
  --repeats 3 \
  --output reports/benchmarks/v1.1.4-stub-core.json
```

报告格式、已生成基线和真实 GUI 对比限制见[基准测试文档](docs/benchmarking.md)。

```bash
# 配对比较；CLI 成功只表示报告已写出，release_gate.allowed 才是发布判定
fusion-osagent benchmark compare \
  --before reports/benchmarks/runtime-v1.json \
  --after reports/benchmarks/runtime-v2.json \
  --comparison-kind same_model_runtime_change \
  --output reports/benchmarks/runtime-comparison.json
```

非 PASS 尝试确定性归因为 `observation`、`localization`、`policy`、`execution`、
`verification` 或 `environment`，并生成脱敏失败复现数据。配对比较保留每次尝试，
提供 Wilson 与配对 bootstrap 区间、延迟/token 差值和缺证据即拒绝的安全发布门。

比较还要求两份报告具备完整强制 fingerprint、attempt/success 计数与实际结果一致，且每对
`task_digest` 相同。正常、超时和异常结果均携带完整任务定义的 SHA-256 摘要；相同 ID 和
attempt 下的任务定义变化不能组成有效配对。

### 受控声明式计划

`DesktopAgent.execute_declarative_plan()` 只执行调用方显式 allowlist 的序列化
`ActRequest`，逐步复用 `DesktopAgent.execute()` 事务。任意代码、callable、`exec`、
文件、网络和进程能力默认拒绝。目标新鲜度、审批、账本和后置条件不放宽；首个非成功
结果后停止执行。

### 协议优先浏览器纵切片

`task_id` 以 `browser:` 开头时，`observe()` 和 `execute()` 先通过官方
`fusion-browser-client`，再考虑桌面 AX/视觉。配置 `OSA_BROWSER_SOCK` 和
`OSA_BROWSER_TOKEN`；token 不写入日志。DOM/AX 最多投影 256 个 typed 节点。
导航使用 `browser-root` 语义目标，URL 变化使旧目标失效；click/type 使用 typed
node ID，与桌面写共享新鲜度、审批、事务和后置条件路径。

浏览器 key、focus、drag 返回 `ERR_UNSUPPORTED_BROWSER_ACTION`；上游
`fusion-browser` #45 提供官方 Python 滚动契约前，scroll 同样拒绝。浏览器写绝不
静默回退桌面 executor。观测失败或协议证据不足时，增加
`perception.browser_downgrade` 后回退桌面。

当前生产 `SessionInfo` 缺少 viewport/capture 尺寸和 CSS 到截图坐标映射（#46），
所以真实客户端观测会降级，不伪造几何。stub 的 `1280x800` 仅用于 L1 契约测试；
尚未证明真实浏览器验收或基线改善。当前客户端来自兄弟仓 editable 安装；干净环境
包安装仍受上游发布 issue `fusion-browser` #47 阻塞。

### 如实的宿主后台与 VM 能力声明

`await agent.capabilities()` 查询当前选择的执行适配器，返回 schema `1.0`
的 `background_read`、`background_write`、`requires_focus`、`guest_ax` 和
`idempotency_support`。`execution_scope` 与 `isolated_from_host` 独立表示：
guest 隔离不等于宿主后台执行，guest 内输入仍可能占用 guest 指针和焦点。

真实适配器必须把五个字段全部返回为布尔值。上游元数据缺失或格式错误时，五字段
均为 `None`，`source="unavailable"`，错误码为
`ERR_CAPABILITIES_UNAVAILABLE` 或 `ERR_INVALID_CAPABILITIES`；不得从截图、AX
权限或 VM 存在推断能力。stub 结果显式使用 `source="stub"`，不是生产证据。VM
能力查询不会启动或恢复 guest。不支持的宿主应用聚焦和 guest 横向滚动在派发前
返回不可重试的 `ERR_UNSUPPORTED_CAPABILITY`。

真实能力发布仍受 `fusion-executor` #82 和 `fusion-autotest` #69 阻塞。本次实测中，
宿主截图/AX 因缺少 Screen Recording/Accessibility 权限失败；干净克隆 guest 已启动，
但 helper 在 240 秒内未就绪。临时克隆已删除，`golden` 未启动、未修改。不声称真实
宿主后台任务、guest AX 或 guest 幂等能力已验证。

### 真实模型验收状态

七项 live 集成用例（`OSA_RUN_INTEGRATION=1`）在 `glm-5.3-flash` 经
`fusion-gateway`（`FUSION_MLX_URL=http://127.0.0.1:11432/v1`）下连续 4 轮全部通过
（28/28），上游 executor 修复后再次 7/7 通过。覆盖：mlx 探活、渲染帧视觉 grounding、
视觉轨感知、SOM 标注、敏感遮罩与快/慢推理路由。另实测了真实 fusion-executor UDS
会话（真实截图、L3 观测、视觉定位、fail-closed 能力上报均正常）。macOS 26.5 上
executor 侧 `AXFocusedApplication` 缺陷（`kAXErrorCannotComplete`，尽管
`AXIsProcessTrusted()` 为 true）已定位、提上游（fusion-executor#84）并在 v0.2.32
修复（NSWorkspace frontmost fallback）；修复后 live AX 树观测返回真实层级
（57/57 节点带 frame），C-13 focused-app 守卫在真实环境中对三个非白名单应用
验证为 fail-closed。新构建的 fusion-browser daemon 也通过了带认证的 UDS 探活，
真实 `browser:` 观测按设计失败关闭并降级桌面（生产客户端缺 viewport/capture
尺寸，上游 #46）。本轮验收还暴露并修复了一个本仓接线缺口：executor `node_tree`
把 `position`/`size` 拆成两个键输出，解析器只读合并的 `frame` 键，真实树全部
无 frame、AX 轨静默降级为纯视觉——已修复并附 4 条 TDD 回归（离线 312 通过/7 跳过）。
真实点击闭环仅因焦点竞态暂缓（用户正在使用机器，`focus_app` 与 click 之间前台
应用被抢占），非代码路径问题。真实录制→回放与 VM guest 就绪仍未实测；这不是
完整 GUI 验收，也不构成生产就绪声明。

带系统级 HTTP 代理的宿主跑 live 时需设 `NO_PROXY=127.0.0.1,localhost`：
httpx 读系统代理但不认 macOS 代理例外列表，回环网关流量会被推进代理，表现为
网关 `403 Model not allowed`。

编程式调用：

```python
import asyncio
import time
import uuid
from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig
from os_agent.contracts import ActRequest, SideEffect


async def main():
    agent = DesktopAgent(OsaConfig(stub_mode=True))  # 真实模式：stub_mode=False
    shot = await agent.screenshot()
    observation = await agent.observe()  # 带版本和 TTL 的快照契约
    await agent.click(100.0, 200.0)
    res = await agent.click_by("OK")  # 双轨：先 AX，视觉兜底
    action_id = uuid.uuid4().hex
    request = ActRequest(
        task_id="example",
        action_id=action_id,
        idempotency_key=action_id,
        verb="type",
        deadline=time.time() + 30,
        text="hello",
        side_effect_class=SideEffect.REVERSIBLE,
    )
    await agent.type_text("hello", request=request)
    await agent.key("Return", modifiers=["command"])
    await agent.close()


asyncio.run(main())
```

`click_by()` 会生成绑定快照的 `Target`，并在执行前重新观测。快照过期、driver/窗口代次变化、坐标空间变化、AX 语义或几何漂移、L3 视觉像素变化都会返回 `STALE_TARGET`，且不会派发点击。已有目标可调用 `await agent.click_target(target)` 获取带类型的 `ActResult`。

直接点击、语义点击、类人轨迹、文本、按键、滚动、拖拽和应用聚焦统一经过 `DesktopAgent.execute()`。`READ` 和显式声明的 `REVERSIBLE` 无需审批，但仍检查目标新鲜度。`UNKNOWN` 永远拒绝；旧式无绑定目标文本输入默认是 `UNKNOWN`，不再隐式信任。`EXTERNAL_COMMIT` 还需要显式 verb allowlist、L1/L2 目标，以及绑定动作 ID、稳定目标身份、参数和过期时间的短期 HMAC `ApprovalToken`。L3 外部提交返回 `HANDOFF_REQUIRED`。配置 `OSA_APPROVAL_SECRET` 和 `OSA_EXTERNAL_COMMIT_ALLOWLIST`；缺配置时拒绝外部提交。策略指标包含 `policy.denied`、`policy.handoff`、`policy.needs_approval`、`policy.commit`，不记录密钥、签名或敏感参数。

`ActRequest.postconditions` 支持 `ax_equals`、`ax_exists`、`url_equals`、`document_equals`、`visual_contains` 和显式 `pixel_changed` 回退。每个 `EXTERNAL_COMMIT` 必须声明适用的非像素业务条件且至少一个业务结果通过，否则返回 `ERR_BUSINESS_POSTCONDITION_REQUIRED`。所有条件共享同一份写后观测；失败条件只在请求 deadline 内有界等待，像素变化不得覆盖业务条件失败。证据格式错误或不可用均 fail closed。适配器超时、可能写操作后的响应丢失，以及写后捕获失败都返回不可盲重试的 `UNKNOWN_OUTCOME`；明确适配器失败默认可重试，除非显式标记不可重试；不支持动词返回 `ERR_UNSUPPORTED_ACTION` 且不可重试。旧 `ActionResult.ok` 仅在 `SUCCEEDED` 时为真，`latency_ms` 保留实测动作延迟。

`TransactionJournal`（`OSA_TRANSACTION_JOURNAL_PATH`，默认 `~/.fusion-osagent/transactions/actions.json`）在 flock 保护下持久化每次直接或回放 GUI 写的认领、派发和带类型结果。相同 action ID 且请求摘要一致时返回持久结果，不重复派发；参数、目标或后置条件变化则返回 `ERR_TRANSACTION_ID_CONFLICT`。中断写操作不会自动重执行：已派发外部提交返回 `UNKNOWN_OUTCOME`，其他未完成事务要求使用新观测和完全一致的原始请求/已校验目标显式恢复；冲突恢复保留中断证据。持久结果写入失败同样返回不可盲重试的 `UNKNOWN_OUTCOME`。Replay 保留逐步帧断言和 `ReplayLedger` 兼容，但走同一执行入口和审批策略；AX/视觉守卫语义重定位，来自其他观测的固定坐标目标失败关闭，不静默重新签发；缺少断言证据的变更回放同样失败关闭。显式 idempotency key 隔离不同运行，无 key 回放通过持久账本去重。持久结果脱敏输入文本、审批材料、凭据、敏感 URL 部分和原始业务证据。
### 录制 → VLA 微调 episodes

录制结果与 `fusion-vla`（Dexter-1 策略）闭环完成权重进化：指针手势可导出为 `dexter_train` episode JSONL 格式的训练数据。`Recorder.save(..., frame_dir=...)` 把每步截图存为 `step-<seq>.jpg`；随后 `export_recording` 完成转换：

```python
from os_agent.vla_episodes import export_recording

n = export_recording(
    "recording.json",  # Recorder.save 输出
    frame_dir="frames/",  # Recorder.save 落盘的分步 JPEG
    out_root="episodes/",  # episodes.jsonl 与帧副本写到这里
    task="open Safari",  # episode 的指令
    source_wh=[1440, 900],  # 录制时的逻辑屏幕尺寸
)
```

仅导出指针手势（`click` / `double_click` / `right_click` / `scroll`）——Dexter-1 只建模鼠标动作；`type` / `key` / 拖拽步骤会被跳过并记录日志。输出可通过 fusion-vla 的 `dexter_train.dataset.load_episodes` 校验，并用 `dexter-train --episodes episodes/ ...` 训练（见 fusion-vla README「微调」）。键入的文本不会进入 episodes——键盘步骤整体被排除。

人类演示用 `record` CLI 一条命令完成全链路——真实事件 tap + 逐步截图 + 导出，Ctrl+C 或 SIGTERM 干净停止：

```bash
fusion-osagent record --task "open Safari and search for fusion" --out ~/osa-data/safari-demo
# ...在真实屏幕上执行任务，然后 Ctrl+C...
# -> ~/osa-data/safari-demo/{recording.json, frames/, episodes.jsonl}
```

需要 macOS 的辅助功能（事件 tap）与屏幕录制（screencapture）权限授予终端宿主。`--source-wh WxH` 可在默认（主显示器）逻辑尺寸不符合捕获空间时覆盖。每次录制会话按指针手势向 `episodes.jsonl` 追加 episode；把 `dexter-train --episodes` 指向存放所有会话的父目录即可。

### Agent 驱动采集（`capture-script`）

管线的自动半程不需要任何桌面事件注入：osagent 通过常规 executor 适配器执行语义 Script，每个成功的指针动作都会连同后置截图被观测记录，再走与 `record` 相同的 episode 导出尾段（`os_agent/episode_capture.py`）。失败步骤绝不记录；`type`/`key` 步骤照常执行但不进入 episodes（Dexter-1 只建模鼠标动作）；scroll 步骤携带 `dy` 方向（`scroll_up`/`scroll_down`）：

```bash
fusion-osagent capture-script --task "open Safari and search for fusion" \
  --script script.json --out ~/osa-data/agent-demo
# -> ~/osa-data/agent-demo/{recording.json, frames/, episodes.jsonl}
```

script JSON 是 `Translator.save`/`Translator.load` 格式（每步 verb + 目标描述 + action 参数）。真实模式用 `screencapture` 抓帧；`--stub` 全离线运行（截图为空、跳过 episode 导出）。编程接口：`EpisodeCollector`（推送观测动作）+ `finish_episodes`，或完整驱动器 `capture_script_episodes(agent, script, ...)`。

### 闭环实测：采集 → 微调 → 评测（2026-12-28）

数据飞轮已在本机端到端实测（真实模型）：

1. **采集**：5 个 Finder 任务脚本（文件行选择、展开列表选择、滚动、视图切换、进子目录返回）走 `capture-script`，产出 13 条 episode。需 fusion-executor ≥ v0.2.40（对无 `kAXPressAction` 的 AX 元素做 HID 点击回退，上游 issue dahai80/fusion-executor#100 已验收）。多 app 采集（TextEdit、系统设置）后来把规模扩到跨 3 个 app 的 178 条 episode——系统设置需要 `OSA_EXECUTOR_DISABLE_BUNDLE_ALLOWLIST=1`（见下方 E4）。
2. **微调**：fusion-vla 的 `dexter_train`（`.venv-server`）在合并后的 episode 根目录上训练 300 步（MPS）——pointer loss 收敛到 ~0。
3. **评测**：ScreenSpot pointing probe（n=1272，同一 torch/MPS server）。五个数据点：
   - 13 条 episode / 300 步：60.2%/68.9% vs base 61.7%/69.7%（acc@0.05/0.10）——grounding 持平。
   - 110 条同质 Finder episode / 400 步：**39.1%/48.7% —— 灾难性遗忘**。
   - 同样 110 条 / 400 步但 `--freeze-vision`：40.8%/49.6% —— 冻结 vision tower 无效；遗忘发生在语言/策略头，同质坐标目标重写了其输出分布。
   - 178 条多 app episode（97 Finder + 45 TextEdit + 36 系统设置）/ 400 步：**34.6%/42.6% —— 多样性假设被否**；同样的坐标监督 SFT 下，多 app 混合遗忘得**更多**而非更少。
   - 同样 178 条 episode 混入 5000 条 OS-Atlas grounding episode 做 replay / 400 步：**55.0%/63.7% —— replay 混合有效**：比纯多 app 回升 20.4pt，距 base 仅 6.7pt（中位距离 0.032——多数样本完全恢复，长尾拖累）。
   - 把同样 178 条 episode 稀释进 20000 条 OS-Atlas / 400 步：49.4%/57.9% —— 固定步数预算下 replay 比例**非单调**：池子越大，同样的 400 次更新摊到从不重复的样本上，gui episode 总共只被采到约 3.5 次。replay1 的 ~1:28 gui:replay 配比才是更优工作点。
   - 兄弟项目 fusion-vla 轨道的参照点：61171 条 OS-Atlas 单独 / 2000 步 = 61.7% acc@0.05 —— 与 base 完全持平。通用 grounding 数据在足够规模**加重复**下能完整保住指向能力。
   结论：遗忘是小训练预算下全量重写策略头的**结构性**问题，app 多样性救不了；对症解法是**把通用 grounding 数据 replay 混入 SFT 数据流**（已实测确认）。固定预算下两种成分都需要重复——下一个实验是 replay1 配比放大到 ~2000 步。策略头参数高效适配（LoRA/adapter）是备选。

复现要点：`dexter_train` 要求 `episodes.jsonl` + 帧 JPG **平铺在 episode 根目录**（无 `frames/` 子目录、无任务子目录——合并多跑时需重命名帧）；serve 本地 checkpoint 需伪造 HF cache（`refs/main` = 40 位完整 SHA（`printf` 写入），`snapshots/<同名 SHA>/` → checkpoint）+ `HF_HUB_OFFLINE=1 HF_HUB_CACHE=<fake>`。采集侧：Finder 的 AX 树会间歇性丢焦点窗口（只剩桌面图标）——用 `AXRaise` + `AXMain` 恢复；nearest-match 解析会跳到侧边栏项，列表视图点击 x 坐标避开侧边栏（x ≥ 800）。

### 租约门控执行平面（P4）

有副作用的步骤可以运行在可独立击杀的 worker 进程组中，由短生命周期租约治理（`os_agent/lease_worker.py`）：

- `LeaseBinding` — 不可变的 `session_id`/`epoch`/`lease_id`/`operation_id`/`step_id`/`expires_at` 元组；每个门（`enqueue` → `dequeue` → `pre_effect`）都重新检查过期、吊销、epoch 封禁、步骤重放、取消和隔离，按最具体优先排序。
- `WorkerPolicy` — 不可变的 action/origin/field 允许列表，模型永远无法扩大；敏感动作额外要求新鲜的前置截图和确定性的元素断言。
- `spawn_lease_worker` — 每个租约一个 `start_new_session` 进程组；`reap_expired` 终止超过有界生命周期的 worker，`reconcile_startup` 击杀上一任 supervisor 遗留的 worker 并隔离其会话。`killpg` 拒绝 `pgid <= 1` 和 supervisor 自己的进程组——损坏的采纳注册表永远不会误杀 init 或 supervisor 本身。
- 吊销组合 epoch 封禁 + 一次性下游取消；解除隔离要求操作员复核 AND 验证过的排空（排队租约被取消，绝不恢复执行）。

`os_agent/lease_adapter.py` 在其上构建 `LeaseGuardedExecutor`：提交经过 supervisor 门并返回带类型的步骤状态（`queued` / `cancelled` / `executed` / `result_unknown`）——取消应答永远不被当作平台未曾收到请求的证明。`os_agent/p4_acceptance.py` 对仅绑定 loopback 的 fixture 站点（`tests/p4_fixture_site.py`）执行端到端验收演练，带租户隔离标记和独立分步回执：selection → upload → submit → notify，每步由活跃租约门控——被吊销或过期的租约可证明产生零站点副作用。

## 测试

```bash
pytest tests/ -v          # 全部单测/stub 测试
pytest tests/test_api.py::test_click_logs_and_returns_ok -v   # 单个用例
ruff check .              # lint
ruff format .             # 格式化
```

- `asyncio_mode=auto`，`testpaths=["tests"]`。
- 默认测试完全离线，跑进程内 stub 适配器
  （`OSA_STUB_MODE=1` / `OsaConfig(stub_mode=True)`）。
- 标记 `integration` 隔离需启动同源服务的用例：
  `OSA_RUN_INTEGRATION=1 pytest -m integration`（需 fusion-mlx 加载 VL 模型，
  如 `mlx-community/Qwen2.5-VL-7B-Instruct-4bit`）。

## 坐标空间

API 暴露**单一逻辑点空间**（Apple "points"）。
适配器经 `scale_factor`（默认 `2.0` Retina）换算成物理像素。

```python
from os_agent.config import points_to_pixels, pixels_to_points

points_to_pixels(100.0, 200.0, 2.0)  # (200.0, 400.0)
pixels_to_points(200.0, 400.0, 2.0)  # (100.0, 200.0)
```

`scale_factor` 自动探测待 executor 暴露能力查询接口（issue E1）；
在此之前默认 `2.0`。

**适配器线上契约（已对照 fe-gui 源码验证）**：executor click 系列接收
`ax_label` / `ax_position`（**逻辑 AX 点**）并执行 AXPress；`scroll`
接收 `dx`/`dy` 整数 + 可选逻辑 `at`；`drag`/`hover`/`move_path` 在同一
逻辑空间发 CGEvent。`ExecutorAdapter` 按此发送（不做像素换算），由
`tests/test_executor_contract.py` 钉死。上游
[E3-click](https://github.com/dahai80/fusion-executor/issues/100) 已在
fusion-executor v0.2.40 修复：无 `kAXPressAction` 的 AX 元素（Finder
文件行、列表行）点击回退到元素中心的 HID 点击——已从本仓实机验收
（Finder 选中项确认变化，guard 未动）。

## 路线图 / 阶段

| 阶段 | 目标 | 状态 |
|------|------|------|
| **0** | 骨架 + stub 适配器、双轨感知、ruff/pytest 绿 | ✅ 完成 |
| **1** | SOM 叠加、帧断言、自愈、FSM 规划器、敏感打码、真实 VL 端到端 | ✅ 完成 |
| **2** | 快/慢双核推理、Bezier 轨迹、crop/zoom、code-debug + autotest 闭环 | ✅ 完成 |
| **3** | 录制/回放+泛化转译、类人轨迹执行、敏感打码接入 | ✅ 完成 |

Phase 0 验收：stub `api.screenshot()` + `api.click(x,y)` 走通双轨调度；
`ruff check .` 与 `pytest tests/` 绿。✅

Phase 3 验收：录制→转译→回放闭环跑通，每步过帧断言；Semantic Guard 按描述
重定位而非固定坐标；Bezier 轨迹驱动类人点击；每次 VLM 调用前敏感区域打码。✅

## 加固（审计 0904）

一次完整对抗审计（`audit/fusion-osagent-0904.md`）推动了 P0–P3 全部发现的加固修复。要点：

- **P0 致命** —— executor 路径改为真实 `asyncio.to_thread`（不再假异步阻塞）；browser 适配器复用单一 UDS socket + 原子 RPC id 计数；敏感打码 fail-closed（无 AX 树 → 整帧模糊，绝不把原始像素送 VLM）；VLM 坐标输出消歧（归一化 vs 像素），`chat_json` fail-loud（返回 `None`，绝不返回 `{}`）；Recorder `CGEventTapSource` 在独立线程跑 tap + 线程安全队列；帧断言按直方图统计变化像素数（非 bbox 面积）；文件句柄全部 `with` 关闭。
- **P1 逻辑** —— AX 定位采用分级置信度（精确 0.95 → 前缀 0.85 → 子串 0.7 → 角色 0.75）且设最小查询长度；planner 愈合重试有界并 `exc_info` 记录；translator guard 无 describer 时降级为 `point`；replayer 拖拽派发一次真实 `drag`；`code_debug` 传 `expected=None`（不做无意义语义匹配）并在点击后采集真实 `before` 帧（B3）。
- **P2 架构** —— 统一 `os_agent/ax_tree.py` 解析器取代三套重复递归遍历（`parse`、`find_by_label` 精确/前缀/子串三模式、`find_by_role`、`collect_interactive`、`collect_sensitive`、`guess_role`、`strip_sensitive_labels`）；坐标携带每帧 `scale_factor` 而非全局假设。
- **P3 性能** —— 共享解码图像缓存（`os_agent/image_cache.py`），mask / SOM / diff 复用同一帧单次解码；帧 diff 先降采样到 256px 缩略图再做直方图；VLM 结果缓存（`os_agent/vlm_cache.py`，TTL+LRU，键为 model+prompt+图像哈希）在 `decide` 两次输入未变时跳过重复推理。
- **可维护性** —— 顶层 import（无内联 `import`）；关键异常路径用 `log.exception` 输出 traceback；报告写入限定在 env 可配白名单根（`OSA_REPORT_ROOT`）并拒绝路径穿越。

D14（真实端到端跑通）受环境门控：7 个集成测试在 `OSA_RUN_INTEGRATION=1` 后端，需 Accessibility TCC 授权 + 已加载 VL 模型。TCC 授权属宿主环境步骤，非代码缺陷。

## 加固（审计 0905）

第二次对抗审计（`audit/fusion-osagent-audit-result-0905.md`）推动了 P0–P3 加固，聚焦并发、阻塞与分辨率无关安全。该审计结论：**尚不可企业级生产商用发布**；修复后可达"受控内部 Beta"。要点：

- **P0 致命** —— `BrowserAdapter._rpc_sync` 全程 `threading.Lock` 串行化 send/recv（并发 RPC 不再在共享 UDS socket 上交错长度前缀帧），并修复真实模式构造崩溃的漏 `import threading`；VLM `chat_vision` 以 `asyncio.wait_for(timeout=cfg.vlm_timeout)` 限界，mlx 推理卡住不再永久挂起 Agent loop；`assert_changed` 缺 `before` 帧时拒绝执行，不再背靠背捕获恒报"无变化"。
- **P1 高危** —— `_extract_json` 优先 ```json``` 代码块，7B fast 口语前缀不再每次强制 escalate slow；mask 模糊半径按帧长边自适应（`max(16, long_edge//32)`），4K Retina fail-closed 打码不再可辨认；planner 愈合成功重置 retry 预算；`CGEventTapSource` 接收真实显示器 scale 而非硬编码 2.0（多 DPI 安全）；`strip_sensitive_labels`/`_to_dict` 改迭代 + 深度上限，深 AX 树不再 RecursionError 崩溃 fail-closed 路径。
- **P2/P3** —— perception 死代码重复 return 块删除；`image_cache` 加锁（`asyncio.to_thread` 下线程安全）；`vlm_cache` prompt 改 sha1 哈希（dict key 不再存 KB 级字符串）；executor `_run` 真重试一次（兑现 docstring）并在 clamp 时告警；`inspect_tree` 独立超时（`OSA_INSPECT_TIMEOUT_MS` 默认 15s），AX 遍历不再被误判为点击超时；`collect_sensitive` 早停。
- 每项修复均有回归测试在 `tests/test_audit0905.py`。

### 审计 0905 —— v2 补充修复

后续一轮关闭了审计剩余项（E4、E6）及邻近运行时缺陷（N5、N9、N10），并收紧两处早期修复：

- **E4（P2）** —— `Reasoner` 与 `Perception` 现共享同一个 `SensitiveMasker`（在 `DesktopAgent` 构造一次）。此前两个独立 masker 的 `masked_count` 计数与 LRU 缓存各自分裂，fast→slow 升级对同一帧重复打码且无缓存复用，打码区域计数也不准。
- **E6（P3）** —— `Translator` 新增 `translate_async`/`_describe_async`，将阻塞的模型 `describer` 通过 `asyncio.to_thread` 下放到工作线程，翻译录制不再按步逐次 VLM 阻塞事件循环且无法取消。同步 `translate()` 路径不变，供离线测试。
- **N5** —— Fast 核心在帧无 AX 树时直接跳到 Slow。fail-closed 打码会把无 AX 整帧模糊到不可辨认，7B Fast 几乎总返回 `"none"` 随即升级 —— 但白白浪费一次 VLM 往返。直接跳过 Fast 移除该无效推理。
- **N9** —— `click_humanlike` 现从已跟踪光标位置（`DesktopAgent._cursor_pos`）起笔，而非固定 `(0,0)`。每次点击从角落瞬移到目标既突兀又是机器人指纹；点击后更新位置。
- **N10** —— `bezier_path` 无显式 seed 时按起止坐标派生每目标 seed（同目标可复现、跨目标变化），而非固定 `seed=7` 使每次点击抖动形状完全一致——强机器人指纹。`OSA_TRAJECTORY_SEED` 默认 `None`（每目标）；严格回放可设固定整数。
- **A2（收紧）** —— `Planner` 以 `max_heal_cycles`（默认 4，`OSA_PLANNER_MAX_HEAL_CYCLES`）限界总愈合次数，flapping 步骤（执行失败→愈合成功→执行失败…）不再死循环，尽管每次愈合成功仍重置单步 retry 预算。
- **R4（收紧）** —— `assert_changed` 阈值改取 `cfg.assert_diff_threshold`（默认 0.002，`OSA_ASSERT_DIFF_THRESHOLD`），光标闪烁误报与小高亮漏报可按场景调参，不再硬编码。

该审计时点的上游阻塞为：E1（executor scale_factor/能力查询）、E2（executor 批量 move）、B2（browser Python 客户端，后续 #12 已关闭）、C1（code 视觉回喂协议）、AT1（autotest 单需求模式）。当前阻塞见[上游依赖](#上游依赖)。

### 审计 0905 —— 企业发布缺口

审计将五处架构层缺口列为 osagent"不可企业级生产商用发布"的原因。本轮全部关闭，agent 达到商用机队部署标准。

- **指标与可观测性（E5）** —— `os_agent/metrics.py` 是零依赖、线程安全的指标核心：计数器、直方图（独立延迟桶 `LATENCY_BUCKETS_MS`）、缓存命中/未命中统计。`DesktopAgent` 持有按 agent 隔离的 `MetricsRegistry`（多节点机队按 agent 隔离计数，而非共享单例）。`Reasoner.decide` 记录 fast-accept / 升级计数与 `decide_latency_ms`；`_act`/`_act_raw` 记录每动作 total/ok/fail 计数与延迟。`metrics_snapshot()` 一次导出完整视图（计数器+直方图+打码总数+vlm 缓存统计）为 JSON-safe dict，供外部 Prometheus exporter 或 fusion-core monitor 抓取。
- **审计日志聚合（缺口 4）** —— `os_agent/audit_log.py` 是结构化 append-only JSONL 审计轨迹：每次 `decide`/`action`/`assert`/`heal`/`replay` 记录 `AuditEntry`（ts、agent_id、kind、detail）。线程安全；坏路径 fail-open（禁用持久化，保留内存缓冲）。`OSA_AUDIT_PATH` 选 JSONL 文件；空（默认）= 仅内存，离线测试无副作用。`query(kind, since)`/`count()` 支持聚合。
- **熔断 + 限流（缺口 3）** —— `os_agent/circuit_breaker.py` 守护每次 `chat_vision`。连续失败达 `breaker_failure_threshold` 或滑动窗口 `breaker_window_s` 内失败率超 `breaker_failure_rate`（最少 `breaker_min_calls_for_rate` 次调用）即开路，`breaker_cooldown_s` 内快速失败抛 `CircuitOpenError`，随后半开探测。全部旋钮可环境变量调（`OSA_BREAKER_*`）。mlx 集群宕机不再每个并发槽位钉满超时。
- **幂等回放事务（缺口 5）** —— `os_agent/replay_ledger.py` 按幂等键将已完成步骤序列持久化到 JSONL 账本。`replay(script, idempotency_key=...)` 跳过已标记完成的步骤，崩溃回放**恢复**而非重复执行变更步骤（无双击/双输/重复提交）。`ReplayLedger` 幂等（对已完成 seq 的 `mark_done` 为空操作），按键隔离进度。不传键则原非幂等行为（向后兼容）。
- **多节点编排（缺口 2）** —— `os_agent/coordination.py` 为共享同一 mlx 集群的 N 个 osagent 节点提供本地优先协调面（无 Redis/etcd——单机 Apple Silicon 机队）：`NodeRegistry` 向 flock 保护的 `nodes.json` 注册/心跳/注销，超 `heartbeat_ttl_s` 的僵尸节点被回收；`ClusterHealth` 跨所有节点聚合 mlx 失败为共享信号，任一节点在**集群**病态时即开路自身熔断，而非仅自身达标才开（4 节点 × 各 5 次自有失败不再 = 集群 20 次命中才有任一开路）。`DesktopAgent` 打 `mlx.node_id`，构造时注册，每周期心跳，`close()` 时注销。`OSA_AGENT_ID` 命名节点；`OSA_CLUSTER_DIR` 重定位状态目录。stub 模式跳过集群接线。

五项缺口的回归测试在 `tests/test_audit0905.py`（指标快照、线程安全注册表、直方图分桶、审计持久化+fail-open、熔断 开路/半开/按速率、幂等回放无双击、账本持久化+键隔离、节点注册表 注册/注销/僵尸回收、集群聚合失败开路、成功裁剪、文件锁非重入）。

### 审计 0905 —— 产品就绪性（六维评审）

产品 + 架构双视角六维评审（功能完整性、架构稳定性、安全风险、性能瓶颈、异常容错、运维配套）判定 osagent **具备受控企业内部生产商用发布条件，暂不具备无约束企业商用 GA 发布条件**。完整报告：`audit/fusion-osagent-audit-result-product-0905.md`。

本轮关闭 1 个 P0 安全旁路与全部新发现 P1/P2/P3：

- **SEC-1（P0）fail-closed 掩码旁路** —— `_mask_impl` 按字符串真值判定空树，`"{}"` / 空子树 JSON 为 truthy → Canvas/Electron 空树场景泄露原始像素（可能含密码框）。改为解析态判定：`tree is None or not tree.children`。
- **SEC-2（P1）** `som_view` 可视化前先掩码。
- **SEC-3（P1）** `_FileLock` 重写为 per-path `threading.Lock` + `fcntl.flock`，非重入（闭环跨线程读改写交错丢更新）。
- **SEC-4（P1）** `NodeRegistry.live_nodes` 过滤已知字段，peer 写额外键不再 TypeError 崩溃全部 reader。
- **SEC-5（P1）** `ReplayLedger.claim(seq)` 执行前原子占步，闭环 `is_done→execute→mark_done` 并发双执行竞态。
- **SEC-6（P2）** `audit_log.record` 降为 debug（不泄露 detail）；新增 `query_disk(kind, since)` 读持久化 JSONL。
- **SEC-7（P2）** `agent_studio.run_graph` 守卫上游返回结构。
- **SEC-8（P2）** `browser._send_recv` 响应上限 16 MiB + 退避。
- **ARCH-1（P1）** `code_debug` 在点击前捕获 `before`，`assert_changed` 比对真实点击前/后帧。
- **ARCH-2（P2）** `autotest.verify` 容错 VLM 超时。
- **ARCH-3（P3）** planner guard 失败历史记录 `action_ok`。
- **PERF-1/2（P0）** `masker.mask` / `som.annotate` / `api.som_view` / `mlx.cluster_health` 经 `asyncio.to_thread` 下放，PIL 与文件锁不再阻塞事件循环。
- **PERF-3（P1）** `image_cache` 解码像素上限 192 MiB（按条目数 + 字节双重 LRU 驱逐），长会话不致 OOM。
- **PERF-4（P1）** `trajectory.DEFAULT_STEPS` 24 → 6（减少每次点击 RPC）。
- **PERF-5（P1）** `executor` 超时退避重试。
- **PERF-6（P2）** 三个缓存均用完整 sha1 hexdigest（原截断 → 脏结果碰撞风险）。
- **PERF-7（P2）** `vlm_cache.put` 不再缓存 `None`（解析失败）。
- **OPS-1（P0）** CLI 运维面：`metrics`、`audit query`、`cluster nodes`、`cluster health` 子命令；SIGTERM → 优雅 `close()`（注销节点 + 关闭适配器）。

**判定**：无 P0 阻断；屏障层安全前提成立；容错有界可恢复。剩余到达商用 GA 的缺口为运维级（Prometheus 端点、审计日志轮转、正式 SLO）——列为后续立项，非可用性/安全性硬阻塞。建议路径：当前版本标记 `v1.0-controlled` 面向受控内部生产；运维补齐后发 `v1.1-ga`。

### 审计 0905 —— GA 运维补齐（v1.1-ga）

六维评审的 4 项运维级缺口现已全部闭合：

- **GA-1 Prometheus 采集端点** —— 新增 `os_agent/prometheus.py`，将 `metrics_snapshot()` 转为 Prometheus 0.0.4 文本格式（计数器、直方图 `_bucket`/`_sum`/`_count`、缓存 gauge、熔断/集群状态 gauge）。零依赖 stdlib HTTP 服务。CLI：`fusion-osagent serve-metrics --host 127.0.0.1 --port 11571` 暴露 `GET /metrics`（issue#6：9100 保留给 fusion-supervisor）。指标名清洗（`.`/`-` → `_`）以符合 `[a-zA-Z_:][a-zA-Z0-9_:]*` 规则。
- **GA-2 审计日志轮转 + 留存** —— `AuditLog` 在活动 JSONL 超过 `rotate_max_bytes` 时轮转为 `.{时间戳}` 归档，并按文件数（`retention_files`）和天数（`retention_days`）裁剪归档。配置项：`OSA_AUDIT_ROTATE_MAX_BYTES`（默认 50 MB）、`OSA_AUDIT_RETENTION_FILES`（默认 10）、`OSA_AUDIT_RETENTION_DAYS`（默认 30）。轮转为尽力而为、fail-open。`0` 禁用对应约束。
- **GA-3 正式 SLO + 容量基线** —— `docs/SLO.md`：各阶段延迟目标（p50/p95/p99 + 硬上限）、错误预算（30 天 1%）、可用性信号、单节点容量基线（2 并发 VLM 推理、32 图像缓存条目、审计磁盘边界）、多节点扩缩上限、Prometheus 告警规则、运维手册。仅对已声明模型（MLX 上 Qwen2.5-VL-7B/32B 4-bit）有效。
- **GA-4 replay_recording 迁移至 claim** —— `replay_recording` 改用 `ReplayLedger.claim(seq)`（执行前原子抢占），与 `replay_script` 对齐。关闭 `is_done→execute→mark_done` 窗口下相同幂等键的并发重放重复执行变更型固定坐标步骤（重复点击/提交）的竞态。

四项均由 `tests/test_audit0905.py` 回归测试覆盖。

## 可靠性：`chat_json` 响应级重试

HTTP 层（`FusionMLXClient` + 熔断器）只重试传输故障。`MlxAdapter.chat_json`
现在对**不可解析的 VLM 回复**也做重试（fusion-core v0.16.0 `chat_json` 模式）：
一次非 JSON 回复不再是永久失败——最多重试 `OSA_CHAT_JSON_RETRIES` 次
（默认 2，`0` 关闭），每次失败记录 warning 日志。D5 fail-loud 契约保持不变：
耗尽后仍返回 `None`（绝不返回 `{}`），调用方继续把 `None` 视为推理失败。

## 回放崩溃证据：中断步骤外显

故障注入发现（方法学来自 arXiv 2611.23353 "Idempotency Is Not Recovery"）：
`ReplayLedger.claim(seq)` 与 `mark_done(seq)` 之间崩溃会在盘上留下
`in_progress` 记录，而此前加载器直接忽略——恢复的回放会**无声**重执行变异
步骤，尽管"该步骤可能已执行"的证据就在盘上。现在 `ReplayLedger` 将
claimed-but-never-done 的 seq 收进 `interrupted()`，两条回放路径都会大声
告警并写入 `report.meta["interrupted_seqs"]`。恢复语义不变（步骤仍会重执行
——ledger 无法知道效果是否已命中目标）；消除的只是"隐瞒"。

## 沙箱执行后端（issue #9）

`OSA_SANDBOX_MODE=host`（默认，使用宿主执行器）vs `OSA_SANDBOX_MODE=vm`（不可信任务）；后台输入等能力以 `capabilities()` 的实测元数据为准。
vm 模式把执行委托给 fusion-autotest VM fleet（issue #37，terminal-mac 模式）的一次性
macOS guest：guest 内助手负责截屏与输入，宿主指针、剪贴板、已登录会话对 agent 不可见。

- 策略钩子：`os_agent.sandbox.recommended_sandbox_mode(task_text)` 规则分类器——
  凭据/密钥/登录/剪贴板/支付信号建议默认 `vm`；显式 `OSA_SANDBOX_MODE` 覆盖。代码决策，不经模型。
- 能力上限（如实声明）：guest 无 AX 树（仅视觉轨道）、无宿主 app（`focus_app` 拒绝）、
  仅纵向滚动、无拟人光标路径（guest 无观察者）。guest 坐标即逻辑点（`scale_factor=1.0`）。
- 需已供给的 guest：`OSA_VM_NAME`（默认 `golden`），用 fusion-autotest `scripts/vm_spike.py`
  供给（一次性 guided golden prep：设置助手/自动登录/TCC——已记录的上游缺口）。

## 配置治理（issue #5）

API key 解析不再落在本仓。`OsaConfig.fusion_mlx_api_key` 改为一行委托
`fusion_core.config.client_key()`（配置治理 Phase 2.2，权威规范
`architecture/config-conventions.md`）：别名链 `FUSION_CLIENT_KEY` →
`FUSION_MLX_API_KEY` → `MLX_API_KEY`；dev 缺 key 返回 `""` + 警告；
`FUSION_PROFILE=prod` 缺 key 直接 `RuntimeError`。本地
`_resolve_mlx_api_key`（env + `~/.fusion-mlx/settings.json` 兜底）已删除，
`scripts/check-env.py` 对本仓 0 违规。

## Ubuntu 兼容性验证（issues #16–#18）

在 Ubuntu 26.04 / Python 3.13 上做兼容性验证（离线全量测试、CLI 冒烟、lint）：
代码在非 Darwin 平台保持平台中立（Quartz 惰性导入、`fcntl`/UDS 路径均可移植）。
验证暴露三处缺陷，已提单并修复：

- **#16 — `MlxAdapter.health()` 假阳性**：`FusionMLXClient.health()` 在端点
  不可达时返回 `False` 而非抛异常，适配器丢弃了该返回值，导致 mlx 挂掉时
  `fusion-osagent health` 仍报 `✅`。现改为透传布尔值，回归测试在
  `tests/test_audit0905.py`。
- **#17 — ruff >= 0.14 会格式化 Markdown 内代码块**：全新环境（未锁版本的
  `ruff>=0.6`）下 `ruff format --check .` 对 `AGENTS.md` 报需重排；已按新版
  风格重排示例代码块，新旧 ruff 均通过。
- **#18 — pytest-asyncio 弃用警告**：`pyproject.toml` 显式固定
  `asyncio_default_fixture_loop_scope = "function"`，提前对齐上游即将切换的默认值。

## 视频面：fusion-shm 帧总线（全双工 Phase 1）

`os_agent/epoch_gate.py` —— 执行终审栅栏（三道栅栏的第三道）：过期 epoch 丢弃、
更新的 epoch 隐式推进本地栅栏、HARD_ABORT 锁定 SUSPENDED 直至人工恢复、
STEER 只升代不挂起。

`os_agent/frame_bus.py` + `os_agent/frame_source.py` —— 可选传输
（`OSA_FRAME_BUS=1`，默认关闭）：把 fusion-executor 的 SCK 连续帧流
（executor#93）桥接进 fusion-shm 槽位 Arena（gateway#953，独立 `fusion-shm`
仓库）。每槽为 40 字节 `FB01` 头 + 原始 BGRA；EpochGate 的代数驱动环级失效，
STEER/HARD_ABORT 在传输层即拦下在途帧，读侧再丢弃低于当前代数的旧帧。
绑定或 TCC 失败时降级为禁用态 —— 旧截图路径始终保底。真机端到端采集
等空闲 GPU 窗口；单元套件（13 项）离线覆盖环回读写、epoch 栅栏、降级与
DesktopAgent 接线。

## 上游依赖

硬阻塞缺口以 issue 上报（不在本仓内补同源仓）：

- **E1** —— `fusion-executor` [#43](https://github.com/dahai80/fusion-executor/issues/43)：暴露 `scale_factor` / 能力查询。
- **E2** —— `fusion-executor` [#44](https://github.com/dahai80/fusion-executor/issues/44)：批量鼠标移动（waypoint 路径）GuiAction。
- **B2（客户端已交付）** —— `fusion-browser` [#12](https://github.com/dahai80/fusion-browser/issues/12) 已关闭，官方 `fusion-browser-client` 已接线。剩余协议阻塞：[#45](https://github.com/dahai80/fusion-browser/issues/45) 缺少 Python 滚动支持；[#46](https://github.com/dahai80/fusion-browser/issues/46) 缺少 viewport/capture 尺寸与明确的 CSS 页面坐标到截图坐标映射。#46 完成前，真实浏览器观测会降级，不伪造 L1 几何。
- **C1** —— `fusion-code` [#217](https://github.com/dahai80/fusion-code/issues/217)：稳定的视觉回喂协议（osagent 发 JSON，code 消费自动修复）。在此之前 `code_debug` 写本地报告 + 可选 `--visual-feedback` CLI 钩子。
- **AT1** —— `fusion-autotest` [#11](https://github.com/dahai80/fusion-autotest/issues/11)：单需求 VLM 断言模式（当前 `vlm` 断言整份 PRD；osagent 解析 `vlm_result.json` 缺陷）。
- **E3（已关闭）** —— `fusion-executor` [#87](https://github.com/dahai80/fusion-executor/issues/87)：后台写入 GuiAction（不移动宿主指针、不抢焦点）。PR #88（v0.2.34，pid 定向 click/type_text/key_press）+ C-13 pid 路径 NSRunningApplication 回退（PR #90，v0.2.35）已在本仓实机验收：bundle allowlist 开启下对非前台 TextEdit 后台输入成功，AX 回读校验通过，前台应用不变。
- **AT2** —— `fusion-autotest` [#71](https://github.com/dahai80/fusion-autotest/issues/71)：VM guest helper 能力扩展（guest AX 树读取、横向滚动、`focus_app`、per-guest `scale_factor`）。在扩展前 VM 轨道只能是纯视觉定位。
- **E4（已带 workaround）** —— `fusion-executor` [#102](https://github.com/dahai80/fusion-executor/issues/102)：GUI bundle 白名单（RUN-12）在 fe-pyo3 `PyExecutor` 客户端内强制执行，上游只提供全局 `disable_bundle_allowlist=True` 开关，没有按 bundle 扩展的接口。上游补齐 `extra_allowed_bundle_ids` 之前，osagent 提供 `OSA_EXECUTOR_DISABLE_BUNDLE_ALLOWLIST=1`（显式 opt-in，executor 侧审计记录），用于驱动额外系统应用（如系统设置）做 episode 采集。

### 全双工路线图依赖（2026-12-26 提交）

源自 `architecture/osagent-dual-1226.md`：在半双工开源模型上，以系统级解耦（感知 / 控制 / 推理 / 反馈四平面）复刻 Skydive 级全双工体验。以下均不阻塞离线测试，各自落地后在本仓接线。

| 平面 | Issue | 状态 |
| --- | --- | --- |
| 感知 | `fusion-executor` [#93](https://github.com/dahai80/fusion-executor/issues/93) | **已验收** —— SCK 连续帧实机验证（真实帧 + 脏区门控 + 1× 逻辑点）；与 #95 联动零自捕获闭环（捕获帧中 overlay 像素为 0） |
| 人工优先打断 | `fusion-executor` [#94](https://github.com/dahai80/fusion-executor/issues/94) | **已验收** —— 真实 CGEventTap 锁存双击 Esc / 30px 位移，本进程事件排除，仅显式 resume() 解除 |
| 反馈 | `fusion-executor` [#95](https://github.com/dahai80/fusion-executor/issues/95) | **已验收** —— helper 子进程 Overlay 渲染正常，不抢焦点，sharing state 0，clear_all() 同步销毁 |
| 语音 | `fusion-speech` [#16](https://github.com/dahai80/fusion-speech/issues/16) | **已验收** —— asr_partial + u64 epoch 标记 + played_ms/played_char_offset 对账（9/9 测试） |
| 推理 | `fusion-mlx` [#2101](https://github.com/dahai80/fusion-mlx/issues/2101) | 部分 —— 缺口 1+3 已由既有能力覆盖（token-prefix cache、`priority` 字段，见 #1705/#1748）；缺口 2 原地转向 epoch 取消在 PR [#2110](https://github.com/dahai80/fusion-mlx/pull/2110) |
| 编排 | `fusion-supervisor` [#238](https://github.com/dahai80/fusion-supervisor/issues/238) | **已验收** —— 随 v0.1.110（PR #239）落地：`[[workers]]` DAG、body 级就绪探针、RECYCLE_EXIT、防孤儿、内存租约；worker e2e 本机复跑 4/4 |
| 控制面 | `fusion-gateway` [#946](https://github.com/dahai80/fusion-gateway/issues/946) | **已验收** —— eventbus 随 gateway PR #947 落地（6/6 go 测试，15ms HARD_ABORT 预算，APPEND/乱序 STEER 回放场景） |
| 中断分类器 | `fusion-gateway` [#951](https://github.com/dahai80/fusion-gateway/issues/951) | 未完成 —— L0 回声门控、L1 带护栏快规则、L2 约束解码路由、L3 仲裁去重（为 #946 总线供信号） |
| 内存治理 + LAN 降级 | `fusion-gateway` [#952](https://github.com/dahai80/fusion-gateway/issues/952) | 未完成 —— 四档迟滞水位、影子路由、NEON JPEG 取帧、epoch 联动 RST_STREAM 取消、熔断器 |
| 共享内存传输 | `fusion-gateway` [#953](https://github.com/dahai80/fusion-gateway/issues/953) | **已验收** —— 独立 `fusion-shm` 仓库（v0.1.1，槽位 Arena + seqlock + TTL + PyO3 视图），G1 门禁本机通过（cargo 6 + pytest 13）；gateway 消费端 PR #960（`internal/media`，purego C ABI） |

本分支已落地的本地组件：代际取消令牌（`os_agent/interrupt.py`）、有界决策协议（`os_agent/decision.py`）、六钟延迟台账 + 安全门电池（`os_agent/benchmarks/`）、轨迹数据集 schema（`os_agent/trajectory_dataset.py`）、执行终审栅栏（`os_agent/epoch_gate.py`）、fusion-shm 视频面（`os_agent/frame_bus.py` + `os_agent/frame_source.py`，`OSA_FRAME_BUS=1` 开启）。Dexter-1-0.8B VLA 权重已下载并经上游 MLX server（`--device mlx`）托管：真机加载冒烟通过（fp16 加载、WS 会话生命周期、4 行动作块、单步推理约 109ms）。经原始策略 WS 探针跑 ScreenSpot（1159 样本，动作行按 [0,1] 解读）acc@0.10 = 3.7% —— 这是受协议限制的探针结果而非基准结论：策略的 fovea 通路依赖探针未模拟的回合状态，且上游仓库未提供 grounding 评测 harness（已向上游提 harness 请求：Steelman-Labs/dexter#71）。

## 许可证

Fusion 本地优先 Apple Silicon 生态的一部分。见仓库根目录。
