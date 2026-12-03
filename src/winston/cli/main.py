"""The winston command. Everything here goes through config and the control API, nothing
touches processes directly."""
import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import typer
from loguru import logger

from winston import __version__
from winston.cli.ext import _call, _ok, ext_app
from winston.config import data_dir, load, repo_root

app = typer.Typer(help="Winston, a self-hosted voice assistant.", no_args_is_help=True, add_completion=False)
config_app = typer.Typer(help="Inspect the configuration.")
ha_app = typer.Typer(help="Home Assistant integration.")
api_app = typer.Typer(help="The control API.")
app.add_typer(config_app, name="config")
app.add_typer(ha_app, name="ha")
app.add_typer(api_app, name="api")
app.add_typer(ext_app, name="ext")


def _quiet():
    logger.remove(); logger.add(sys.stderr, level="WARNING")


@app.command()
def version():
    print(__version__)


@app.command()
def init(force: bool = typer.Option(False, help="Overwrite existing files."),
         profile: str = typer.Option("nvidia-24gb", help="Hardware profile for the config; see --list."),
         list_profiles: bool = typer.Option(False, "--list", help="Show the profiles and exit.")):
    """Create the data directory from the examples (config for your hardware, persona, bundled voices)."""
    from winston.config.presets import PROFILES, profile as get_profile
    from winston.setup import make_data_dir
    if list_profiles:
        for p in PROFILES:
            print(f"{p['id']:<16} {p['title']}: {p['hint']}")
        return
    get_profile(profile)                           # fail early on a typo
    d = make_data_dir(profile, force)
    print(f"\ndata directory: {d}\nnext: edit {d / 'config.yaml'} and {d / '.env'}, then `winston up`")


setup_app = typer.Typer(help="Set up this computer: the data directory, what needs root, the service, the setup "
                             "link.")
app.add_typer(setup_app, name="setup")


@setup_app.callback(invoke_without_command=True)
def setup(ctx: typer.Context, yes: bool = typer.Option(False, "--yes", help="Yes to everything, the root steps too."),
          profile: str = typer.Option(None, help="Start from this profile instead of the one that suits this computer; "
                                                 "see `winston init --list`.")):
    """Set up this computer: the data directory (starting from the profile that suits it), what needs root, the
    service, and the setup link for the wizard, where the brain and voice are picked."""
    if ctx.invoked_subcommand:
        return
    from winston.setup import run
    _quiet()
    run(yes, profile)


@setup_app.command("system")
def setup_system(yes: bool = typer.Option(False, "--yes", help="Yes to every root step.")):
    """Install what the saved brain, voice and hearing need as root (Docker, NVIDIA's toolkit, Ollama), after
    picking one on the pages that this computer lacks. Settings are not touched."""
    from winston.setup import system
    _quiet()
    system(yes)


@setup_app.command("link")
def setup_link():
    """A new setup link, for another device to open the wizard while setup is not done; the one before stops working."""
    from winston.setup import link
    link()


@app.command()
def update(version: str = typer.Argument(None, help="This release instead of the latest, e.g. 0.2.0.")):
    """Install the latest release beside this one and restart the service. The data directory is not touched."""
    from winston.setup import update as run
    _quiet()
    run(version)


@app.command()
def uninstall(data: bool = typer.Option(False, "--data", help="The data directory too: config, memory, voices, logs."),
              yes: bool = typer.Option(False, "--yes", help="Do not ask first.")):
    """Remove the service and the code, keep the data directory, and list what stays with its size."""
    from winston.setup import uninstall as run
    _quiet()
    run(data, yes)


@app.command()
def up(host: str = typer.Option(None), port: int = typer.Option(None),
       no_start: bool = typer.Option(False, "--no-start", help="Run the control service without starting engines.")):
    """Run winstond: start the engines and the channels, serve the control API. Ctrl-C stops everything."""
    import socket

    import uvicorn
    from winston.api.app import create_app
    from winston.api import setup_link
    from winston.api.secrets import loopback
    from winston.setup import bundle_voices
    cfg = load()
    bundle_voices(data_dir(), print=lambda *a: None)
    # Until setup is done the wizard is served to another device with the setup link (docs/setup.md), so a
    # winstond that would listen on this computer alone listens on the network. Not when --host says where.
    opened = host is None and setup_link.active() and loopback(cfg.control.host)
    host, port = "0.0.0.0" if opened else host or cfg.control.host, port or cfg.control.port
    # Before anything starts: uvicorn binds after the lifespan has started the engines and extensions, and a
    # failed bind left that process running a second copy of every extension.
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
        except OSError:
            raise SystemExit(f"port {port} is in use: winstond is already running (`winston status`) or something "
                             f"else has it")
    application = create_app(cfg, autostart=not no_start)
    application.state.opened_for_setup = opened
    server = application.state.server = uvicorn.Server(uvicorn.Config(
        application, host=host, port=port, log_level="warning",
        timeout_graceful_shutdown=5))   # open SSE streams (status, live) would otherwise hold shutdown forever
    server.run()
    # Restart from the page (/api/restart): everything has stopped as on Ctrl-C; the same command again, in
    # this process, so a service or a terminal keeps it.
    if getattr(application.state, "restart", False):
        os.execv(sys.argv[0], sys.argv)


