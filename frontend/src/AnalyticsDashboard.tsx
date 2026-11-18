import { useEffect, useState } from 'react'

type AnalyticsSummary = {
  timezone: string
  totals: {
    order_count: number
    total_sales_cents: number
    units_sold: number
  }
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

function formatMoney(cents: number) {
  return (cents / 100).toFixed(2)
}

export default function AnalyticsDashboard() {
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
  }, [refreshCount])

  return (
    <section>
      <h2>Sales dashboard</h2>
      <p>Demo sales from simulated checkout.</p>

      <button
        onClick={() => setRefreshCount((count) => count + 1)}
        disabled={loading}
      >
        {loading ? 'Loading…' : 'Refresh analytics'}
      </button>

      {error && <p role="alert">{error}</p>}

      {!loading && !error && summary && (
        <>
          <h3>All-time totals</h3>

          <dl>
            <dt>Total sales</dt>
            <dd>{formatMoney(summary.totals.total_sales_cents)}</dd>

            <dt>Orders</dt>
            <dd>{summary.totals.order_count}</dd>

            <dt>Units sold</dt>
            <dd>{summary.totals.units_sold}</dd>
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