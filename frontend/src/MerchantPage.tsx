import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { formatMoney } from './money'
import AnalyticsDashboard from './AnalyticsDashboard'
import LedgerDashboard from './LedgerDashboard'
import type { RefundRequest } from './refundRequest'
import { refundRequestLabels } from './refundRequest'
import DeliveryDetails from './DeliveryDetails'
import type { Address, FulfilmentStatus, Shipment } from './fulfilment'
import { fulfilmentLabels } from './fulfilment'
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
  fulfilment_status: FulfilmentStatus | null
  status: Status
  total_cents: number
  created_at: string
  paid_at: string | null
}

type OrderList = {
  orders: (Order & {
    needs_attention: boolean
    checkout_review_reason: string | null
    refund_request_status: RefundRequest['status'] | null
    refund_status: RefundStatus | null
  })[]
  currency: string
  next_before_id: number | null
}

const refundStatuses = {
  requested: 'Refund submitted',
  pending: 'Refund pending',
  requires_action: 'Refund needs action',
  succeeded: 'Refunded',
  failed: 'Refund failed',
  canceled: 'Refund canceled',
}

type RefundStatus = keyof typeof refundStatuses
type Refund = { amount_cents: number; status: RefundStatus; updated_at: string }

function OrderStatus({ status, refundStatus }: { status: Status; refundStatus?: RefundStatus | null }) {
  const display = refundStatus === 'succeeded' ? 'refunded' : status
  return <span className={`status-pill status-${display}`}>{display === 'refunded' ? 'Refunded' : statuses[display]}</span>
}

