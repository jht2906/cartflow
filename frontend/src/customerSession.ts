import { useEffect, useState } from 'react'

export type Customer = { id: number; email: string }

export function useCustomerSession() {
  const [customer, setCustomer] = useState<Customer | null | undefined>(undefined)

  useEffect(() => {
    const controller = new AbortController()
    fetch('/api/account/session', { signal: controller.signal, cache: 'no-store' })
      .then((response) => {
        if (!response.ok) throw new Error('Session unavailable')
        return response.json() as Promise<Customer | null>
      })
      .then((result) => { if (!controller.signal.aborted) setCustomer(result) })
      .catch(() => { if (!controller.signal.aborted) setCustomer(null) })
    return () => controller.abort()
  }, [])

  return customer
}
