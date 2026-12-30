import {
  App,
  applyDocumentTheme,
  applyHostFonts,
  applyHostStyleVariables,
  type McpUiHostContext,
} from '@modelcontextprotocol/ext-apps'

import { assetName, voiceErrorDetail } from './labels'
import { isLightColor } from './contrast'
import { colorName } from './ntc'
import { parseSearchQuery, stepIndex } from './search'
import { EMPTY_VOICE_TEXT, TABS, emptyTabText } from './tabs'

/** Subset of the Brand API response the card renders. */
interface BrandFormat {
  src: string
  format: string // svg | png | webp | jpeg ...
  background?: string | null
  width?: number | null
  height?: number | null
  size?: number | null
}

interface BrandLogo {
  type: string // logo | symbol | icon | other
  theme?: string | null // light | dark
  formats: BrandFormat[]
  tags?: string[]
}

interface BrandColor {
  hex: string
  type: string // accent | dark | light | brand | ...
  brightness?: number
}

interface BrandFont {
  name?: string | null
  type: string // title | body
  origin?: string // google | custom | system
}

interface BrandImage {
  type: string // banner | other
  theme?: string | null // light | dark
  formats: BrandFormat[]
}

interface BrandIndustry {
  name?: string
  score?: number
  parent?: { name?: string } | null
}

interface BrandCompany {
  employees?: number | null
  foundedYear?: number | null
  industries?: BrandIndustry[]
  kind?: string | null
  location?: {
    city?: string | null
    state?: string | null
    country?: string | null
    countryCode?: string | null
  } | null
}

/** One row of a brand_search response (also carries `verified`, unused here). */
interface SearchResult {
  brandId?: string
  domain?: string
  name?: string
  icon?: string
  claimed?: boolean
}

interface BrandLink {
  name: string
  url: string
}

interface Brand {
  id?: string
  name?: string | null
  domain?: string
  claimed?: boolean
  description?: string | null
  longDescription?: string | null
  links?: BrandLink[]
  logos?: BrandLogo[]
  colors?: BrandColor[]
  fonts?: BrandFont[]
  images?: BrandImage[]
  qualityScore?: number
  company?: BrandCompany
}

/** Brand Context API response subset (get_brand_context). */
interface BrandContext {
  identity?: {
    tagline?: string | null
    mission?: string | null
    description?: string | null
    tags?: string[]
  }
  positioning?: {
    value_proposition?: string | null
    target_audience?: { segment?: string; description?: string }[]
    products_and_services?: { name?: string; type?: string; description?: string }[]
  }
  brand?: {
    voice?: { summary?: string | null; attributes?: string[]; avoid?: string[] }
    style?: { summary?: string | null; attributes?: string[] }
  }
}

const $ = <T extends HTMLElement>(id: string): T => document.getElementById(id) as T

const skeletonEl = $('skeleton')
const cardEl = $('card')
const errorEl = $('error')
const tabsEl = $('tabs')

const app = new App({ name: 'brandfetch-brand-card', version: '0.4.0' })

let brand: Brand | undefined
// One-shot deep link: get_brand's optional `view` argument opens the card on
// the matching tab ("okta brand voice" → Brand voice). Consumed on first
// render only, so in-widget brand switches keep the normal default.
let requestedView: string | undefined
const VIEW_TABS: Record<string, string> = {
  about: 'about',
  logos: 'logos',
  colors: 'colors',
  fonts: 'fonts',
  images: 'images',
  brand_voice: 'context',
}
// Bumped whenever a brand selection starts or a render commits; an in-flight
// selection discards itself if a newer one has superseded it, so a slow
// get_brand response can never clobber a newer brand or write the wrong brand
// into the model context. (The context load guards on the displayed domain
// instead: a failed selection leaves the current brand up, and its pending
// context response must still be allowed to land.)
let selectionSeq = 0
// Renders that actually committed. The model-context queue keys on this, not
// on selectionSeq: a selection that FAILS bumps selectionSeq without changing
// the card, and must not discard the displayed brand's still-queued write.
let renderCommitSeq = 0

function applyHostContext(ctx: McpUiHostContext | undefined): void {
  if (!ctx) return
  if (ctx.theme === 'dark' || ctx.theme === 'light') applyDocumentTheme(ctx.theme)
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables)
  if (ctx.styles?.css?.fonts) applyHostFonts(ctx.styles.css.fonts)
  // Keep interactive controls clear of host overlays (composer, mobile nav).
  const insets = ctx.safeAreaInsets
  if (insets) {
    document.body.style.padding = `${insets.top ?? 0}px ${insets.right ?? 0}px ${
      insets.bottom ?? 0
    }px ${insets.left ?? 0}px`
    scheduleReflow()
  }
}

function reportSize(): void {
  // Measure at max-content: scrollHeight never goes below the iframe's
  // current viewport, which is why the card used to grow but never shrink
  // back when leaving a tall tab.
  const root = document.documentElement
  const previous = root.style.height
  root.style.height = 'max-content'
  const height = Math.ceil(root.getBoundingClientRect().height)
  root.style.height = previous
  app.sendSizeChanged({ height }).catch(() => {})
}

function openExternal(url: string): void {
  app.openLink({ url }).catch(() => window.open(url, '_blank'))
}

/** Tiny element builder — this card has no framework. */
function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag)
  if (className) node.className = className
  if (text !== undefined) node.textContent = text
  return node
}

/** Hosts that withhold clipboard-write from the frame (ChatGPT) refuse the
 * Clipboard API, so the value is shown selected for a keyboard copy. */
function showManualCopy(text: string): void {
  const panel = $('manual-copy')
  const input = $<HTMLInputElement>('manual-copy-value')
  const isMac = /Mac|iPhone|iPad/.test(navigator.userAgent)
  $('manual-copy-hint').textContent = `Press ${isMac ? '⌘C' : 'Ctrl+C'} to copy`
  input.value = text
  panel.classList.remove('hidden')
  input.focus()
  input.select()
  const hide = () => panel.classList.add('hidden')
  input.oncopy = () => setTimeout(hide, 600)
  input.onblur = hide
}

/** Copy with the design-spec feedback: the given label element briefly reads "Copied". */
function copyWithLabelFeedback(text: string, labelEl: HTMLElement): void {
  const original = labelEl.textContent
  navigator.clipboard
    .writeText(text)
    .then(() => {
      labelEl.textContent = 'Copied'
      setTimeout(() => (labelEl.textContent = original), 1200)
    })
    .catch(() => showManualCopy(text))
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(2)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function flashText(node: HTMLElement, text: string, ms = 2500): void {
  const label = node.textContent
  node.textContent = text
  setTimeout(() => (node.textContent = label), ms)
}

/* --------------------------------------------------------------- app height */

// Every tab's content area has one minimum height (set in CSS), so the card
// does not jump between short tabs. Nothing scrolls inside the card: longer
// content makes it taller, and each reflow reports the new height to the host.
// Carousels re-measure on every reflow, keyed by the panel they live in.
const reflowChecks = new Map<string, () => void>()

let reflowTimer: number | undefined
function scheduleReflow(): void {
  clearTimeout(reflowTimer)
  reflowTimer = window.setTimeout(() => {
    for (const check of clampChecks.values()) check()
    for (const check of reflowChecks.values()) check()
    reportSize()
  }, 60)
}

// Below this the two-column gallery no longer fits beside the card's padding.
const NARROW_WIDTH = 576

let lastWidth = 0
new ResizeObserver((entries) => {
  const width = entries[0]?.contentRect.width ?? 0
  if (Math.abs(width - lastWidth) > 1) {
    lastWidth = width
    document.body.classList.toggle('narrow', width < NARROW_WIDTH)
    if (brand) scheduleReflow()
  }
}).observe(document.body)

const TYPE_ORDER = ['logo', 'symbol', 'icon', 'other']

/** Every displayable asset, ordered logo > symbol > icon > other. Within a
 * type, theme "dark" (Brandfetch's dark-on-light artwork) leads so the default
 * selection previews well on the light tile; "light" variants stay browsable
 * via the thumbnail grid, shown on a dark tile instead. */
function collectAssets(logos: BrandLogo[]): BrandLogo[] {
  const themeRank = (theme: string | null | undefined) =>
    theme === 'dark' ? 0 : theme === 'light' ? 1 : 2
  const rank = (l: BrandLogo) => {
    const t = TYPE_ORDER.indexOf(l.type)
    return (t === -1 ? TYPE_ORDER.length : t) * 3 + themeRank(l.theme)
  }
  return logos.filter((l) => l.formats?.some((f) => f.src)).sort((a, b) => rank(a) - rank(b))
}

/** The asset tile is the INVERSE of the artwork: `theme: "light"` means light
 * artwork, which is only legible on a dark backdrop. No theme means a light
 * backdrop, and icons keep a light backdrop whatever their theme says, since
 * they usually ship with a filled background of their own (PRD-5043). */
function needsDarkTile(type: string, theme: string | null | undefined): boolean {
  return theme === 'light' && type !== 'icon'
}

function showError(message: string): void {
  skeletonEl.classList.add('hidden')
  cardEl.classList.add('hidden')
  errorEl.textContent = message
  errorEl.classList.remove('hidden')
  reportSize()
}

/* ------------------------------------------------------------- downloading */

const FORMAT_MIME_TYPES: Record<string, string> = {
  svg: 'image/svg+xml',
  png: 'image/png',
  webp: 'image/webp',
  jpeg: 'image/jpeg',
  jpg: 'image/jpeg',
  gif: 'image/gif',
}

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve((reader.result as string).split(',', 2)[1])
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(blob)
  })
}

