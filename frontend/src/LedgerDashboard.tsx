import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { formatMoney } from './money'
import './LedgerDashboard.css'

type Entry = {
  id: number
  kind: string
  debit_account: string
  credit_account: string
  amount_cents: number
  order_id: number | null
  payout_id: number | null
  created_at: string
}

type Payout = {
  id: number
  status: 'reserved' | 'settled' | 'failed'
  amount_cents: number
}

type Summary = {
  available_cents: number
  reserved_cents: number
  settled_cents: number
  currency: string
  entries: Entry[]
  payouts: Payout[]
}

const entryLabels: Record<string, string> = {
  payment: 'Payment',
  fee: 'Processing fee',
  refund: 'Refund',
  refund_reversal: 'Refund reversal',
  payout_reserved: 'Payout reserved',
  payout_settled: 'Payout settled',
  payout_released: 'Payout released',
}

const accounts: Record<string, string> = {
  clearing: 'Provider clearing',
  available: 'Available',
  reserved: 'Reserved',
  fees: 'Fees',
}

const payoutLabels = { reserved: 'Reserved', settled: 'Settled', failed: 'Failed' }
const attemptKey = 'cartflow-demo-payout-attempt'
const dateFormat = new Intl.DateTimeFormat('en-SG', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Singapore' })

async function ledgerRequest<T>(path: string, key: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/merchant/${path}`, {
    ...options,
    headers: { 'Merchant-Access-Key': key, 'Content-Type': 'application/json' },
    cache: 'no-store',
  })
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Ledger request failed.')
  return data
}

function parseCents(amount: string) {
  if (!/^\d{1,10}(\.\d{1,2})?$/.test(amount.trim())) return 0
  const [whole, fraction = ''] = amount.trim().split('.')
  return Number(whole) * 100 + Number(fraction.padEnd(2, '0'))
}

export default function LedgerDashboard({ accessKey, openOrder }: {
  accessKey: string
  openOrder: (id: number) => void
}) {
  const [summary, setSummary] = useState<Summary | null>(null)
  const [amount, setAmount] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [revision, setRevision] = useState(0)
  const cents = parseCents(amount)

  useEffect(() => {
    const controller = new AbortController()
    ledgerRequest<Summary>('ledger', accessKey, { signal: controller.signal })
      .then((value) => { if (!controller.signal.aborted) setSummary(value) })
      .catch((failure: Error) => { if (!controller.signal.aborted) setError(failure.message) })
    return () => controller.abort()
  }, [accessKey, revision])

  async function changePayout(path: string, body: object) {
    setBusy(true)
    setError('')
    try {
      await ledgerRequest<Payout>(path, accessKey, { method: 'POST', body: JSON.stringify(body) })
      if (path === 'payouts') {
        sessionStorage.removeItem(attemptKey)
        setAmount('')
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not update the payout.')
    } finally {
      setRevision((value) => value + 1)
      setBusy(false)
    }
  }

  function reserve(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || cents <= 0) return
    const previous = JSON.parse(sessionStorage.getItem(attemptKey) ?? 'null')
    const key: string = previous?.cents === cents ? previous.key : crypto.randomUUID()
    sessionStorage.setItem(attemptKey, JSON.stringify({ cents, key }))
    void changePayout('payouts', { amount_cents: cents, request_key: key })
  }

  const currency = summary?.currency ?? 'SGD'
  return (
    <section className="ledger-dashboard" aria-labelledby="ledger-heading">
      <div className="merchant-toolbar ledger-heading">
        <div>
          <h2 id="ledger-heading">Ledger &amp; payouts</h2>
          <p>Sandbox balances use a 3% demo fee. Payouts are simulated.</p>
        </div>
        <button type="button" disabled={busy} onClick={() => {
          setError('')
          setRevision((value) => value + 1)
        }}>Refresh ledger</button>
      </div>
      {error && <p role="alert">{error}</p>}
      {!summary && !error && <p role="status">Loading ledger...</p>}
      {summary && (
        <>
          <dl className="sales-totals">
            <div><dt>Available</dt><dd>{formatMoney(summary.available_cents, currency)}</dd></div>
            <div><dt>Reserved for payouts</dt><dd>{formatMoney(summary.reserved_cents, currency)}</dd></div>
            <div><dt>Total settled</dt><dd>{formatMoney(summary.settled_cents, currency)}</dd></div>
          </dl>
          {summary.available_cents < 0 && <p>Refunds and fees exceed the remaining balance. Future payments reduce the shortfall.</p>}
          <section className="ledger-panel" aria-labelledby="payout-heading">
            <h3 id="payout-heading">Simulated payouts</h3>
            <form className="merchant-toolbar" onSubmit={reserve}>
              <label>
                Payout amount in SGD
                <input value={amount} onChange={(event) => setAmount(event.target.value)} inputMode="decimal" placeholder="10.00" required />
              </label>
              <button type="submit" disabled={busy || cents <= 0}>Reserve payout</button>
            </form>
            {summary.payouts.length === 0 && <p>No payouts yet.</p>}
            {summary.payouts.length > 0 && (
              <ul className="ledger-payouts">
                {summary.payouts.map((payout) => (
                  <li key={payout.id}>
                    <div><strong>Payout #{payout.id}</strong><p>{formatMoney(payout.amount_cents, currency)} &middot; {payoutLabels[payout.status]}</p></div>
                    {payout.status === 'reserved' && (
                      <div className="ledger-actions">
                        <button type="button" disabled={busy} onClick={() => void changePayout(`payouts/${payout.id}/resolve`, { status: 'settled' })}>
                          Simulate success
                        </button>
                        <button type="button" disabled={busy} onClick={() => void changePayout(`payouts/${payout.id}/resolve`, { status: 'failed' })}>
                          Simulate failure
                        </button>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <h3>Recent journal entries</h3>
          {summary.entries.length === 0 ? <p>Confirmed payments will appear here.</p> : (
            <div className="merchant-table-wrap">
              <table>
                <thead><tr><th scope="col">Entry</th><th scope="col">Debit</th><th scope="col">Credit</th><th scope="col">Amount</th><th scope="col">Source</th></tr></thead>
                <tbody>
                  {summary.entries.map((entry) => (
                    <tr key={entry.id}>
                      <td>{entryLabels[entry.kind]}<small className="ledger-date">{dateFormat.format(new Date(entry.created_at))}</small></td>
                      <td>{accounts[entry.debit_account]}</td>
                      <td>{accounts[entry.credit_account]}</td>
                      <td>{formatMoney(entry.amount_cents, currency)}</td>
                      <td>{entry.order_id !== null
                        ? <button type="button" onClick={() => openOrder(entry.order_id!)}>Order #{entry.order_id}</button>
                        : `Payout #${entry.payout_id}`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  )
}
