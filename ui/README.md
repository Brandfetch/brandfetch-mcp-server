# Brand card UI (MCP Apps widget)

Source of the interactive brand card that MCP Apps hosts (claude.ai, Claude
Desktop, ...) render in place of `get_brand` results. Built with
[`@modelcontextprotocol/ext-apps`](https://www.npmjs.com/package/@modelcontextprotocol/ext-apps)
and bundled by vite + `vite-plugin-singlefile` into one self-contained HTML
file the Python server serves as the `ui://brandfetch/brand-card.<hash>.html`
resource, named after a hash of the built file so ChatGPT fetches each new
build.

## Build

```bash
npm ci
npm run typecheck
npm test          # node's own test runner, no extra dependency
npm run build   # writes ../src/ui/brand-card.html
```

The build output `../src/ui/brand-card.html` is **committed** — the Dockerfile
and the public mirror only ship `src/`, so the artifact must be rebuilt and
committed whenever anything in this directory changes. Never edit the copy
under `src/ui/` by hand; `tests/test_app.py` guards against a missing or
non-self-contained artifact.

`npm run dev` serves the page standalone for quick iteration. Host APIs (tool
results, theme, downloadFile) only exist inside a real MCP Apps host, so in dev
`src/dev.ts` stands in for one: from the browser console,
`brandCardDev.render(brand)` draws a `get_brand` payload,
`brandCardDev.theme('dark')` switches theme, and `brandCardDev.tools` holds the
answers to the card's own calls (`brand_search`, `get_brand`,
`get_brand_context`); an answer can be a function of the call's arguments,
which may return a promise to delay the call or throw to fail it. None of it is part of the built card.

## Third-party

The Colors tab names each colour with the list from
[Name that Color](https://chir.ag/projects/ntc) (ntc.js) by Chirag Mehta,
licensed under
[Creative Commons Attribution 2.5](https://creativecommons.org/licenses/by/2.5/).
The list lives in `src/ntc.ts`, and a comment at the top of `brand-card.html`
carries the same notice into the built card.
