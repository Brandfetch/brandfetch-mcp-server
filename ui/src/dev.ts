import { applyDocumentTheme, type App } from '@modelcontextprotocol/ext-apps'

/** Stands in for an MCP Apps host under `npm run dev`, where there is none:
 * the page exposes `window.brandCardDev` to render a `get_brand` payload, to
 * answer the card's own tool calls and to switch theme. Never part of the
 * built card. */
interface DevState {
  render: (brand: unknown) => void
  theme: (theme: 'light' | 'dark') => void
  /** Tool name to the JSON its call answers with, or to a function of the
   * call's arguments that returns it (a promise delays the answer, a throw
   * fails the call with the error's message); a missing tool errors. */
  tools: Record<string, unknown>
  /** The height the card last reported to the host. */
  height?: number
}

export function installDevHost(app: App, render: (brand: never) => void): void {
  const state: DevState = {
    render: (brand) => render(brand as never),
    theme: applyDocumentTheme,
    tools: {},
  }
  const stub = app as unknown as Record<string, unknown>
  stub.getHostCapabilities = () => ({ serverTools: {}, updateModelContext: {}, openLinks: {} })
  stub.sendSizeChanged = async ({ height }: { height?: number }) => {
    state.height = height
    return {}
  }
  stub.updateModelContext = async () => ({})
  stub.openLink = async ({ url }: { url: string }) => {
    window.open(url, '_blank')
    return {}
  }
  stub.callServerTool = async ({
    name,
    arguments: args,
  }: {
    name: string
    arguments?: unknown
  }) => {
    const failed = (text: string) => ({ isError: true, content: [{ type: 'text', text }] })
    if (!(name in state.tools)) return failed(`No dev answer for ${name}.`)
    try {
      const answer = state.tools[name]
      const value = typeof answer === 'function' ? await answer(args) : answer
      return { content: [{ type: 'text', text: JSON.stringify(value) }] }
    } catch (error) {
      return failed(error instanceof Error ? error.message : String(error))
    }
  }
  ;(window as unknown as { brandCardDev: DevState }).brandCardDev = state
}
