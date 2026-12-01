"""SGD demo ledger. Each journal row records both sides of one posting."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from database import get_connection

router = APIRouter(prefix="/merchant")


class PayoutInput(BaseModel):
    amount_cents: int = Field(strict=True, gt=0, le=10**12)
    request_key: UUID


class PayoutResolution(BaseModel):
    status: Literal["settled", "failed"]


def lock_ledger(connection):
    # Serialize balance changes for the single demo merchant.
    connection.execute("SELECT pg_advisory_xact_lock(724503, 1)")


def post(connection, kind, debit, credit, amount, *, order_id=None, payout_id=None):
    if amount == 0:
        return
    connection.execute(
        """
        INSERT INTO merchant_journal
            (kind, debit_account, credit_account, amount_cents, order_id, payout_id)
        VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (kind, debit, credit, amount, order_id, payout_id),
    )


def record_payment(connection, order_id: int, amount: int):
    lock_ledger(connection)
    fee = (amount * 3 + 50) // 100
    post(connection, "payment", "clearing", "available", amount, order_id=order_id)
    post(connection, "fee", "available", "fees", fee, order_id=order_id)


def record_refund_change(connection, order_id: int, amount: int, previous: str, current: str):
    if previous != "succeeded" and current == "succeeded":
        lock_ledger(connection)
        post(connection, "refund", "available", "clearing", amount, order_id=order_id)
    elif previous == "succeeded" and current != "succeeded":
        lock_ledger(connection)
        post(connection, "refund_reversal", "clearing", "available", amount, order_id=order_id)


def balances(connection):
    return connection.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN credit_account = 'available' THEN amount_cents
                              WHEN debit_account = 'available' THEN -amount_cents END), 0)::BIGINT
                AS available_cents,
            COALESCE(SUM(CASE WHEN credit_account = 'reserved' THEN amount_cents
                              WHEN debit_account = 'reserved' THEN -amount_cents END), 0)::BIGINT
                AS reserved_cents,
            COALESCE(SUM(amount_cents) FILTER (WHERE kind = 'payout_settled'), 0)::BIGINT
                AS settled_cents
        FROM merchant_journal
        """
    ).fetchone()


@router.get("/ledger")
def ledger_summary():
    with get_connection() as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        totals = balances(connection)
        entries = connection.execute(
            """
            SELECT id, kind, debit_account, credit_account, amount_cents, order_id, payout_id, created_at
            FROM merchant_journal ORDER BY created_at DESC, id DESC LIMIT 50
            """
        ).fetchall()
        payouts = connection.execute(
            """
            SELECT id, status, amount_cents, created_at, resolved_at
            FROM merchant_payouts
            WHERE status = 'reserved' OR id IN (
                SELECT id FROM merchant_payouts WHERE status <> 'reserved' ORDER BY id DESC LIMIT 25
            )
            ORDER BY id DESC
            """
        ).fetchall()
    return {**totals, "currency": "SGD", "entries": entries, "payouts": payouts}


@router.post("/payouts", status_code=201)
def reserve_payout(body: PayoutInput):
    with get_connection() as connection:
        lock_ledger(connection)
        payout = connection.execute(
            """
            SELECT id, status, amount_cents, created_at, resolved_at
            FROM merchant_payouts WHERE request_key = %s
            """,
            (body.request_key,),
        ).fetchone()
        if payout:
            if payout["amount_cents"] != body.amount_cents:
                raise HTTPException(status_code=409, detail="Payout key was used for a different amount")
            return payout

        if body.amount_cents > balances(connection)["available_cents"]:
            raise HTTPException(status_code=409, detail="Insufficient available balance")

        payout = connection.execute(
            """
            INSERT INTO merchant_payouts (request_key, amount_cents) VALUES (%s, %s)
            RETURNING id, status, amount_cents, created_at, resolved_at
            """,
            (body.request_key, body.amount_cents),
        ).fetchone()
        post(
            connection, "payout_reserved", "available", "reserved",
            body.amount_cents, payout_id=payout["id"],
        )
        return payout


@router.post("/payouts/{payout_id}/resolve")
def resolve_payout(payout_id: int, body: PayoutResolution):
    with get_connection() as connection:
        lock_ledger(connection)
        payout = connection.execute(
            """
            SELECT id, status, amount_cents, created_at, resolved_at
            FROM merchant_payouts WHERE id = %s
            """,
            (payout_id,),
        ).fetchone()
        if payout is None:
            raise HTTPException(status_code=404, detail="Payout not found")
        if payout["status"] == body.status:
            return payout
        if payout["status"] != "reserved":
            raise HTTPException(status_code=409, detail="Payout has already been resolved")

        kind, destination = (
            ("payout_settled", "clearing") if body.status == "settled"
            else ("payout_released", "available")
        )
        post(connection, kind, "reserved", destination, payout["amount_cents"], payout_id=payout_id)
        return connection.execute(
            """
            UPDATE merchant_payouts SET status = %s, resolved_at = CURRENT_TIMESTAMP
            WHERE id = %s RETURNING id, status, amount_cents, created_at, resolved_at
            """,
            (body.status, payout_id),
        ).fetchone()
