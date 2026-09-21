import asyncio
import os
import sys
import asyncpg

POSTGRES_USER = os.getenv("POSTGRES_USER", "postgres")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "postgrespassword")
POSTGRES_HOST = os.getenv("POSTGRES_HOST", "127.0.0.1")
POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", "5433"))
POSTGRES_DB = os.getenv("POSTGRES_DB", "app_db")
ACCOUNT_ID = os.getenv("ACCOUNT_ID", "c0eebc99-9c0b-4ef8-bb6d-6bb9bd380a33")
INITIAL_BALANCE = int(os.getenv("INITIAL_BALANCE", "5000000")) # R$ 50.000,00

async def verify():
    dsn = f"postgresql://{POSTGRES_USER}:{POSTGRES_PASSWORD}@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DB}"
    conn = await asyncpg.connect(dsn)
    try:
        acc = await conn.fetchrow("SELECT balance_cents, version FROM accounts WHERE id = $1", ACCOUNT_ID)
        if not acc:
            print(f"❌ Conta {ACCOUNT_ID} não localizada.")
            sys.exit(1)

        current_balance = acc["balance_cents"]
        version = acc["version"]

        ledger_stats = await conn.fetchrow(
            """
            SELECT 
                COUNT(*) as total_entries,
                COALESCE(SUM(amount_cents), 0) as total_debited
            FROM account_ledger_entries 
            WHERE account_id = $1
            """,
            ACCOUNT_ID
        )

        total_entries = ledger_stats["total_entries"]
        total_delta = ledger_stats["total_debited"]
        computed_balance = INITIAL_BALANCE + total_delta

        print("==================================================")
        print("          AUDITORIA DE INVARIANTE CONTÁBIL        ")
        print("==================================================")
        print(f"Saldo Inicial:       R$ {INITIAL_BALANCE / 100:.2f}")
        print(f"Lançamentos Ledger:  {total_entries}")
        print(f"Delta Total Ledger:  R$ {total_delta / 100:.2f}")
        print(f"Saldo em Tabela:     R$ {current_balance / 100:.2f}")
        print(f"Versão MVCC Atual:   {version}")
        print("--------------------------------------------------")

        if current_balance == computed_balance:
            print("✅ INVARIANTE RESPEITADA: Saldo Tabela == Saldo Computado pelo Ledger.")
        else:
            print(f"❌ CORRUPÇÃO CONTÁBIL DETECTADA! Divergência: {current_balance - computed_balance} centavos")
            sys.exit(1)

    finally:
        await conn.close()

if __name__ == "__main__":
    asyncio.run(verify())
