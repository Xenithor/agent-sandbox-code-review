import json
from pathlib import Path


def read_settings(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def resolve_endpoint(settings_path, env):
    settings = read_settings(settings_path)
    hosts = settings.get("hosts")
    return hosts[env]["url"]


def build_client_map(settings_path, envs):
    return {env: resolve_endpoint(settings_path, env) for env in envs}
