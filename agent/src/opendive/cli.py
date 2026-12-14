"""Typer CLI (`opendive`) for diagnostics, running instructions, and local microbenchmarks."""

from __future__ import annotations

import asyncio
import os
import statistics
import time
from pathlib import Path
from typing import Literal

import httpx
import typer
from rich.console import Console
from rich.table import Table

from opendive.host_client import (
    DEFAULT_SOCKET_PATH,
    HostClientError,
    UnixSocketHostClient,
)
from opendive.loop import AgentLoop, LoopConfig
from opendive.providers.ax_grounder import AXGrounder
from opendive.providers.local_vlm import (
    DEFAULT_LOCAL_BASE_URL,
    DEFAULT_LOCAL_MODEL,
    LocalVLMProvider,
    is_mlx_vlm_available,
)
from opendive.providers.remote_vlm import RemoteVLMProvider
from opendive.safety import SafetyGate
from opendive.schema import (
    Action,
    AXElement,
    AXSnapshot,
    ClickAction,
    HotkeyAction,
    Rect,
    SafetyVerdict,
    StepTelemetry,
    TypeTextAction,
)
from opendive.traces import DEFAULT_TRACES_DIR, TraceRecorder, summarize_traces
from opendive.voice import VoiceSession

app = typer.Typer(
    name="opendive",
    help="OpenDive — hybrid System 1 (AX) + System 2 (Local/Remote VLM) macOS GUI agent.",
    no_args_is_help=True,
)
console = Console()


async def _check_http_server(url: str, timeout: float = 1.0) -> tuple[bool, str]:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
            if resp.status_code < 500:
                return True, f"reachable (HTTP {resp.status_code})"
            return False, f"HTTP {resp.status_code}"
    except Exception as exc:
        return False, f"unreachable ({type(exc).__name__})"


async def _run_doctor(socket_path: str) -> None:
    table = Table(title="OpenDive Doctor", show_lines=False)
    table.add_column("Component", style="bold cyan")
    table.add_column("Status")
    table.add_column("Details")

    # 1. Host Unix socket
    client = UnixSocketHostClient(socket_path=socket_path, timeout=1.5)
    try:
        pong = await client.ping()
        perms = await client.permissions()
        table.add_row(
            "Host Socket",
            "[green]OK[/green]",
            f"{socket_path} | ping={pong} | perms={perms}",
        )
    except HostClientError as exc:
        table.add_row("Host Socket", "[yellow]OFFLINE[/yellow]", str(exc))
    finally:
        await client.close()

    # 2. Remote API keys
    for env_var, label in (
        ("OPENAI_API_KEY", "OpenAI API"),
        ("ANTHROPIC_API_KEY", "Anthropic API"),
        ("GEMINI_API_KEY", "Gemini API"),
    ):
        val = os.environ.get(env_var)
        if val:
            table.add_row(
                label, "[green]CONFIGURED[/green]", f"{env_var} set (len={len(val)})"
            )
        else:
            table.add_row(label, "[dim]NOT SET[/dim]", f"{env_var} not set")

    # 3. Local OpenAI-compatible VLM servers
    local_endpoints = [
        ("mlx_vlm.server", "http://localhost:8080/v1/models"),
        ("Ollama", "http://localhost:11434/v1/models"),
    ]
    if DEFAULT_LOCAL_BASE_URL not in (
        "http://localhost:8080/v1",
        "http://localhost:11434/v1",
    ):
        local_endpoints.insert(
            0,
            ("OPENDIVE_LOCAL_VLM_URL", f"{DEFAULT_LOCAL_BASE_URL.rstrip('/')}/models"),
        )

    results = await asyncio.gather(
        *(_check_http_server(url) for _, url in local_endpoints)
    )
    for (name, url), (ok, detail) in zip(local_endpoints, results, strict=True):
        status = "[green]UP[/green]" if ok else "[dim]DOWN[/dim]"
        table.add_row(f"Local Server ({name})", status, f"{url} — {detail}")

    # 4. mlx_vlm Python package
    mlx_ok = is_mlx_vlm_available()
    table.add_row(
        "mlx_vlm (in-process)",
        "[green]INSTALLED[/green]" if mlx_ok else "[dim]NOT INSTALLED[/dim]",
        "Ready for in-process Apple Silicon VLM"
        if mlx_ok
        else "Install with `uv sync --extra mlx`",
    )

    console.print(table)


