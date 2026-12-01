import { useEffect, useRef, useState } from 'react'
import AnalyticsDashboard from './AnalyticsDashboard'

type Product = {
  id: number
  name: string
  price_cents: number
  stock: number
}

const returnParams = new URLSearchParams(window.location.search)
const orderParam = returnParams.get('checkout_order')
const returnedOrderId = orderParam && /^[1-9][0-9]*$/.test(orderParam) ? orderParam : null
const cancelled = returnParams.has('checkout_cancelled')

type CheckoutAttempt = { payload: string; key: string }

function App() {
  const [products, setProducts] = useState<Product[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [cart, setCart] = useState<Record<number, number>>(
    () => JSON.parse(sessionStorage.getItem('cartflow-cart') ?? '{}'),
  )
  const [checkingOut, setCheckingOut] = useState(false)
  const [checkoutError, setCheckoutError] = useState('')
  const [paymentStatus, setPaymentStatus] = useState('')
  const [orderToCheck, setOrderToCheck] = useState(returnedOrderId)
  const checkoutAttempt = useRef<CheckoutAttempt | null>(
    JSON.parse(sessionStorage.getItem('cartflow-attempt') ?? 'null'),
  )

  useEffect(() => {
    sessionStorage.setItem('cartflow-cart', JSON.stringify(cart))
  }, [cart])

  useEffect(() => {
    if (!orderToCheck) return
    const controller = new AbortController()
    let timer: number | undefined

    async function checkPayment(remaining: number) {
      try {
        const response = await fetch(`/api/orders/${orderToCheck}`, {
          signal: controller.signal,
          cache: 'no-store',
        })
        if (!response.ok) throw new Error('Could not check payment status')
        const order = await response.json()
        if (controller.signal.aborted) return
        if (order.status === 'paid') {
          const matchingOrder = sessionStorage.getItem('cartflow-order') === orderToCheck
          if (matchingOrder) {
            checkoutAttempt.current = null
            sessionStorage.removeItem('cartflow-attempt')
            sessionStorage.removeItem('cartflow-order')
            setCart({})
          }
          setPaymentStatus(`Payment confirmed for order #${order.id}.`)
        } else if (order.status === 'expired') {
          setPaymentStatus('Checkout expired. Your items are available to order again.')
          if (sessionStorage.getItem('cartflow-order') === orderToCheck) {
            checkoutAttempt.current = null
            sessionStorage.removeItem('cartflow-attempt')
            sessionStorage.removeItem('cartflow-order')
          }
        } else if (order.status === 'pending_payment' && remaining > 0) {
          setPaymentStatus('Waiting for payment confirmation...')
          timer = window.setTimeout(() => void checkPayment(remaining - 1), 1500)
        } else if (order.status === 'pending_payment') {
          setPaymentStatus('Payment is still pending. Reload this page to check again.')
        } else {
          setPaymentStatus('This order has no Stripe payment status.')
        }
      } catch {
        if (!controller.signal.aborted) {
          setPaymentStatus('Could not check payment status. Reload this page to try again.')
        }
      }
    }

    void checkPayment(12)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [orderToCheck])

  useEffect(() => {
    const controller = new AbortController()

    async function loadProducts() {
      try {
        const response = await fetch('/api/products', {
          signal: controller.signal,
        })

        if (!response.ok) {
          throw new Error(`Could not load products (${response.status})`)
        }

        const data: Product[] = await response.json()
        setProducts(data)
      } catch (error) {
        if (!controller.signal.aborted) {
          setError(
            error instanceof Error ? error.message : 'Something went wrong',
          )
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
        }
      }
    }

    void loadProducts()

    return () => controller.abort()
  }, [])

  function addToCart(product: Product) {
    setCart((current) => {
      const quantity = current[product.id] ?? 0

      if (quantity >= product.stock) {
        return current
      }

      return {
        ...current,
        [product.id]: quantity + 1,
      }
    })
  }

  function removeFromCart(productId: number) {
    setCart((current) => {
      const updated = { ...current }
      delete updated[productId]
      return updated
    })
  }

  const cartItems = products
    .filter((product) => (cart[product.id] ?? 0) > 0)
    .map((product) => ({
      ...product,
      quantity: cart[product.id],
    }))

  const cartTotalCents = cartItems.reduce(
    (total, item) => total + item.price_cents * item.quantity,
    0,
  )

  async function checkout() {
    if (cartItems.length === 0 || checkingOut) {
      return
    }

    const payload = JSON.stringify({
      items: cartItems
        .map((item) => ({
          product_id: item.id,
          quantity: item.quantity,
        }))
        .sort((a, b) => a.product_id - b.product_id),
    })

    if (checkoutAttempt.current?.payload !== payload) {
      checkoutAttempt.current = {
        payload,
        key: crypto.randomUUID(),
      }
    }

    sessionStorage.setItem('cartflow-attempt', JSON.stringify(checkoutAttempt.current))
    const idempotencyKey = checkoutAttempt.current.key

    setCheckingOut(true)
    setCheckoutError('')
    setPaymentStatus('')

    try {
      const response = await fetch('/api/checkout', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Idempotency-Key': idempotencyKey,
        },
        body: payload,
      })

      if (!response.ok) {
        const body = await response.json()

        throw new Error(
          typeof body.detail === 'string'
            ? body.detail
            : 'Could not place your order',
        )
      }

      const checkout = await response.json()
      const orderId = String(checkout.order_id)
      sessionStorage.setItem('cartflow-order', orderId)
      if (checkout.checkout_url) {
        window.location.assign(checkout.checkout_url)
      } else {
        const url = new URL(window.location.href)
        url.searchParams.delete('checkout_cancelled')
        url.searchParams.set('checkout_order', orderId)
        window.history.replaceState(null, '', url)
        setOrderToCheck(orderId)
      }
    } catch (error) {
      // Keep the key so retrying the same purchase is safe.
      setCheckoutError(
        error instanceof TypeError
          ? 'Connection lost. Retry with the same cart to reuse the checkout key.'
          : error instanceof Error
            ? error.message
            : 'An unexpected error occurred. Check your orders before retrying.',
      )
    } finally {
      setCheckingOut(false)
    }
  }

  return (
    <main>
      <h1>CartFlow</h1>
      <p>Browse our products.</p>

      {loading && <p>Loading products…</p>}
      {error && <p role="alert">{error}</p>}

      {!loading && !error && products.length === 0 && (
        <p>No products available.</p>
      )}

      <ul>
        {products.map((product) => (
          <li key={product.id}>
            <h2>{product.name}</h2>
            <p>Price: {(product.price_cents / 100).toFixed(2)}</p>
            <p>In stock: {product.stock}</p>

            <button
              onClick={() => addToCart(product)}
              disabled={
                checkingOut ||
                (cart[product.id] ?? 0) >= product.stock
              }
            >
              {product.stock === 0 ? 'Out of stock' : 'Add to cart'}
            </button>
          </li>
        ))}
      </ul>

      <section>
        <h2>Your cart</h2>

        {cartItems.length === 0 ? (
          <p>Your cart is empty.</p>
        ) : (
          <>
            <ul>
              {cartItems.map((item) => (
                <li key={item.id}>
                  <span>
                    {item.name} × {item.quantity}
                    {' — '}
                    {(
                      (item.price_cents * item.quantity) / 100
                    ).toFixed(2)}
                  </span>
                  {' '}
                  <button
                    onClick={() => removeFromCart(item.id)}
                    disabled={checkingOut}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>

            <p>Total: {(cartTotalCents / 100).toFixed(2)}</p>

            <button onClick={checkout} disabled={checkingOut}>
              {checkingOut ? 'Placing order…' : 'Checkout'}
            </button>
          </>
        )}
      </section>

      {cancelled && !orderToCheck && (
        <p role="status">You left Stripe Checkout. Use Checkout to resume the same cart.</p>
      )}
      {checkoutError && <p role="alert">{checkoutError}</p>}

      {paymentStatus && <p role="status">{paymentStatus}</p>}
      <AnalyticsDashboard />
    </main>
  )
}

export default App