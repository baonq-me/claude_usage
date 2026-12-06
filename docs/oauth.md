# Sign-in and tokens

The tool signs in with OAuth 2.0 + PKCE, using Claude Code's public client (`9d1c250a-e61b-44d9-88ed-5944d1962f5e`). The flow mirrors Claude Code 2.1.337.

## Flow

1. `login` / `login-url` creates a PKCE verifier and a state, saves them to `pending.json`, and prints a sign-in link.
2. You sign in. The callback page (`https://platform.claude.com/oauth/code/callback`) shows `CODE#STATE`.
3. `login` / `exchange` sends the code to the token endpoint and saves the tokens to `tokens.json`.

## Scope

Only `user:profile` is requested.

- Claude Code reads usage only when its token has `user:profile`, so the usage endpoint needs it.
- `user:inference` is never requested, so the token cannot call the model.

## Short sign-in link

This is the default format, the same one Claude Code shows, e.g. `https://claude.ai/oauth/authorize?Eok6Y67kkM6eaRc7ReOlJX2FEAoBopsbnc_EiNxiBVgg`. It was confirmed working on 2026-12-06.

```
{CLAUDE_AI_ORIGIN}/oauth/authorize?<P><code_challenge>[&scope=<unknown scopes>]
```

- `P` is a number written in base64url digits (`A–Z a–z 0–9 - _`), most significant first.
  - Bit 0 holds the client index (0 = the Claude Code client).
  - The scope at position `i` in this list sets bit `i + 1`: `org:create_api_key`, `user:profile`, `user:inference`, `user:sessions:claude_code`, `user:mcp_servers`, `user:file_upload`, `user:plugins`, `user:projects:read`, `user:projects:write`, `user:privacy_consents:write`, `org:desktop_config`.
  - `user:profile` alone gives `P = E`.
- `code_challenge` is the 43-character S256 PKCE challenge.
- The server fills in `code=true`, `response_type=code`, the manual redirect and `code_challenge_method=S256`.
- `state` is not sent, so the state on the callback page is not compared with ours. PKCE still ties the code to this login, and the token exchange sends our saved state, as Claude Code does.

The tool falls back to the long link when `CLAUDE_FULL_SIGN_IN_LINK=1` is set or when the authorize URL or redirect is overridden:

```
{CLAUDE_AUTHORIZE_URL}?code=true&response_type=code&client_id=…&redirect_uri=…&scope=…&code_challenge=…&code_challenge_method=S256&state=…
```

## Endpoints

| Step | Request |
|---|---|
| Authorize | Short link above, or `https://claude.com/cai/oauth/authorize` (long link) |
| Token | `POST https://platform.claude.com/v1/oauth/token` with a JSON body. The code exchange sends `grant_type=authorization_code`, `code`, `state`, `client_id`, `redirect_uri` and `code_verifier`. A refresh sends `grant_type=refresh_token`, `refresh_token`, `client_id` and `scope` |
| Usage | `GET https://api.anthropic.com/api/oauth/usage` with `Authorization: Bearer …` and `anthropic-beta: oauth-2025-04-20` |

The usage response has `five_hour` and `seven_day` objects, each with `utilization` (0–100) and `resets_at`. Either can be `null`.

## Token storage

- `tokens.json` and `pending.json` live in `.tokens/` (or `CLAUDE_USAGE_DIR`). Files are mode 0600 and the folder is 0700. The folder is git-ignored.
- Writes are atomic: a temp file is written, then renamed.
- The access token is refreshed 5 minutes before it expires. If a request gets a 401, the tool refreshes once and retries.
- The refresh token can rotate, so the new tokens are saved right after every refresh.

Fields in `tokens.json`: `access_token`, `refresh_token`, `expires_at`, `scope`, `logged_in_at`, `relogin_at`, `relogin_estimated`.

## When you must log in again

`relogin_at` is when the refresh token expires. After that, `login` must run again. It follows Claude Code's rules:

- **At sign-in:** now + `refresh_token_expires_in` from the token response. If the server doesn't send it, the tool assumes 30 days and sets `relogin_estimated: true`.
- **On refresh:** the earlier of the stored value and now + `refresh_token_expires_in`. Refreshing never moves the date later.
- **Tokens saved before 2026-12-06** have no `relogin_at`, so the console shows "unknown" until the next `login`.
