# Projeto A — Motor Transacional de Alta Concorrência

## 1. Visão Geral da Arquitetura
O motor transacional foi projetado para liquidação contábil e reserva de recursos finitos sob concorrência agressiva, garantindo consistência estrita (ACID), idempotência e ausência de dual-write via Transactional Outbox Pattern.

```mermaid
flowchart TD
    Client[HTTP Client] -->|POST /v1/transactions| API[API FastAPI]
    API -->|1. SET some_key NX PX 5000| Redis[(Redis Distributed Lock)]
    API -->|2. AGENDA TX (SELECT FOR UPDATE)| PG[(PostgreSQL Primary)]
    PG -->|3. Append Outbox Event| PG
    Relay[Outbox Relay Worker] -->|4. SELECT FOR UPDATE SKIP LOCKED| PG
    Relay -->|5. Publish Event| Broker[Message Broker / Kafka]
```

---

## 2. Decisões Arquiteturais de Banco de Dados (PostgreSQL)

### 2.1 Armazenamento de Saldo: balance_cents (BIGINT)
- Exclusão total de tipos float e double precision, prevenindo erros de arredondamento (IEEE 754).
- Constraint explícita `CHECK (balance_cents >= 0)` impedindo saldo negativo diretamente no engine relacional.

### 2.2 Otimização de I/O e MVCC: fillfactor = 80
- Em cenários de alta concorrência, o PostgreSQL (MVCC) gera novas versões de linha sobre atualizações.
- O parâmetro `fillfactor = 80` aloca 20% de espaço livre em cada página de 8 KB para garantir updates no próprio bloco fisico de disco via HOT (Heap-Only Tuples), reduzindo o bloat de tabela e dispensando a regravação de índices B-Tree.

### 2.3 Append-Only Ledger (account_ledger_entries)
- Tabela imutável para auditoria e deparamçato.
- Idempotência garantida pela restrição de unicidade `idempotency_key UUID UNIQUE NOT NULL`.

### 2.4 Transactional Outbox Pattern (outbox_events)
- Elimina o problema de dual-write, persistindo o evento na mesma transação ACID do láncamento.
- Indexado com índice parcial acelerador:
```sql
CREATE INDEX idx_outbox_pending_events 
    ON outbox_events (created_at ASC) 
    WHERE status = 'PENDING';
```

---

## 3. Topologia de Infraestrutura (Docker Compose)

| Serviço | Imagem | Porta Container | Porta Host (Fedora) | Papel Arquitetural |
| :------------ | :--------------- | :-------------- | :------------------ | :-------------------------------- |
| `postgres_db` | postgres:16-alpine | 5432 | 5433 | Banco Relacional ACID e Ledger |
| `redis_cache` | redis:7-alpine | 6379 | 6379 | Idempotência e Lock Distribuido |

> **SELinux Note:** O mount do script DDL elege a flag `:ro,z` para garantir granularidade de leitura sem conflitos com o contexto SELinux do Fedora.
---

## 7. Observabilidade & Distributed Tracing (Task 5)

### 7.1 Arquitetura de Spans OpenTelemetry
A aplicação implementa rastreamento granular de ponta a ponta para auditoria de latência e gargalos em alta concorrência:

```mermaid
sequenceDiagram
    activator Client
    Client->>API: POST /v1/transactions [Idempotency-Key]
    Note over API: Span: fastapi.http.server
    API->>Redis: Span: idempotency.cache_lookup
    Redis-->>API: Cache Miss
    API->>Redis: Span: redis.acquire_lock
    Redis-->>API: Lock Acquired (NX/PX 5000ms)
    API->>PostgreS: Span: postgres.acid_transaction
    Note over PostgreS: SELECT FOR UPDATE + HOT Update + Outbox Insert
    Postgres-->>API: Commit Success
    API->>Redis: Span: redis.release_lock (Lua EvalSha)
    Redis-->>API: Lock Released
    API-->>Client: 201 Created [Released Spans]
```

### 7.2 Atributos e Métricas de Concorrência
1. **Span `idempotency.cache_lookup`:** Registra `idempotency_key` e o booleano `cache_hit`.
2. **Span `redis.acaquire_lock`:** Mede o tempo de bloqueio no Redis e grava `lock_acquired`.
3. **Span `postgres.acid_transaction`:** Contém `account_id`, `amount_cents` e monitora a duração do bloqueio pessimista e escrita no ledger.
4. **Span `redis.release_lock`:** Mede a latência da execução do script Lua para desalaocação do token de lock.