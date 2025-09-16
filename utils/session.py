import os
import json
from typing import Any, Dict, Optional

USE_REDIS = os.getenv("USE_REDIS", "false").lower() == "true"
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

class InMemorySession:
    def __init__(self):
        self._store: Dict[str, Dict[str, Any]] = {}

    async def get(self, sid: str) -> Dict[str, Any]:
        return self._store.setdefault(sid, {})

    async def set(self, sid: str, state: Dict[str, Any]):
        self._store[sid] = state

_session_singleton = None

async def get_session_store():
    global _session_singleton
    if _session_singleton:
        return _session_singleton

    if USE_REDIS:
        try:
            import redis.asyncio as redis
            r = redis.from_url(REDIS_URL, decode_responses=True)
            class RedisSession:
                async def get(self, sid: str) -> Dict[str, Any]:
                    raw = await r.get(sid)
                    return json.loads(raw) if raw else {}

                async def set(self, sid: str, state: Dict[str, Any]):
                    await r.set(sid, json.dumps(state), ex=3600)
            _session_singleton = RedisSession()
            return _session_singleton
        except Exception:
            # fallback to memory if redis not available
            pass

    _session_singleton = InMemorySession()
    return _session_singleton
