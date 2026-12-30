"""fusion-osagent CLI: preflight + one-shot actions + ops surface.

Subcommands:
  preflight        software self-check (pattern migrated from fusion-robot d1_preflight)
  screenshot       capture one frame, write png to --out
  click            click at (x,y) logical points
  health           ping mlx + executor + browser (aggregate)
  metrics          dump metrics_snapshot() as JSON (counters/histograms/breaker/cluster)
  audit query      query the persisted audit JSONL (--kind, --since, --last)
  cluster nodes    list live osagent nodes in the fleet registry
  cluster health   show cluster-level mlx health (aggregate failures, open?)
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import platform
import signal
import sys
from pathlib import Path

from fusion_core import get_logger

from os_agent.api import DesktopAgent
from os_agent.config import OsaConfig

log = get_logger("os_agent.cli")


async def _mlx_health_ping(cfg: OsaConfig) -> bool:
    """E2: live mlx health check for the (otherwise synchronous) preflight."""
    from os_agent.adapters.mlx import MlxAdapter

    mlx = MlxAdapter(cfg)
    try:
        return await mlx.health()
    finally:
        await mlx.close()


def preflight() -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))
        mark = "✅" if ok else "❌"
        print(f"{mark} {name}: {detail[:200]}")

    try:
        import fusion_core

        check("fusion-core import", True, getattr(fusion_core, "__file__", "?"))
    except Exception as e:
        check("fusion-core import", False, str(e))

    try:
        import fusion_executor  # noqa: F401

        check("fusion-executor import", True, getattr(fusion_executor, "__file__", "ok"))
    except Exception as e:
        check("fusion-executor import", False, str(e))

    sock = Path(OsaConfig().executor_sock)
    check("executor sock path", True, str(sock))

    mlx_url = OsaConfig().fusion_mlx_url
    check("fusion-mlx url", True, mlx_url)

    model = OsaConfig().fast_model
    check("fast model", True, model)

    cache = Path.home() / ".fusion-mlx" / "models"
    check("mlx model cache dir", cache.is_dir(), str(cache))

    # E2: a path/url string check always reports ✅ even when mlx is down, so
    # ops pass preflight and only discover the breakage when every click fails.
    # Actually ping the mlx health endpoint so a stopped engine fails loudly.
    try:
        mlx_ok = asyncio.run(_mlx_health_ping(OsaConfig()))
        check(
            "fusion-mlx reachable (health ping)", mlx_ok, mlx_url if mlx_ok else "health ping failed — is mlx running?"
        )
    except Exception as e:
        check("fusion-mlx reachable (health ping)", False, str(e))

    ok_count = sum(1 for _, ok, _ in results if ok)
    fail = len(results) - ok_count
    print(f"\n{'=' * 50}\npreflight: {ok_count} ok / {fail} fail / {len(results)} total")
    return 0 if fail == 0 else 1


def _install_sigterm_close(agent: DesktopAgent) -> None:
    """P1 fix: wire SIGTERM → graceful close so a killed agent deregisters
    from the fleet registry and closes adapters instead of leaving stale
    nodes + leaked UDS sessions."""
    loop = asyncio.get_event_loop()

    def _handler(*_):
        log.warning("SIGTERM received — graceful close")
        asyncio.create_task(agent.close())

    try:
        loop.add_signal_handler(signal.SIGTERM, _handler)
    except (NotImplementedError, RuntimeError):
        # add_signal_handler unavailable (e.g. non-main thread / Windows)
        signal.signal(signal.SIGTERM, lambda *_: None)


async def _screenshot(out: str, stub: bool) -> int:
    cfg = OsaConfig(stub_mode=stub)
    agent = DesktopAgent(cfg)
    _install_sigterm_close(agent)
    try:
        shot = await agent.screenshot()
        if not shot.png_b64:
            print("screenshot: no image returned")
            return 1
        Path(out).write_bytes(base64.b64decode(shot.png_b64))
        print(f"screenshot: wrote {out} ({shot.width}x{shot.height} scale={shot.scale_factor})")
        return 0
    finally:
        await agent.close()


async def _click(x: float, y: float, stub: bool) -> int:
    cfg = OsaConfig(stub_mode=stub)
    agent = DesktopAgent(cfg)
    _install_sigterm_close(agent)
    try:
        res = await agent.click(x, y)
        print(f"click: ok={res.ok} latency={res.latency_ms}ms err={res.error}")
        return 0 if res.ok else 1
    finally:
        await agent.close()


async def _health(stub: bool) -> int:
    cfg = OsaConfig(stub_mode=stub)
    agent = DesktopAgent(cfg)
    try:
        results = await agent.health()
        for name, ok in results.items():
            if name == "ok":
                continue
            print(f"{name} health: {'✅' if ok else '❌'}")
        print(f"overall: {'✅' if results['ok'] else '❌'}")
        return 0 if results["ok"] else 1
    finally:
        await agent.close()


async def _metrics(stub: bool) -> int:
    # metrics are meaningful in stub too (counters/histograms populate in any
    # run); but a fresh agent has no activity — still emit the schema so an
    # exporter can discover the shape.
    cfg = OsaConfig(stub_mode=stub)
    agent = DesktopAgent(cfg)
    try:
        print(json.dumps(agent.metrics_snapshot(), ensure_ascii=False, indent=2, default=str))
        return 0
    finally:
        await agent.close()


def _audit_query(kind: str | None, since: float | None, last: int | None, path: str | None) -> int:
    from os_agent.audit_log import AuditLog, default_path

    audit_path = path or default_path()
    if not Path(audit_path).is_file():
        print(f"audit: no persisted log at {audit_path} (set OSA_AUDIT_PATH to enable persistence)")
        return 1
    # query_disk reads the persisted JSONL (query() is in-memory only).
    audit = AuditLog(path=audit_path)
    entries = [
        {"ts": e.ts, "agent_id": e.agent_id, "kind": e.kind, "detail": e.detail}
        for e in audit.query_disk(kind=kind, since=since)
    ]
    if last:
        entries = entries[-last:]
    print(json.dumps(entries, ensure_ascii=False, indent=2, default=str))
    print(f"audit: {len(entries)} record(s) from {audit_path}")
    return 0


async def _cluster_nodes() -> int:
    from os_agent.coordination import NodeRegistry

    reg = NodeRegistry()
    nodes = reg.live_nodes()
    out = [
        {
            "node_id": n.node_id,
            "started_at": n.started_at,
            "last_heartbeat": n.last_heartbeat,
            "meta": n.meta,
        }
        for n in nodes
    ]
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    print(f"cluster: {len(nodes)} live node(s)")
    return 0


async def _cluster_health() -> int:
    from os_agent.coordination import build_cluster_health

    ch = build_cluster_health()
    try:
        snap = ch.snapshot()
    except OSError as e:
        print(f"cluster health: read failed: {e}")
        return 1
    print(json.dumps(snap, ensure_ascii=False, indent=2, default=str))
    return 0


async def _serve_metrics(host: str, port: int, stub: bool) -> int:
    # GA ops gap 1: long-running Prometheus scrape endpoint. A real scrape needs
    # a persistent agent that accumulates counters across decide/action cycles;
    # a fresh agent per request would always read zero. Build one agent, then
    # serve /metrics from it until killed.
    from os_agent.prometheus import serve_metrics

    try:
        import setproctitle

        setproctitle.setproctitle(f"fusion-osagent serve-metrics :{port}")
    except Exception:
        pass

    cfg = OsaConfig(stub_mode=stub)
    agent = DesktopAgent(cfg)
    _install_sigterm_close(agent)
    try:
        await serve_metrics(agent, host=host, port=port)
        return 0
    finally:
        await agent.close()


def _benchmark_run(tasks: str, repeats: int, output: str) -> int:
    from os_agent import __version__
    from os_agent.benchmarks.runner import BenchmarkFingerprint, load_tasks, run_suite
    from os_agent.benchmarks.stub import StubBenchmarkRunner

    suite = load_tasks(tasks)
    fingerprint = BenchmarkFingerprint(
        runtime="stub",
        model="deterministic-stub",
        hardware=f"{platform.system()} {platform.machine()}",
        extra={"osagent_version": __version__},
    )
    report = asyncio.run(run_suite(suite, StubBenchmarkRunner(), repeats=repeats, fingerprint=fingerprint))
    destination = Path(output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(report.to_json() + "\n")
    log.info(
        "benchmark report written output=%s attempts=%d successes=%d", destination, report.attempts, report.successes
    )
    print(report.to_json())
    return 0


def _benchmark_compare(before: str, after: str, output: str, comparison_kind: str, bootstrap_samples: int) -> int:
    from os_agent.benchmarks.compare import compare_reports, load_report, write_comparison

    report = compare_reports(
        load_report(before),
        load_report(after),
        comparison_kind=comparison_kind,
        bootstrap_samples=bootstrap_samples,
    )
    write_comparison(report, output)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


def _main_display_wh() -> list[int]:
    try:
        import Quartz

        b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        return [int(b.size.width), int(b.size.height)]
    except ImportError:
        raise SystemExit("record requires macOS (Quartz) for display size and event tap") from None


def _screen_capture() -> str | None:
    import base64
    import subprocess
    import tempfile

    try:
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            path = tmp.name
        subprocess.run(
            ["screencapture", "-x", "-t", "jpg", path],
            check=True,
            capture_output=True,
            timeout=10,
        )
        return base64.b64encode(Path(path).read_bytes()).decode()
    except (subprocess.SubprocessError, OSError) as e:
        log.warning("screen capture failed: %s", e)
        return None
    finally:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass


def _record(task: str, out: str, source_wh_arg: str | None) -> int:
    import threading

    from os_agent.record_session import record_session
    from os_agent.recorder import CGEventTapSource

    if source_wh_arg:
        w, h = source_wh_arg.lower().split("x")
        source_wh = [int(w), int(h)]
    else:
        source_wh = _main_display_wh()
    cfg = OsaConfig()
    source = CGEventTapSource(scale_factor=cfg.scale_factor)
    result: dict = {}
    error: list[Exception] = []

    def worker() -> None:
        try:
            result.update(
                record_session(
                    source,
                    capture=_screen_capture,
                    task=task,
                    out_root=out,
                    source_wh=source_wh,
                )
            )
        except Exception as e:  # pragma: no cover - surfaced via join
            error.append(e)

    log.info("recording task=%r to %s (Ctrl+C or SIGTERM to stop and export)", task, out)
    stop_flag = threading.Event()

    def _request_stop(_sig=None, _frm=None) -> None:
        if stop_flag.is_set():
            return
        stop_flag.set()
        log.info("stop requested — flushing recording")
        source.stop()

    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    t = threading.Thread(target=worker, name="osa-record", daemon=True)
    t.start()
    while t.is_alive():
        t.join(timeout=0.5)
    if error:
        raise error[0]
    print(json.dumps({"episodes": result.get("episodes", 0), "out": out}))
    return 0


def _capture_script(task: str, script_path: str, out: str, source_wh_arg: str | None, stub: bool) -> int:
    import asyncio

    from os_agent.config import OsaConfig
    from os_agent.episode_capture import capture_script_episodes
    from os_agent.translator import Translator

    if source_wh_arg:
        w, h = source_wh_arg.lower().split("x")
        source_wh = [int(w), int(h)]
    else:
        try:
            source_wh = _main_display_wh()
        except SystemExit as e:
            log.error("capture-script needs a display size: %s", e)
            print(json.dumps({"error": str(e)}))
            return 1
    try:
        script = Translator.load(script_path)
    except (OSError, ValueError, KeyError) as e:
        log.error("cannot load script: %s (%s)", script_path, e)
        print(json.dumps({"error": f"cannot load script: {e}"}))
        return 1
    cfg = OsaConfig(stub_mode=stub)

    async def _run() -> dict:
        agent = DesktopAgent(cfg)
        try:
            capture = None if stub else _screen_capture
            return await capture_script_episodes(
                agent,
                script,
                capture=capture,
                task=task,
                out_root=out,
                source_wh=source_wh,
            )
        finally:
            await agent.close()

    summary = asyncio.run(_run())
    print(json.dumps({"episodes": summary["episodes"], "out": out}))
    return 0


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="fusion-osagent", description="Desktop Embodied AI barrier layer")
    ap.add_argument("--stub", action="store_true", help="use stub adapters (offline)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("preflight", help="software self-check")
    p_shot = sub.add_parser("screenshot", help="capture one frame")
    p_shot.add_argument("--out", default="osa_screenshot.png")
    p_click = sub.add_parser("click", help="click at logical point (x,y)")
    p_click.add_argument("x", type=float)
    p_click.add_argument("y", type=float)
    sub.add_parser("health", help="ping mlx + executor + browser (aggregate)")
    sub.add_parser("metrics", help="dump metrics snapshot as JSON")
    p_audit = sub.add_parser("audit", help="query the audit trail")
    p_audit_sub = p_audit.add_subparsers(dest="audit_cmd", required=True)
    p_q = p_audit_sub.add_parser("query", help="query persisted audit JSONL")
    p_q.add_argument("--kind", default=None, help="filter by kind (decide/action/assert/heal/replay)")
    p_q.add_argument("--since", type=float, default=None, help="unix timestamp lower bound")
    p_q.add_argument("--last", type=int, default=None, help="only the last N records")
    p_q.add_argument("--path", default=None, help="audit JSONL path (default OSA_AUDIT_PATH)")
    p_cluster = sub.add_parser("cluster", help="fleet coordination")
    p_cluster_sub = p_cluster.add_subparsers(dest="cluster_cmd", required=True)
    p_cluster_sub.add_parser("nodes", help="list live osagent nodes")
    p_cluster_sub.add_parser("health", help="cluster-level mlx health")
    p_rec = sub.add_parser("record", help="record GUI events into fusion-vla training episodes")
    p_rec.add_argument("--task", required=True, help="instruction describing the recorded task")
    p_rec.add_argument("--out", required=True, help="output directory (recording.json, frames/, episodes.jsonl)")
    p_rec.add_argument(
        "--source-wh",
        default=None,
        help="logical screen size WxH (default: main display size)",
    )
    p_cap = sub.add_parser("capture-script", help="run a semantic script and export pointer episodes")
    p_cap.add_argument("--task", required=True, help="instruction describing the scripted task")
    p_cap.add_argument("--script", required=True, help="semantic script JSON path (Script.save output)")
    p_cap.add_argument("--out", required=True, help="output directory (recording.json, frames/, episodes.jsonl)")
    p_cap.add_argument(
        "--source-wh",
        default=None,
        help="logical screen size WxH (default: main display size)",
    )
    p_voice = sub.add_parser(
        "serve-voice", help="run the voice control-plane UDS service (review-1230)"
    )
    p_voice.add_argument("--socket", required=True, help="UDS socket path to listen on")
    p_serve = sub.add_parser("serve-metrics", help="run a Prometheus scrape endpoint (/metrics)")
    p_serve.add_argument("--host", default="127.0.0.1", help="bind host (default localhost)")
    p_serve.add_argument(
        "--port",
        type=int,
        default=11571,
        help="bind port (default 11571, issue#6: 9100 reserved for fusion-supervisor)",
    )
    p_benchmark = sub.add_parser("benchmark", help="run reproducible task suites")
    p_benchmark_sub = p_benchmark.add_subparsers(dest="benchmark_cmd", required=True)
    p_benchmark_run = p_benchmark_sub.add_parser("run", help="run the deterministic offline suite")
    p_benchmark_run.add_argument("--tasks", required=True, help="task suite JSON path")
    p_benchmark_run.add_argument("--repeats", type=int, default=3, help="attempts per task")
    p_benchmark_run.add_argument("--output", required=True, help="benchmark report JSON path")
    p_benchmark_compare = p_benchmark_sub.add_parser("compare", help="compare paired benchmark reports")
    p_benchmark_compare.add_argument("--before", required=True, help="baseline report JSON path")
    p_benchmark_compare.add_argument("--after", required=True, help="candidate report JSON path")
    p_benchmark_compare.add_argument("--output", required=True, help="comparison report JSON path")
    p_benchmark_compare.add_argument(
        "--comparison-kind",
        choices=("same_model_runtime_change", "same_runtime_model_change"),
        default="same_model_runtime_change",
    )
    p_benchmark_compare.add_argument("--bootstrap-samples", type=int, default=10000)
    args = ap.parse_args(argv)

    if args.cmd == "preflight":
        sys.exit(preflight())
    if args.cmd == "screenshot":
        sys.exit(asyncio.run(_screenshot(args.out, args.stub)))
    if args.cmd == "click":
        sys.exit(asyncio.run(_click(args.x, args.y, args.stub)))
    if args.cmd == "health":
        sys.exit(asyncio.run(_health(args.stub)))
    if args.cmd == "metrics":
        sys.exit(asyncio.run(_metrics(args.stub)))
    if args.cmd == "audit":
        if args.audit_cmd == "query":
            sys.exit(_audit_query(args.kind, args.since, args.last, args.path))
    if args.cmd == "cluster":
        if args.cluster_cmd == "nodes":
            sys.exit(asyncio.run(_cluster_nodes()))
        if args.cluster_cmd == "health":
            sys.exit(asyncio.run(_cluster_health()))
    if args.cmd == "benchmark":
        if args.benchmark_cmd == "run":
            sys.exit(_benchmark_run(args.tasks, args.repeats, args.output))
        if args.benchmark_cmd == "compare":
            sys.exit(
                _benchmark_compare(
                    args.before,
                    args.after,
                    args.output,
                    args.comparison_kind,
                    args.bootstrap_samples,
                )
            )
    if args.cmd == "record":
        sys.exit(_record(args.task, args.out, args.source_wh))
    if args.cmd == "capture-script":
        sys.exit(_capture_script(args.task, args.script, args.out, args.source_wh, args.stub))
    if args.cmd == "serve-voice":
        from os_agent.serve_voice import run_serve_voice

        sys.exit(asyncio.run(run_serve_voice(args.socket, stub=args.stub)))
    if args.cmd == "serve-metrics":
        sys.exit(asyncio.run(_serve_metrics(args.host, args.port, args.stub)))


if __name__ == "__main__":
    main()