// claude.ai saves files when the bytes are embedded inline (verified on
// PRD-5043) — it cannot fetch a linked URI itself, so the card fetches the
// bytes here (CDN CORS allows it) and hands them over embedded. The
// resource_link and in-page fallbacks cover other hosts.
type DownloadOutcome = 'ok' | 'declined' | 'unsupported'

async function downloadAsset(
  src: string,
  format: string,
  filename: string,
  button: HTMLButtonElement,
): Promise<DownloadOutcome> {
  button.disabled = true
  try {
    if (app.getHostCapabilities()?.downloadFile) {
      // The host supports downloads, so any failure past this point is a
      // decline (usually the user cancelling the host's confirm modal) — not
      // a blocked host, and the right-click workaround pitch would be wrong.
      try {
        const resp = await fetch(src)
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
        const blob = await resp.blob()
        const result = await app.downloadFile({
          contents: [
            {
              type: 'resource',
              resource: {
                uri: `asset://${filename}`,
                mimeType: FORMAT_MIME_TYPES[format] ?? blob.type,
                blob: await blobToBase64(blob),
              },
            },
          ],
        })
        return result.isError ? 'declined' : 'ok'
      } catch {
        // In-iframe fetch failed: fall back to a linked URI the host fetches.
        const result = await app.downloadFile({
          contents: [
            {
              type: 'resource_link',
              uri: src,
              name: filename,
              mimeType: FORMAT_MIME_TYPES[format],
            },
          ],
        })
        return result.isError ? 'declined' : 'ok'
      }
    }
    // Sandboxes without allow-downloads (ChatGPT's) drop the in-page download
    // below without an error, so a host that can open links opens the asset
    // in the browser, where the user saves it.
    if (app.getHostCapabilities()?.openLinks) {
      openExternal(src)
      return 'ok'
    }
    // Hosts without ui/download-file: try an in-page blob download. Silently
    // ignored in sandboxes without allow-downloads, but works elsewhere.
    const resp = await fetch(src)
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
    const blob = await resp.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    a.click()
    URL.revokeObjectURL(url)
    return 'ok'
  } catch {
    return 'unsupported'
  } finally {
    button.disabled = false
  }
}

/* -------------------------------------------------------------------- icons */

const icon = (paths: string, size = 16, strokeWidth = 2): string =>
  `<svg aria-hidden="true" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="${strokeWidth}" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`

const DOWNLOAD_ICON = icon('<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>')
const COPY_ICON = icon(
  '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3"/>',
)
// Google Fonts' own mark, in its colours, cropped to the symbol.
const GOOGLE_FONTS_ICON =
  '<svg aria-hidden="true" viewBox="0 2.996 28 20.837" width="16" height="12" fill="none">' +
  '<path fill="#fbbc04" d="m14.217 3.647-.542-.651L0 23.833h9.442l4.244-6.467.53-1.15z"/>' +
  '<path fill="#1a73e8" d="M22.14 2.996h-8.465v20.837h8.465z"/>' +
  '<path fill="#ea4335" d="M4.558 10.81a3.907 3.907 0 1 0 0-7.814 3.907 3.907 0 0 0 0 7.814"/>' +
  '<path fill="#0d652d" d="M22.79 17.973c0 3.236 2.586 5.86-.65 5.86a5.861 5.861 0 0 1 0-11.72c3.236 0 .65 2.623.65 5.86"/>' +
  '<path fill="#174ea6" d="M17.582 7.554a4.56 4.56 0 0 1 4.558-4.558c2.517 0 .814 2.041.814 4.558s1.703 4.558-.814 4.558a4.56 4.56 0 0 1-4.558-4.558"/>' +
  '<path fill="#1a73e8" d="M22.14 2.996a4.559 4.559 0 0 1 0 9.116"/>' +
  '<path fill="#34a853" d="M22.14 12.112a5.861 5.861 0 0 1 0 11.721"/>' +
  '</svg>'
const CHEVRON_LEFT_SMALL_ICON = icon('<path d="m15 6-6 6 6 6"/>', 20, 2.25)
const CHEVRON_RIGHT_SMALL_ICON = icon('<path d="m9 6 6 6-6 6"/>', 20, 2.25)
const CHEVRON_RIGHT_ICON = icon('<path d="m9 6 6 6-6 6"/>')
const CLAIMED_ICON =
  '<svg role="img" aria-label="Claimed" viewBox="0 0 24 24" width="12" height="12"><circle cx="12" cy="12" r="11" fill="var(--accent)"/><path d="m7.5 12.5 3 3 6-6.5" fill="none" stroke="#ffffff" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/></svg>'

const capitalize = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1)

/* ---------------------------------------------------- gallery (logos/images) */

/** How the artwork is sized inside its tile. */
type AssetKind = 'logo' | 'symbol' | 'icon' | 'image'

interface GalleryItem {
  /** Raw asset type, used for the default selection. */
  type: string
  kind: AssetKind
  /** "Spotify's dark logo": the heading beside the preview and the thumbnail's name. */
  name: string
  formats: BrandFormat[]
  onDark?: boolean
  filenameBase: string
}

function defaultFormat(item: GalleryItem, preferSvg: boolean): BrandFormat {
  const formats = item.formats
  return (
    (preferSvg
      ? formats.find((f) => f.format === 'svg')
      : formats.find((f) => f.format !== 'svg')) ?? formats[0]
  )
}

const FORMAT_ORDER = ['svg', 'png', 'webp', 'jpeg', 'jpg']
const FORMAT_LABELS: Record<string, string> = {
  svg: 'SVG',
  png: 'PNG',
  webp: 'WebP',
  jpeg: 'JPEG',
  jpg: 'JPEG',
}

function formatLabel(format: string | undefined): string {
  if (!format) return 'asset'
  return FORMAT_LABELS[format] ?? format.toUpperCase()
}

// The tile colours the asset backdrops use in a light host theme.
const TILE_LIGHT = '#f2f2f0'
const TILE_DARK = '#30302e'

/** Whether an asset actually shows something once composited onto the tile it
 * will sit on. Some brand assets load fine but are drawn in ink that matches
 * their backdrop, which would leave an empty frame in the grid (PRD-5043).
 *
 * Fails open: a load error, a CORS-tainted canvas or a timeout all count as
 * renderable, so a false negative can never hide a good asset. */
function isRenderable(src: string, onDark: boolean): Promise<boolean> {
  return new Promise((resolve) => {
    const done = (value: boolean) => {
      clearTimeout(timer)
      resolve(value)
    }
    const timer = setTimeout(() => done(true), 4000)
    const probe = new Image()
    probe.crossOrigin = 'anonymous'
    probe.onerror = () => done(false)
    probe.onload = () => {
      try {
        const size = 48
        const canvas = document.createElement('canvas')
        canvas.width = size
        canvas.height = size
        const ctx = canvas.getContext('2d', { willReadFrequently: true })
        if (!ctx) return done(true)
        ctx.fillStyle = onDark ? TILE_DARK : TILE_LIGHT
        ctx.fillRect(0, 0, size, size)
        const scale = Math.min(size / (probe.width || size), size / (probe.height || size))
        const w = (probe.width || size) * scale
        const h = (probe.height || size) * scale
        ctx.drawImage(probe, (size - w) / 2, (size - h) / 2, w, h)
        const { data } = ctx.getImageData(0, 0, size, size)
        const tile = onDark ? [48, 48, 46] : [242, 242, 240]
        let visible = 0
        for (let i = 0; i < data.length; i += 4) {
          const delta =
            Math.abs(data[i] - tile[0]) +
            Math.abs(data[i + 1] - tile[1]) +
            Math.abs(data[i + 2] - tile[2])
          if (delta > 24) visible++
        }
        // Anti-aliasing alone can tint a few pixels; require a real mark.
        done(visible / (size * size) > 0.005)
      } catch {
        done(true)
      }
    }
    probe.src = src
  })
}

