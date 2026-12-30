const capitalize = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1)

// Only logos and symbols come in a light and a dark version to pick between,
// so only their names carry the theme.
const THEMED_TYPES = ['logo', 'symbol']

/** "Spotify's dark logo" or "Spotify's icon", or "Dark logo" and "Icon" for a
 * brand with no name. An asset of type `other` is named by `fallbackType`. */
export function assetName(
  owner: string | null | undefined,
  type: string,
  theme: string | null | undefined,
  fallbackType: string,
): string {
  const themed = theme && THEMED_TYPES.includes(type)
  const what = `${themed ? `${theme} ` : ''}${type === 'other' ? fallbackType : type}`
  return owner ? `${owner}'s ${what}` : capitalize(what)
}

/** The line under "Brand voice didn't load". The tool's own error text is
 * written for the assistant, so the card never shows it: it only tells an
 * unavailable API apart from every other failure. */
export function voiceErrorDetail(error: string): string {
  return /\b503\b|temporarily unavailable/i.test(error)
    ? 'The Brand Context API is temporarily unavailable.'
    : 'Try again in a moment.'
}
