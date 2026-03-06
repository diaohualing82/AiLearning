"""Configuration loader for YouTube Channel Monitor."""

import os
import yaml
from pathlib import Path

DEFAULT_CONFIG_PATH = Path(__file__).parent / "config.yaml"


def load_config(config_path: str = None) -> dict:
    """Load and validate configuration from YAML file."""
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH

    if not path.exists():
        raise FileNotFoundError(
            f"Config file not found: {path}\n"
            "Please copy config.yaml and fill in your API keys."
        )

    with open(path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    # Expand ~ in output_dir
    config["output_dir"] = str(Path(config.get("output_dir", "~/youtube_monitor_reports")).expanduser())

    # Expand temp audio dir
    config.setdefault("transcript", {})
    config["transcript"].setdefault("temp_audio_dir", "/tmp/youtube_monitor_audio")
    config["transcript"].setdefault("max_chars_for_summary", 12000)

    config.setdefault("fetch", {})
    config["fetch"].setdefault("days_back", 1)
    config["fetch"].setdefault("max_videos_per_channel", 20)

    config.setdefault("schedule_time", "08:00")
    config.setdefault("language", "zh")
    config.setdefault("summary_language", "zh")

    # Ensure output directory exists
    Path(config["output_dir"]).mkdir(parents=True, exist_ok=True)
    Path(config["transcript"]["temp_audio_dir"]).mkdir(parents=True, exist_ok=True)

    return config


def get_api_key(config: dict, key_name: str) -> str:
    """Get API key from config, with env variable override."""
    env_map = {
        "deepseek_api_key": "DEEPSEEK_API_KEY",
        "gemini_api_key": "GEMINI_API_KEY",
        "volc_access_key": "VOLC_ACCESSKEY",
        "volc_secret_key": "VOLC_SECRETKEY",
        "volc_app_id": "VOLC_APP_ID",
    }
    # Environment variable takes precedence
    env_var = env_map.get(key_name)
    if env_var and os.environ.get(env_var):
        return os.environ[env_var]
    return config.get("apis", {}).get(key_name, "")