/** Drops assets that would render as an empty frame, then re-renders. Runs
 * after first paint so the card is never held back by the probes. */
async function pruneUnrenderable(
  items: GalleryItem[],
  opts: { preferSvg: boolean },
  render: (kept: GalleryItem[]) => void,
): Promise<void> {
  const verdicts = await Promise.all(
    items.map((entry) =>
      isRenderable(defaultFormat(entry, opts.preferSvg).src, Boolean(entry.onDark)),
    ),
  )
  const kept = items.filter((_, index) => verdicts[index])
  if (kept.length && kept.length !== items.length) {
    render(kept)
    scheduleReflow()
  }
}

/** A one-row strip of asset thumbnails that scrolls sideways. Round arrow
 * buttons page through it, each shown only while there is more on its side,
 * and the row fades at whichever edge has more. */
function thumbCarousel(key: string): { root: HTMLElement; strip: HTMLElement } {
  const root = el('div', 'g-carousel')
  const strip = el('div', 'g-thumbs')
  strip.setAttribute('role', 'group')
  strip.setAttribute('aria-label', 'Asset')
  const arrow = (className: string, label: string, svg: string, direction: number) => {
    const button = el('button', `carousel-btn ${className} hidden`)
    button.type = 'button'
    button.setAttribute('aria-label', label)
    button.innerHTML = svg
    button.onclick = () =>
      strip.scrollBy({ left: direction * Math.max(64, strip.clientWidth - 64), behavior: 'smooth' })
    return button
  }
  const prev = arrow('prev', 'Previous assets', CHEVRON_LEFT_SMALL_ICON, -1)
  const next = arrow('next', 'More assets', CHEVRON_RIGHT_SMALL_ICON, 1)
  const sync = (): void => {
    if (strip.offsetParent === null) return
    const left = strip.scrollLeft > 4
    const right = strip.scrollWidth - strip.clientWidth - strip.scrollLeft > 4
    prev.classList.toggle('hidden', !left)
    next.classList.toggle('hidden', !right)
    strip.classList.toggle('fade-left', left)
    strip.classList.toggle('fade-right', right)
  }
  strip.addEventListener('scroll', sync, { passive: true })
  reflowChecks.set(key, sync)
  root.append(strip, prev, next)
  return { root, strip }
}

/** Preview, asset picker, details and actions, shared by the Logos and Images
 * tabs: the preview on the left and the details and stacked actions on the
 * right, with the thumbnail carousel in a full-width row under both (under the
 * preview when narrow). A lone asset drops the carousel. */
function renderGallery(
  panel: HTMLElement,
  items: GalleryItem[],
  opts: { preferSvg: boolean },
): void {
  panel.replaceChildren()
  reflowChecks.delete(panel.id)
  if (!items.length) return
  // Open on the full lockup, falling back to the mark then the app icon.
  // Never `other` unless the brand has nothing else.
  const preferredType = ['logo', 'symbol', 'icon'].find((t) => items.some((i) => i.type === t))
  let item = (preferredType && items.find((i) => i.type === preferredType)) || items[0]
  let format = defaultFormat(item, opts.preferSvg)
  const single = items.length === 1

  const preview = el('div', 'preview')
  preview.classList.toggle('single', single)
  const img = el('img')
  img.onload = scheduleReflow
  preview.appendChild(img)

  const name = el('h3', 'asset-name')
  const formatSlot = el('div')
  let formatChips: HTMLButtonElement[] = []

  const downloadBtn = el('button', 'btn primary')
  downloadBtn.type = 'button'
  downloadBtn.innerHTML = DOWNLOAD_ICON
  const downloadLabel = el('span')
  downloadBtn.appendChild(downloadLabel)
  const copyBtn = el('button', 'btn')
  copyBtn.type = 'button'
  copyBtn.innerHTML = COPY_ICON
  const copyLabel = el('span', undefined, 'Copy URL')
  copyBtn.appendChild(copyLabel)

  // Only the rows the API has data for are shown.
  const detailRow = (label: string) => {
    const row = el('div', 'detail-row')
    const term = el('dt', undefined, label)
    const value = el('dd')
    row.append(term, value)
    return { row, term, value }
  }
  const sizeRow = detailRow('Size')
  const dimensionsRow = detailRow('Dimensions')
  const formatRow = detailRow('Format')
  formatRow.value.appendChild(formatSlot)

  const main = el('div', 'g-main')
  main.appendChild(preview)
  const thumbs: HTMLButtonElement[] = []
  if (!single) {
    const carousel = thumbCarousel(panel.id)
    for (const entry of items) {
      const thumb = el('button', 'thumb')
      thumb.type = 'button'
      thumb.dataset.kind = entry.kind
      if (entry.onDark) thumb.classList.add('on-dark')
      thumb.title = entry.name
      thumb.setAttribute('aria-label', entry.name)
      const thumbImg = el('img')
      thumbImg.alt = ''
      thumbImg.src = defaultFormat(entry, opts.preferSvg).src
      thumb.appendChild(thumbImg)
      thumb.onclick = () => selectItem(entry)
      thumbs.push(thumb)
      carousel.strip.appendChild(thumb)
    }
    main.appendChild(carousel.root)
  }
  const list = el('dl', 'details')
  list.append(sizeRow.row, dimensionsRow.row, formatRow.row)
  const details = el('div', 'g-details')
  details.append(name, list)
  const actions = el('div', 'g-actions')
  actions.append(downloadBtn, copyBtn)
  const side = el('div', 'g-side')
  side.append(details, actions)
  const layout = el('div', 'g-layout')
  layout.append(main, side)
  panel.appendChild(layout)

  const hint = el(
    'div',
    'muted hidden',
    'This host blocks downloads started from cards. Right-click (or long-press) the image and choose “Save image as…”, or use Copy URL.',
  )
  panel.appendChild(hint)

  downloadBtn.onclick = async () => {
    const filename = `${item.filenameBase}.${format.format}`
    const outcome = await downloadAsset(format.src, format.format, filename, downloadBtn)
    if (outcome === 'declined') {
      // The user cancelled the host's own confirm dialog — nothing is broken,
      // and any message here reads as a bug, so say nothing.
    } else if (outcome === 'unsupported') {
      flashText(downloadLabel, 'Right-click image to save')
      hint.classList.remove('hidden')
      scheduleReflow()
    }
  }
  copyBtn.onclick = () => copyWithLabelFeedback(format.src, copyLabel)

  function selectFormat(next: BrandFormat): void {
    format = next
    img.src = next.src
    const size = typeof next.size === 'number' && next.size > 0 ? formatBytes(next.size) : undefined
    const dimensions =
      typeof next.width === 'number' && typeof next.height === 'number'
        ? `${next.width} × ${next.height} px`
        : undefined
    sizeRow.row.classList.toggle('hidden', !size)
    sizeRow.value.textContent = size ?? ''
    dimensionsRow.row.classList.toggle('hidden', !dimensions)
    dimensionsRow.value.textContent = dimensions ?? ''
    downloadLabel.textContent = `Download ${formatLabel(next.format)}`
    for (const chip of formatChips) {
      const checked = chip.dataset.format === next.format
      chip.setAttribute('aria-checked', String(checked))
      chip.tabIndex = checked ? 0 : -1
    }
  }

  function selectItem(next: GalleryItem): void {
    item = next
    preview.classList.toggle('on-dark', Boolean(next.onDark))
    preview.dataset.kind = next.kind
    img.alt = next.name
    name.textContent = next.name
    const initial = defaultFormat(next, opts.preferSvg)
    // One entry per format this asset actually has, in canonical order — the
    // API returns them inconsistently ordered.
    const rank = (f: BrandFormat) => {
      const i = FORMAT_ORDER.indexOf(f.format)
      return i === -1 ? FORMAT_ORDER.length : i
    }
    const ordered = [...next.formats]
      .sort((a, b) => rank(a) - rank(b))
      .filter((f, index, all) => all.findIndex((other) => other.format === f.format) === index)
    formatSlot.replaceChildren()
    formatChips = []
    formatRow.term.textContent = ordered.length > 1 ? 'Formats' : 'Format'
    if (ordered.length > 1) {
      const group = el('div', 'format-chips')
      group.setAttribute('role', 'radiogroup')
      group.setAttribute('aria-label', 'File format')
      formatChips = ordered.map((f) => {
        const chip = el('button', 'format-chip', formatLabel(f.format))
        chip.type = 'button'
        chip.dataset.format = f.format
        chip.setAttribute('role', 'radio')
        chip.onclick = () => selectFormat(f)
        return chip
      })
      // Arrow keys move the selection, as in any radio group.
      group.onkeydown = (event) => {
        const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
        if (!step) return
        event.preventDefault()
        const current = ordered.findIndex((f) => f.format === format.format)
        const target = (current + step + ordered.length) % ordered.length
        selectFormat(ordered[target])
        formatChips[target].focus()
      }
      group.append(...formatChips)
      formatSlot.appendChild(group)
    } else {
      formatSlot.appendChild(el('span', undefined, formatLabel(ordered[0]?.format)))
    }
    selectFormat(initial)
    thumbs.forEach((thumb, index) =>
      thumb.setAttribute('aria-pressed', String(items[index] === next)),
    )
  }

  selectItem(item)
}

