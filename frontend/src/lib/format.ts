// Money, times and sizes as an officer reads them. City time is always shown, whatever the
// clock of the computer says, because documents and deadlines are written in city time.

const CITY_ZONE = 'Asia/Dhaka'

const whole = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const clock = new Intl.DateTimeFormat('en-GB', {
  timeZone: CITY_ZONE,
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})
const shortDay = new Intl.DateTimeFormat('en-GB', { timeZone: CITY_ZONE, day: 'numeric', month: 'short' })
const fullDay = new Intl.DateTimeFormat('en-GB', {
  timeZone: CITY_ZONE,
  weekday: 'long',
  day: 'numeric',
  month: 'long',
  year: 'numeric',
})

/** 85000 -> "85,000 Tk", with a space that never breaks over two lines. */
export function taka(amount: number): string {
  return `${whole.format(amount)}\u00a0Tk`
}

/** 1234 -> "1,234" */
export function count(value: number): string {
  return whole.format(value)
}

/** 1, "case" -> "1 case"; 3, "case" -> "3 cases" */
export function plural(value: number, one: string, many = `${one}s`): string {
  return `${whole.format(value)} ${value === 1 ? one : many}`
}

/** Model calls cost fractions of a cent, so small amounts keep more digits. */
export function usd(amount: number): string {
  if (amount === 0) return '$0'
  if (amount < 0.000001) return 'under $0.000001'
  const digits = amount >= 1 ? 2 : amount >= 0.01 ? 4 : 6
  return `$${amount.toFixed(digits)}`
}

/** The time of day in the city, "22:05". */
export function cityTime(iso: string): string {
  return clock.format(new Date(iso))
}

/** The day in the city, "1 Jan". */
export function cityDay(iso: string): string {
  return shortDay.format(new Date(iso))
}

/** The whole truth about a moment, for the hover text. */
export function fullMoment(iso: string): string {
  const at = new Date(iso)
  return `${fullDay.format(at)}, ${clock.format(at)}`
}

/** A calendar date without a time, such as the day a document takes effect. */
export function cityDate(iso: string): string {
  const at = new Date(iso.length === 10 ? `${iso}T12:00:00+06:00` : iso)
  return new Intl.DateTimeFormat('en-GB', {
    timeZone: CITY_ZONE,
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  }).format(at)
}

/** Minutes between two moments, as words: "45 min", "2 h 5 min". */
export function duration(fromIso: string, toIso: string): string {
  const minutes = Math.max(0, Math.round((Date.parse(toIso) - Date.parse(fromIso)) / 60_000))
  if (minutes < 60) return `${minutes} min`
  const rest = minutes % 60
  return rest ? `${Math.floor(minutes / 60)} h ${rest} min` : `${minutes / 60} h`
}

/** True when a text holds Bangla letters, so it gets lang="bn" and room for tall marks. */
export function isBangla(text: string): boolean {
  return /[\u0980-\u09ff]/.test(text)
}
