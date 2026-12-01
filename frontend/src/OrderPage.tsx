import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import type { RefundRequest } from './refundRequest'
import { refundRequestLabels } from './refundRequest'
import { formatMoney } from './money'
import './OrderPage.css'

type Order = {
  id: number
  status: 'pending_payment' | 'paid' | 'expired' | 'placed'
  total_cents: number
  currency: string
  created_at: string
  paid_at: string | null
  refund: { amount_cents: number; status: string } | null
  checkout_url: string | null
  refund_request: RefundRequest | null
  can_request_refund: boolean
  items: {
    product_id: number
    name: string
    quantity: number
    unit_price_cents: number
  }[]
}

const statuses = {
  pending_payment: 'Payment pending',
  paid: 'Payment confirmed',
  expired: 'Checkout expired',
  placed: 'Order placed',
}

const dateFormat = new Intl.DateTimeFormat('en-SG', {
  dateStyle: 'medium',
  timeStyle: 'short',
  timeZone: 'Asia/Singapore',
})

function clearCheckout(orderId: string, key: string | null, clearCart: boolean) {
  if (sessionStorage.getItem('cartflow-order') !== orderId) return

  const attempt = JSON.parse(sessionStorage.getItem('cartflow-attempt') ?? 'null')
  sessionStorage.removeItem('cartflow-order')
  if (attempt?.key === key) {
    sessionStorage.removeItem('cartflow-attempt')
    if (clearCart) sessionStorage.removeItem('cartflow-cart')
  }
}

