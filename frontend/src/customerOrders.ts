import type { RefundRequest } from './refundRequest'

export type CustomerOrder = {
  id: number
  status: 'pending_payment' | 'paid' | 'expired' | 'placed'
  total_cents: number
  currency: string
  created_at: string
  paid_at: string | null
  refund: { amount_cents: number; status: string } | null
  checkout_url: string | null
  refund_request: RefundRequest | null
  can_request_refund: boolean
  items: {
    product_id: number
    name: string
    quantity: number
    unit_price_cents: number
  }[]
}

const orderKeyPrefix = 'cartflow-order-key:'
const validOrderId = /^[1-9][0-9]*$/

export function rememberCustomerOrder(orderId: string, key: string) {
  sessionStorage.setItem(orderKeyPrefix + orderId, key)
  localStorage.setItem(orderKeyPrefix + orderId, key)
}

export function getCustomerOrderKey(orderId: string) {
  const storageKey = orderKeyPrefix + orderId
  const savedKey = sessionStorage.getItem(storageKey) ?? localStorage.getItem(storageKey)
  if (savedKey) {
    // Preserve receipts opened before cross-tab history was added.
    localStorage.setItem(storageKey, savedKey)
    return savedKey
  }
  if (sessionStorage.getItem('cartflow-order') === orderId) {
    const previousAttempt = JSON.parse(sessionStorage.getItem('cartflow-attempt') ?? 'null')
    if (typeof previousAttempt?.key === 'string') {
      rememberCustomerOrder(orderId, previousAttempt.key)
      return previousAttempt.key as string
    }
  }
  return null
}

export async function getCustomerOrder(orderId: string, signal: AbortSignal): Promise<CustomerOrder | null> {
  const key = getCustomerOrderKey(orderId)
  const response = await fetch(`/api/orders/${encodeURIComponent(orderId)}`, {
    signal,
    cache: 'no-store',
    headers: key ? { 'Order-Access-Key': key } : {},
  })
  if (response.status === 404) return null
  if (!response.ok) throw new Error('Could not load this order. Try again.')
  return response.json()
}

export async function listCustomerOrders(signal: AbortSignal) {
  const orderIds = new Set<string>()
  for (const storage of [localStorage, sessionStorage]) {
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index)
      if (!key?.startsWith(orderKeyPrefix)) continue
      const orderId = key.slice(orderKeyPrefix.length)
      if (validOrderId.test(orderId)) orderIds.add(orderId)
    }
  }
  const activeOrder = sessionStorage.getItem('cartflow-order')
  if (activeOrder && validOrderId.test(activeOrder) && getCustomerOrderKey(activeOrder)) {
    orderIds.add(activeOrder)
  }

  // Keep this as the source boundary for a future account-backed list API.
  const results = await Promise.allSettled(
    [...orderIds].map((orderId) => getCustomerOrder(orderId, signal)),
  )
  const orders: CustomerOrder[] = []
  let unavailable = 0
  for (const result of results) {
    if (result.status === 'fulfilled' && result.value) orders.push(result.value)
    else unavailable += 1
  }
  orders.sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id - a.id)
  return { orders, unavailable }
}
