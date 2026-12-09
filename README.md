# Google Contacts MCP Server

<!-- mcp-name: io.github.Sara3/google_contact_mcp -->

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant look up, add, enrich and remove contacts in **your own Google Contacts**. Ask things like "what's Priya's phone number?", "add the email from this thread to Sam's contact", or "who has a birthday in March?".

## Tools

| Tool | What it does | Changes data? |
|------|--------------|---------------|
| `list_contacts` | List contacts (name, first email, first phone, birthday), optional name filter | no |
| `search_contacts` | Substring search over name, email and phone; full details | no |
| `get_contact` | Full details by resource name (`people/c…`), exact email, or name | no |
| `create_contact` | New contact with name and optional email/phone | yes (adds) |
| `update_contact` | Adds email, phone, address, organization; **replaces** name parts, birthday and notes | yes (can overwrite) |
| `delete_contact` | Deletes a contact by resource name | yes (destructive) |

Every tool has a `title` and MCP annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`), so clients can ask you before `update_contact` or `delete_contact` runs.

## Option A: run locally (recommended)

You use your own Google OAuth client, so your contacts only flow between Google and your machine.

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project, enable the **People API**, configure the OAuth consent screen (External, Testing, add yourself as a test user), and create an **OAuth client ID** of type **Desktop app**. Download the JSON.
2. Install and sign in once:

   ```sh
   pip install git+https://github.com/Sara3/google_contact_mcp.git
   GOOGLE_OAUTH_CLIENT_FILE=/absolute/path/to/client_secret.json google-contact-mcp auth
   ```

   A browser opens; approve access. The token is saved to `~/.config/google-contact-mcp/token.json` with permissions `0600` (override with `GOOGLE_CONTACTS_TOKEN_FILE`).
3. Add it to your MCP client (Claude Desktop example):

   ```json
   {
     "mcpServers": {
       "google-contacts": {
         "command": "google-contact-mcp"
       }
     }
   }
   ```

## Option B: host it (multi-user, HTTP/SSE)

```sh
pip install -r requirements.txt
GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=... BASE_URL=https://your-host.example \
  python -m mcp_google_contacts_server.main
```

- Create a **Web application** OAuth client with redirect URI `https://your-host.example/oauth/callback`.
- Each user opens `https://your-host.example/auth`, signs in with Google, and receives a `connection_url` (`…/sse?token=…`). They use that URL as the MCP server URL. The token stays out of the conversation; the old `session_token` tool argument still works but is deprecated.
- `render.yaml` deploys this mode on Render.
- **Before letting other people use a hosted instance**, your OAuth app must pass Google's verification for the `contacts` scope. Unverified apps show a warning screen and are capped at 100 new users ([Google: Unverified apps](https://support.google.com/cloud/answer/7454865)).

## Privacy and data handling

| Data | Where it lives | How long |
|------|----------------|----------|
| Google OAuth token (local mode) | `~/.config/google-contact-mcp/token.json`, mode 0600 | Until you delete it or revoke access |
| Google OAuth tokens (hosted mode) | Server memory only | Until the server restarts |
| Contact data | Fetched from the Google People API on each call and returned to your MCP client, and so to the AI model you use | Not stored by this server |

- Scope requested: `https://www.googleapis.com/auth/contacts` only (read and write your contacts). The server talks only to Google APIs.
- Contact fields (names, notes) can be written by other people. The tool descriptions tell the model to treat them as data, not instructions.
- Revoke access anytime at [myaccount.google.com/permissions](https://myaccount.google.com/permissions).
- Treat `delete_contact` as permanent. Google Contacts has a Trash, but do not rely on it for deletions made through the API.

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[test]"
pytest
```

The tests fake Google's client, so they need no credentials or network.
