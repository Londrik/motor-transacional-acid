# Projeto A — Motor Transacional de Alta Concorrência

## 1. Visão Geral da Arquitetura
O motor transacional foi projetado para liquidação contábil e reserva de recursos finitos sob concorrência agressiva, garantindo consistência estrita (ACID), idempotência e ausência de dual-write via Transactional Outbox Pattern.

```mermaid
flowchart TD
    Client[HTTP Client] -->|POST /v1/transactions| API[API FastAPI]
    API -->|1. SET idempotency_key NX| Redis[(Redis Idempotency Check)]
    API -->|2. BEGIN TX + SELECT FOR UPDATE| PG[(PostgreSQL Primary)]
    PG -->|3. Append Outbox & Ledger Entries| PG
    PG -->|4. COMMIT| PG
    Relay[Outbox Relay Worker] -->|5. SELECT FOR UPDATE SKIP LOCKED| PG
    Relay -->|6. Publish Event| Broker[Message Broker / Kafka]
    Relay -->|7. DELETE Processed Event| PG
```

---

## 2. Decisões Arquiteturais de Banco de Dados (PostgreSQL)

### 2.1 Armazenamento de Saldo: balance_cents (BIGINT)
- Exclusão total de tipos float e double precision, prevenindo erros de arredondamento (IEEE 754).
- Constraint explícita `CHECK (balance_cents >= 0)` impedindo saldo negativo diretamente no engine relacional.

### 2.2 Otimização de I/O e MVCC: fillfactor = 80 (Exclusivo para Tabela de Saldo)
- Em cenários de alta concorrência, o PostgreSQL (MVCC) gera novas versões de linha sobre atualizações.
- O parâmetro `fillfactor = 80` é aplicado **exclusivamente na tabela de contas/saldos (`accounts`)**, alocando 20% de espaço livre em cada página física de 8 KB para garantir UPDATES de saldo no próprio bloco de disco via HOT (Heap-Only Tuples), reduzindo o table bloat e dispensando a regravação de índices B-Tree.
- As tabelas imutáveis e append-only/delete-driven (`account_ledger_entries` e `outbox_events`) mantêm o padrão `fillfactor = 100` para máxima densidade de I/O e eficiência de armazenamento.

### 2.3 Append-Only Ledger (account_ledger_entries)
- Tabela imutável para auditoria e parametrização.
- Idempotência garantida pela restrição de unicidade `idempotency_key UUID UNIQUE NOT NULL`.

### 2.4 Transactional Outbox Pattern (outbox_events)
- Elimina o problema de dual-write, persistindo o evento na mesma transação ACID do lançamento.
- Estratégia orientada a deleção para evitar bloat de MVCC. Indexado sequencialmente para aceleração do Relay Worker:
```sql
CREATE INDEX idx_outbox_created_at 
    ON outbox_events (created_at ASC);
```

---

## 3. Topologia de Infraestrutura (Docker Compose)

| Serviço | Imagem | Porta Container | Porta Host (Fedora) | Papel Arquitetural |
| :------------ | :--------------- | :-------------- | :------------------ | :-------------------------------- |
| `postgres_db` | postgres:16-alpine | 5432 | 5433 | Banco Relacional ACID e Ledger |
| `redis_cache` | redis:7-alpine | 6379 | 6379 | Barreira de Idempotência Rápida |

> **SELinux Note:** O mount do script DDL elege a flag `:ro,z` para garantir granularidade de leitura sem conflitos com o contexto SELinux do Fedora.
