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

## 5. Motor Transacional de Alta Concorrência (Task 3)

### 5.1 Fluxo de Isolamento e Controle de Concorrência
```mermaid
flowchart TDA
    Client[Cliente HTTP] -->|1. POST /v1/transactions\n(Idempotency-Key)| API[FastAPI Engine]
    API -->|2. Checa Cache / Lock| Redis[(Redis Cache & Lock)]
    Redis -->|3. Retorna 200 Cached / 409 Conflict| Client
    API -->|4. BEGIN TRANSACTION| pg[(PostgreSQL Primary)]
    pg -->|5. SELECT ... FOR UPDATE| pg
    pg -->|6. Insert Ledger & Outbox| pg
    pg -->|7. INSERT Idempotency Keys| pg
    pg -->|8. COMMIT\
(HOU Update Fillfactor 80)| API
    API -->|9. Libera Lock Lua & Salva Cache| Redis
    API -->|8. 201 Created| Client
```

### 5.2 Mecanismos de Proteção e Invariantes Contábiis
1. **Idempotência Efêmera no Redis:** Aquisição atomôica via `SET [0]: set_key NX PX 5000`, interceptando concorrências agressivas antes da abertura de conexões no banco relacional.
2. **Isolamento Pessimista (Row-Level Locks):** `SELECT id, balance_cents, version FROM accounts WHERE id = $1 FOR UPDATE`, garantindo que nenhuma outra transação disputando a mesma conta altere o saldo em paralelo.
3. **Persistência Atômica de Outbox:** Inserção de eventos de integração na tabela `Outbox_events` no mesmo bloco TX alinhado com o lançamento contábil imutÁvel (`account_ledger_entries`).
4. **Concorrência em Testes:** Validação de 50 requisições concorrentes em execução simultânea com 100% de consistência no balance e ausência de race conditions.