@app.command()
def status():
    """Engines, channel and GPU, from the running winstond."""
    s = _ok(_call("GET", "/api/status", timeout=10))
    icons = {"healthy": "●", "starting": "◐", "installing": "◐", "unhealthy": "◑", "stopped": "○", "error": "✕"}
    for e in s["engines"]:
        port = f":{e['port']}" if e["port"] else ""
        if e["state"] == "error":           # the reason is the point: on its own line, never cut
            print(f"  {icons['error']} {e['name']:<8} {e['state']:<10} {port}\n      {e['detail'] or 'no detail'}")
        else:
            print(f"  {icons.get(e['state'], '?')} {e['name']:<8} {e['state']:<10} {port:<6}  {e['detail']}")
    if g := s.get("gpu"):
        print(f"  ▮ gpu      {g['used_mb']} / {g['total_mb']} MB  {g['name']}")
    for x in s.get("extensions", []):
        icon = {"running": "●", "starting": "◐", "restarting": "◑", "failed": "✕"}.get(x["state"], "○")
        print(f"  {icon} {x['id']:<8} {x['state']:<10} extension  {x['detail']}")
    lock = _call("GET", "/api/lockdown")         # a winstond from before lockdown has none: nothing to say
    if lock.status_code == 200 and lock.json()["on"]:
        print(f"  ▲ {_lockdown_line(lock.json())}")


def _usd(x: float | None) -> str:
    return "-" if x is None else f"${x:.2f}" if x >= 0.01 or x == 0 else f"${x:.4f}"


@app.command(name="usage")
def usage_cmd():
    """This month's brain and hearing use: tokens, seconds heard, and what it cost where that is known."""
    u = _ok(_call("GET", "/api/usage", timeout=20))
    note = " (part estimated)" if u["estimated"] else ""
    budget = f" of a ${u['budget']:.2f} budget ({u['month'] / u['budget']:.0%})" if u["budget"] else ""
    print(f"  today {_usd(u['today'])}, this month {_usd(u['month'])}{budget}{note}")
    if u["unreported"]:
        print(f"  {u['unreported']} hosted calls said nothing of their cost")
    for r in u["rows"]:
        used = f"{r['secs'] / 60:.1f} min heard" if r["slot"] == "hearing" else \
            f"{r['tokens_in']:,} in ({r['cached']:,} cached), {r['tokens_out']:,} out"
        cost = {"local": "local", "unreported": "not reported"}.get(r["how"], _usd(r["cost"]) +
                                                                     (" est." if r["how"] == "estimated" else ""))
        print(f"  {r['slot']:<8} {r['model'][:40]:<40} {r['calls']:>5} calls  {used:<34} {cost}")
    if u["who"]:
        print("  by who asked: " + ", ".join(f"{w['who']} {w['calls']}" + (f" {_usd(w['cost'])}" if w["cost"] else "")
                                             for w in u["who"]))
    for a in u["accounts"]:
        left = f", {_usd(a['remaining'])} left of {_usd(a['limit'])}" if a["limit"] is not None else ""
        print(f"  {a['host']} account ({a['key_env']}): today {_usd(a['today'])}, this month {_usd(a['month'])} "
              f"(UTC){left}")


def _lockdown_line(s: dict) -> str:
    """'lockdown on since 20:14 (by cli)' or 'lockdown off'. An unreadable state file has no since."""
    if not s["on"]:
        return "lockdown off"
    at = f" since {time.strftime('%H:%M', time.localtime(s['since']))}" if s.get("since") else ""
    return f"lockdown on{at} (by {s['by']})"


