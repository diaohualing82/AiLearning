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
    config["output_dir"] = str(
        Path(config.get("output_dir", "~/youtube_monitor_reports")).expanduser()
    )

    # Expand temp audio dir
    config.setdefault("transcript", {})
    config["transcript"].setdefault("temp_audio_dir", "/tmp/youtube_monitor_audio")
    config["transcript"].setdefault("max_chars_for_summary", 12000)
    config["transcript"].setdefault("funasr_enabled", True)
    config["transcript"].setdefault("funasr_model", "paraformer-zh")
    config["transcript"].setdefault("funasr_punc_model", "ct-punc")
    config["transcript"].setdefault("funasr_vad_model", "fsmn-vad")
    config["transcript"].setdefault("funasr_device", "auto")
    config["transcript"].setdefault("funasr_batch_size_s", 8)
    config["transcript"].setdefault("funasr_use_itn", True)
    config["transcript"].setdefault("funasr_merge_vad", True)

    config.setdefault("fetch", {})
    config["fetch"].setdefault("days_back", 1)
    config["fetch"].setdefault("max_videos_per_channel", 20)
    config["fetch"].setdefault("retry_non_success", True)
    config["fetch"].setdefault("retry_statuses", ["no_content", "failed"])

    config.setdefault("schedule_time", "08:00")
    config.setdefault("language", "zh")
    config.setdefault("summary_language", "zh")
    config.setdefault("apis", {})
    config["apis"].setdefault("bailian_asr_model", "paraformer-realtime-v2")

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
        "bailian_api_key": "DASHSCOPE_API_KEY",
    }
    # Environment variable takes precedence
    env_var = env_map.get(key_name)
    if env_var and os.environ.get(env_var):
        return os.environ[env_var]
    return config.get("apis", {}).get(key_name, "")