@app.command()
def doctor(
    socket: str = typer.Option(
        DEFAULT_SOCKET_PATH, "--socket", help="Path to opendive-host Unix socket."
    ),
) -> None:
    """Check host socket, remote API keys, local VLM servers, and mlx_vlm availability."""
    asyncio.run(_run_doctor(socket))


@app.command()
def run(
    instruction: str = typer.Argument(
        ..., help="Natural-language GUI instruction to execute."
    ),
    mode: Literal["ax", "local", "remote", "hybrid"] = typer.Option(
        "local",
        "--mode",
        help="Execution mode: ax | local | remote | hybrid (default: local/offline).",
    ),
    allow_cloud: bool = typer.Option(
        False,
        "--allow-cloud",
        help="Explicit opt-in required before sending screen/AX context to a remote VLM.",
    ),
    dry_run: bool = typer.Option(
        True,
        "--dry-run/--live-input",
        help="Preview with overlays only (default); pass --live-input to inject CGEvents.",
    ),
    max_steps: int = typer.Option(
        8, "--max-steps", min=1, max=50, help="Maximum agent steps."
    ),
    socket: str = typer.Option(
        DEFAULT_SOCKET_PATH, "--socket", help="Path to opendive-host Unix socket."
    ),
    local_url: str = typer.Option(
        DEFAULT_LOCAL_BASE_URL, "--local-url", help="Local OpenAI-compatible VLM URL."
    ),
    local_model: str = typer.Option(
        DEFAULT_LOCAL_MODEL, "--local-model", help="Local VLM model name."
    ),
    record_traces: bool = typer.Option(
        False,
        "--record-traces",
        help="Opt-in: append sanitized JSONL run traces under ~/.opendive/traces/.",
    ),
) -> None:
    """Run a GUI instruction through the hybrid System 1 + System 2 agent loop."""

    async def _exec() -> None:
        host = UnixSocketHostClient(socket_path=socket)
        local_vlm = LocalVLMProvider(
            transport="openai_server", model=local_model, base_url=local_url
        )
        remote_vlm = RemoteVLMProvider()
        remote_provider = (
            remote_vlm if (allow_cloud and remote_vlm.is_configured) else None
        )
        if mode == "remote" and not allow_cloud:
            console.print(
                "[red]Refusing cloud egress without explicit --allow-cloud flag.[/red]"
            )
            raise typer.Exit(code=2)

        def _confirm(action: Action, verdict: SafetyVerdict) -> bool:
            console.print(
                f"[bold yellow]Safety confirmation required:[/bold yellow] {verdict.reason}"
            )
            console.print(f"  Action: {action.model_dump(exclude_none=True)}")
            return typer.confirm("Proceed?", default=False)

        step_actions: list[tuple[StepTelemetry, Action]] = []

        def _on_step(tel: StepTelemetry, action: Action) -> None:
            step_actions.append((tel, action))
            console.print(
                f"[cyan]Step {tel.step}[/cyan] [{tel.grounding_source}] {tel.provider} "
                f"-> [bold]{action.type}[/bold] ({tel.latency_ms:.2f}ms, safety={tel.safety_decision})"
            )

        loop = AgentLoop(
            host,
            local_vlm=local_vlm if mode in ("local", "hybrid") else None,
            remote_vlm=remote_provider if mode in ("remote", "hybrid") else None,
            config=LoopConfig(mode=mode, max_steps=max_steps, dry_run=dry_run),
            confirm_callback=_confirm,
            on_step=_on_step,
        )
        t0 = time.perf_counter()
        try:
            result = await loop.run(instruction)
        except HostClientError as exc:
            console.print(f"[bold red]Host error:[/bold red] {exc}")
            raise typer.Exit(code=1) from exc
        finally:
            await host.close()

        if record_traces:
            rec = TraceRecorder()
            rec.record_run(
                instruction,
                result,
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
                step_actions=step_actions,
            )
            console.print(f"[dim]Trace saved -> {rec.path}[/dim]")

        if result.completed:
            console.print(f"[bold green]Completed:[/bold green] {result.final_summary}")
        else:
            console.print(
                f"[bold yellow]Stopped:[/bold yellow] {result.aborted_reason}"
            )
            raise typer.Exit(code=1)

    asyncio.run(_exec())


