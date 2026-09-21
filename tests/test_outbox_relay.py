import asyncio
import json
import uuid
import pytest
import pytest_asyncio
import asyncpg
from app.config import settings
from app.outbox_relay import OutboxRelayWorker

@pytest_asyncio.fixture
async def db_pool():
    pool = await asyncpg.create_pool(
        dsn=settings.postgres_dsn,
        min_size=2,
        max_size=5
    )
    yield pool
    await pool.close()

@pytest.mark.asyncio
async def test_outbox_relay_worker_lifecycle_and_skip_locked(db_pool):
    account_id = uuid.uuid4()
    worker_1 = OutboxRelayWorker(batch_size=10, poll_interval_ms=50)
    worker_2 = OutboxRelayWorker(batch_size=10, poll_interval_ms=50)
    await worker_1.init_pool()
    await worker_2.init_pool()

    # Inserção de 20 eventos pendentes
    async with db_pool.acquire() as conn:
        for i in range(20):
            eid = uuid.uuid4()
            await conn.execute(
                """
                INSERT INTO outbox_events (id, aggregate_type, aggregate_id, event_type, payload, status) 
                VALUES ($1, 'ACCOUNT', $2, 'TRANSACTION_COMMITTED', $3, 'PENDING')
                """,
                eid, account_id, json.dumps({"test_seq": i, "amount": 100})
            )

    try:
        # Polling concorrente até drenagem total (tolerância a delays assíncronos)
        for _ in range(5):
            await asyncio.gather(
                worker_1.process_batch(),
                worker_2.process_batch()
            )
            async with db_pool.acquire() as conn:
                pending = await conn.fetchval(
                    "SELECT count(*) FROM outbox_events WHERE aggregate_id = $1 AND status = 'PENDING'",
                    account_id
                )
                if pending == 0:
                    break
            await asyncio.sleep(0.05)

        async with db_pool.acquire() as conn:
            pending_count = await conn.fetchval(
                "SELECT count(*) FROM outbox_events WHERE aggregate_id = $1 AND status = 'PENDING'",
                account_id
            )
            processed_count = await conn.fetchval(
                "SELECT count(*) FROM outbox_events WHERE aggregate_id = $1 AND status = 'PROCESSED'",
                account_id
            )
            assert pending_count == 0
            assert processed_count == 20

    finally:
        async with db_pool.acquire() as conn:
            await conn.execute("DELETE FROM outbox_events WHERE aggregate_id = $1", account_id)
        await worker_1.close_pool()
        await worker_2.close_pool()