@app.command()
def lockdown(to: str = typer.Argument(None, help="on or off; none prints whether it is on.")):
    """Lockdown for guests: actions asked in a room wait for your phone. Off here is at once."""
    if to is not None:
        if to not in ("on", "off"):
            print("on or off")
            raise typer.Exit(2)
        # On names the CLI as who did it; off without a channel is at once, as asked at the machine.
        _ok(_call("POST", "/api/lockdown", json={"on": True, "channel": "cli"} if to == "on" else {"on": False}))
    print(_lockdown_line(_ok(_call("GET", "/api/lockdown"))))


@app.command()
def restart(name: str):
    """Restart one engine or channel."""
    print(_ok(_call("POST", f"/api/engines/{name}/restart")))


@app.command()
def down():
    """Stop every engine and channel (winstond keeps serving)."""
    print(_ok(_call("POST", "/api/engines/stop_all", timeout=120)))


@app.command()
def talk(message: list[str] = typer.Argument(None, help="Messages to send; none means interactive.")):
    """Chat with the assistant in text, same brain and tools as voice."""
    from winston.channels.text import run
    _quiet()
    asyncio.run(run(load(), message or None))


@app.command()
def announce(text: str = typer.Argument(..., help="What the assistant says."),
             context: list[str] = typer.Option(None, "--context", "-c",
                                               help="key=value details kept for follow-up questions; repeatable.")):
    """Make the assistant say something on its own: chime and speech on connected speakers, Discord per config."""
    ctx = dict(kv.split("=", 1) for kv in context or [] if "=" in kv)
    d = _ok(_call("POST", "/api/announce", json={"text": text, "context": ctx, "source": "cli"}, timeout=10))
    where = [f"{d['spoken_on']} speaker(s)"] if d["spoken_on"] else []
    where += ["Discord"] if d["discord"] else []
    print(f"announced on {', '.join(where)}" if where else
          "delivered nowhere: no speaker connected" + (" (quiet hours)" if d["quiet"] else "") + " and Discord off")


@app.command()
def memory():
    """Show what the assistant remembers, as it goes into the prompt. Edit the files to change it."""
    from winston.core.memory import prompt_block, vault
    cfg = load()
    print(prompt_block(cfg) or "Nothing remembered yet.")
    print(f"\n({vault(cfg)})")


turns_app = typer.Typer(help="The turn record: each spoken turn with its audio (logging.turns), and its marks.",
                        invoke_without_command=True, no_args_is_help=False)
app.add_typer(turns_app, name="turns")


def _turn_line(t: dict) -> str:
    from datetime import datetime
    tools = ", ".join(c["name"].split("__")[-1] for c in t["tools"])
    mark = f"  [{t['mark']['kind']}]" if t.get("mark") else ""
    return (f"{datetime.fromtimestamp(t['ts']):%H:%M:%S}  {t['id']}  {t['channel']:<9} {t['start']:<9} {t['outcome']:<13} "
            f"{t['heard']!r}" + (f" [{tools}]" if tools else "") + (f" -> {t['said']!r}" if t["said"] else "") + mark)


@turns_app.callback()
def turns_list(ctx: typer.Context,
               day: str = typer.Option(None, help="The day to show, YYYY-MM-DD; the newest when left out."),
               last: int = typer.Option(30, help="How many of the day's turns, newest last.")):
    """Each spoken turn of a day: what was heard, what he did and said, and any mark."""
    if ctx.invoked_subcommand:
        return
    from winston.core.turns import TurnStore
    store = TurnStore(load())
    if not store.enabled:
        print("Turns are not being kept (logging.turns.enabled is off).")
    days = store.days()
    day = day or (days[0] if days else None)
    rows = store.day(day) if day else []
    if not rows:
        print(f"No turns{f' on {day}' if day else ''} in {store.root}."); return
    for t in rows[-last:]:
        print(_turn_line(t))
    print(f"\n{len(rows)} turns on {day}; other days: {', '.join(d for d in days if d != day)[:200] or 'none'}")


@turns_app.command("mark")
def turns_mark(turn_id: str,
               kind: str = typer.Argument(..., help="misheard | not_addressed | wrong_action | too_slow"),
               said: str = typer.Option(None, help="What you actually said."),
               wanted: str = typer.Option(None, help="What should have happened."),
               expect: list[str] = typer.Option(None, help="A tool it should call (substring, a|b for either)."),
               forbid: list[str] = typer.Option(None, help="A tool it must not call (substring)."),
               note: str = typer.Option(None)):
    """Mark a turn as a mistake; it is kept until unmarked and replayed by `winston check turns`."""
    from winston.core.turns import TurnStore
    try:
        t = TurnStore(load()).mark(turn_id, kind, said=said, wanted=wanted, expect=expect, forbid=forbid, note=note,
                                   by="cli")
    except (KeyError, ValueError) as e:
        print(e.args[0] if e.args else e); raise typer.Exit(1)
    print(_turn_line(t))


