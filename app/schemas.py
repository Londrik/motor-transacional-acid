from uuid import UUID
from pydantic import BaseModel, Field
from typing import Literal

class TransactionRequest(BaseModel):
    account_id: UUID
    amount_cents: int = Field(gt=0, description="Valor estrito em centavos, maior que zero")
    transaction_type: Literal["DEBIT", "CREDIT"]

class TransactionResponse(BaseModel):
    status: str
    account_id: UUID
    balance_after_cents: int
    transaction_id: UUID
    idempotency_key: UUID
