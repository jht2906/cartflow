export type RefundRequest = {
  status: 'pending' | 'approved' | 'declined'
  reason: string
}

export const refundRequestLabels = {
  pending: 'Refund requested',
  approved: 'Refund request approved',
  declined: 'Refund request declined',
}
