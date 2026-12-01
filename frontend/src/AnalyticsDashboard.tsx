import { useEffect, useState } from 'react'
import { formatMoney } from './money'

type AnalyticsSummary = {
  timezone: string
  totals: {
    order_count: number
    total_sales_cents: number
    units_sold: number
  }
  refunds: { refunded_cents: number; net_sales_cents: number }
  top_products: {
    product_id: number
    name: string
    units_sold: number
    sales_cents: number
  }[]
  daily_sales: {
    sale_date: string
    order_count: number
    sales_cents: number
  }[]
}

export default function AnalyticsDashboard({ accessKey }: { accessKey: string }) {
  const [summary, setSummary] = useState<AnalyticsSummary | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [refreshCount, setRefreshCount] = useState(0)

  useEffect(() => {
    const controller = new AbortController()

    async function loadAnalytics() {
      setLoading(true)
      setError('')

      try {
        const response = await fetch('/api/analytics/summary', {
          signal: controller.signal,
          cache: 'no-store',
          headers: { 'Merchant-Access-Key': accessKey },
        })

        if (!response.ok) {
          throw new Error(`Could not load analytics (${response.status})`)
        }

        const data: AnalyticsSummary = await response.json()
        setSummary(data)
      } catch (error) {
        if (!controller.signal.aborted) {
          setError(
            error instanceof Error
              ? error.message
              : 'Could not load analytics',
          )
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
        }
      }
    }

    void loadAnalytics()

    return () => controller.abort()
  }, [accessKey, refreshCount])

  return (
    <section className="sales-dashboard">
      <div className="merchant-toolbar">
        <h2>Sales overview</h2>
        <button onClick={() => setRefreshCount((count) => count + 1)} disabled={loading}>
          {loading ? 'Loading...' : 'Refresh analytics'}
        </button>
      </div>

      {error && <p role="alert">{error}</p>}

      {!loading && !error && summary && (
        <>
          <dl className="sales-totals">
            <div><dt>Gross sales</dt><dd>{formatMoney(summary.totals.total_sales_cents)}</dd></div>
            <div><dt>Refunded</dt><dd>{formatMoney(summary.refunds.refunded_cents)}</dd></div>
            <div><dt>Net sales</dt><dd>{formatMoney(summary.refunds.net_sales_cents)}</dd></div>
            <div><dt>Orders</dt><dd>{summary.totals.order_count}</dd></div>
            <div><dt>Units sold</dt><dd>{summary.totals.units_sold}</dd></div>
          </dl>

          <h3>Top products</h3>

          {summary.top_products.length === 0 ? (
            <p>No sales yet.</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th scope="col">Product</th>
                  <th scope="col">Units sold</th>
                  <th scope="col">Sales</th>
                </tr>
              </thead>
              <tbody>
                {summary.top_products.map((product) => (
                  <tr key={product.product_id}>
                    <td>{product.name}</td>
                    <td>{product.units_sold}</td>
                    <td>{formatMoney(product.sales_cents)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          <h3>Daily sales: last seven days</h3>
          <p>Dates use {summary.timezone} time.</p>

          <table>
            <thead>
              <tr>
                <th scope="col">Date</th>
                <th scope="col">Orders</th>
                <th scope="col">Sales</th>
              </tr>
            </thead>
            <tbody>
              {summary.daily_sales.map((day) => (
                <tr key={day.sale_date}>
                  <td>{day.sale_date}</td>
                  <td>{day.order_count}</td>
                  <td>{formatMoney(day.sales_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </section>
  )
}