@turns_app.command("unmark")
def turns_unmark(turn_id: str):
    """Take a turn's mark off; it is then removed with its day."""
    from winston.core.turns import TurnStore
    try:
        found = TurnStore(load()).unmark(turn_id)
    except ValueError as e:
        print(e); raise typer.Exit(1)
    print("unmarked" if found else f"turn {turn_id} has no mark")


@turns_app.command("marked")
def turns_marked():
    """Every marked turn, oldest first."""
    from winston.core.turns import TurnStore
    rows = TurnStore(load()).marked()
    for t in rows:
        print(f"{t['day']}  {_turn_line(t)}")
    print(f"{len(rows)} marked")


diary_app = typer.Typer(help="Winston's diary: a few lines about each day, written from the turn record.",
                        invoke_without_command=True, no_args_is_help=False)
app.add_typer(diary_app, name="diary")


@diary_app.callback()
def diary_list(day: str = typer.Option(None, help="Show a specific day's entry, YYYY-MM-DD."),
               last: int = typer.Option(7, help="How many recent entries to show.")):
    """Show diary entries."""
    from winston.core.diary import Diary
    cfg = load()
    diary = Diary(cfg)
    if day:
        text = diary.entry(day)
        if not text:
            print(f"No diary entry for {day}."); return
        print(f"\n{day}\n{'=' * len(day)}\n{text}")
    else:
        entries = diary.entries(last)
        if not entries:
            print("No diary entries yet."); return
        for d, text in reversed(entries):
            print(f"\n{d}\n{'=' * len(d)}\n{text}")
    print()


@diary_app.command("write")
def diary_write(day: str = typer.Option(None, help="The day to write, YYYY-MM-DD; yesterday when left out.")):
    """Write a diary entry for a day (needs the LLM engine running)."""
    import asyncio
    from datetime import date as d, timedelta as td
    from winston.core.diary import Diary
    cfg = load()
    diary = Diary(cfg)
    target = day or (d.today() - td(1)).isoformat()

    async def run():
        text = await diary.write(target)
        if text:
            print(f"\n{target}\n{'=' * len(target)}\n{text}\n")
        else:
            print(f"No turns on {target} to write about.")
    asyncio.run(run())


@diary_app.command("pending")
def diary_pending():
    """Write entries for any recent days that have turns but no entry yet."""
    import asyncio
    from winston.core.diary import Diary
    cfg = load()
    diary = Diary(cfg)
    missing = diary.days_without()
    if not missing:
        print("All recent days have entries."); return
    print(f"Writing entries for: {', '.join(missing)}")

    async def run():
        await diary.write_pending()
    asyncio.run(run())
    print("Done.")


