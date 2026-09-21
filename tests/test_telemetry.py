import uuid
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from app.main import app
from app.database import init_infrastructure, close_infrastructure, infra
from app.telemetry import register_span_exporter

@pytest_asyncio.fixture(autouse=True)
async def setup_teardown():
    await init_infrastructure()
    yield
    await close_infrastructure()

@pytest.mark.asyncio
async def test_opentelemetry_distributed_tracing_spans():
    memory_exporter = InMemorySpanExporter()
    register_span_exporter(memory_exporter)

    account_id = uuid.uuid4()
    initial_balance = 50_000

    async with infra.pg_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO accounts (id, account_number, balance_cents) VALUES ($1, $2, $3)",
            account_id, f"ACC-{account_id.hex[:8]}", initial_balance
        )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        idempotency_key = str(uuid.uuid4())
        response = await client.post(
            "/v1/transactions",
            json={"account_id": str(account_id), "amount_cents": 5_000, "transaction_type": "DEBIT"},
            headers={"Idempotency-Key": idempotency_key}
        )
        assert response.status_code == 201

    spans = memory_exporter.get_finished_spans()
    span_names = [s.name for s in spans]

    assert "idempotency.cache_lookup" in span_names
    assert "redis.acquire_lock" in span_names
    assert "postgres.acid_transaction" in span_names
    assert "redis.release_lock" in span_names

    pg_span = next(s for s in spans if s.name == "postgres.acid_transaction")
    assert pg_span.attributes["account_id"] == str(account_id)
    assert pg_span.attributes["amount_cents"] == 5_000

    async with infra.pg_pool.acquire() as conn:
        await conn.execute("DELETE FROM outbox_events WHERE aggregate_id = $1", account_id)
        await conn.execute("DELETE FROM account_ledger_entries WHERE account_id = $1", account_id)
        await conn.execute("DELETE FROM idempotency_keys WHERE key = $1", uuid.UUID(idempotency_key))
        await conn.execute("DELETE FROM accounts WHERE id = $1", account_id)
