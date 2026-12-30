# Installing the Brandfetch MCP server

These instructions are for AI agents (such as Cline) that set up MCP servers for a user.

Brandfetch hosts this server. **Do not clone, build or run this repository.** Add the hosted endpoint to the client's MCP settings instead:

```
https://mcp.brandfetch.io/mcp
```

The transport is Streamable HTTP.

## 1. Get a token from the user

Ask the user for a Brandfetch MCP token. It starts with `bf1.`. They can create one on the **Keys and MCP** page of the [Brandfetch dashboard](https://developers.brandfetch.com). The free plan works.

## 2. Add the server

In Cline, add this entry to `cline_mcp_settings.json`, replacing `bf1.YOUR_TOKEN` with the user's token:

```json
{
  "mcpServers": {
    "brandfetch": {
      "type": "streamableHttp",
      "url": "https://mcp.brandfetch.io/mcp",
      "headers": {
        "Authorization": "Bearer bf1.YOUR_TOKEN"
      },
      "disabled": false,
      "autoApprove": []
    }
  }
}
```

Set `"type": "streamableHttp"` explicitly. Without it, Cline uses the legacy SSE transport, which this server doesn't serve.

If the client supports OAuth for remote servers, the user can leave out `headers` and sign in with their Brandfetch account in the browser instead.

## 3. Check it works

Call `brand_search` with `{"query": "Stripe"}`. It should return `stripe.com`. Then call `get_brand_data` with `{"identifier": "stripe.com"}` to get Stripe's logos, colors and fonts.

A 401 error means the token is missing, mistyped, or doesn't start with `bf1.`.
