"""Customer credentials and revocable browser sessions."""

import hashlib
import hmac
import os
import secrets
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, SecretStr

from database import get_connection

router = APIRouter(prefix="/account")
COOKIE = "cartflow_customer"
SESSION_AGE = timedelta(days=14)


class Credentials(BaseModel):
    email: EmailStr
    password: SecretStr


def password_digest(password: str, salt: bytes):
    return hashlib.scrypt(
        password.encode(), salt=salt, n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2,
    )


def token_digest(token: str):
    return hashlib.sha256(token.encode()).digest()


def session_customer(connection, token: str | None):
    if not token or len(token) != 43:
        return None
    return connection.execute(
        """
        SELECT c.id, c.email FROM customer_sessions AS s
        JOIN customers AS c ON c.id = s.customer_id
        WHERE s.token_hash = %s AND s.expires_at > CURRENT_TIMESTAMP
        """,
        (token_digest(token),),
    ).fetchone()


def current_customer_id(token: Annotated[str | None, Cookie(alias=COOKIE)] = None):
    if not token:
        return None
    with get_connection() as connection:
        customer = session_customer(connection, token)
    return customer["id"] if customer else None


def require_customer(customer_id: int | None = Depends(current_customer_id)):
    if customer_id is None:
        raise HTTPException(status_code=401, detail="Sign in to continue")
    return customer_id


def secure_cookie(request: Request):
    return request.url.scheme == "https" or os.getenv("CHECKOUT_RETURN_ORIGIN", "").startswith("https://")


def begin_session(connection, request: Request, response: Response, customer_id: int):
    token = secrets.token_urlsafe(32)
    previous = request.cookies.get(COOKIE)
    if previous:
        connection.execute("DELETE FROM customer_sessions WHERE token_hash = %s", (token_digest(previous),))
    connection.execute(
        "DELETE FROM customer_sessions WHERE customer_id = %s AND expires_at <= CURRENT_TIMESTAMP",
        (customer_id,),
    )
    connection.execute(
        """
        INSERT INTO customer_sessions (token_hash, customer_id, expires_at)
        VALUES (%s, %s, CURRENT_TIMESTAMP + %s)
        """,
        (token_digest(token), customer_id, SESSION_AGE),
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.set_cookie(
        COOKIE, token, max_age=int(SESSION_AGE.total_seconds()),
        httponly=True, samesite="lax", secure=secure_cookie(request),
    )


@router.post("/register", status_code=201)
def register(body: Credentials, request: Request, response: Response):
    password = body.password.get_secret_value()
    if not 12 <= len(password) <= 128:
        raise HTTPException(status_code=422, detail="Use a password with 12 to 128 characters")
    salt = secrets.token_bytes(16)
    password_hash = f"scrypt:{salt.hex()}:{password_digest(password, salt).hex()}"
    with get_connection() as connection:
        customer = connection.execute(
            """
            INSERT INTO customers (email, password_hash) VALUES (%s, %s)
            ON CONFLICT (email) DO NOTHING RETURNING id, email
            """,
            (body.email.casefold(), password_hash),
        ).fetchone()
        if customer is None:
            raise HTTPException(status_code=409, detail="An account already uses this email")
        begin_session(connection, request, response, customer["id"])
    return customer


@router.post("/login")
def login(body: Credentials, request: Request, response: Response):
    password = body.password.get_secret_value()
    if not 12 <= len(password) <= 128:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    with get_connection() as connection:
        customer = connection.execute(
            "SELECT id, email, password_hash FROM customers WHERE email = %s",
            (body.email.casefold(),),
        ).fetchone()
        stored = customer["password_hash"] if customer else f"scrypt:{'00' * 16}:{'00' * 32}"
        _, salt, expected = stored.split(":")
        valid = hmac.compare_digest(password_digest(password, bytes.fromhex(salt)), bytes.fromhex(expected))
        if not valid or customer is None:
            raise HTTPException(status_code=401, detail="Invalid email or password")
        begin_session(connection, request, response, customer["id"])
    return {"id": customer["id"], "email": customer["email"]}


@router.get("/session")
def get_session(request: Request, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    with get_connection() as connection:
        return session_customer(connection, token)


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token:
        with get_connection() as connection:
            connection.execute("DELETE FROM customer_sessions WHERE token_hash = %s", (token_digest(token),))
    response.headers["Cache-Control"] = "private, no-store"
    response.delete_cookie(COOKIE, httponly=True, samesite="lax", secure=secure_cookie(request))
