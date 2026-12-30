// The two inks a swatch's name can take, as the card's CSS draws them.
const DARK_INK = '#141413'
const LIGHT_INK = '#ffffff'

/** WCAG relative luminance of a six-digit hex, or undefined for anything else. */
function luminance(hex: string): number | undefined {
  const match = /^#?([0-9a-f]{6})$/i.exec(hex.trim())
  if (!match) return undefined
  const [r, g, b] = [0, 2, 4].map((i) => {
    const channel = parseInt(match[1].slice(i, i + 2), 16) / 255
    return channel <= 0.03928 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

/** WCAG contrast ratio between two relative luminances. */
function contrast(a: number, b: number): number {
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)
}

/** Whether text on this colour should be dark: whichever ink has the higher
 * contrast against it wins. Anything that is not a six-digit hex counts as
 * dark, so it gets light text. */
export function isLightColor(hex: string): boolean {
  const background = luminance(hex)
  if (background === undefined) return false
  const dark = contrast(background, luminance(DARK_INK) ?? 0)
  const light = contrast(background, luminance(LIGHT_INK) ?? 1)
  return dark > light
}