type OrderDetail = Order & {
  delivery_address: Address | null
  shipment: Shipment | null
  refund: Refund | null
  refund_request: RefundRequest | null
  currency: string
  stripe_session_id: string | null
  checkout_review_reason: string | null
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

function MerchantOrderDetail({ id, accessKey, close, onOrderChange }: {
  id: number
  accessKey: string
  close: () => void
  onOrderChange: (order: OrderDetail) => void
}) {
  const [order, setOrder] = useState<OrderDetail | null>(null)
  const [confirmRefund, setConfirmRefund] = useState(false)
  const [refunding, setRefunding] = useState(false)
  const [carrier, setCarrier] = useState('')
  const [tracking, setTracking] = useState('')
  const [shipping, setShipping] = useState(false)
  const [shippingError, setShippingError] = useState('')
  const [refundError, setRefundError] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    merchantRequest<OrderDetail>(`/${id}`, accessKey, controller.signal)
      .then((result) => { if (!controller.signal.aborted) setOrder(result) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [accessKey, id])

  async function updateRefund(action: 'refund' | 'refund-request/decline') {
    if (!order || refunding) return
    setRefunding(true)
    setConfirmRefund(false)
    setRefundError('')
    try {
      const response = await fetch(`/api/merchant/orders/${id}/${action}`, {
        method: 'POST',
        headers: { 'Merchant-Access-Key': accessKey },
      })
      const result = await response.json()
      if (!response.ok) {
        throw new Error(typeof result.detail === 'string' ? result.detail : 'Could not check refund.')
      }
      const detail = await merchantRequest<OrderDetail>(
        `/${id}`, accessKey, AbortSignal.timeout(10000),
      )
      setOrder(detail)
      onOrderChange(detail)
    } catch (failure) {
      setRefundError(failure instanceof Error ? failure.message : 'Could not update the refund.')
      // Approval may already have been recorded even if Stripe's reply was lost.
      try {
        const detail = await merchantRequest<OrderDetail>(`/${id}`, accessKey, AbortSignal.timeout(10000))
        setOrder(detail)
        onOrderChange(detail)
      } catch {
        // Keep the last visible order and the original error.
      }
    } finally {
      setRefunding(false)
    }
  }

  async function shipOrder(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!order || shipping || !carrier.trim() || !tracking.trim()) return
    setShipping(true)
    setShippingError('')
    try {
      const response = await fetch(`/api/merchant/orders/${id}/shipment`, {
        method: 'POST',
        headers: { 'Merchant-Access-Key': accessKey, 'Content-Type': 'application/json' },
        body: JSON.stringify({ carrier, tracking_number: tracking }),
      })
      const result = await response.json()
      if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Could not save shipment.')
      const detail: OrderDetail = { ...order, fulfilment_status: 'shipped', shipment: result }
      setOrder(detail)
      onOrderChange(detail)
    } catch (failure) {
      setShippingError(failure instanceof Error ? failure.message : 'Could not save shipment.')
    } finally {
      setShipping(false)
    }
  }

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
            <dt>Status</dt><dd><OrderStatus status={order.status} refundStatus={order.refund?.status} /></dd>
            <dt>Created</dt><dd>{formatDate(order.created_at)}</dd>
            {order.paid_at && <><dt>Paid</dt><dd>{formatDate(order.paid_at)}</dd></>}
            <dt>Stripe session</dt><dd>{order.stripe_session_id ?? 'Unavailable'}</dd>
            {order.checkout_review_reason && (
              <><dt>Checkout needs review</dt><dd>{order.checkout_review_reason}</dd></>
            )}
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
          {order.delivery_address && (
            <section aria-labelledby="merchant-shipping-heading" className="merchant-refund">
              <h3 id="merchant-shipping-heading">Fulfilment</h3>
              <DeliveryDetails address={order.delivery_address} status={order.fulfilment_status} shipment={order.shipment} />
              {order.fulfilment_status === 'ready_to_ship' && (
                <form className="merchant-toolbar" onSubmit={shipOrder}>
                  <label>Carrier
                    <input required maxLength={80} value={carrier} onChange={(event) => setCarrier(event.target.value)} />
                  </label>
                  <label>Tracking number
                    <input required maxLength={120} value={tracking} onChange={(event) => setTracking(event.target.value)} />
                  </label>
                  <button type="submit" disabled={shipping || !carrier.trim() || !tracking.trim()}>
                    {shipping ? 'Saving...' : 'Mark shipped'}
                  </button>
                </form>
              )}
              {shippingError && <p role="alert">{shippingError}</p>}
            </section>
          )}
          <section aria-labelledby="refund-heading" className="merchant-refund">
            <h3 id="refund-heading">Refund</h3>
            {order.refund_request && (
              <div className="merchant-request">
                <strong>{refundRequestLabels[order.refund_request.status]}</strong>
                <p>{order.refund_request.reason}</p>
              </div>
            )}
            {order.refund && (
              <p role="status">
                {formatMoney(order.refund.amount_cents, order.currency)} &middot; {refundStatuses[order.refund.status]}
              </p>
            )}
            {refundError && <p role="alert">{refundError}</p>}
            {order.status === 'paid' && order.stripe_session_id && order.total_cents > 0 && !order.refund && order.refund_request?.status !== 'declined' && !confirmRefund && (
              <button type="button" disabled={refunding} onClick={() => setConfirmRefund(true)}>
                {order.refund_request?.status === 'pending' ? 'Approve and refund' : refundError ? 'Retry full refund' : 'Issue full refund'}
              </button>
            )}
            {order.refund_request?.status === 'pending' && !confirmRefund && (
              <button type="button" disabled={refunding} onClick={() => updateRefund('refund-request/decline')}>
                Decline request
              </button>
            )}
            {confirmRefund && (
              <>
                <p>Return {formatMoney(order.total_cents, order.currency)} to the original payment method in Stripe test mode. Inventory is handled separately.</p>
                <div className="merchant-toolbar">
                  <button type="button" onClick={() => updateRefund('refund')}>Confirm refund</button>
                  <button type="button" onClick={() => setConfirmRefund(false)}>Cancel</button>
                </div>
              </>
            )}
            {order.refund && ['requested', 'pending', 'requires_action'].includes(order.refund.status) && (
              <button type="button" disabled={refunding} onClick={() => updateRefund('refund')}>Check Stripe refund</button>
            )}
            {refunding && <p role="status">Checking Stripe...</p>}
            {!order.refund && (order.status !== 'paid' || !order.stripe_session_id || order.total_cents <= 0) && (
              <p>No refundable Stripe payment.</p>
            )}
          </section>
        </>
      )}
    </section>
  )
}

