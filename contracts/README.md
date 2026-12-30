---
doc_id: fusion-osagent/voice-contracts
product: fusion-osagent
class: app
entry: developer
doc_type: guide
title: { zh: "fusion-desk 语音事件契约", en: "fusion-desk voice event contracts" }
audience: engineer
status: stable
version: 1.1.5
updated: 2026-12-30
owner: "@dahai"
source_of_truth:
  - contracts/README.md
---

# fusion-desk voice event contracts

Single source of truth for the six voice-control events shared by
fusion-speech, fusion-osagent, and fusion-desk:

`user.input` / `control.preempt` / `os.action` / `os.overlay` /
`safety.approval_required` / `vla.correction_captured`

- Python models: `os_agent/voice_events.py` (pydantic v2, `extra=forbid`, frozen)
- JSON Schema (Draft 2020-12) for Rust/TS/Go codegen:
  `fusion-desk-events.v1.schema.json`
- Epoch semantics: `plan_epoch` / `new_plan_epoch` follow the fence in
  `os_agent/epoch_gate.py` (contract also in fusion-gateway#946)

## Regenerate

```bash
python scripts/export_voice_contracts.py
```

CI runs the same script with `--check`; a schema that does not match the
models fails the build. Update models first, regenerate, commit both.
