import json
import uuid
from contextlib import asynccontextmanager
from uuid import UUID
from fastapi import FastAPI, Header, HTTPException, status
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from app.database import infra, init_infrastructure, close_infrastructure
from app.schemas import TransactionRequest, TransactionResponse
from app.telemetry import get_tracer

tracer = get_tracer()

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_infrastructure()
    yield
    await close_infrastructure()

app = FastAPI(title="Motor Transacional de Alta Concorrência", lifespan=lifespan)
FastAPIInstrumentor.instrument_app(app)

@app.post("/v1/transactions", response_model=TransactionResponse, status_code=status.HTTP_201_CREATED)
async def process_transaction(
    payload: TransactionRequest,
    idempotency_key: UUID = Header(..., alias="Idempotency-Key")
):
    str_idempotency_key = str(idempotency_key)
    redis_resp_key = f"response:idempotency:{str_idempotency_key}"
    redis_lock_key = f"lock:idempotency:{str_idempotency_key}"
    lock_token = str(uuid.uuid4())

    with tracer.start_as_current_span("idempotency.cache_lookup") as span:
        span.set_attribute("idempotency_key", str_idempotency_key)
        cached_response = await infra.redis_client.get(redis_resp_key)
        if cached_response:
            span.set_attribute("cache_hit", True)
            return json.loads(cached_response)
        span.set_attribute("cache_hit", False)

    with tracer.start_as_current_span("idempotency.pg_fallback") as span:
        async with infra.pg_pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT response_body FROM idempotency_keys WHERE key = $1",
                idempotency_key
            )
            if row:
                span.set_attribute("pg_hit", True)
                saved_resp = json.loads(row["response_body"])
                await infra.redis_client.set(redis_resp_key, json.dumps(saved_resp), ex=86400)
                return saved_resp
            span.set_attribute("pg_hit", False)

    with tracer.start_as_current_span("redis.acquire_lock") as span:
        lock_acquired = await infra.redis_client.set(redis_lock_key, lock_token, nx=True, px=5000)
        span.set_attribute("lock_acquired", bool(lock_acquired))
        if not lock_acquired:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Transação em processamento concorrente. Tente novamente em instantes."
            )

    try:
        with tracer.start_as_current_span("postgres.acid_transaction") as span:
            span.set_attribute("account_id", str(payload.account_id))
            span.set_attribute("amount_cents", payload.amount_cents)
            
            async with infra.pg_pool.acquire() as conn:
                async with conn.transaction():
                    account = await conn.fetchrow(
                        "SELECT id, balance_cents, version FROM accounts WHERE id = $1 FOR UPDATE",
                        payload.account_id
                    )
                    if not account:
                        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conta não localizada")

                    current_balance = account["balance_cents"]

                    if payload.transaction_type == "DEBIT":
                        if current_balance < payload.amount_cents:
                            raise HTTPException(
                                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail="Saldo insuficiente para efetivação do débito"
                            )
                        new_balance = current_balance - payload.amount_cents
                    else:
                        new_balance = current_balance + payload.amount_cents

                    await conn.execute(
                        """
                        UPDATE accounts 
                        SET balance_cents = $1, version = version + 1, updated_at = NOW() 
                        WHERE id = $2
                        """,
                        new_balance, payload.account_id
                    )

                    ledger_id = uuid.uuid4()
                    effective_amount = -payload.amount_cents if payload.transaction_type == "DEBIT" else payload.amount_cents
                    await conn.execute(
                        """
                        INSERT INTO account_ledger_entries (
                            id, account_id, amount_cents, balance_after_cents, transaction_type, idempotency_key
                        ) VALUES ($1, $2, $3, $4, $5, $6)
                        """,
                        ledger_id, payload.account_id, effective_amount, new_balance, payload.transaction_type, idempotency_key
                    )

                    outbox_payload = {
                        "ledger_id": str(ledger_id),
                        "account_id": str(payload.account_id),
                        "amount_cents": effective_amount,
                        "balance_after_cents": new_balance,
                        "transaction_type": payload.transaction_type
                    }
                    await conn.execute(
                        """
                        INSERT INTO outbox_events (
                            aggregate_type, aggregate_id, event_type, payload, status
                        ) VALUES ($1, $2, $3, $4, 'PENDING')
                        """,
                        "ACCOUNT", payload.account_id, f"TRANSACTION_{payload.transaction_type}", json.dumps(outbox_payload)
                    )

                    response_data = {
                        "status": "COMPLETED",
                        "account_id": str(payload.account_id),
                        "balance_after_cents": new_balance,
                        "transaction_id": str(ledger_id),
                        "idempotency_key": str_idempotency_key
                    }
                    await conn.execute(
                        """
                        INSERT INTO idempotency_keys (key, response_code, response_body)
                        VALUES ($1, $2, $3)
                        """,
                        idempotency_key, 201, json.dumps(response_data)
                    )

            await infra.redis_client.set(redis_resp_key, json.dumps(response_data), ex=86400)
            return response_data

    finally:
        with tracer.start_as_current_span("redis.release_lock"):
            await infra.redis_client.evalsha(infra.release_lock_sha, 1, redis_lock_key, lock_token)