export default function MerchantPage() {
  const [view, setView] = useState<'orders' | 'sales' | 'ledger'>('orders')
  const [draftKey, setDraftKey] = useState('')
  const [accessKey, setAccessKey] = useState('')
  const [status, setStatus] = useState<Status | ''>('')
  const [refundReview, setRefundReview] = useState(false)
  const [readyToShip, setReadyToShip] = useState(false)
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
    if (refundReview) query.set('refund_review', 'true')
    if (readyToShip) query.set('ready_to_ship', 'true')
    if (before) query.set('before_id', String(before))
    merchantRequest<OrderList>(`?${query}`, accessKey, controller.signal)
      .then((result) => { if (!controller.signal.aborted) setList(result) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [accessKey, before, readyToShip, refundReview, revision, status])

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
    setRefundReview(false)
    setReadyToShip(false)
    setCursors([])
  }

  const updateOrderRow = useCallback((detail: OrderDetail) => {
    setList((current) => current && {
      ...current,
      orders: current.orders.flatMap((row) => {
        if (row.id !== detail.id) return [row]
        const review = detail.refund_request?.status ?? null
        if ((refundReview && review !== 'pending') || (readyToShip && detail.fulfilment_status !== 'ready_to_ship')) return []
        return [{ ...row, fulfilment_status: detail.fulfilment_status, refund_status: detail.refund?.status ?? null, refund_request_status: review }]
      }),
    })
  }, [readyToShip, refundReview])

  const next = list?.next_before_id
  return (
    <main className="merchant-page">
      <a className="back-link" href="/">&#8592; Back to shop</a>
      <h1>Merchant dashboard</h1>
      {list && (
        <nav className="merchant-tabs" aria-label="Merchant views">
          <button type="button" aria-pressed={view === 'orders'} onClick={() => setView('orders')}>Orders</button>
          <button type="button" aria-pressed={view === 'sales'} onClick={() => setView('sales')}>Sales</button>
          <button type="button" aria-pressed={view === 'ledger'} onClick={() => setView('ledger')}>Ledger &amp; payouts</button>
          <button type="button" onClick={disconnect}>Lock dashboard</button>
        </nav>
      )}
      {list && view === 'ledger' ? <LedgerDashboard accessKey={accessKey} openOrder={(id) => {
        setSelected(id)
        setView('orders')
      }} /> : list && view === 'sales' ? <AnalyticsDashboard accessKey={accessKey} /> : (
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
            <label className="merchant-review-filter">
            <input type="checkbox" checked={refundReview} onChange={(event) => {
              resetResults()
              setCursors([])
              setRefundReview(event.target.checked)
              if (event.target.checked) setReadyToShip(false)
            }} />
            Refunds awaiting review
          </label>
          <label className="merchant-review-filter">
            <input type="checkbox" checked={readyToShip} onChange={(event) => {
              resetResults()
              setCursors([])
              setReadyToShip(event.target.checked)
              if (event.target.checked) {
                setRefundReview(false)
                setStatus('')
              }
            }} />
            Ready to ship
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
                          <OrderStatus status={order.status} refundStatus={order.refund_status} />
                          {order.fulfilment_status && <small className="merchant-attention">{fulfilmentLabels[order.fulfilment_status]}</small>}
                          {order.refund_status && order.refund_status !== 'succeeded' && (
                            <small className="merchant-attention">{refundStatuses[order.refund_status]}</small>
                          )}
                          {order.refund_request_status === 'pending' && (
                            <small className="merchant-attention">Refund requested</small>
                          )}
                          {order.checkout_review_reason
                            ? <small className="merchant-attention">Checkout needs review: {order.checkout_review_reason}</small>
                            : order.needs_attention && <small className="merchant-attention">Pending for 1 hour or longer</small>}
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
          <MerchantOrderDetail
            key={selected}
            id={selected}
            accessKey={accessKey}
            close={() => setSelected(null)}
            onOrderChange={updateOrderRow}
          />
        )}
        </>
      )}
    </main>
  )
}
