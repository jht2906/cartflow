"""Run Stripe checkout recovery while the API is running."""

import asyncio
from contextlib import asynccontextmanager
import logging
import os

import stripe

logger = logging.getLogger(__name__)


async def recover_checkouts(sessions, interval: int, stop: asyncio.Event):
    from reconcile_checkout import reconcile_pending_orders

    while not stop.is_set():
        try:
            results = await asyncio.to_thread(
                reconcile_pending_orders, sessions, limit=25, should_stop=stop.is_set,
            )
            for order_id, outcome in results.items():
                if outcome.startswith("error"):
                    logger.warning("Checkout recovery for order #%s returned %s", order_id, outcome)
        except Exception as error:
            logger.warning("Checkout recovery pass failed (%s); will retry", type(error).__name__)

        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            pass


@asynccontextmanager
async def checkout_recovery_lifespan(_app):
    interval = int(os.getenv("CHECKOUT_RECONCILE_INTERVAL_SECONDS", "60"))
    if interval < 0:
        raise ValueError("CHECKOUT_RECONCILE_INTERVAL_SECONDS must be non-negative")

    key = os.getenv("STRIPE_SECRET_KEY", "")
    if not interval or not key.startswith("sk_test_"):
        yield
        return

    client = stripe.StripeClient(key, http_client=stripe.RequestsClient(timeout=10, max_network_retries=0))
    stop = asyncio.Event()
    task = asyncio.create_task(recover_checkouts(client.v1.checkout.sessions, interval, stop))
    try:
        yield
    finally:
        stop.set()
        await task