def _build_synthetic_snapshot(num_elements: int = 60) -> AXSnapshot:
    elements: list[AXElement] = [
        AXElement(
            id="btn_save",
            role="AXButton",
            title="Save Changes",
            frame=Rect(x=1200, y=80, width=110, height=32),
        ),
        AXElement(
            id="btn_settings",
            role="AXButton",
            title="Settings",
            description="Open application settings",
            frame=Rect(x=40, y=820, width=90, height=30),
        ),
        AXElement(
            id="btn_delete",
            role="AXButton",
            title="Delete Project",
            frame=Rect(x=1100, y=600, width=130, height=32),
        ),
        AXElement(
            id="btn_send",
            role="AXButton",
            title="Send Message",
            frame=Rect(x=1250, y=830, width=120, height=34),
        ),
        AXElement(
            id="field_search",
            role="AXSearchField",
            title="Search",
            description="Search files and symbols",
            frame=Rect(x=500, y=40, width=320, height=28),
        ),
        AXElement(
            id="tab_network",
            role="AXTab",
            title="Network",
            frame=Rect(x=240, y=90, width=80, height=26),
        ),
    ]
    for i in range(len(elements), num_elements):
        elements.append(
            AXElement(
                id=f"el_{i}",
                role="AXButton" if i % 3 == 0 else "AXStaticText",
                title=f"Workspace Item {i}",
                description=f"Secondary toolbar control {i}",
                frame=Rect(
                    x=float((i * 47) % 1300),
                    y=float((i * 31) % 820),
                    width=100.0,
                    height=28.0,
                ),
            )
        )
    return AXSnapshot(
        app_name="BenchmarkApp",
        window_title="Main Workspace",
        screen_width=1440.0,
        screen_height=900.0,
        elements=elements,
    )


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, int(round((pct / 100.0) * (len(sorted_vals) - 1))))
    return sorted_vals[idx]


@app.command()
def bench(
    iterations: int = typer.Option(
        1000, "--iterations", min=50, max=50000, help="Benchmark iterations per suite."
    ),
    elements: int = typer.Option(
        60,
        "--elements",
        min=10,
        max=500,
        help="Number of AX elements in synthetic tree.",
    ),
) -> None:
    """Run synthetic AX grounding and SafetyGate microbenchmarks and print p50/p95 latency."""
    snapshot = _build_synthetic_snapshot(num_elements=elements)
    grounder = AXGrounder()
    gate = SafetyGate()

    queries = [
        "Save Changes",
        "Settings button",
        "Search field",
        "Network tab",
        "Workspace Item 42",
    ]

    # Warmup
    for q in queries:
        grounder.ground_sync(q, snapshot)

    ax_latencies_ms: list[float] = []
    for i in range(iterations):
        q = queries[i % len(queries)]
        t0 = time.perf_counter()
        grounder.ground_sync(q, snapshot)
        ax_latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    sample_actions: list[Action] = [
        ClickAction(x=1255, y=96, target_label="Save Changes"),
        ClickAction(x=1165, y=616, target_label="Delete Project"),
        ClickAction(x=1310, y=847, target_label="Send Message"),
        HotkeyAction(keys=["cmd", "backspace"]),
        TypeTextAction(text="echo hello", submit=True),
    ]

    for act in sample_actions:
        gate.evaluate(act, snapshot)

    safety_latencies_ms: list[float] = []
    for i in range(iterations):
        act = sample_actions[i % len(sample_actions)]
        t0 = time.perf_counter()
        gate.evaluate(act, snapshot)
        safety_latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    ax_sorted = sorted(ax_latencies_ms)
    safety_sorted = sorted(safety_latencies_ms)

    table = Table(
        title=f"OpenDive Local Microbenchmarks ({iterations} iters, {elements} AX elements)"
    )
    table.add_column("Benchmark", style="bold cyan")
    table.add_column("p50 (ms)", justify="right")
    table.add_column("p95 (ms)", justify="right")
    table.add_column("mean (ms)", justify="right")
    table.add_column("Budget", justify="right")

    ax_p50 = _percentile(ax_sorted, 50)
    ax_p95 = _percentile(ax_sorted, 95)
    ax_mean = statistics.fmean(ax_sorted)
    table.add_row(
        "AXGrounder.ground_sync",
        f"{ax_p50:.4f}",
        f"{ax_p95:.4f}",
        f"{ax_mean:.4f}",
        "[green]< 1.0 ms[/green]" if ax_p95 < 1.0 else "[yellow]>= 1.0 ms[/yellow]",
    )

    s_p50 = _percentile(safety_sorted, 50)
    s_p95 = _percentile(safety_sorted, 95)
    s_mean = statistics.fmean(safety_sorted)
    table.add_row(
        "SafetyGate.evaluate",
        f"{s_p50:.4f}",
        f"{s_p95:.4f}",
        f"{s_mean:.4f}",
        "[green]< 1.0 ms[/green]" if s_p95 < 1.0 else "[yellow]>= 1.0 ms[/yellow]",
    )

    console.print(table)


