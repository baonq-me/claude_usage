# Sign-in and tokens

The tool signs in with OAuth 2.0 + PKCE, using Claude Code's public client (`9d1c250a-e61b-44d9-88ed-5944d1962f5e`). The flow mirrors Claude Code 2.1.337.

## Flow

1. On start, the tool creates a random PKCE verifier and a random state, keeps them in memory, and prints a sign-in link.
2. You sign in. The callback page (`https://platform.claude.com/oauth/code/callback`) shows `CODE#STATE`.
3. You paste it at the `Code:` prompt. The tool sends the code to the token endpoint and keeps the tokens in memory. A rejected code can be retried twice.

## Client ID

The client ID is fixed. It is Claude Code's public client, and it is not a secret.

- The server accepts only registered clients. A random ID gets `Client with id … not found`, checked on 2026-12-06.
- The short link also needs it, because the server reads the client from bit 0 of `P` (below).
- The values that change on every sign-in are the PKCE verifier and challenge, and the state.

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

### Account profile

`GET https://api.anthropic.com/api/oauth/profile` (overridable with `CLAUDE_PROFILE_URL`), with the same Bearer token and `anthropic-beta` header as usage. It needs only `user:profile`. Claude Code reads it this way and caches it for 24 h.

```json
{ "account": { "uuid": "…", "email": "…", "display_name": "…", "full_name": "…", "created_at": "…" },
  "organization": { "uuid": "…", "name": "…", "organization_type": "claude_max", "plan_display_name": "Max 20x",
                    "rate_limit_tier": "…", "billing_type": "…", "has_extra_usage_enabled": true } }
```

- **Name:** `display_name`, else `full_name`.
- **Plan:** `plan_display_name` if it passes Claude Code's own check (letters, digits, spaces and `. + -`, at most 40 characters). Otherwise the `organization_type` map: `claude_max` → Max, `claude_pro` → Pro, `claude_team` → Team, `claude_enterprise` → Enterprise.
- **Robustness:** every field is optional to us. Text is cleaned into one line and capped. A 401 refreshes and retries once, and a 429 holds off as usage does.
- **Errors:** they never include the response body, because it holds personal data.

### Extra usage

The usage response may carry `extra_usage`: `is_enabled`, `used_credits`, `monthly_limit`, `utilization` and `currency`.

- **Units:** amounts are in minor units of the currency, as Claude Code's schema says (cents for USD, none for JPY, three decimals for KWD). They are converted before display.
- **Percent:** if `utilization` is missing, it is worked out from used / limit.

### Per-model weekly limits (Fable)

These are not top-level fields. They come in a `limits[]` array, which is how Claude Code 2.1.337 reads them:

```json
"limits": [
  { "kind": "weekly_scoped", "group": "…", "percent": 40.0, "percent_precise": 40.17,
    "resets_at": "2026-12-12T02:00:00Z", "severity": "…", "is_active": true,
    "scope": { "model": { "display_name": "Fable" } } }
]
```

- Only rows with `kind == "weekly_scoped"` and a `scope.model.display_name` are used. The name must start with an entry in `CLAUDE_MODEL_LIMITS` (default `Fable`), like Claude Code's `/^fable\b/i` and its allowlist.
- `percent_precise` is used when it is a number, otherwise `percent`.
- `resets_at` may be an ISO string or Unix seconds. Both are turned into ISO.
- Malformed rows are skipped, and the rest of the update still works. With no `limits[]`, there is simply no Fable row.
- The summary key is the model name plus `_7d`, e.g. `fable_7d`. `--once --raw` prints the full response, including `limits[]`.

## Tokens: memory only

- Tokens and the pending PKCE verifier are kept in memory (`claude_usage/store.py`). Nothing is written to disk. When the process exits they are gone, and the next run signs in again.
- This is on purpose: the project is a demonstration of reading usage, so it holds no long-lived secrets.
- The access token is refreshed 5 minutes before it expires. If a request gets a 401, the tool refreshes once and retries.
- The refresh token can rotate, so the in-memory record is replaced right after every refresh.
- Tests check that no file is written during sign-in, refresh or fetch.

Fields in the token record: `access_token`, `refresh_token`, `expires_at`, `scope`, `logged_in_at`, `relogin_at`, `relogin_estimated`.

## When you must log in again

`relogin_at` is when the refresh token expires. The tool cannot keep going past it without a new sign-in, so you must restart the program. It follows Claude Code's rules:

- **At sign-in:** now + `refresh_token_expires_in` from the token response. If the server doesn't send it, the tool assumes 30 days and sets `relogin_estimated: true`.
- **On refresh:** the earlier of the stored value and now + `refresh_token_expires_in`. Refreshing never moves the date later.
