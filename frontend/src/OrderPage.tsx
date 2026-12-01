import { useEffect, useState } from 'react'
import { formatMoney } from './money'
import './OrderPage.css'

type Order = {
  id: number
  status: 'pending_payment' | 'paid' | 'expired' | 'placed'
  total_cents: number
  currency: string
  created_at: string
  paid_at: string | null
  checkout_url: string | null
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