function renderLogos(assets: BrandLogo[]): void {
  const items: GalleryItem[] = assets.map((asset) => {
    const formats = asset.formats.filter((f) => f.src)
    // Square artwork whose format reports `background: null` carries a baked
    // background of its own, like an icon.
    const lead = formats.find((f) => f.format === 'svg') ?? formats[0]
    const baked =
      lead.background === null && typeof lead.width === 'number' && lead.width === lead.height
    return {
      type: asset.type,
      kind: asset.type === 'icon' || baked ? 'icon' : asset.type === 'logo' ? 'logo' : 'symbol',
      name: assetName(brand?.name || brand?.domain, asset.type, asset.theme, 'asset'),
      formats,
      onDark: needsDarkTile(asset.type, asset.theme),
      filenameBase: `${brand?.domain ?? 'brand'}-${asset.type}${
        asset.theme ? `-${asset.theme}` : ''
      }`,
    }
  })
  const opts = { preferSvg: true }
  const render = (list: GalleryItem[]) => renderGallery($('panel-logos'), list, opts)
  render(items)
  void pruneUnrenderable(items, opts, render)
}

function renderImages(images: BrandImage[]): void {
  const items: GalleryItem[] = images
    .map((image, index) => ({
      type: image.type,
      kind: 'image' as const,
      name: assetName(brand?.name || brand?.domain, image.type, undefined, 'image'),
      formats: (image.formats ?? []).filter((f) => f.src),
      filenameBase: `${brand?.domain ?? 'brand'}-${image.type}-${index + 1}`,
    }))
    .filter((entry) => entry.formats.length > 0)
  const opts = { preferSvg: false }
  const render = (list: GalleryItem[]) => renderGallery($('panel-images'), list, opts)
  render(items)
  void pruneUnrenderable(items, opts, render)
}

/* --------------------------------------------------------------- colors tab */

// Colour priority: accent leads, then brand, light, dark; anything the API
// isn't in this list keeps its relative position at the end.
const COLOR_TYPE_ORDER = ['accent', 'brand', 'light', 'dark']

// Three rows of two when narrow, two rows of four when wide; CSS hides the
// rest of a collapsed grid and picks the limit for the current width, since
// the card can change width after it renders.
const GRID_LIMIT_NARROW = 6
const GRID_LIMIT_WIDE = 8

/** Collapses a Colors or Fonts grid to its first two rows, with a "Show all
 * 12 colors" toggle under it when there is more. Each render starts
 * collapsed. */
function collapseGrid(grid: HTMLElement, noun: string): void {
  grid.parentElement?.querySelector('.grid-toggle')?.remove()
  const count = grid.childElementCount
  grid.classList.toggle('collapsed', count > GRID_LIMIT_NARROW)
  grid.classList.toggle('fits-wide', count <= GRID_LIMIT_WIDE)
  if (count <= GRID_LIMIT_NARROW) return
  const label = `Show all ${count} ${noun}`
  const toggle = el('button', 'text-toggle grid-toggle', label)
  toggle.type = 'button'
  toggle.setAttribute('aria-expanded', 'false')
  toggle.onclick = () => {
    const open = toggle.getAttribute('aria-expanded') !== 'true'
    toggle.setAttribute('aria-expanded', String(open))
    toggle.textContent = open ? 'Show less' : label
    grid.classList.toggle('collapsed', !open)
    scheduleReflow()
  }
  grid.after(toggle)
}

function renderColors(colors: BrandColor[]): void {
  const grid = $('color-grid')
  grid.replaceChildren()
  const rank = (c: BrandColor) => {
    const index = COLOR_TYPE_ORDER.indexOf(c.type)
    return index === -1 ? COLOR_TYPE_ORDER.length : index
  }
  // Every color the API returns, repeated "brand" roles included.
  for (const color of [...colors].sort((a, b) => rank(a) - rank(b))) {
    const hex = color.hex.toUpperCase()
    const card = el('button', 'swatch-btn')
    card.type = 'button'
    card.setAttribute('aria-label', `Copy ${color.type} color ${hex}`)
    const swatch = el('span', 'swatch')
    swatch.style.background = color.hex
    const chip = el('span', 'copy-chip on-color')
    chip.innerHTML = COPY_ICON
    swatch.appendChild(chip)
    // The hex sits inside the swatch in an ink that reads on it and the
    // colour's name goes below; a value that is not a hex has no name, so it
    // stays below on its own.
    const name = colorName(color.hex)
    if (name) {
      const ink = isLightColor(color.hex) ? 'on-light' : 'on-dark'
      swatch.appendChild(el('span', `swatch-tag mono ${ink}`, hex))
    }
    const value = name ? el('span', 'swatch-label', name) : el('span', 'swatch-label mono', hex)
    const row = el('span', 'swatch-row')
    row.append(value, el('span', 'swatch-value', capitalize(color.type)))
    card.append(swatch, row)
    card.onclick = () => copyWithLabelFeedback(hex, value)
    grid.appendChild(card)
  }
  collapseGrid(grid, 'colors')
}

/* ---------------------------------------------------------------- fonts tab */

const FONT_ORIGIN_LABELS: Record<string, string> = {
  google: 'Google Fonts',
  custom: 'Custom',
  system: 'System',
}

const FONT_TYPE_ORDER = ['title', 'body']

function renderFonts(fonts: BrandFont[]): void {
  const list = $('font-list')
  list.replaceChildren()
  // Title before body regardless of payload order; API order kept within a
  // group.
  const ordered = [...fonts].sort((a, b) => {
    const rank = (f: BrandFont) => {
      const i = FONT_TYPE_ORDER.indexOf(f.type)
      return i === -1 ? FONT_TYPE_ORDER.length : i
    }
    return rank(a) - rank(b)
  })
  for (const font of ordered) {
    if (!font.name) continue
    const name = font.name
    const card = el('div', 'tile-card')
    const copy = el('button', 'swatch-btn')
    copy.type = 'button'
    copy.setAttribute('aria-label', `Copy font name ${name}`)
    const tile = el('span', 'swatch font')
    // Google and system fonts may be installed on the viewer's device, so the
    // sample asks for them by name; a custom font can't be drawn, so its
    // sample is a faint placeholder.
    const drawable = font.origin === 'google' || font.origin === 'system'
    const sample = el('span', drawable ? 'font-sample' : 'font-sample placeholder', 'Aa')
    sample.style.fontWeight = font.type === 'title' ? '700' : '400'
    if (drawable) sample.style.fontFamily = `"${name}", sans-serif`
    const chip = el('span', 'copy-chip')
    chip.innerHTML = COPY_ICON
    tile.append(sample, chip)
    const origin = font.origin ? (FONT_ORIGIN_LABELS[font.origin] ?? font.origin) : undefined
    if (origin) tile.appendChild(el('span', 'swatch-tag', origin))
    const label = el('span', 'swatch-label', name)
    const row = el('span', 'swatch-row')
    row.append(label, el('span', 'swatch-value', capitalize(font.type)))
    copy.append(tile, row)
    copy.onclick = () => copyWithLabelFeedback(name, label)
    card.appendChild(copy)
    if (font.origin === 'google') {
      // Google-hosted fonts link out to their specimen page. The link sits
      // over the tile but outside the copy button, which can't contain it.
      const link = el('a', 'font-link')
      link.href = `https://fonts.google.com/specimen/${name.trim().replace(/\s+/g, '+')}`
      link.dataset.external = ''
      link.title = 'Open on Google Fonts'
      link.setAttribute('aria-label', `Open ${name} on Google Fonts`)
      link.innerHTML = GOOGLE_FONTS_ICON
      card.appendChild(link)
    }
    list.appendChild(card)
  }
  collapseGrid(list, 'fonts')
}

/* -------------------------------------------------------------- company tab */

// The API's documented band lower bounds; en dash with no spaces per the
// house style. No "employees" suffix: the row label
// already says Company size.
const EMPLOYEE_BUCKETS: Record<number, string> = {
  1: '1',
  2: '2\u201310',
  11: '11\u201350',
  51: '51\u2013200',
  201: '201\u2013500',
  501: '501\u20131,000',
  1001: '1,001\u20135,000',
  5001: '5,001\u201310,000',
  10001: '10,001+',
}

