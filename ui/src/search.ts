/** What a search query is: a domain to open as it stands, or text to search
 * for. A pasted URL counts as its domain. */
export interface SearchQuery {
  /** The hostname without `www.` for a domain, the trimmed text otherwise. */
  value: string
  isDomain: boolean
}

const EMAIL = /^[^\s/@＠]+[@＠][^\s/@＠]+$/
const HOSTNAME = /^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:[a-z]{2,}|xn--[a-z0-9-]+)$/

export function parseSearchQuery(input: string): SearchQuery {
  const text = input.trim()
  const asText = { value: text, isDomain: false }
  if (!text || /\s/.test(text) || EMAIL.test(text)) return asText
  const scheme = /^([a-z][a-z0-9+.-]*):\/\//i.exec(text)?.[1].toLowerCase()
  if (scheme && scheme !== 'http' && scheme !== 'https') return asText
  try {
    const url = new URL(scheme ? text : `https://${text}`)
    if (url.username || url.password) return asText
    const hostname = url.hostname.replace(/^www\./, '')
    return HOSTNAME.test(hostname) ? { value: hostname, isDomain: true } : asText
  } catch {
    return asText
  }
}

/** The row an arrow key lands on, wrapping at both ends. `current` is -1
 * while no row is highlighted, so the first step goes to the nearest end. */
export function stepIndex(current: number, count: number, step: 1 | -1): number {
  if (count < 1) return -1
  if (current < 0) return step === 1 ? 0 : count - 1
  return (current + step + count) % count
}
