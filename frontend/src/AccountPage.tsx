import { useState } from 'react'
import type { Customer } from './customerSession'
import type { FormEvent } from 'react'
import './AccountPage.css'

function returnPath() {
  const next = new URLSearchParams(window.location.search).get('return_to')
  if (next && (next === '/#cart' || next === '/orders' || /^\/order\/[1-9][0-9]*$/.test(next))) return next
  return '/orders'
}

export default function AccountPage({ customer }: { customer: Customer | null | undefined }) {
  const [registering, setRegistering] = useState(false)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setBusy(true)
    try {
      const response = await fetch(`/api/account/${registering ? 'register' : 'login'}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      })
      if (!response.ok) {
        const body = await response.json()
        throw new Error(typeof body.detail === 'string' ? body.detail : 'Check your email and password.')
      }
      window.location.assign(returnPath())
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Could not sign in.')
    } finally {
      setBusy(false)
    }
  }

  async function signOut() {
    setError('')
    setBusy(true)
    try {
      const response = await fetch('/api/account/logout', { method: 'POST' })
      if (!response.ok) throw new Error('Could not sign out. Try again.')
      sessionStorage.removeItem('cartflow-attempt')
      sessionStorage.removeItem('cartflow-order')
      sessionStorage.removeItem('cartflow-cart')
      window.location.assign('/')
    } catch {
      setError('Could not sign out. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="site-width account-page">
      <h1>{customer ? 'Your account' : registering ? 'Create an account' : 'Sign in'}</h1>
      {error && <p role="alert">{error}</p>}
      {customer === undefined && <p role="status">Checking your session...</p>}
      {customer && (
        <section className="account-panel">
          <p>Signed in as <strong>{customer.email}</strong></p>
          <div className="account-actions">
            <a className="button button-primary" href={returnPath()}>Continue</a>
            <button type="button" className="button button-secondary" disabled={busy} onClick={signOut}>Sign out</button>
          </div>
        </section>
      )}
      {customer === null && (
        <section className="account-panel">
          <form onSubmit={submit}>
            <label>Email address
              <input type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
            </label>
            <label>Password
              <input type="password" autoComplete={registering ? 'new-password' : 'current-password'}
                minLength={registering ? 12 : undefined} maxLength={128} value={password}
                onChange={(e) => setPassword(e.target.value)} required />
            </label>
            {registering && <p>Use at least 12 characters.</p>}
            <button className="button button-primary" type="submit" disabled={busy}>
              {registering ? 'Create account' : 'Sign in'}
            </button>
          </form>
          <button type="button" className="button button-secondary" disabled={busy} onClick={() => {
            setError('')
            setRegistering((value) => !value)
          }}>{registering ? 'Use an existing account' : 'Create an account'}</button>
        </section>
      )}
    </main>
  )
}
