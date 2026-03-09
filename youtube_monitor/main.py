#!/usr/bin/env python3
"""
YouTube Channel Monitor — CLI Entry Point

Usage:
  python main.py add <URL> [--name <name>]   Add a channel to monitor
  python main.py remove <URL>                Remove a channel
  python main.py list                        List all channels
  python main.py run                         Run pipeline now (manual)
  python main.py start                       Start daily scheduler (daemon)
  python main.py config                      Show current configuration
  python main.py web                         Start web GUI server
"""

import logging
import sys
from pathlib import Path

# Ensure the module's directory is on sys.path
sys.path.insert(0, str(Path(__file__).parent))

import click
from config import load_config
import database as db

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


@click.group()
@click.option("--config", "config_path", default=None, help="Path to config.yaml")
@click.pass_context
def cli(ctx, config_path):
    """YouTube Channel Monitor — monitor channels and generate daily DOCX reports."""
    ctx.ensure_object(dict)
    try:
        cfg = load_config(config_path)
        ctx.obj["config"] = cfg
    except FileNotFoundError as e:
        click.echo(f"ERROR: {e}", err=True)
        sys.exit(1)

    # Initialize DB on every command
    db.init_db()


@cli.command()
@click.argument("url")
@click.option("--name", "-n", default=None, help="Display name for the channel")
@click.pass_context
def add(ctx, url, name):
    """Add a YouTube channel to monitor.

    URL examples:
      https://www.youtube.com/@channelname
      https://www.youtube.com/channel/UCxxxxxxx
    """
    if not name:
        # Derive name from URL
        name = url.rstrip("/").split("/")[-1].lstrip("@")

    try:
        channel_id = db.add_channel(name=name, url=url)
        click.echo(f"✓ Added channel '{name}' (id={channel_id})")
        click.echo(f"  URL: {url}")
    except Exception as e:
        if "UNIQUE constraint" in str(e):
            click.echo(f"Channel already exists: {url}", err=True)
        else:
            click.echo(f"ERROR: {e}", err=True)
        sys.exit(1)


@cli.command()
@click.argument("url")
@click.pass_context
def remove(ctx, url):
    """Remove a channel from monitoring (disables it)."""
    removed = db.remove_channel(url)
    if removed:
        click.echo(f"✓ Removed channel: {url}")
    else:
        click.echo(f"Channel not found: {url}", err=True)
        sys.exit(1)


@cli.command("list")
@click.pass_context
def list_channels(ctx):
    """List all monitored channels."""
    channels = db.list_channels()
    if not channels:
        click.echo("No channels configured. Use 'python main.py add <url>' to add one.")
        return

    click.echo(f"\n{'ID':<4} {'Status':<8} {'Name':<30} {'URL'}")
    click.echo("-" * 80)
    for ch in channels:
        status = "ACTIVE" if ch["enabled"] else "disabled"
        click.echo(f"{ch['id']:<4} {status:<8} {ch['name']:<30} {ch['channel_url']}")
    click.echo()


@cli.command()
@click.pass_context
def run(ctx):
    """Run the monitoring pipeline now (manual trigger)."""
    config = ctx.obj["config"]
    click.echo("Starting pipeline...\n")
    from scheduler import run_pipeline
    run_pipeline(config)
    click.echo("\nDone.")


@cli.command()
@click.pass_context
def start(ctx):
    """Start the daily scheduler (blocking — keep terminal open)."""
    config = ctx.obj["config"]
    schedule_time = config.get("schedule_time", "08:00")
    click.echo(f"Starting scheduler. Daily run at {schedule_time} (Asia/Shanghai).")
    click.echo("Press Ctrl+C to stop.\n")
    from scheduler import start_scheduler
    start_scheduler(config)


@cli.command("config")
@click.pass_context
def show_config(ctx):
    """Show current configuration (masks API keys)."""
    import yaml
    config = ctx.obj["config"]

    # Mask sensitive keys
    display = dict(config)
    apis = dict(display.get("apis", {}))
    for key in apis:
        if apis[key]:
            apis[key] = apis[key][:6] + "..." + apis[key][-4:] if len(apis[key]) > 10 else "****"
    display["apis"] = apis

    click.echo(yaml.dump(display, default_flow_style=False, allow_unicode=True))


@cli.command()
@click.option("--host", default="127.0.0.1", help="Host to bind (use 0.0.0.0 for LAN access)")
@click.option("--port", default=8080, help="Port to listen on")
@click.option("--open-browser", is_flag=True, default=True, help="Open browser automatically")
@click.pass_context
def web(ctx, host, port, open_browser):
    """Start the Web GUI server and open in browser.

    Access the dashboard at: http://localhost:8080
    """
    import threading
    import webbrowser
    import time

    try:
        import uvicorn
    except ImportError:
        click.echo("ERROR: uvicorn not installed. Run: pip install uvicorn", err=True)
        sys.exit(1)

    url = f"http://{'localhost' if host == '127.0.0.1' else host}:{port}"
    click.echo(f"Starting Web GUI...")
    click.echo(f"  Dashboard: {url}")
    click.echo("  Press Ctrl+C to stop.\n")

    if open_browser:
        def _open():
            time.sleep(1.5)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()

    uvicorn.run(
        "web_server:app",
        host=host,
        port=port,
        log_level="warning",
    )


if __name__ == "__main__":
    cli()
