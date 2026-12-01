import { useEffect, useState } from 'react'
import OrderPage from './OrderPage'
import MerchantPage from './MerchantPage'
import { formatMoney } from './money'
import './Cart.css'

type Product = {
  id: number
  name: string
  price_cents: number
  stock: number
}

type CheckoutAttempt = { payload: string; key: string }

function availableQuantity(product: Product) {
  return Math.min(product.stock, 1000)
}

async function fetchProducts(signal?: AbortSignal): Promise<Product[]> {
  const response = await fetch('/api/products', { signal, cache: 'no-store' })
  if (!response.ok) throw new Error(`Could not load products (${response.status})`)
  return response.json()
}

function App() {
  if (window.location.pathname.replace(/\/$/, '') === '/merchant') return <MerchantPage />

  const params = new URLSearchParams(window.location.search)
  const pathOrderId = /^\/order\/([1-9][0-9]*)\/?$/.exec(window.location.pathname)?.[1]
  const orderId = pathOrderId ?? params.get('checkout_order') ??
    (params.has('checkout_cancelled') ? sessionStorage.getItem('cartflow-order') : null)

  if (orderId && /^[1-9][0-9]*$/.test(orderId)) {
    return <OrderPage orderId={orderId} />
  }
  return <Storefront />
}

function Storefront() {
  const latestOrder = sessionStorage.getItem('cartflow-order') ?? sessionStorage.getItem('cartflow-last-order')
  const [products, setProducts] = useState<Product[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [cart, setCart] = useState<Record<number, number>>(
    () => JSON.parse(sessionStorage.getItem('cartflow-cart') ?? '{}'),
  )
  const [checkingOut, setCheckingOut] = useState(false)
  const [checkoutError, setCheckoutError] = useState('')
  const [checkoutAttempt, setCheckoutAttempt] = useState<CheckoutAttempt | null>(
    () => JSON.parse(sessionStorage.getItem('cartflow-attempt') ?? 'null'),
  )

  useEffect(() => {
    sessionStorage.setItem('cartflow-cart', JSON.stringify(cart))
  }, [cart])

  useEffect(() => {
    const controller = new AbortController()

    async function loadProducts() {
      try {
        setProducts(await fetchProducts(controller.signal))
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

  function changeQuantity(product: Product, increment: 1 | -1) {
    setCheckoutError('')
    setCart((current) => {
      const quantity = current[product.id] ?? 0
      if (increment === 1 && quantity >= availableQuantity(product)) return current
      return { ...current, [product.id]: Math.max(0, quantity + increment) }
    })
  }

  function removeFromCart(productId: number) {
    setCheckoutError('')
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

  const payload = JSON.stringify({
    items: cartItems
      .map((item) => ({ product_id: item.id, quantity: item.quantity }))
      .sort((a, b) => a.product_id - b.product_id),
  })
  const overLimit = cartItems.some((item) => item.quantity > availableQuantity(item))
  // A retry may already hold these units if the previous response was lost.
  const needsAdjustment = overLimit && checkoutAttempt?.payload !== payload

  async function checkout() {
    if (cartItems.length === 0 || checkingOut || needsAdjustment) return

    const attempt = checkoutAttempt?.payload === payload
      ? checkoutAttempt
      : { payload, key: crypto.randomUUID() }
    setCheckoutAttempt(attempt)
    sessionStorage.setItem('cartflow-attempt', JSON.stringify(attempt))
    const idempotencyKey = attempt.key

    setCheckingOut(true)
    setCheckoutError('')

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
        if (response.status === 409 && body.detail?.code === 'insufficient_stock') {
          setCheckoutAttempt(null)
          sessionStorage.removeItem('cartflow-attempt')
          const name = cartItems.find((item) => item.id === body.detail.product_id)?.name ?? 'A cart item'
          try {
            setProducts(await fetchProducts())
            setCheckoutError(`${name} had a stock change. Review the updated availability in your cart.`)
          } catch {
            setCheckoutError(`${name} had a stock change. Reload for current availability. Your cart is saved in this tab.`)
          }
          return
        }

        throw new Error(
          typeof body.detail === 'string'
            ? body.detail
            : 'Could not place your order',
        )
      }

      const checkout = await response.json()
      const orderId = String(checkout.order_id)
      sessionStorage.setItem('cartflow-order', orderId)
      sessionStorage.setItem(`cartflow-order-key:${orderId}`, idempotencyKey)
      if (checkout.checkout_url) {
        window.location.assign(checkout.checkout_url)
      } else {
        window.location.assign(`/order/${orderId}`)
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

  const itemCount = cartItems.reduce((total, item) => total + item.quantity, 0)

  return (
    <>
      <header className="shop-header">
        <div className="site-width shop-nav">
          <a className="wordmark" href="/">CartFlow<span>.</span></a>
          <nav aria-label="Store navigation">
            {latestOrder && <a href={`/order/${latestOrder}`}>Latest order</a>}
            <a href="/merchant">Merchant</a>
            <a className="nav-cart" href="#cart">Cart <span>{itemCount}</span></a>
          </nav>
        </div>
      </header>
      <main className="site-width shop-main">
        <section className="shop-hero" aria-labelledby="shop-title">
          <div>
            <p className="eyebrow">Stripe sandbox store</p>
            <h1 id="shop-title">Desk essentials</h1>
            <a className="button button-primary" href="#products">Shop products <span aria-hidden="true">&#8595;</span></a>
          </div>
          <img src="/desk-essentials.jpg" alt="Charcoal keyboard and wireless mouse on a cream desk" fetchPriority="high" />
        </section>

        <div className="shop-layout">
          <section id="products" className="catalog" aria-labelledby="catalog-heading">
            <div className="catalog-heading">
              <h2 id="catalog-heading">Shop products</h2>
              {!loading && !error && <p>{products.length} {products.length === 1 ? 'product' : 'products'}</p>}
            </div>
            {loading && <p>Loading products…</p>}
            {error && <p role="alert">{error}</p>}

            {!loading && !error && products.length === 0 && (
              <p>No products available.</p>
            )}

            <ul className="product-grid">
              {products.map((product) => (
                <li className="product-card" key={product.id}>
                  <p className={product.stock ? 'product-stock' : 'product-stock is-unavailable'}>
                    {product.stock ? `${product.stock} in stock` : 'Sold out'}
                  </p>
                  <h3>{product.name}</h3>
                  <p className="product-price">{formatMoney(product.price_cents)}</p>

                  <button
                    className="button button-secondary"
                    onClick={() => changeQuantity(product, 1)}
                    disabled={
                      checkingOut ||
                      (cart[product.id] ?? 0) >= availableQuantity(product)
                    }
                  >
                    {product.stock === 0 ? 'Out of stock' : 'Add to cart'}
                  </button>
                </li>
              ))}
            </ul>
          </section>

          <section id="cart" className="cart" aria-labelledby="cart-heading">
            <div className="cart-heading">
              <h2 id="cart-heading">Your cart</h2>
              <span aria-live="polite">{itemCount} {itemCount === 1 ? 'item' : 'items'}</span>
            </div>

            {cartItems.length === 0 ? (
              <p className="cart-empty">Your cart is empty.</p>
            ) : (
              <>
                <ul className="cart-items">
                  {cartItems.map((item) => (
                    <li key={item.id} className="cart-item">
                      <div>
                        <strong>{item.name}</strong>
                        <p>{formatMoney(item.price_cents)} each</p>
                        <p className={item.quantity > availableQuantity(item) ? 'cart-warning' : undefined}>
                          {item.stock === 0 ? 'Out of stock' : `${availableQuantity(item)} available for this order`}
                        </p>
                      </div>
                      <div className="cart-quantity">
                        <button
                          type="button"
                          aria-label={`Decrease ${item.name} quantity`}
                          onClick={() => changeQuantity(item, -1)}
                          disabled={checkingOut || item.quantity <= 1}
                        >
                          −
                        </button>
                        <output aria-label={`${item.name} quantity`}>{item.quantity}</output>
                        <button
                          type="button"
                          aria-label={`Increase ${item.name} quantity`}
                          onClick={() => changeQuantity(item, 1)}
                          disabled={checkingOut || item.quantity >= availableQuantity(item)}
                        >
                          +
                        </button>
                      </div>
                      <strong>{formatMoney(item.price_cents * item.quantity)}</strong>
                      <button type="button" aria-label={`Remove ${item.name}`}
                        onClick={() => removeFromCart(item.id)} disabled={checkingOut}>
                        Remove
                      </button>
                    </li>
                  ))}
                </ul>
                <p className="cart-total"><span>Total</span><strong>{formatMoney(cartTotalCents)}</strong></p>
                {checkoutError && <p className="cart-warning" role="alert">{checkoutError}</p>}
                {needsAdjustment && <p>Adjust the quantities above to continue to checkout.</p>}
                <p className="cart-test-details" id="cart-test-details">
                  <strong>Stripe sandbox</strong> · No real charge. Use <code>4242 4242 4242 4242</code>,
                  any future expiry date, and any three-digit CVC.
                </p>
                <button className="button button-primary cart-checkout" onClick={checkout} disabled={checkingOut || needsAdjustment} aria-describedby="cart-test-details">
                  {checkingOut ? 'Starting checkout...' : 'Checkout'}
                </button>
              </>
            )}
          </section>

        </div>
      </main>
      <footer className="shop-footer">
        <div className="site-width"><a className="wordmark" href="/">CartFlow<span>.</span></a><span>Sandbox payments only</span></div>
      </footer>
    </>
  )
}

export default App