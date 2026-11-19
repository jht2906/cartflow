import { useEffect, useRef, useState } from 'react'
import AnalyticsDashboard from './AnalyticsDashboard'

type Product = {
  id: number
  name: string
  price_cents: number
  stock: number
}

function App() {
  const [products, setProducts] = useState<Product[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [cart, setCart] = useState<Record<number, number>>({})
  const [checkingOut, setCheckingOut] = useState(false)
  const [checkoutError, setCheckoutError] = useState('')
  const [confirmation, setConfirmation] = useState<{
    id: number
    total_cents: number
  } | null>(null)
  const checkoutAttempt = useRef<{
    payload: string
    key: string
  } | null>(null)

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

    const idempotencyKey = checkoutAttempt.current.key

    setCheckingOut(true)
    setCheckoutError('')
    setConfirmation(null)

    try {
      const response = await fetch('/api/orders', {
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

      const order = await response.json()

      setConfirmation({
        id: order.id,
        total_cents: order.total_cents,
      })
      setCart({})
      checkoutAttempt.current = null

      // Refresh stock after the order succeeds.
      try {
        const productsResponse = await fetch('/api/products')

        if (!productsResponse.ok) {
          throw new Error('Could not refresh products')
        }

        const updatedProducts: Product[] = await productsResponse.json()
        setProducts(updatedProducts)
      } catch {
        setCheckoutError(
          'Your order was placed, but stock could not refresh. Refresh the page.',
        )
      }
    } catch (error) {
      // Keep the key so retrying the same purchase is safe.
      setCheckoutError(
        error instanceof TypeError
          ? 'Connection lost. Retry without changing the cart or refreshing the page to reuse the same checkout key.'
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

      {checkoutError && <p role="alert">{checkoutError}</p>}

      {confirmation && (
        <section role="status">
          <h2>Order placed!</h2>
          <p>Order number: {confirmation.id}</p>
          <p>
            Total: {(confirmation.total_cents / 100).toFixed(2)}
          </p>
        </section>
      )}
      <AnalyticsDashboard />
    </main>
  )
}

export default App