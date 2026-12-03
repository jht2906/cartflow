import { useEffect, useState } from 'react'
import { listAccountOrders, listBrowserOrders } from './customerOrders'
import type { OrderSummary } from './customerOrders'
import type { Customer } from './customerSession'
import { formatMoney } from './money'
import { fulfilmentLabels } from './fulfilment'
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

function orderStatus(order: OrderSummary) {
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

type HistoryResult = { orders: OrderSummary[]; unavailable: number; next: number | null }

export default function OrderHistory({ customer }: { customer: Customer | null | undefined }) {
  const [result, setResult] = useState<HistoryResult | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [refresh, setRefresh] = useState(0)
  const [before, setBefore] = useState<number>()
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const signedIn = !!customer
  const sessionReady = customer !== undefined

  useEffect(() => {
    if (!sessionReady) return
    const controller = new AbortController()
    async function load() {
      try {
        const [account, browser] = await Promise.all([
          signedIn
            ? listAccountOrders(controller.signal, before)
            : { orders: [], next_before_id: null },
          before === undefined
            ? listBrowserOrders(controller.signal)
            : { orders: [], unavailable: 0 },
        ])
        if (controller.signal.aborted) return
        setResult((previous) => {
          const startingOrders = before === undefined ? browser.orders : previous?.orders ?? []
          const byId = new Map(startingOrders.map((order) => [order.id, order]))
          for (const order of account.orders) byId.set(order.id, order)
          const orders = [...byId.values()].sort((a, b) => b.id - a.id)
          return { orders, unavailable: before === undefined ? browser.unavailable : previous?.unavailable ?? 0,
            next: account.next_before_id }
        })
      } catch (failure) {
        if (!controller.signal.aborted) {
          setError(failure instanceof Error ? failure.message : 'Could not load orders.')
        }
      } finally {
        if (!controller.signal.aborted) setLoading(false)
      }
    }
    void load()
    return () => controller.abort()
  }, [before, refresh, sessionReady, signedIn])

  const orders = result?.orders ?? []
  const shown = filter === 'all' ? orders : orders.filter((order) => orderStatus(order).filter === filter)

  function refreshOrders() {
    setResult(null)
    setError('')
    setLoading(true)
    setBefore(undefined)
    setRefresh((value) => value + 1)
  }

  return (
    <main className="site-width history-page">
      <div className="history-heading">
        <div>
          <h1>My orders</h1>
          <p>View purchases and track payments and refunds.</p>
        </div>
        <button type="button" className="button button-secondary" disabled={loading} onClick={refreshOrders}>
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
      {loading && <p role="status">Loading orders...</p>}
      {error && <p role="alert">{error}</p>}
      {customer === null && (
        <p className="history-note">
          <a href="/account?return_to=%2Forders">Sign in</a> to see your account orders.
          Earlier guest receipts can still appear on this browser.
        </p>
      )}
      {!!result?.unavailable && (
        <p role="status" className="history-note">
          {result.unavailable === 1 ? 'One saved order could' : `${result.unavailable} saved orders could`} not be loaded. Try refreshing.
        </p>
      )}
      {result && orders.length === 0 && result.unavailable === 0 && (
        <section className="history-empty">
          <h2>No orders yet</h2>
          <p>Orders you place while signed in will appear here.</p>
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
                  {order.fulfilment_status && <small>{fulfilmentLabels[order.fulfilment_status]}</small>}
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
      {result?.next != null && (
        <button type="button" className="button button-secondary history-more" disabled={loading} onClick={() => {
          setError('')
          setLoading(true)
          setBefore(result.next ?? undefined)
          setRefresh((value) => value + 1)
        }}>Load older orders</button>
      )}
    </main>
  )
}
