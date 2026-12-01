export default function ShopHeader({ current, cartCount, signedIn }: {
  current: 'shop' | 'orders' | 'account'
  cartCount?: number
  signedIn: boolean
}) {
  return (
    <header className="shop-header">
      <div className="site-width shop-nav">
        <a className="wordmark" href="/">CartFlow<span>.</span></a>
        <nav aria-label="Store navigation">
          <a href="/" aria-current={current === 'shop' ? 'page' : undefined}>Shop</a>
          <a href="/orders" aria-current={current === 'orders' ? 'page' : undefined}>My orders</a>
          <a href="/account" aria-current={current === 'account' ? 'page' : undefined}>{signedIn ? 'Account' : 'Sign in'}</a>
          <a className="nav-cart" href="/#cart">
            Cart {cartCount !== undefined && <span>{cartCount}</span>}
          </a>
        </nav>
      </div>
    </header>
  )
}
