/** The card's tabs, always all six and always in this order. */
export const TABS = [
  { id: 'about', label: 'About' },
  { id: 'logos', label: 'Logos' },
  { id: 'colors', label: 'Colors' },
  { id: 'fonts', label: 'Fonts' },
  { id: 'images', label: 'Images' },
  { id: 'context', label: 'Brand voice' },
] as const

export type TabId = (typeof TABS)[number]['id']

export const EMPTY_VOICE_TEXT = "There's no brand voice for this brand yet."

interface Asset {
  formats?: { src?: string | null }[] | null
}

interface TabData {
  logos?: Asset[] | null
  colors?: unknown[] | null
  fonts?: { name?: string | null }[] | null
  images?: Asset[] | null
}

// An asset with no file to load cannot be shown, so it counts as missing.
const hasFile = (asset: Asset): boolean => (asset.formats ?? []).some((format) => format.src)

/** The line each tab shows in place of its content when the brand has nothing
 * for it. About fills its own sections, and Brand voice is only known once
 * its request answers, so neither is decided here. */
export function emptyTabText(data: TabData): Partial<Record<TabId, string>> {
  const text: Partial<Record<TabId, string>> = {}
  if (!(data.logos ?? []).some(hasFile)) text.logos = 'There are no logos for this brand yet.'
  if (!(data.colors ?? []).length) text.colors = 'There are no colors for this brand yet.'
  if (!(data.fonts ?? []).some((font) => font.name)) {
    text.fonts = 'There are no fonts for this brand yet.'
  }
  if (!(data.images ?? []).some(hasFile)) text.images = 'There are no images for this brand yet.'
  return text
}