export default function OrderPage({ orderId }: { orderId: string }) {
  const [order, setOrder] = useState<Order | null>(null)
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(true)
  const [refresh, setRefresh] = useState(0)
  const [reason, setReason] = useState('')
  const [submittingRefund, setSubmittingRefund] = useState(false)
  const [refundRequestError, setRefundRequestError] = useState('')

  async function requestRefund(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const key = sessionStorage.getItem(`cartflow-order-key:${orderId}`)
    if (!key || submittingRefund || !reason.trim()) return
    setSubmittingRefund(true)
    setRefundRequestError('')
    try {
      const response = await fetch(`/api/orders/${orderId}/refund-request`, {
        method: 'POST',
        headers: { 'Order-Access-Key': key, 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason }),
      })
      const result = await response.json()
      if (!response.ok) {
        throw new Error(typeof result.detail === 'string' ? result.detail : 'Could not send the refund request.')
      }
      setOrder((current) => current && { ...current, refund_request: result, can_request_refund: false })
      setReason('')
    } catch (failure) {
      setRefundRequestError(failure instanceof Error ? failure.message : 'Could not send the refund request.')
    } finally {
      setSubmittingRefund(false)
    }
  }

  useEffect(() => {
    if (window.location.pathname !== `/order/${orderId}`) {
      window.history.replaceState(null, '', `/order/${orderId}`)
    }
    const controller = new AbortController()
    let timer: number | undefined
    let accessKey = sessionStorage.getItem(`cartflow-order-key:${orderId}`)
    if (!accessKey && sessionStorage.getItem('cartflow-order') === orderId) {
      const previousAttempt = JSON.parse(sessionStorage.getItem('cartflow-attempt') ?? 'null')
      accessKey = previousAttempt?.key ?? null
      if (accessKey) sessionStorage.setItem(`cartflow-order-key:${orderId}`, accessKey)
    }

    async function loadOrder(remaining: number) {
      try {
        const response = await fetch(`/api/orders/${orderId}`, {
          signal: controller.signal,
          cache: 'no-store',
          headers: accessKey ? { 'Order-Access-Key': accessKey } : {},
        })
        if (response.status === 404) {
          throw new Error('Order unavailable. Open it in the browser tab where you checked out.')
        }
        if (!response.ok) throw new Error('Could not load this order. Try again.')
        const current: Order = await response.json()
        if (controller.signal.aborted) return
        setOrder(current)
        sessionStorage.setItem('cartflow-last-order', orderId)
        if (current.status === 'pending_payment' && remaining > 0) {
          timer = window.setTimeout(() => void loadOrder(remaining - 1), 1500)
          return
        }
        if (current.status === 'paid' || current.status === 'expired') {
          clearCheckout(orderId, accessKey, current.status === 'paid')
        }
        setChecking(false)
      } catch (failure) {
        if (!controller.signal.aborted) {
          setError(failure instanceof Error ? failure.message : 'Could not load this order.')
          setChecking(false)
        }
      }
    }

    void loadOrder(12)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [orderId, refresh])

  function checkAgain() {
    setChecking(true)
    setError('')
    setRefresh((current) => current + 1)
  }

  function rebuildCart() {
    if (!order) return
    sessionStorage.setItem('cartflow-cart', JSON.stringify(
      Object.fromEntries(order.items.map((item) => [item.product_id, item.quantity])),
    ))
    sessionStorage.removeItem('cartflow-attempt')
    sessionStorage.removeItem('cartflow-order')
    window.location.assign('/#cart')
  }

  return (
    <main className="order-page">
      <a className="back-link" href="/">&#8592; Back to shop</a>
      <h1>Order #{orderId}</h1>
      {!order && checking && <p role="status">Loading order...</p>}
      {error && <p role="alert">{error}</p>}
      {order && (
        <>
          <section className="order-panel" aria-labelledby="order-status">
            <h2 id="order-status" role="status" className={`status-pill status-${order.status}`}>{statuses[order.status]}</h2>
            <p>Placed {dateFormat.format(new Date(order.created_at))} SGT</p>
            {order.paid_at && <p>Paid {dateFormat.format(new Date(order.paid_at))} SGT</p>}
            {order.refund?.status === 'succeeded' && (
              <p><strong>Refunded {formatMoney(order.refund.amount_cents, order.currency)}</strong></p>
            )}
            {order.refund && ['pending', 'requires_action'].includes(order.refund.status) && (
              <p>Refund is being processed.</p>
            )}
            {order.status === 'pending_payment' && (
              <p>Stripe is still confirming payment. If you left checkout before paying, you can resume it.</p>
            )}
            {order.status === 'expired' && <p>The stock reservation was released. You can rebuild your cart and check availability again.</p>}
          </section>
          <section className="order-panel" aria-labelledby="order-items">
            <h2 id="order-items">Items</h2>
            <ul className="order-items">
              {order.items.map((item) => (
                <li key={item.product_id}>
                  <span><strong>{item.name}</strong><small>{item.quantity} × {formatMoney(item.unit_price_cents, order.currency)}</small></span>
                  <span>{formatMoney(item.quantity * item.unit_price_cents, order.currency)}</span>
                </li>
              ))}
            </ul>
            <p className="order-total"><strong>Total</strong><strong>{formatMoney(order.total_cents, order.currency)}</strong></p>
          </section>
        </>
      )}
      {order?.refund_request && (
        <section className="order-panel" aria-labelledby="refund-request-heading">
          <h2 id="refund-request-heading">Refund request</h2>
          <p role="status">{refundRequestLabels[order.refund_request.status]}</p>
          <p>{order.refund_request.reason}</p>
          {order.refund_request.status === 'approved' && order.refund?.status === 'requested' && (
            <p>The merchant approved your request. Stripe has yet to confirm the refund.</p>
          )}
          {order.refund_request.status === 'approved' && ['failed', 'canceled'].includes(order.refund?.status ?? '') && (
            <p>Stripe could not complete the refund. Contact the merchant for help.</p>
          )}
          {(order.refund_request.status === 'pending' || (
            order.refund_request.status === 'approved' &&
            ['requested', 'pending', 'requires_action'].includes(order.refund?.status ?? '')
          )) && (
            <button type="button" className="button button-secondary" disabled={checking} onClick={checkAgain}>
              Check refund status
            </button>
          )}
        </section>
      )}
      {order?.can_request_refund && (
        <section className="order-panel" aria-labelledby="request-refund-heading">
          <h2 id="request-refund-heading">Request a refund</h2>
          <p>The merchant will review your request before issuing a refund.</p>
          <form className="refund-request-form" onSubmit={requestRefund}>
            <label htmlFor="refund-reason">Reason for requesting a refund</label>
            <textarea id="refund-reason" rows={3} maxLength={500} required value={reason}
              onChange={(event) => setReason(event.target.value)} />
            {refundRequestError && <p role="alert">{refundRequestError}</p>}
            <button type="submit" className="button button-secondary" disabled={submittingRefund || !reason.trim()}>
              {submittingRefund ? 'Sending request...' : 'Send refund request'}
            </button>
          </form>
        </section>
      )}
      <div className="order-actions">
        {!error && order?.status === 'pending_payment' && order.checkout_url && (
          <a className="button button-primary order-action" href={order.checkout_url}>Resume Stripe checkout</a>
        )}
        {!checking && (error || order?.status === 'pending_payment') && (
          <button className="button button-primary order-action" onClick={checkAgain}>Check status again</button>
        )}
        {!error && order?.status === 'expired' && (
          <button className="button button-primary order-action" onClick={rebuildCart}>Rebuild cart</button>
        )}
      </div>
    </main>
  )
}
