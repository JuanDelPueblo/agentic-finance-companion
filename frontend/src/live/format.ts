export function formatMoney(amount: string | null, currency: string) {
  if (amount === null) return 'Unavailable'
  return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(Number(amount))
}

export function categoryName(value: string) {
  return value.toLowerCase().replaceAll('_', ' ').replace(/^./, (letter) => letter.toUpperCase())
}

export function monthLabel(month: string) {
  return new Intl.DateTimeFormat(undefined, { month: 'long', year: 'numeric', timeZone: 'UTC' })
    .format(new Date(month))
}
