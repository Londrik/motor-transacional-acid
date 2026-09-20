import asyncpg
import redis.asyncio as aioredis
from app.config import settings

# Script Lua canônico para liberação atômica de lock distribuído (Redlock pattern)
RELEASE_LOCK_LUA_SCRIPT = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""

class Infrastructure:
    pg_pool: asyncpg.Pool = None
    redis_client: aioredis.Redis = None
    release_lock_sha: str = None

infra = Infrastructure()

async def init_infrastructure():
    infra.pg_pool = await asyncpg.create_pool(
        dsn=settings.postgres_dsn,
        min_size=settings.POOL_MIN_SIZE,
        max_size=settings.POOL_MAX_SIZE
    )
    infra.redis_client = aioredis.Redis(
        host=settings.REDIS_HOST,
        port=settings.REDIS_PORT,
        decode_responses=True
    )
    infra.release_lock_sha = await infra.redis_client.script_load(RELEASE_LOCK_LUA_SCRIPT)

async def close_infrastructure():
    if infra.pg_pool:
        await infra.pg_pool.close()
    if infra.redis_client:
        await infra.redis_client.aclose()
