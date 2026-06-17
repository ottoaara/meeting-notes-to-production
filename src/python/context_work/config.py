import json
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
CONFIG_PATH = PROJECT_ROOT / ".agent_config.json"


def load_agent_config() -> dict:
    if not CONFIG_PATH.exists():
        raise FileNotFoundError(
            f"No agent config at {CONFIG_PATH}. Run: python -m context_work setup"
        )
    return json.loads(CONFIG_PATH.read_text())


def save_agent_config(agent_id: str, env_id: str) -> None:
    CONFIG_PATH.write_text(json.dumps({"agent_id": agent_id, "env_id": env_id}, indent=2))
    print(f"Config saved: {CONFIG_PATH}")
