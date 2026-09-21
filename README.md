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

## 6. Transactional Outbox Relay Worker (Task 4)

### 6.1 Desacoplamento e Eliminação de Dual-Write
Em arquiteturas distribuídas, tentar atualizar o banco relacional e publicar diretamente em um broker na mesma rota HTTP gera inconsistências graves em caso de queda do processo. O Projeto A persiste o evento de integração na tabela `account_ledger_entries` e `contas (outbox_events`) dentro do mesmo bloco ACID.

```mermaid
flowchart LR
    A[FastAPI Route] -->|1t. ACID Commit| B[(PostgreSQL)]
    B[(PostgreSQL)] -->|2t. Persiste Outbox PENDING| B
    C.Worker 1[Outbox Relay 1] -->|3t. SELECT FOR UPDATE SKIP LOCKED| B
    D.Worker 2[Outbox Relay 2] -->|4t. SELECT FOR UPDATE SKIP LOCKED| B
    C -->|5t. Publish Event| E[Message Broker / Kafka]
    D -->|6t. Publish Event| E
    C -->|7t. UPDATE status = PROCESSED| B
    D -->|8t. UPDATE status = PROCESSED| B
```

### 6.2 Garantias de Engenharia de Dados
1. **SKIP LOCKED Concurrency:** A cláusula `SELECT ... FOR UPDATE SKIP LOCKED` permite que múltiplos daemons assíncronos drenem a mesma fila relacional sem colisão de locks e sem gerar bloat por spin.locks.
2. **Semântica At-Least-Once:** Os eventos só são marcados como `PROCESSED` após o ACK de publicação no message broker, prevenindo perdas de mensagens em caso de falhas no worker.
3. **Indexação Parcial:** O índice `idx_outbox_pending_events` vapula apenas registros ativos com `WHERE status = 'PENDING'`, garantindo que a varredura do relay tenha complexidade O (log N), mesmo com bilhões de linhas no histórico.