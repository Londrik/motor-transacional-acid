import asyncio
import json
import logging
from typing import Any
import asyncpg
from app.config import settings

logger = logging.getLogger("outbox_relay")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

class OutboxRelayWorker:
    def __init__(self, batch_size: int = 50, poll_interval_ms: int = 200):
        self.batch_size = batch_size
        self.poll_interval = poll_interval_ms / 1000.0
        self.is_running = False
        self.pool: asyncpg.Pool | None = None

    async def init_pool(self):
        self.pool = await asyncpg.create_pool(
            dsn=settings.postgres_dsn,
            min_size=2,
            max_size=10
        )

    async def close_pool(self):
        if self.pool:
            await self.pool.close()

    async def publish_to_broker(self, event_id: str, event_type: str, payload: dict[str, Any]) -> bool:
        """
        Simulador de publicação com garantia de entrega At-Least-Once no Broker.
        """
        logger.info(f"Published event {event_id} [{event_type}]: {json.dumps(payload)}")
        return True

    async def process_batch(self) -> int:
        if not self.pool:
            raise RuntimeError("Database pool not initialized")

        async with self.pool.acquire() as conn:
            async with conn.transaction():
                # Drenagem segura entre múltiplos workers sem contenção de lock
                rows = await conn.fetch(
                    """
                    SELECT id, aggregate_type, aggregate_id, event_type, payload
                    FROM outbox_events
                    WHERE status = 'PENDING'
                    ORDER BY created_at ASC
                    LIMIT $1
                    FOR UPDATE SKIP LOCKED
                    """,
                    self.batch_size
                )

                if not rows:
                    return 0

                processed_ids = []
                for row in rows:
                    event_id = str(row["id"])
                    event_payload = json.loads(row["payload"]) if isinstance(row["payload"], str) else row["payload"]
                    
                    success = await self.publish_to_broker(
                        event_id=event_id,
                        event_type=row["event_type"],
                        payload=event_payload
                    )

                    if success:
                        processed_ids.append(row["id"])

                if processed_ids:
                    await conn.execute(
                        """
                        UPDATE outbox_events
                        SET status = 'PROCESSED', processed_at = NOW()
                        WHERE id = ANY($1::uuid[])
                        """,
                        processed_ids
                    )

                return len(processed_ids)

    async def run(self):
        self.is_running = True
        logger.info("Outbox Relay Worker started.")
        while self.is_running:
            try:
                processed_count = await self.process_batch()
                if processed_count == 0:
                    await asyncio.sleep(self.poll_interval)
            except Exception as e:
                logger.error(f"Error processing outbox events: {e}", exc_info=True)
                await asyncio.sleep(self.poll_interval)

    def stop(self):
        self.is_running = False
        logger.info("Stopping Outbox Relay Worker...")
