import { useEffect, useState } from 'react'
import { listCustomerOrders } from './customerOrders'
import type { CustomerOrder } from './customerOrders'
import { formatMoney } from './money'
import './OrderHistory.css'

const filters = [
  { id: 'all', label: 'All orders' },
  { id: 'pending', label: 'Pending payment' },
  { id: 'paid', label: 'Paid' },
  { id: 'refunds', label: 'Refunds' },
  { id: 'expired', label: 'Expired' },
] as const

type Filter = typeof filters[number]['id']

const dates = new Intl.DateTimeFormat('en-SG', { dateStyle: 'medium', timeZone: 'Asia/Singapore' })

function orderStatus(order: CustomerOrder) {
  if (order.refund?.status === 'succeeded') return { label: 'Refunded', tone: 'refunded', filter: 'refunds' }
  if (order.refund?.status === 'failed' || order.refund?.status === 'canceled') {
    return { label: order.refund.status === 'failed' ? 'Refund failed' : 'Refund canceled', tone: 'expired', filter: 'refunds' }
  }
  if (order.refund || order.refund_request?.status === 'approved') {
    return { label: 'Refund pending', tone: 'pending_payment', filter: 'refunds' }
  }
  if (order.refund_request?.status === 'pending') {
    return { label: 'Refund requested', tone: 'pending_payment', filter: 'refunds' }
  }
  if (order.refund_request?.status === 'declined') {
    return { label: 'Refund declined', tone: 'expired', filter: 'refunds' }
  }
  if (order.status === 'pending_payment') return { label: 'Payment pending', tone: 'pending_payment', filter: 'pending' }
  if (order.status === 'expired') return { label: 'Checkout expired', tone: 'expired', filter: 'expired' }
  if (order.status === 'placed') return { label: 'Order placed', tone: 'placed', filter: 'all' }
  return { label: 'Paid', tone: 'paid', filter: 'paid' }
}

export default function OrderHistory() {
  const [result, setResult] = useState<Awaited<ReturnType<typeof listCustomerOrders>> | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [refresh, setRefresh] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    async function load() {
      const history = await listCustomerOrders(controller.signal)
      if (!controller.signal.aborted) setResult(history)
    }
    void load()
    return () => controller.abort()
  }, [refresh])

  const orders = result?.orders ?? []
  const shown = filter === 'all' ? orders : orders.filter((order) => orderStatus(order).filter === filter)

  function refreshOrders() {
    setResult(null)
    setRefresh((value) => value + 1)
  }

  return (
    <main className="site-width history-page">
      <div className="history-heading">
        <div>
          <h1>My orders</h1>
          <p>View purchases and track payments and refunds.</p>
        </div>
        <button type="button" className="button button-secondary" disabled={!result} onClick={refreshOrders}>
          Refresh orders
        </button>
      </div>
      {orders.length > 0 && (
        <div className="history-filters" aria-label="Filter orders">
          {filters.map(({ id, label }) => (
            <button type="button" className="button button-secondary" key={id}
              aria-pressed={filter === id} onClick={() => setFilter(id)}>
              {label}
            </button>
          ))}
        </div>
      )}
      {!result && <p role="status">Loading orders...</p>}
      {!!result?.unavailable && (
        <p role="status" className="history-note">
          {result.unavailable === 1 ? 'One saved order could' : `${result.unavailable} saved orders could`} not be loaded. Try refreshing.
        </p>
      )}
      {result && orders.length === 0 && result.unavailable === 0 && (
        <section className="history-empty">
          <h2>No orders yet</h2>
          <p>Orders placed in this browser will appear here.</p>
          <a href="/" className="button button-primary">Browse the shop</a>
        </section>
      )}
      {orders.length > 0 && shown.length === 0 && <p>No orders match this filter.</p>}
      {shown.length > 0 && (
        <ul className="history-list">
          {shown.map((order) => {
            const status = orderStatus(order)
            const itemCount = order.items.reduce((total, item) => total + item.quantity, 0)
            return (
              <li key={order.id} className="history-card">
                <div>
                  <h2>Order #{order.id}</h2>
                  <p><time dateTime={order.created_at}>{dates.format(new Date(order.created_at))}</time> &middot; {itemCount} {itemCount === 1 ? 'item' : 'items'}</p>
                  <p className="history-products">{order.items.map((item) => item.name).join(', ')}</p>
                </div>
                <div className="history-summary">
                  <span className={`status-pill status-${status.tone}`}>{status.label}</span>
                  <strong>{formatMoney(order.total_cents, order.currency)}</strong>
                  <a className="button button-secondary" href={`/order/${order.id}`} aria-label={`View order #${order.id}`}>
                    View order
                  </a>
                </div>
              </li>
            )
          })}
        </ul>
      )}
    </main>
  )
}
