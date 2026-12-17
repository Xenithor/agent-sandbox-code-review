"""agent-console：给任意 Python Agent 项目加事件记录、回放与本地网页控制台。

零外部依赖，只用标准库（sqlite3 + http.server）。
"""

from .trace import EventStore, Tracer

__all__ = ["EventStore", "Tracer"]
__version__ = "0.1.0"