const COMPANY_KIND_LABELS: Record<string, string> = {
  EDUCATIONAL: 'Educational',
  GOVERNMENT_AGENCY: 'Government agency',
  NON_PROFIT: 'Non-profit',
  PARTNERSHIP: 'Partnership',
  PRIVATELY_HELD: 'Privately held',
  PUBLIC_COMPANY: 'Public company',
  SELF_EMPLOYED: 'Self-employed',
  SELF_OWNED: 'Self-owned',
}

/** The most specific industry entries: the ones that have a parent (leaf
 * nodes in the taxonomy), best score first, at most two (PRD-5045 5.1). */
function specificIndustries(industries: BrandIndustry[] | undefined): string[] {
  const all = (industries ?? []).filter((i) => i.name)
  const leaves = all.filter((i) => i.parent?.name)
  const picked = (leaves.length ? leaves : all).sort((a, b) => (b.score ?? 0) - (a.score ?? 0))
  return picked.slice(0, 2).map((i) => i.name as string)
}

/** "Stockholm, Sweden": the city and country, with the state or the country
 * code standing in for whichever is missing. */
function hqLabel(company: BrandCompany | undefined): string | undefined {
  const location = company?.location ?? {}
  const place = location.city || location.state
  const country = location.country || location.countryCode
  return [place, country].filter(Boolean).join(', ') || undefined
}

function employeeBand(employees: number): string {
  return EMPLOYEE_BUCKETS[employees] ?? String(employees)
}

// Clamped text re-measures on every reflow, keyed by the panel it lives in:
// whether three lines cut anything off depends on the width, and a hidden
// panel cannot be measured at all.
const clampChecks = new Map<string, () => void>()

/** A paragraph clamped to three lines behind a Read more toggle, which also
 * reveals any further paragraphs. The toggle hides while there is nothing
 * more to show. */
function expandableText(key: string, lead: string, more: string[] = []): HTMLElement {
  const wrap = el('div', 'expandable')
  const first = el('p', 'lead clamped', lead)
  const rest = el('div', 'expandable-more hidden')
  for (const paragraph of more) rest.appendChild(el('p', undefined, paragraph))
  const toggle = el('button', 'text-toggle', 'Read more…')
  toggle.type = 'button'
  toggle.setAttribute('aria-expanded', 'false')
  toggle.onclick = () => {
    const open = toggle.getAttribute('aria-expanded') !== 'true'
    toggle.setAttribute('aria-expanded', String(open))
    toggle.textContent = open ? 'Show less' : 'Read more…'
    first.classList.toggle('clamped', !open)
    rest.classList.toggle('hidden', !open || !more.length)
    scheduleReflow()
  }
  wrap.append(first, rest, toggle)
  clampChecks.set(key, () => {
    if (first.offsetParent === null || toggle.getAttribute('aria-expanded') === 'true') return
    const cut = first.scrollHeight > first.clientHeight + 2
    toggle.classList.toggle('hidden', !cut && !more.length)
  })
  return wrap
}

function addFact(list: HTMLElement, label: string, value?: string): void {
  if (!value) return
  const row = el('div', 'detail-row fact-row')
  row.append(el('dt', undefined, label), el('dd', undefined, value))
  list.appendChild(row)
}

// Solid monochrome marks from Simple Icons, keyed by the `links[].name` slug
// and listed in display order. `twitter` is the API's key for X.
const SOCIALS: Record<string, { label: string; path: string }> = {
  linkedin: {
    label: 'LinkedIn',
    path: 'M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 4.267 5.455v6.286zM5.337 7.433c-1.144 0-2.063-.926-2.063-2.065 0-1.138.92-2.063 2.063-2.063 1.14 0 2.064.925 2.064 2.063 0 1.139-.925 2.065-2.064 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z',
  },
  instagram: {
    label: 'Instagram',
    path: 'M12 0C8.74 0 8.333.015 7.053.072 5.775.132 4.905.333 4.14.63c-.789.306-1.459.717-2.126 1.384S.935 3.35.63 4.14C.333 4.905.131 5.775.072 7.053.012 8.333 0 8.74 0 12s.015 3.667.072 4.947c.06 1.277.261 2.148.558 2.913.306.788.717 1.459 1.384 2.126.667.666 1.336 1.079 2.126 1.384.766.296 1.636.499 2.913.558C8.333 23.988 8.74 24 12 24s3.667-.015 4.947-.072c1.277-.06 2.148-.262 2.913-.558.788-.306 1.459-.718 2.126-1.384.666-.667 1.079-1.335 1.384-2.126.296-.765.499-1.636.558-2.913.06-1.28.072-1.687.072-4.947s-.015-3.667-.072-4.947c-.06-1.277-.262-2.149-.558-2.913-.306-.789-.718-1.459-1.384-2.126C21.319 1.347 20.651.935 19.86.63c-.765-.297-1.636-.499-2.913-.558C15.667.012 15.26 0 12 0zm0 2.16c3.203 0 3.585.016 4.85.071 1.17.055 1.805.249 2.227.415.562.217.96.477 1.382.896.419.42.679.819.896 1.381.164.422.36 1.057.413 2.227.057 1.266.07 1.646.07 4.85s-.015 3.585-.074 4.85c-.061 1.17-.256 1.805-.421 2.227-.224.562-.479.96-.899 1.382-.419.419-.824.679-1.38.896-.42.164-1.065.36-2.235.413-1.274.057-1.649.07-4.859.07-3.211 0-3.586-.015-4.859-.074-1.171-.061-1.816-.256-2.236-.421-.569-.224-.96-.479-1.379-.899-.421-.419-.69-.824-.9-1.38-.165-.42-.359-1.065-.42-2.235-.045-1.26-.061-1.649-.061-4.844 0-3.196.016-3.586.061-4.861.061-1.17.255-1.814.42-2.234.21-.57.479-.96.9-1.381.419-.419.81-.689 1.379-.898.42-.166 1.051-.361 2.221-.421 1.275-.045 1.65-.06 4.859-.06l.045.03zm0 3.678c-3.405 0-6.162 2.76-6.162 6.162 0 3.405 2.76 6.162 6.162 6.162 3.405 0 6.162-2.76 6.162-6.162 0-3.405-2.76-6.162-6.162-6.162zM12 16c-2.21 0-4-1.79-4-4s1.79-4 4-4 4 1.79 4 4-1.79 4-4 4zm7.846-10.405c0 .795-.646 1.44-1.44 1.44-.795 0-1.44-.646-1.44-1.44 0-.794.646-1.439 1.44-1.439.793-.001 1.44.645 1.44 1.439z',
  },
  twitter: {
    label: 'X',
    path: 'M18.901 1.153h3.68l-8.04 9.19L24 22.846h-7.406l-5.8-7.584-6.638 7.584H.474l8.6-9.83L0 1.154h7.594l5.243 6.932ZM17.61 20.644h2.039L6.486 3.24H4.298Z',
  },
  facebook: {
    label: 'Facebook',
    path: 'M9.101 23.691v-7.98H6.627v-3.667h2.474v-1.58c0-4.085 1.848-5.978 5.858-5.978.401 0 .955.042 1.468.103a8.68 8.68 0 0 1 1.141.195v3.325a8.623 8.623 0 0 0-.653-.036 26.805 26.805 0 0 0-.733-.009c-.707 0-1.259.096-1.675.309a1.686 1.686 0 0 0-.679.622c-.258.42-.374.995-.374 1.752v1.297h3.919l-.386 2.103-.287 1.564h-3.246v8.245C19.396 23.238 24 18.179 24 12.044c0-6.627-5.373-12-12-12s-12 5.373-12 12c0 5.628 3.874 10.35 9.101 11.647Z',
  },
  youtube: {
    label: 'YouTube',
    path: 'M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z',
  },
  tiktok: {
    label: 'TikTok',
    path: 'M12.525.02c1.31-.02 2.61-.01 3.91-.02.08 1.53.63 3.09 1.75 4.17 1.12 1.11 2.7 1.62 4.24 1.79v4.03c-1.44-.05-2.89-.35-4.2-.97-.57-.26-1.1-.59-1.62-.93-.01 2.92.01 5.84-.02 8.75-.08 1.4-.54 2.79-1.35 3.94-1.31 1.92-3.58 3.17-5.91 3.21-1.43.08-2.86-.31-4.08-1.03-2.02-1.19-3.44-3.37-3.65-5.71-.02-.5-.03-1-.01-1.49.18-1.9 1.12-3.72 2.58-4.96 1.66-1.44 3.98-2.13 6.15-1.72.02 1.48-.04 2.96-.04 4.44-.99-.32-2.15-.23-3.02.37-.63.41-1.11 1.04-1.36 1.75-.21.51-.15 1.07-.14 1.61.24 1.64 1.82 3.02 3.5 2.87 1.12-.01 2.19-.66 2.77-1.61.19-.33.4-.67.41-1.06.1-1.79.06-3.57.07-5.36.01-4.03-.01-8.05.02-12.07z',
  },
  github: {
    label: 'GitHub',
    path: 'M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12',
  },
  crunchbase: {
    label: 'Crunchbase',
    path: 'M21.6 0H2.4A2.41 2.41 0 0 0 0 2.4v19.2A2.41 2.41 0 0 0 2.4 24h19.2a2.41 2.41 0 0 0 2.4-2.4V2.4A2.41 2.41 0 0 0 21.6 0zM7.045 14.465A2.11 2.11 0 0 0 9.84 13.42h1.66a3.69 3.69 0 1 1 0-1.75H9.84a2.11 2.11 0 1 0-2.795 2.795zm11.345.845a3.55 3.55 0 0 1-1.06.63 3.68 3.68 0 0 1-3.39-.38v.38h-1.51V5.37h1.5v4.11a3.74 3.74 0 0 1 1.8-.63H16a3.67 3.67 0 0 1 2.39 6.46zm-.223-2.766a2.104 2.104 0 1 1-4.207 0 2.104 2.104 0 0 1 4.207 0z',
  },
}

