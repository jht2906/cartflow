import { fulfilmentLabels } from './fulfilment'
import type { Address, FulfilmentStatus, Shipment } from './fulfilment'

export default function DeliveryDetails({ address, status, shipment }: {
  address: Address | null
  status: FulfilmentStatus | null
  shipment: Shipment | null
}) {
  return (
    <dl className="delivery-details">
      <dt>Delivery</dt><dd>{status ? fulfilmentLabels[status] : 'No shipment'}</dd>
      {address && (
        <><dt>Ship to</dt><dd>
          {address.recipient}<br />{address.line1}<br />
          {address.line2 && <>{address.line2}<br /></>}
          Singapore {address.postal_code}
        </dd></>
      )}
      {shipment && (
        <>
          <dt>Carrier</dt><dd>{shipment.carrier}</dd>
          <dt>Tracking number</dt><dd>{shipment.tracking_number}</dd>
          <dt>Shipped</dt><dd>{new Intl.DateTimeFormat('en-SG', {
            dateStyle: 'medium', timeZone: 'Asia/Singapore',
          }).format(new Date(shipment.shipped_at))}</dd>
        </>
      )}
    </dl>
  )
}
