---
doc_id: fusion-osagent/config-reference
product: fusion-osagent
class: app
entry: developer
doc_type: config-reference
title: { zh: "fusion-osagent 配置参考", en: "fusion-osagent config reference" }
audience: engineer
status: draft
version: 1.1.4
updated: 2026-12-23
owner: "@dahai"
source_of_truth:
  - README.md
  - os_agent/config.py
---

# 配置参考 / Config Reference

配置以 env 驱动的 `OsaConfig`（`os_agent/config.py`）为单点；API key 解析委托 fusion-core（config Phase 2.2，issue #5）。

## 模式与环境

| 变量 | 说明 |
|------|------|
| `OSA_STUB_MODE` | `1` = stub 模式：完全离线，截图为 1x1 占位图，跳过集群接线 |
| `FUSION_PROFILE` | `prod` 时缺 API key 直接 RuntimeError；dev 缺 key 为空串 + warning |
| `OSA_RUN_INTEGRATION` | `1` 才运行 `integration` 标记测试（需 TCC 授权 + 已加载 VL 模型的 fusion-mlx） |

## API key 解析链（fusion-core 单点）

`FUSION_CLIENT_KEY` → `FUSION_MLX_API_KEY` → `MLX_API_KEY`；本仓不再读取 `~/.fusion-mlx/settings.json` 回退（已在 issue #5 中删除）。

## 感知与动作

| 变量 | 默认 | 说明 |
|------|------|------|
| `OSA_INSPECT_TIMEOUT_MS` | 15000 | AX 遍历超时（ms），防止 AX 卡死 |
| `OSA_SNAPSHOT_TTL_L1_L2` | 15 | 协议/AX 观测与元素目标有效期（秒），过期必须重观测 |
| `OSA_SNAPSHOT_TTL_L3` | 5 | 视觉观测与元素目标有效期（秒），过期必须重观测 |
| `OSA_ASSERT_DIFF_THRESHOLD` | 0.002 | 动作后帧断言的像素 diff 阈值 |
| `OSA_PLANNER_MAX_HEAL_CYCLES` | 4 | 自愈循环上限 |
| `OSA_TRAJECTORY_SEED` | None | 拟人轨迹随机种子（默认按目标随机；设为固定值可复现轨迹） |
| `OSA_APPROVAL_SECRET` | 空 | HMAC 外部提交审批密钥；为空时所有外部提交均拒绝。不会写入日志或审计 |
| `OSA_EXTERNAL_COMMIT_ALLOWLIST` | 空 | 逗号分隔、大小写归一的外部提交 verb allowlist；默认空列表。`UNKNOWN` 不因加入 allowlist 而可执行 |
| `OSA_TRANSACTION_JOURNAL_PATH` | `~/.fusion-osagent/transactions/actions.json` | 持久事务账本；记录动作状态、请求安全摘要与结果，不保存原始输入文本、密钥或签名。路径不可用时写操作 fail closed |
| `OSA_BROWSER_SOCK` | `~/.fusion-browser/fb.sock` | fusion-browser UDS 路径；官方 `fusion-browser-client` 使用 |
| `OSA_BROWSER_TOKEN` | 空 | fusion-browser 认证 token；不会写入日志。`browser:` 任务优先走协议观测，失败时记录降级后回到桌面 |

## 审计与报告

| 变量 | 默认 | 说明 |
|------|------|------|
| `OSA_AUDIT_PATH` | 见 `os_agent/config.py` | 审计日志路径 |
| `OSA_AUDIT_ROTATE_MAX_BYTES` | 50 MB | 审计轮转大小阈值 |
| `OSA_AUDIT_RETENTION_FILES` | 10 | 保留的轮转文件数 |
| `OSA_AUDIT_RETENTION_DAYS` | — | 按天保留 |
| `OSA_REPORT_ROOT` | — | 报告写入白名单根目录（拒绝路径穿越） |

## 集群与熔断

| 变量 | 说明 |
|------|------|
| `OSA_AGENT_ID` | 集群内节点名 |
| `OSA_CLUSTER_DIR` | 集群状态目录重定位；stub 模式跳过集群接线 |
| `OSA_BREAKER_*` | MLX 熔断器旋钮（半开探测等，全部 env 可调）；DOWN 状态的 mlx 由熔断器短路 |
| `OSA_CHAT_JSON_RETRIES` | 2 | `chat_json` 对不可解析 VLM 回复的响应级重试次数（`0` 关闭；耗尽仍返回 `None`，D5 fail-loud 契约不变） |
| `OSA_SANDBOX_MODE` | `host`（默认，宿主执行器）或 `vm`（隔离沙箱：一次性 guest，宿主指针/剪贴板不暴露；仅视觉轨道、无宿主 app、仅纵向滚动；issue #9）。后台输入、guest AX 和幂等支持以 `DesktopAgent.capabilities()` 实测为准，不从模式名称推断 |
| `OSA_VM_NAME` | vm 模式使用的 guest 名（fleet 内，默认 `golden`） |

### 沙箱策略（issue #9）

`os_agent.sandbox.recommended_sandbox_mode(task_text)` 按规则分类任务文本：命中凭据/密钥/登录/剪贴板/支付等信号 → 建议 `vm`；否则 `host`。该建议作为默认模式，显式 `OSA_SANDBOX_MODE` 覆盖之。

## 端口

| 端口 | 用途 |
|------|------|
| 11571 | `serve-metrics` HTTP `/metrics`（默认；issue #6 由 9100 迁移） |
| 11434 | fusion-mlx 推理（上游） |

vm 模式不经端口：执行委托给 fusion-autotest VM fleet 的 guest 邮箱协议（进程内）。

端口登记见工作区 `architecture/port-registry.yaml`。