/** The "Social links" section: one round icon tile per platform the brand
 * has, or a line saying it has none. */
function socialLinks(data: Brand): HTMLElement {
  const owner = data.name || data.domain || 'this brand'
  const list = el('ul', 'socials')
  for (const [slug, social] of Object.entries(SOCIALS)) {
    const link = (data.links ?? []).find((l) => l.url && l.name?.toLowerCase() === slug)
    if (!link) continue
    const anchor = el('a', 'social-link')
    anchor.href = link.url
    anchor.dataset.external = ''
    anchor.title = social.label
    anchor.setAttribute('aria-label', `Open ${owner} on ${social.label}`)
    anchor.innerHTML = `<svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16"><path fill="currentColor" d="${social.path}"/></svg>`
    const item = el('li')
    item.appendChild(anchor)
    list.appendChild(item)
  }
  const section = el('div', 'section')
  section.append(
    el('h3', undefined, 'Social links'),
    list.childElementCount
      ? list
      : el('p', 'empty-text', 'There are no social links for this brand yet.'),
  )
  return section
}

// About: the description on the left, the company facts and social links on
// the right. A company row with no data is left out; a section with nothing
// at all keeps its heading over a line saying so.
function renderAbout(data: Brand): void {
  const panel = $('panel-about')
  panel.replaceChildren()
  clampChecks.delete('about')
  const columns = el('div', 'two-col')

  const long =
    data.longDescription && data.longDescription !== data.description
      ? data.longDescription
          .split(/\n+/)
          .map((paragraph) => paragraph.trim())
          .filter(Boolean)
      : []
  const lead = data.description || long.shift()
  const description = el('div', 'section')
  description.append(
    el('h3', undefined, 'Description'),
    lead
      ? expandableText('about', lead, long)
      : el('p', 'empty-text', "There's no description for this brand yet."),
  )
  columns.appendChild(description)

  const company = data.company ?? {}
  const facts = el('dl', 'details')
  addFact(facts, 'Industry', specificIndustries(company.industries).join(', ') || undefined)
  addFact(
    facts,
    'Company size',
    company.employees != null ? employeeBand(company.employees) : undefined,
  )
  addFact(facts, 'Founded', company.foundedYear != null ? String(company.foundedYear) : undefined)
  addFact(facts, 'Location', hqLabel(company))
  addFact(
    facts,
    'Company type',
    company.kind ? (COMPANY_KIND_LABELS[company.kind] ?? company.kind) : undefined,
  )
  const companySection = el('div', 'section')
  companySection.append(
    el('h3', undefined, 'Company'),
    facts.childElementCount
      ? facts
      : el('p', 'empty-text', "There's no company data for this brand yet."),
  )
  const side = el('div', 'col')
  side.append(companySection, socialLinks(data))
  columns.appendChild(side)

  panel.appendChild(columns)
}

/* -------------------------------------------------------------- context tab */

let contextState: 'idle' | 'loading' | 'done' = 'idle'
// Only the newest context request may touch state: an older in-flight request
// for the SAME domain (an A→B→A switch) passes a domain-only check, and its
// late rejection would clobber the newer request's loading state.
let contextSeq = 0

function contextMessage(text: string): void {
  $('panel-context').replaceChildren(el('p', 'muted', text))
  scheduleReflow()
}

/** A block centred in the panel's fixed height, so the loading and error
 * states take the same room as the loaded tab. */
function showContextState(role: 'status' | 'alert', ...children: HTMLElement[]): void {
  const block = el('div', 'panel-state')
  block.setAttribute('role', role)
  if (role === 'status') block.setAttribute('aria-live', 'polite')
  block.append(...children)
  $('panel-context').replaceChildren(block)
  scheduleReflow()
}

function showContextLoading(): void {
  const spinner = el('span', 'spinner')
  spinner.setAttribute('aria-hidden', 'true')
  showContextState('status', spinner, el('span', 'panel-state-note', 'Loading brand voice'))
}

function showContextError(error: string): void {
  const text = el('div', 'panel-state-text')
  text.append(
    el('strong', undefined, "Brand voice didn't load"),
    el('span', 'panel-state-note', voiceErrorDetail(error)),
  )
  const retry = el('button', 'btn', 'Retry')
  retry.type = 'button'
  retry.onclick = () => {
    contextState = 'idle'
    void loadContext()
  }
  showContextState('alert', text, retry)
}

function chipGroup(label: string, values: string[], tone: string): HTMLElement {
  const group = el('div', 'section')
  group.appendChild(el('h3', undefined, label))
  const row = el('div', 'chips')
  // Sentence case, first letter only ("Jargon-heavy language").
  for (const value of values) row.appendChild(el('span', `chip ${tone}`, capitalize(value)))
  group.appendChild(row)
  return group
}

// Brand voice only: the summary on the left (clamped behind Read more), the
// attribute and avoid chips stacked on the right.
function renderContext(ctx: BrandContext): void {
  const panel = $('panel-context')
  panel.replaceChildren()
  clampChecks.delete('context')

  const voice = ctx.brand?.voice
  const attributes = (voice?.attributes ?? []).filter(Boolean)
  const avoid = (voice?.avoid ?? []).filter(Boolean)
  if (!voice?.summary && !attributes.length && !avoid.length) {
    panel.appendChild(emptyBlock(EMPTY_VOICE_TEXT))
    scheduleReflow()
    return
  }

  const columns = el('div', 'two-col')
  const description = el('div', 'section')
  description.append(
    el('h3', undefined, 'Description'),
    voice?.summary
      ? expandableText('context', voice.summary)
      : el('p', 'empty-text', "There's no brand voice description for this brand yet."),
  )
  columns.appendChild(description)
  if (attributes.length || avoid.length) {
    const side = el('div', 'col')
    if (attributes.length) side.appendChild(chipGroup('Attributes', attributes, 'good'))
    if (avoid.length) side.appendChild(chipGroup('Avoid', avoid, 'avoid'))
    columns.appendChild(side)
  }
  panel.appendChild(columns)
  scheduleReflow()
}

async function loadContext(): Promise<void> {
  if (contextState !== 'idle') return
  const domain = brand?.domain
  if (!domain) {
    // Brand voice is looked up by domain, so without one there is none.
    contextState = 'done'
    $('panel-context').replaceChildren(emptyBlock(EMPTY_VOICE_TEXT))
    scheduleReflow()
    return
  }
  if (!app.getHostCapabilities()?.serverTools) {
    contextState = 'done'
    contextMessage(
      'This host does not let the card load brand context. Ask the assistant for it instead.',
    )
    return
  }
  contextState = 'loading'
  showContextLoading()
  const token = ++contextSeq
  try {
    const result = await app.callServerTool({ name: 'get_brand_context', arguments: { domain } })
    // Superseded by a newer request, or the card switched brands — either
    // way this response no longer owns the context state.
    if (token !== contextSeq || brand?.domain !== domain) return
    const text = result.content?.find((c) => c.type === 'text')
    if (result.isError || text?.type !== 'text') {
      throw new Error(text?.type === 'text' ? text.text : 'Brand context unavailable.')
    }
    renderContext(JSON.parse(text.text) as BrandContext)
    contextState = 'done'
  } catch (error) {
    if (token !== contextSeq || brand?.domain !== domain) return
    contextState = 'idle'
    const raw = error instanceof Error ? error.message : ''
    console.warn('get_brand_context failed:', raw)
    showContextError(raw)
  }
}

/* --------------------------------------------------------------------- tabs */

