/** "12 s", "3 min", "2 h": for how long something has run or will take. A no-break space keeps the
 * number with its unit when a narrow cell wraps. */
export function duration(seconds: number): string {
  if (seconds < 90) return `${Math.max(1, Math.round(seconds))}\u00a0s`
  if (seconds < 5400) return `${Math.round(seconds / 60)}\u00a0min`
  return `${Math.round(seconds / 3600)}\u00a0h`
}

export function since(epochSeconds: number): string {
  return duration(Date.now() / 1000 - epochSeconds)
}

/** "living room" -> "Living room". */
/** "a feed", "an entity": a button's noun with its article ("Add a feed"). By the first letter, which holds
 * for the nouns the schema names. */
export const withArticle = (noun: string) => `${/^[aeiou]/i.test(noun) ? 'an' : 'a'} ${noun}`

export function capitalize(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** "reasoning_effort" -> "Reasoning effort", for a key the schema gives no title. */
export function humanize(key: string): string {
  return capitalize(key.replaceAll('_', ' '))
}

/** "$0.80", "$0.0012": US dollars to the cent, or two digits below a cent. */
export const usd = (x: number) => `$${x === 0 || x >= 0.01 ? x.toFixed(2) : Number(x.toPrecision(2))}`

/** "16.4 GB", or "120 MB" under a tenth of a gigabyte (at least 1 MB unless nothing), as the server words sizes. */
export function size(bytes: number): string {
  return bytes >= 1e8 ? `${(bytes / 1e9).toFixed(1)} GB` : `${bytes ? Math.max(1, Math.round(bytes / 1e6)) : 0} MB`
}

/** "Brain, Voice and Hearing". */
export function joinNames(names: string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** "Desk lamp, Porch light and 16 more": up to three names, else two and how many more. */
export function fewNames(names: string[]): string {
  return joinNames(names.length > 3 ? [...names.slice(0, 2), `${names.length - 2} more`] : names)
}

export type Clock = 'auto' | '24h' | '12h'
export type DateOrder = 'auto' | 'day_month' | 'month_day'

/** Epoch seconds, as the API gives times, or a Date. */
const toDate = (t: number | Date) => (typeof t === 'number' ? new Date(t * 1000) : t)

const CLOCKS: Record<Clock, Intl.DateTimeFormatOptions> = {
  auto: { hour: 'numeric', minute: '2-digit' },
  '24h': { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' },
  '12h': { hour: 'numeric', minute: '2-digit', hourCycle: 'h12' },
}

// A set order reads as British or American English; auto is the browser's own language.
const dateLocale = (order: DateOrder) => (order === 'day_month' ? 'en-GB' : order === 'month_day' ? 'en-US' : undefined)

/** "14:25" or "2:25 PM", by the Region's clock; auto is the browser's. */
export function formatTime(t: number | Date, clock: Clock = 'auto'): string {
  return toDate(t).toLocaleTimeString([], CLOCKS[clock])
}

/** "Sat 17 Oct" or "Sat, Oct 17", by the Region's date order. */
export function formatDay(t: number | Date, order: DateOrder = 'auto'): string {
  return toDate(t).toLocaleDateString(dateLocale(order), { weekday: 'short', day: 'numeric', month: 'short' })
}

/** "23 Sep" or "Sep 23", by the Region's date order. */
export function formatDate(t: number | Date, order: DateOrder = 'auto'): string {
  return toDate(t).toLocaleDateString(dateLocale(order), { day: 'numeric', month: 'short' })
}
