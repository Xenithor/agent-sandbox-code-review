from pathlib import Path
from string import Template

PROMPT_DIR = Path(__file__).resolve().parent

ACTIVE = {
    "system": "v1",
    "reviewer": "v6",
    "verifier": "v1",
    "summarizer": "v1",
    "judge": "v1",
}

SCENES = {
    "reviewer": {"first": "v1", "retry": "v1"},
}


def load(role, version=None):
    version = version or ACTIVE[role]
    path = PROMPT_DIR / f"{role}_{version}.txt"
    if not path.exists():
        raise FileNotFoundError(f"提示模板不存在：{path.name}")
    return path.read_text(encoding="utf-8")


def render(role, version=None, **variables):
    return Template(load(role, version)).substitute(**variables)


def versions(role):
    return sorted(p.stem.split("_", 1)[1] for p in PROMPT_DIR.glob(f"{role}_v*.txt"))


def active_versions():
    scenes = {f"{role}_scene_{name}": v
              for role, names in SCENES.items() for name, v in names.items()}
    return {**ACTIVE, **scenes}
