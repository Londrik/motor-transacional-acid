-- Extensões para Chaves Primárias Universais
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- 1. Ledger Master (Contas / Carteiras)
-- balance_cents: BIGINT blindado contra problemas de precisão de ponto flutuante
-- FILLFACTOR = 80: Garante updates de saldo via Heap-Only Tuples (HOT), reduzindo I/O e bloat
CREATE TABLE accounts (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    account_number VARCHAR(32) NOT NULL UNIQUE,
    balance_cents BIGINT NOT NULL CHECK (balance_cents >= 0),
    version BIGINT NOT NULL DEFAULT 1,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
) WITH (fillfactor = 80);

-- 2. Lançamentos Contábeis (Append-Only / Audit Trail Imutável)
CREATE TABLE account_ledger_entries (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    account_id UUID NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
    amount_cents BIGINT NOT NULL,
    balance_after_cents BIGINT NOT NULL,
    transaction_type VARCHAR(32) NOT NULL,
    idempotency_key UUID NOT NULL UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_ledger_account_created ON account_ledger_entries (account_id, created_at DESC);

-- 3. Transactional Outbox Pattern
-- Índice parcial estritamente em 'PENDING' para varredura sem Sequential Scan
CREATE TABLE outbox_events (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    aggregate_type VARCHAR(64) NOT NULL,
    aggregate_id UUID NOT NULL,
    event_type VARCHAR(64) NOT NULL,
    payload JSONB NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'PROCESSED', 'FAILED')),
    retry_count INT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ
);

CREATE INDEX idx_outbox_pending_events 
    ON outbox_events (created_at ASC) 
    WHERE status = 'PENDING';
