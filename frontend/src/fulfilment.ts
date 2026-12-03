export type Address = {
  recipient: string
  line1: string
  line2: string
  postal_code: string
  country: 'SG'
}

export type Shipment = { carrier: string; tracking_number: string; shipped_at: string }
export type FulfilmentStatus = 'awaiting_payment' | 'ready_to_ship' | 'on_hold' | 'shipped'

export const fulfilmentLabels: Record<FulfilmentStatus, string> = {
  awaiting_payment: 'Awaiting payment',
  ready_to_ship: 'Ready to ship',
  on_hold: 'Shipping on hold',
  shipped: 'Shipped',
}