function selectTab(id: string): void {
  for (const tab of TABS) {
    $(`panel-${tab.id}`).classList.toggle('hidden', tab.id !== id)
  }
  for (const btn of tabsEl.querySelectorAll<HTMLButtonElement>('.tab')) {
    btn.setAttribute('aria-selected', String(btn.dataset.tab === id))
  }
  if (id === 'context') void loadContext()
  scheduleReflow()
}

function renderTabs(): void {
  tabsEl.replaceChildren()
  for (const tab of TABS) {
    const btn = el('button', 'tab', tab.label)
    btn.type = 'button'
    btn.dataset.tab = tab.id
    btn.setAttribute('role', 'tab')
    btn.onclick = () => selectTab(tab.id)
    tabsEl.appendChild(btn)
  }
}

/** A line centred in the panel's minimum height, in place of content the
 * brand does not have. */
function emptyBlock(text: string): HTMLElement {
  const block = el('div', 'panel-state panel-empty')
  block.appendChild(el('span', undefined, text))
  return block
}

/** Shows a tab's placeholder, or clears it ahead of rendering real content.
 * Colors and Fonts keep their grid element, so it is hidden, not replaced. */
function setTabEmpty(id: 'logos' | 'colors' | 'fonts' | 'images', text: string | undefined): void {
  const panel = $(`panel-${id}`)
  panel.querySelector('.panel-empty')?.remove()
  const grid = id === 'colors' ? $('color-grid') : id === 'fonts' ? $('font-list') : undefined
  grid?.classList.toggle('hidden', Boolean(text))
  if (!text) return
  if (grid) {
    grid.replaceChildren()
    panel.querySelector('.grid-toggle')?.remove()
  } else {
    panel.replaceChildren()
    reflowChecks.delete(panel.id)
  }
  panel.appendChild(emptyBlock(text))
}

/* --------------------------------------------------------------------- card */

function renderHeader(data: Brand, assets: BrandLogo[]): void {
  const domain = data.domain ?? ''
  const name = data.name || domain
  $('brand-name').textContent = name
  $('brand-domain').textContent = domain
  cardEl.setAttribute('aria-label', `${name || 'Brand'} brand card`)

  // The blue checkmark and its tooltip appear on claimed brands only.
  const badge = $('claim-badge')
  badge.classList.toggle('hidden', !data.claimed)
  badge.setAttribute('aria-label', `Claimed by ${name}`)

  const headerAsset =
    assets.find((a) => a.type === 'icon') ?? assets.find((a) => a.type === 'symbol') ?? assets[0]
  const tile = $('brand-tile')
  const logo = $<HTMLImageElement>('brand-logo')
  const initial = $('brand-initial')
  logo.classList.toggle('hidden', !headerAsset)
  initial.classList.toggle('hidden', Boolean(headerAsset))
  if (headerAsset) {
    const formats = headerAsset.formats.filter((f) => f.src)
    logo.src = (formats.find((f) => f.format === 'svg') ?? formats[0]).src
    tile.classList.toggle('on-dark', needsDarkTile(headerAsset.type, headerAsset.theme))
    // Icon artwork carries its own baked background: edge to edge, the
    // radius clips it.
    tile.classList.toggle('fill', headerAsset.type === 'icon')
  } else {
    // A brand with no logo gets its initial in the tile.
    initial.textContent = name.charAt(0).toUpperCase()
    tile.classList.remove('on-dark', 'fill')
  }

  const view = $<HTMLAnchorElement>('view-bf-btn')
  view.classList.toggle('hidden', !domain)
  view.href = `https://brandfetch.com/${domain}`
}

/** Keep the host's model context pointing at the displayed brand, on first
 * render and on every in-widget switch (PRD-5045 §4). Without this, "that
 * logo" in a follow-up message resolves to the brand of the original tool
 * call — a silent wrong answer. */
let modelContextChain: Promise<void> = Promise.resolve()

function writeModelContext(data: Brand): void {
  if (!app.getHostCapabilities()?.updateModelContext) return
  const name = data.name || data.domain || 'unknown'
  // Writes go out strictly in order (hosts keep the last update received);
  // a payload superseded by a newer committed render is skipped rather than
  // sent late.
  const seq = renderCommitSeq
  modelContextChain = modelContextChain.then(() => {
    if (seq !== renderCommitSeq) return
    return app
      .updateModelContext({
        content: [
          {
            type: 'text',
            text:
              `The Brandfetch brand card is now displaying ${name} ` +
              `(domain: ${data.domain ?? 'unknown'}, id: ${data.id ?? 'unknown'}). ` +
              `References to "this brand" or its assets mean ${name}.`,
          },
        ],
      })
      .then(
        () => {},
        () => {},
      )
  })
}

function renderCard(data: Brand): void {
  selectionSeq++
  renderCommitSeq++
  brand = data
  contextState = 'idle'
  $('panel-context').replaceChildren()
  const assets = collectAssets(data.logos ?? [])

  renderHeader(data, assets)
  renderTabs()
  // Every tab is always there; one the brand has nothing for says so.
  const empty = emptyTabText(data)
  for (const id of ['logos', 'colors', 'fonts', 'images'] as const) setTabEmpty(id, empty[id])
  if (!empty.logos) renderLogos(assets)
  if (!empty.colors) renderColors(data.colors ?? [])
  if (!empty.fonts) renderFonts(data.fonts ?? [])
  if (!empty.images) renderImages(data.images ?? [])
  renderAbout(data)

  // A requested view opens its tab, empty or not; otherwise the card opens
  // on Logos.
  const viewTab = requestedView ? VIEW_TABS[requestedView] : undefined
  requestedView = undefined
  selectTab(TABS.some((tab) => tab.id === viewTab) ? (viewTab as string) : 'logos')

  syncSearch()
  writeModelContext(data)

  skeletonEl.classList.add('hidden')
  errorEl.classList.add('hidden')
  cardEl.classList.remove('hidden')
  // The layout is settled here as well as on resize, so a first render
  // never waits on the observer to learn how wide the card is.
  lastWidth = document.body.getBoundingClientRect().width
  document.body.classList.toggle('narrow', lastWidth < NARROW_WIDTH)
  scheduleReflow()
}

/* ------------------------------------------------------------------- search */

// A picker, not a browser: five results, no pagination, closes on selection.
// Opened from the header icon, it takes over the header and the card body
// instead of dropping a list over them, because popovers clip inside the
// host's frame. Only offered when the host supports both the server tools
// this needs and model-context write-back — without write-back, switching
// brands here would silently desync the assistant, so the icon hides.
const SEARCH_DEBOUNCE_MS = 100
let searchTimer: number | undefined
let searchSeq = 0

const headerEl = $('header')
const searchBarEl = $('search-bar')
const searchBodyEl = $('search-body')
const mainEl = $('main')
const searchInput = $<HTMLInputElement>('search-input')
const searchSpinner = $('search-spinner')

// The result rows on screen and the one the arrow keys have highlighted
// (-1 for none). Focus stays in the input, which points at the highlighted
// row for screen readers.
let searchRows: { button: HTMLButtonElement; result: SearchResult }[] = []
let activeRow = -1

function setActiveRow(index: number): void {
  activeRow = index
  searchRows.forEach((row, i) => row.button.setAttribute('aria-selected', String(i === index)))
  if (index < 0) searchInput.removeAttribute('aria-activedescendant')
  else searchInput.setAttribute('aria-activedescendant', searchRows[index].button.id)
}

function setSearchRows(rows: typeof searchRows): void {
  searchRows = rows
  searchInput.setAttribute('aria-expanded', String(rows.length > 0))
  setActiveRow(-1)
}

function searchAvailable(): boolean {
  const caps = app.getHostCapabilities()
  return Boolean(caps?.serverTools && caps?.updateModelContext)
}

function showSearchNote(text: string): void {
  const note = el('p', 'search-note', text)
  note.setAttribute('role', 'status')
  searchBodyEl.replaceChildren(note)
  setSearchRows([])
}

/** A brand opening from search, or failing to: one block centred in the
 * search body, the same as the Brand voice tab's loading state. */
function showSearchState(text: string, loading: boolean): void {
  const block = el('div', 'panel-state')
  block.setAttribute('role', 'status')
  block.setAttribute('aria-live', 'polite')
  if (loading) {
    const spinner = el('span', 'spinner')
    spinner.setAttribute('aria-hidden', 'true')
    block.appendChild(spinner)
  }
  block.appendChild(el('span', 'panel-state-note', text))
  searchBodyEl.replaceChildren(block)
  setSearchRows([])
}

function showSearchIdle(): void {
  searchBodyEl.replaceChildren(el('p', 'search-note', 'Find any brand by its name or domain.'))
  setSearchRows([])
}

/** Drops any search still on its way, so its results cannot land. */
function cancelSearch(): void {
  clearTimeout(searchTimer)
  searchSeq++
  searchSpinner.classList.add('hidden')
}