@app.command()
def check(which: str = typer.Argument("all", help="unit | ui | m0 | m1 | m2 | brain | clone | turns | all"),
          with_: Path = typer.Option(None, "--with", help="turns: a config file laid over the config, a candidate "
                                                            "setup to score"),
          phrases: Path = typer.Option(None, "--phrases", help="turns: typed requests to score (YAML) instead of "
                                                               "the marked turns"),
          runs: int = typer.Option(1, "--runs", help="turns --phrases: runs per request")):
    """Run the checks: unit needs nothing, ui a built web UI (a throwaway winstond on a copy of data/),
    the milestones need the engines up."""
    tests = repo_root() / "tests"
    unit = sorted(tests.glob("*_cases.py")) + [tests / "profiles_load.py", repo_root() / "sdk" / "tests" / "sdk_cases.py"]
    builtin = sorted(p.name.removesuffix("_test.py") for p in (repo_root() / "src" / "winston" / "extensions").glob("*_test.py"))
    # each file is a step of its own, so one failing does not hide the rest
    unit_steps = {t.name: [sys.executable, str(t)] for t in unit} | \
        {f"{name}_test.py": [sys.executable, "-m", "winston.cli.main", "ext", "test", name]
         for name in builtin} | \
        {"computer cases.py": ["uv", "run", "--project", str(repo_root() / "computer"), "python",
                               str(repo_root() / "computer" / "tests" / "cases.py")]}   # its own environment
    plan = {"unit": unit_steps,
            "ui": ["pnpm", "--dir", str(repo_root() / "web"), "smoke"],
            "m0": ["bash", str(tests / "m0_tool_call.sh")],
            "m1": [sys.executable, str(tests / "m1_ha.py")],
            "m2": [sys.executable, str(tests / "m2_components.py")],
            "brain": [sys.executable, str(tests / "brain_trials.py")],
            "clone": [sys.executable, str(tests / "clone_voice_headless.py")],
            "turns": [sys.executable, str(tests / "turns_check.py"), *(["--with", str(with_)] if with_ else []),
                      *(["--phrases", str(phrases.resolve()), "--runs", str(runs)] if phrases else [])]}
    # brain and turns are comparisons and clone takes a minute and a half; they run on purpose
    names = [n for n in plan if n not in ("brain", "clone", "turns")] if which == "all" else [which]
    failed = []
    # every check's temporary files, and those of what it starts, in one folder removed afterwards:
    # /tmp is often memory, and a check that forgets its own (or is stopped halfway) leaves nothing
    tmp = tempfile.mkdtemp(prefix="winston-check-")
    try:
        for n in names:
            print(f"\n=== {n}")
            for step, cmd in (plan[n] if n == "unit" else {n: plan[n]}).items():
                if subprocess.run(cmd, cwd=repo_root(), check=False, env={**os.environ, "TMPDIR": tmp}).returncode:
                    failed.append(step)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if failed:
        print(f"\nFAILED: {failed}"); raise typer.Exit(1)
    print("\nall passed")


@config_app.command("path")
def config_path():
    print(data_dir() / "config.yaml")


@config_app.command("show")
def config_show():
    import yaml
    print(yaml.safe_dump(load().model_dump(mode="json", exclude_none=True), sort_keys=False))


@config_app.command("schema")
def config_schema():
    import json
    from winston.config.schema import WinstonConfig
    print(json.dumps(WinstonConfig.model_json_schema(), indent=2))


@api_app.command("schema")
def api_schema():
    """Print the OpenAPI description of winstond (the web client is generated from it)."""
    import json
    from winston.api.app import openapi_spec
    print(json.dumps(openapi_spec(), indent=2))


@ha_app.command("ping")
def ha_ping():
    from winston.providers.home_assistant import HomeAssistant
    print(asyncio.run(HomeAssistant(load()).ping()))


@ha_app.command("expose")
def ha_expose(list_only: bool = typer.Option(False, "--list", help="Show the plan and what is exposed, change nothing."),
              yes: bool = typer.Option(False, "--yes", "-y", help="Un-expose what is not on the list without asking.")):
    """Make Home Assistant's Assist exposure match the list in config (Save on the page does the same).
    Adds aliases, never renames; aliases are removed only by a save that drops them. Asks first when that
    un-exposes something, which another Winston or Home Assistant itself may have exposed."""
    from winston.providers.home_assistant import HomeAssistant

    ha = HomeAssistant(load())

    async def run():
        p, snap = await ha.plan()
        if snap.errors:
            print("Home Assistant refused:", "; ".join(snap.errors))
        for eid in p.skipped:
            print(f"skip       {eid} (Home Assistant does not know it)")
        for eid in p.no_registry:
            print(f"no aliases {eid} (not in Home Assistant's entity registry)")
        if p.auto_expose_off:
            print("turn off   Home Assistant's auto-expose for Assist")
        for eid in p.expose:
            print(f"expose     {eid}")
        for eid in p.unexpose:
            print(f"un-expose  {eid}")
        for eid, add in p.aliases_add.items():
            print(f"aliases    {eid} + {', '.join(add)}")
        if p.empty:
            print("in sync: nothing to change")
        if list_only or p.empty:
            print(f"exposed ({len(snap.exposed or ())}):")
            for eid in sorted(snap.exposed or ()):
                print("  ", eid)
            return 0
        if p.unexpose and not yes and not typer.confirm(
                f"Un-expose {len(p.unexpose)} not on this list? Another Winston, or Home Assistant itself, may have "
                f"exposed them, and its own Assist loses them too"):
            print("nothing changed")
            return 1
        r = await ha.apply()
        if r.error:
            print("not applied:", r.error)
            return 1
        print(f"applied: exposed {len(r.exposed)}, un-exposed {len(r.unexposed)}, "
              f"aliases added on {len(r.aliases_added)} entities")
        return 0

    raise typer.Exit(asyncio.run(run()))


if __name__ == "__main__":
    app()
