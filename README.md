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

## 4. Engine de Idempotência e Lock Distribuído (Task 2)

### 4.1 Fluxo de Execução da Requisição
```mermaid
flowchart TD
    A[Inicio: Requisicao HTTP] -->|Possui Idempotency-Key?| B{Validacao}
    B -->|Nao[ Faltante] | C4[Retorna 400 Bad Request]
    B -->|Sim | D[Search Redis Lock / Cache]
    D -->|Cache Hit| C2[Retorna 200 OK Cached Response]
    D -->|Lock Acquired| E[Abre Transacao PG]
    D -->|Lock Active (In-Flight)| C3[Retorna 409 Conflict]
    E -->|SELECT FOR UPDATE | F[Check Saldo]
    F -->|Saldo Suficiente} G[Atualiza Saldo + Insert Ledger]
    F -->|Saldo Insuficiente| H[Rollback + Release Lock]
    G --> I[Insert Outbox Events]
    I --> G[Insert Idempotency Keys]
    Gd --> K[COMMIT Transacao]
    K --> L[Salva Cache Redis + Libera Lock via Lua]
    L --> M[Retorna 201 Created]
```

### 4.2 Mecanismo de Proteção de Concorrência
1. **Lock Efêmero no Redis:** Aquisição atômica via `SET lock:idempotency:<uuid> <token> NX PX 5000` evita race conditions no gateway.
2. **Liberação Segura via Lua:** Garante que um processo não delete o lock de outro caso o timeout seja alcançado.
3. **Persistência Relacional:** Tabela `idempotency_keys` armazena o payload da resposta para reply determinístico em falhas de rede.