function openSearch(): void {
  // The results take the body's place at the body's height, so opening and
  // closing search does not resize the card.
  searchBodyEl.style.minHeight = `${Math.max(mainEl.offsetHeight, 305)}px`
  headerEl.classList.add('hidden')
  mainEl.classList.add('hidden')
  searchBarEl.classList.remove('hidden')
  searchBodyEl.classList.remove('hidden')
  searchInput.value = ''
  showSearchIdle()
  searchInput.focus()
  searchInput.select()
  scheduleReflow()
}

function closeSearch(): void {
  cancelSearch()
  setSearchRows([])
  searchBarEl.classList.add('hidden')
  searchBodyEl.classList.add('hidden')
  searchBodyEl.replaceChildren()
  headerEl.classList.remove('hidden')
  mainEl.classList.remove('hidden')
  scheduleReflow()
}

async function selectSearchResult(result: SearchResult): Promise<void> {
  if (!result.domain) return
  cancelSearch()
  const seq = ++selectionSeq
  showSearchState(`Loading ${result.name || result.domain}`, true)
  try {
    const reply = await app.callServerTool({
      name: 'get_brand',
      arguments: { identifier: result.domain },
    })
    // A newer selection or tool result landed while this one was in flight.
    if (seq !== selectionSeq) return
    const text = reply.content?.find((c) => c.type === 'text')
    if (reply.isError || text?.type !== 'text') throw new Error('Brand lookup failed.')
    renderCard(JSON.parse(text.text) as Brand)
  } catch {
    if (seq === selectionSeq) {
      showSearchState('Could not load that brand. Try another result.', false)
    }
  }
}

function searchResultRow(result: SearchResult, index: number): HTMLButtonElement {
  const name = result.name || result.domain || ''
  const row = el('button', 'row-btn')
  row.type = 'button'
  row.id = `search-option-${index}`
  row.setAttribute('role', 'option')
  // The arrow keys reach the rows from the input, so Tab skips them.
  row.tabIndex = -1
  row.setAttribute('aria-label', `Open ${[name, result.domain].filter(Boolean).join(', ')}`)
  const iconWrap = el('span', 'row-icon')
  if (result.icon) {
    const img = el('img')
    img.alt = ''
    img.src = result.icon
    iconWrap.appendChild(img)
  } else {
    iconWrap.appendChild(el('span', 'row-initial', name.charAt(0).toUpperCase()))
  }
  if (result.claimed) {
    const badge = el('span', 'row-badge')
    badge.innerHTML = CLAIMED_ICON
    iconWrap.appendChild(badge)
  }
  const text = el('span', 'row-text')
  text.appendChild(el('span', 'row-name', name))
  if (result.domain) text.appendChild(el('span', 'row-domain', result.domain))
  row.append(iconWrap, text)
  row.insertAdjacentHTML('beforeend', CHEVRON_RIGHT_ICON)
  row.onclick = () => void selectSearchResult(result)
  return row
}

function renderSearchResults(results: SearchResult[], query: string): void {
  const shown = results.filter((r) => r.domain).slice(0, 5)
  if (!shown.length) {
    const none = el('div', 'search-none')
    none.setAttribute('role', 'status')
    none.append(
      el('strong', undefined, `No brands found for “${query}”`),
      el('span', 'muted', "Check the spelling, or try the brand's domain, like nike.com."),
    )
    searchBodyEl.replaceChildren(none)
    setSearchRows([])
    return
  }
  const count = el(
    'span',
    'search-count',
    shown.length === 1 ? '1 brand' : `${shown.length} brands`,
  )
  count.setAttribute('role', 'status')
  const list = el('ul', 'search-list')
  list.id = 'search-list'
  list.setAttribute('role', 'listbox')
  list.setAttribute('aria-label', 'Search results')
  const rows = shown.map((result, index) => ({ button: searchResultRow(result, index), result }))
  for (const row of rows) {
    const item = el('li')
    item.setAttribute('role', 'presentation')
    item.appendChild(row.button)
    list.appendChild(item)
  }
  searchBodyEl.replaceChildren(count, list)
  setSearchRows(rows)
}

async function runSearch(query: string): Promise<void> {
  const seq = ++searchSeq
  searchSpinner.classList.remove('hidden')
  try {
    const reply = await app.callServerTool({ name: 'brand_search', arguments: { query } })
    if (seq !== searchSeq) return
    const text = reply.content?.find((c) => c.type === 'text')
    if (reply.isError || text?.type !== 'text') throw new Error('search failed')
    const parsed = JSON.parse(text.text) as SearchResult[] | { results?: SearchResult[] }
    renderSearchResults(Array.isArray(parsed) ? parsed : (parsed.results ?? []), query)
  } catch {
    if (seq === searchSeq) showSearchNote('Search unavailable')
  } finally {
    if (seq === searchSeq) searchSpinner.classList.add('hidden')
  }
}

/** Enter: the highlighted row, else a typed domain as it stands (indexed or
 * not), else the full results page on brandfetch.com. */
function submitSearch(): void {
  if (activeRow >= 0) {
    void selectSearchResult(searchRows[activeRow].result)
    return
  }
  const query = parseSearchQuery(searchInput.value)
  if (!query.value) return
  if (query.isDomain) {
    cancelSearch()
    searchInput.value = query.value
    void selectSearchResult({ domain: query.value })
    return
  }
  openExternal(`https://brandfetch.com/search?q=${encodeURIComponent(query.value)}`)
}

function initSearch(): void {
  const openBtn = $<HTMLButtonElement>('search-open')
  const close = (): void => {
    closeSearch()
    openBtn.focus()
  }
  openBtn.onclick = openSearch
  $<HTMLButtonElement>('search-close').onclick = close
  // The button does what Enter does. Enter is handled on the field, because
  // a sandboxed frame may not let the form submit at all.
  $<HTMLButtonElement>('search-submit').onclick = submitSearch
  $<HTMLFormElement>('search-form').onsubmit = (event) => event.preventDefault()
  searchInput.addEventListener('input', () => {
    // A pasted URL is searched by its domain.
    const query = parseSearchQuery(searchInput.value).value
    cancelSearch()
    // The rows still on screen answer the previous query, so Enter must not pick one of them.
    setActiveRow(-1)
    if (!query) {
      showSearchIdle()
      return
    }
    searchTimer = window.setTimeout(() => void runSearch(query), SEARCH_DEBOUNCE_MS)
  })
  searchInput.addEventListener('focus', () => searchInput.select())
  searchInput.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      close()
    } else if (event.key === 'Enter') {
      event.preventDefault()
      submitSearch()
    } else if (['ArrowDown', 'ArrowUp', 'Tab'].includes(event.key) && searchRows.length) {
      // Tab is taken over only while there are rows to move through.
      event.preventDefault()
      const back = event.key === 'ArrowUp' || (event.key === 'Tab' && event.shiftKey)
      setActiveRow(stepIndex(activeRow, searchRows.length, back ? -1 : 1))
    }
  })
}

/** Offer the search icon when the host can support it, and leave search mode
 * whenever a brand renders. */
function syncSearch(): void {
  $('search-open').classList.toggle('hidden', !searchAvailable())
  closeSearch()
}

app.ontoolinput = (params) => {
  const view = params.arguments?.view
  if (typeof view === 'string') requestedView = view
}

app.ontoolresult = (result) => {
  if (result.isError) {
    const text = result.content?.find((c) => c.type === 'text')
    showError(text?.type === 'text' ? text.text : 'Brand lookup failed.')
    return
  }
  const text = result.content?.find((c) => c.type === 'text')
  if (text?.type !== 'text') {
    showError('Unexpected tool result: no brand data received.')
    return
  }
  try {
    renderCard(JSON.parse(text.text) as Brand)
  } catch {
    showError('Could not parse brand data.')
  }
}

initSearch()

// Links cannot navigate the sandboxed frame, so each one is handed to the
// host to open.
document.addEventListener('click', (event) => {
  const link = (event.target as HTMLElement).closest<HTMLAnchorElement>('a[data-external]')
  if (!link) return
  event.preventDefault()
  openExternal(link.href)
})

app.onhostcontextchanged = applyHostContext

// ChatGPT draws its border at the frame's edge with no inset, unlike Claude, so
// the card pads itself there. It injects window.openai into the frame.
const isChatGpt = () =>
  'openai' in window || /chatgpt|openai/i.test(app.getHostVersion()?.name ?? '')
document.body.classList.toggle('host-chatgpt', isChatGpt())

app.connect().then(() => {
  document.body.classList.toggle('host-chatgpt', isChatGpt())
  applyHostContext(app.getHostContext())
  reportSize()
})

if (import.meta.env.DEV) {
  void import('./dev').then((dev) => dev.installDevHost(app, renderCard))
}
