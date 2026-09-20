-- Tabela de Chaves de Idempotência (Garantia de resposta idempotente e blindagem contra duplo processamento)
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key UUID PRIMARY KEY,
    response_code INT NOT NULL,
    response_body JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Índice para limpezas periódicas de chaves antigas
CREATE INDEX IF NOT EXISTS idx_idempotency_created_at ON idempotency_keys (created_at ASC);
