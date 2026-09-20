import asyncio
import uuid
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.database import init_infrastructure, close_infrastructure, infra

@pytest_asyncio.fixture(autouse=True)
async def setup_teardown():
    await init_infrastructure()
    yield
    await close_infrastructure()

@pytest.mark.asyncio
async def test_high_concurrency_race_condition_and_idempotency():
    account_id = uuid.uuid4()
    initial_balance = 100_000  # R$ 1.000,00

    # Provisiona conta de teste com 1.000,00 reais
    async with infra.pg_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO accounts (id, account_number, balance_cents) VALUES ($1, $2, $3)",
            account_id, f"ACC-{account_id.hex[:8]}", initial_balance
        )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Teste de Idempotência Estrita (10 requisições simultâneas com a MESMA chave)
        shared_idempotency_key = str(uuid.uuid4())
        tasks = [
            client.post(
                "/v1/transactions",
                json={"account_id": str(account_id), "amount_cents": 10_000, "transaction_type": "DEBIT"},
                headers={"Idempotency-Key": shared_idempotency_key}
            )
            for _ in range(10)
        ]
        responses = await asyncio.gather(*tasks)
        
        # Apenas uma efetua o débito; outras retornam cache 200/201 ou 409 Conflict
        success_or_cache = [r for r in responses if r.status_code in (200, 201)]
        conflicts = [r for r in responses if r.status_code == 409]
        assert len(success_or_cache) >= 1
        assert (len(success_or_cache) + len(conflicts)) == 10

        # Valida que o saldo foi debitado exatamente UMA vez (R$ 900,00 restante)
        async with infra.pg_pool.acquire() as conn:
            acc = await conn.fetchrow("SELECT balance_cents FROM accounts WHERE id = $1", account_id)
            assert acc["balance_cents"] == 90_000

        # 2. Teste de Concorrência Real Agressiva (50 requisições simultâneas debitando a mesma conta com chaves distintas)
        concurrent_debit = 1_000  # R$ 10,00 por débito
        tasks_race = [
            client.post(
                "/v1/transactions",
                json={"account_id": str(account_id), "amount_cents": concurrent_debit, "transaction_type": "DEBIT"},
                headers={"Idempotency-Key": str(uuid.uuid4())}
            )
            for _ in range(50)
        ]
        responses_race = await asyncio.gather(*tasks_race)
        assert all(r.status_code == 201 for r in responses_race)

        # Saldo final esperado: 90.000 - (50 * 1.000) = 40.000 centavos
        async with infra.pg_pool.acquire() as conn:
            acc_final = await conn.fetchrow("SELECT balance_cents FROM accounts WHERE id = $1", account_id)
            assert acc_final["balance_cents"] == 40_000

            # Valida integridade do ledger
            ledger_count = await conn.fetchval("SELECT count(*) FROM account_ledger_entries WHERE account_id = $1", account_id)
            assert ledger_count == 51  # 1 do teste de idempotência + 50 da concorrência

            # Valida integridade da outbox
            outbox_count = await conn.fetchval("SELECT count(*) FROM outbox_events WHERE aggregate_id = $1", account_id)
            assert outbox_count == 51

            # Cleanup
            await conn.execute("DELETE FROM outbox_events WHERE aggregate_id = $1", account_id)
            await conn.execute("DELETE FROM account_ledger_entries WHERE account_id = $1", account_id)
            await conn.execute("DELETE FROM accounts WHERE id = $1", account_id)
