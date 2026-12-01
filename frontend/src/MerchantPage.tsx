import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { formatMoney } from './money'
import AnalyticsDashboard from './AnalyticsDashboard'
import './MerchantPage.css'

const statuses = {
  pending_payment: 'Pending payment',
  paid: 'Paid',
  expired: 'Expired',
  placed: 'Placed (legacy)',
}

type Status = keyof typeof statuses
type Order = {
  id: number
  status: Status
  total_cents: number
  created_at: string
  paid_at: string | null
}

type OrderList = {
  orders: (Order & { needs_attention: boolean })[]
  currency: string
  next_before_id: number | null
}

type OrderDetail = Order & {
  currency: string
  stripe_session_id: string | null
  items: { product_id: number; name: string; quantity: number; unit_price_cents: number }[]
}

const dates = new Intl.DateTimeFormat('en-SG', {
  dateStyle: 'medium',
  timeStyle: 'short',
  timeZone: 'Asia/Singapore',
})

function formatDate(date: string) {
  return dates.format(new Date(date)) + ' SGT'
}

async function merchantRequest<T>(path: string, key: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(`/api/merchant/orders${path}`, {
    headers: { 'Merchant-Access-Key': key },
    cache: 'no-store',
    signal,
  })
  if (response.status === 401) throw new Error('Invalid merchant access key.')
  if (response.status === 503) throw new Error('Merchant access is not configured.')
  if (!response.ok) throw new Error('Could not load merchant orders. Try again.')
  return response.json()
}

function MerchantOrderDetail({ id, accessKey, close }: {
  id: number
  accessKey: string
  close: () => void
}) {
  const [order, setOrder] = useState<OrderDetail | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    merchantRequest<OrderDetail>(`/${id}`, accessKey, controller.signal)
      .then((result) => { if (!controller.signal.aborted) setOrder(result) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [accessKey, id])

  return (
    <section className="merchant-detail" aria-labelledby="merchant-order-heading">
      <div className="merchant-toolbar">
        <h2 id="merchant-order-heading">Order #{id}</h2>
        <button type="button" onClick={close}>Close details</button>
      </div>
      {error && <p role="alert">{error}</p>}
      {!order && !error && <p role="status">Loading order details...</p>}
      {order && (
        <>
          <dl>
            <dt>Status</dt><dd>{statuses[order.status]}</dd>
            <dt>Created</dt><dd>{formatDate(order.created_at)}</dd>
            {order.paid_at && <><dt>Paid</dt><dd>{formatDate(order.paid_at)}</dd></>}
            <dt>Stripe session</dt><dd>{order.stripe_session_id ?? 'Unavailable'}</dd>
          </dl>
          <ul className="merchant-items">
            {order.items.map((item) => (
              <li key={item.product_id}>
                <span>{item.name} x {item.quantity}</span>
                <span>{formatMoney(item.unit_price_cents * item.quantity, order.currency)}</span>
              </li>
            ))}
          </ul>
          <p><strong>Total {formatMoney(order.total_cents, order.currency)}</strong></p>
        </>
      )}
    </section>
  )
}

export default function MerchantPage() {
  const [view, setView] = useState<'orders' | 'sales'>('orders')
  const [draftKey, setDraftKey] = useState('')
  const [accessKey, setAccessKey] = useState('')
  const [status, setStatus] = useState<Status | ''>('')
  const [cursors, setCursors] = useState<number[]>([])
  const [list, setList] = useState<OrderList | null>(null)
  const [selected, setSelected] = useState<number | null>(null)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const before = cursors.at(-1)

  useEffect(() => {
    if (!accessKey) return
    const controller = new AbortController()
    const query = new URLSearchParams()
    if (status) query.set('status', status)
    if (before) query.set('before_id', String(before))
    merchantRequest<OrderList>(`?${query}`, accessKey, controller.signal)
      .then((result) => { if (!controller.signal.aborted) setList(result) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [accessKey, before, revision, status])

  function resetResults() {
    setError('')
    setList(null)
    setSelected(null)
  }

  function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    resetResults()
    setAccessKey(draftKey.trim())
    setDraftKey('')
    setRevision((value) => value + 1)
  }

  function disconnect() {
    resetResults()
    setAccessKey('')
    setView('orders')
    setStatus('')
    setCursors([])
  }

  const next = list?.next_before_id
  return (
    <main className="merchant-page">
      <a className="back-link" href="/">&#8592; Back to shop</a>
      <h1>Merchant dashboard</h1>
      {list && (
        <nav className="merchant-tabs" aria-label="Merchant views">
          <button type="button" aria-pressed={view === 'orders'} onClick={() => setView('orders')}>Orders</button>
          <button type="button" aria-pressed={view === 'sales'} onClick={() => setView('sales')}>Sales</button>
          <button type="button" onClick={disconnect}>Lock dashboard</button>
        </nav>
      )}
      {list && view === 'sales' ? <AnalyticsDashboard accessKey={accessKey} /> : (
        <>
        {(!list && (!accessKey || error)) ? (
          <form className="merchant-toolbar" onSubmit={connect}>
            <label>
              Merchant access key
              <input type="password" autoComplete="off" value={draftKey}
                onChange={(event) => setDraftKey(event.target.value)} required />
            </label>
            <button type="submit" disabled={!draftKey.trim()}>Open orders</button>
          </form>
        ) : (
          <div className="merchant-toolbar">
            <label>
              Status
              <select value={status} onChange={(event) => {
                resetResults()
                setCursors([])
                setStatus(event.target.value as Status | '')
              }}>
                <option value="">All statuses</option>
                {Object.entries(statuses).map(([value, label]) => (
                  <option key={value} value={value}>{label}</option>
                ))}
              </select>
            </label>
            <button type="button" onClick={() => {
              resetResults()
              setCursors([])
              setRevision((value) => value + 1)
            }}>Refresh orders</button>
          </div>
        )}
        {error && <p role="alert">{error}</p>}
        {accessKey && !list && !error && <p role="status">Loading orders...</p>}
        {list && (
          <>
            {list.orders.length === 0 ? <p>No matching orders.</p> : (
              <div className="merchant-table-wrap">
                <table>
                  <thead><tr><th scope="col">Order</th><th scope="col">Status</th><th scope="col">Total</th><th scope="col">Created</th></tr></thead>
                  <tbody>
                    {list.orders.map((order) => (
                      <tr key={order.id}>
                        <td><button type="button" onClick={() => setSelected(order.id)}>#{order.id}</button></td>
                        <td>
                          <span className={`status-pill status-${order.status}`}>{statuses[order.status]}</span>
                          {order.needs_attention && <small className="merchant-attention">Pending for 1 hour or longer</small>}
                        </td>
                        <td>{formatMoney(order.total_cents, list.currency)}</td>
                        <td>{formatDate(order.created_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {(cursors.length > 0 || next != null) && (
              <nav className="merchant-toolbar" aria-label="Order pages">
                <button type="button" disabled={cursors.length === 0} onClick={() => {
                  resetResults()
                  setCursors((values) => values.slice(0, -1))
                }}>Previous page</button>
                <button type="button" disabled={next == null} onClick={() => {
                  if (next == null) return
                  resetResults()
                  setCursors((values) => [...values, next])
                }}>Next page</button>
              </nav>
            )}
          </>
        )}
        {selected !== null && (
          <MerchantOrderDetail key={selected} id={selected} accessKey={accessKey} close={() => setSelected(null)} />
        )}
        </>
      )}
    </main>
  )
}