@app.command()
def listen(
    mode: Literal["ax", "local", "remote", "hybrid"] = typer.Option(
        "local",
        "--mode",
        help="Execution mode for spoken commands (default: local/offline).",
    ),
    allow_cloud: bool = typer.Option(
        False,
        "--allow-cloud",
        help="Explicit opt-in required before sending screen/AX context to a remote VLM.",
    ),
    dry_run: bool = typer.Option(
        True,
        "--dry-run/--live-input",
        help="Preview with overlays only (default); pass --live-input to inject CGEvents.",
    ),
    socket: str = typer.Option(
        DEFAULT_SOCKET_PATH, "--socket", help="Path to opendive-host Unix socket."
    ),
    local_base_url: str = typer.Option(
        DEFAULT_LOCAL_BASE_URL, "--local-base-url", help="Local VLM base URL."
    ),
    local_model: str = typer.Option(
        DEFAULT_LOCAL_MODEL, "--local-model", help="Local VLM model name."
    ),
    record_traces: bool = typer.Option(
        False,
        "--record-traces",
        help="Opt-in: append sanitized JSONL run traces under ~/.opendive/traces/.",
    ),
) -> None:
    """Start live on-device voice listening with AX biasing and two-stage barge-in."""

    async def _listen_async() -> None:
        host = UnixSocketHostClient(socket_path=socket)
        local_vlm = (
            LocalVLMProvider(
                transport="openai_server", base_url=local_base_url, model=local_model
            )
            if mode in ("local", "hybrid")
            else None
        )
        remote_candidate = RemoteVLMProvider()
        remote_vlm = (
            remote_candidate
            if (
                allow_cloud
                and mode in ("remote", "hybrid")
                and remote_candidate.is_configured
            )
            else None
        )
        if mode == "remote" and not allow_cloud:
            console.print(
                "[red]Refusing cloud egress without explicit --allow-cloud flag.[/red]"
            )
            raise typer.Exit(code=2)
        loop = AgentLoop(
            host,
            local_vlm=local_vlm,
            remote_vlm=remote_vlm,
            config=LoopConfig(
                mode=mode,
                dry_run=dry_run,
                check_voice_barge_in=True,
            ),
        )
        session = VoiceSession(
            host,
            loop,
            on_partial=lambda text: console.print(f"[dim]… {text}[/dim]"),
            on_utterance=lambda text: console.print(f"[bold cyan]▶ {text}[/bold cyan]"),
            on_result=lambda _text, res: console.print(
                f"[green]✓ {res.final_summary}[/green]"
                if res.completed
                else f"[yellow]■ {res.aborted_reason}[/yellow]"
            ),
        )
        console.print(
            f"[bold green]Listening via opendive-host[/bold green] (mode={mode}, dry_run={dry_run}). Press Ctrl+C to stop."
        )
        try:
            await session.run_forever()
        finally:
            await host.close()

    try:
        asyncio.run(_listen_async())
    except KeyboardInterrupt:
        console.print("\n[dim]Stopped listening.[/dim]")
    except HostClientError as exc:
        console.print(f"[red]Host connection error:[/red] {exc}")
        raise typer.Exit(code=1) from exc


@app.command()
def traces(
    path: Path | None = typer.Argument(
        None,
        help="Optional path to a specific JSONL trace file (defaults to latest under ~/.opendive/traces).",
    ),
) -> None:
    """Summarize sanitized local run traces (completion, overrides, barge-ins, rejections)."""
    target = path
    if target is None:
        files = sorted(DEFAULT_TRACES_DIR.glob("*/*.jsonl"))
        if not files:
            console.print(
                f"[dim]No traces found under {DEFAULT_TRACES_DIR}. Run with --record-traces to capture.[/dim]"
            )
            return
        target = files[-1]

    stats = summarize_traces(target)
    table = Table(title=f"OpenDive Trace Summary — {target.name}")
    table.add_column("Metric", style="bold cyan")
    table.add_column("Value", justify="right")
    table.add_row("Total runs", str(stats["total_runs"]))
    table.add_row("Completed", str(stats["completed"]))
    table.add_row("Human overrides", str(stats["human_overrides"]))
    table.add_row("Voice barge-ins", str(stats["voice_barge_ins"]))
    table.add_row("Host rejections", str(stats["host_rejections"]))
    table.add_row("Median elapsed (ms)", f"{stats['median_elapsed_ms']:.2f}")
    console.print(table)
