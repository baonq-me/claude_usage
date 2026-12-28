# Anthropic APIs used by this repo

The list of every Anthropic endpoint this tool calls, and what it knows about each one.

> ⚠️ **None of these are public, documented APIs.** They are the endpoints Claude Code uses for its own sign-in and `/usage` screen. Their behaviour here was worked out from the Claude Code **2.1.337** program (macOS arm64 build from npm, read on 2026-12-06 and 2026-12-07) and from live checks. Any of them can change without notice. That's why every host can be overridden ([configuration.md](configuration.md)) and every parser is lenient.

**Keep this file current.** Any change that adds, removes or changes a call to an Anthropic host must update this record and add a changelog entry.

## Summary

| # | Endpoint | Method | Purpose | Code |
|---|---|---|---|---|
| 1 | `https://claude.ai/oauth/authorize?<P><challenge>` (short) or `https://claude.com/cai/oauth/authorize?…` (long) | browser GET | Sign-in page the user opens | `oauth.compact_url`, `oauth._full_url` |
| 2 | `https://platform.claude.com/oauth/code/callback` | browser (redirect) | Shows `CODE#STATE` for the user to paste | `config.REDIRECT_URI` |
| 3 | `https://platform.claude.com/v1/oauth/token` | POST | Exchange the code for tokens | `oauth.finish_login` |
| 4 | same as 3 | POST | Refresh the access token | `oauth.refresh` |
| 5 | `https://api.anthropic.com/api/oauth/usage` | GET | 5-hour, 7-day and per-model weekly limits, extra usage | `usage.fetch_raw` |
| 6 | `https://api.anthropic.com/api/oauth/profile` | GET | Account name, email, plan, organization | `profile.fetch_raw` |

The tool calls nothing else, and in particular **never a model or inference endpoint** (`/v1/messages` and the like).

## Shared facts

| | |
|---|---|
| **OAuth client** | `client_id = 9d1c250a-e61b-44d9-88ed-5944d1962f5e`, Claude Code's public client. It is fixed: a random ID gets `Client with id … not found` (checked 2026-12-06). It is not a secret. |
| **Scope** | `user:profile` only. Usage and profile both need it: Claude Code reads usage only when its token has it. `user:inference` is refused at start-up (`config.FORBIDDEN_SCOPES`), so the token cannot call the model. |
| **PKCE** | S256. A fresh 32-byte verifier and a random state are made for every sign-in and kept in memory only. |
| **Tokens** | Access and refresh tokens are kept in memory only (`store.py`) and never written to disk, logs or errors. |
| **Transport** | All calls go through `net.py`: connect timeout 5 s, read timeout 15 s (30 s for the token endpoint), and 2 retries with 0.5 s / 1 s backoff on refused or reset connections, timeouts, cut-off replies and HTTP 5xx. A 503's `Retry-After` is honoured, capped at 30 s. |
| **Overrides** | `CLAUDE_AUTHORIZE_URL`, `CLAUDE_AI_ORIGIN`, `CLAUDE_REDIRECT_URI`, `CLAUDE_TOKEN_URL`, `CLAUDE_USAGE_URL`, `CLAUDE_PROFILE_URL`, `CLAUDE_SCOPES` |

## 1. Authorize (sign-in page)

Opened by the user in a browser; the tool only prints the link.

**Short link (default)**, the format Claude Code 2.1.337 shows:

```
https://claude.ai/oauth/authorize?<P><code_challenge>[&scope=<scopes not in the table>]
```

- **`P`:** one number written in base64url digits (`A–Z a–z 0–9 - _`), most significant first.
  - Bit 0 holds the client index (0 = the Claude Code client).
  - The scope at position *i* sets bit *i + 1*. The scopes, by position: `org:create_api_key`, `user:profile`, `user:inference`, `user:sessions:claude_code`, `user:mcp_servers`, `user:file_upload`, `user:plugins`, `user:projects:read`, `user:projects:write`, `user:privacy_consents:write`, `org:desktop_config`.
  - `user:profile` alone gives `P = E`.
- **`code_challenge`:** the 43-character base64url SHA-256 of the verifier.
- **What the server fills in itself:** `code=true`, `response_type=code`, the manual redirect URI (2) and `code_challenge_method=S256`.
- **`state` is not sent.** The state shown on the callback page therefore isn't checked; PKCE still ties the code to this sign-in.

**Long link (fallback):** used when `CLAUDE_FULL_SIGN_IN_LINK=1` is set, or when the authorize URL or redirect is overridden.

```
https://claude.com/cai/oauth/authorize?code=true&response_type=code&client_id=…&redirect_uri=…&scope=user%3Aprofile
  &code_challenge=…&code_challenge_method=S256&state=…
```

The older host `https://claude.ai/oauth/authorize?<long params>` is behind a feature flag in Claude Code.

**Checked:** the short link worked for a real sign-in on 2026-12-06. claude.ai answers scripted requests with 403 (bot protection), so the link can't be tested automatically.

## 2. Callback page

`https://platform.claude.com/oauth/code/callback` is the manual redirect. It shows `CODE#STATE`, which the user pastes at the `Code:` prompt. Only `CODE` is used.

## 3. Token: code exchange

```
POST https://platform.claude.com/v1/oauth/token
Content-Type: application/json
anthropic-version: 2023-06-01

{"grant_type": "authorization_code", "code": "<CODE>", "state": "<saved state>",
 "client_id": "9d1c250a-…", "redirect_uri": "https://platform.claude.com/oauth/code/callback",
 "code_verifier": "<verifier>"}
```

- **State:** the **saved** state is always sent, like Claude Code, whatever the pasted text says.
- **Response:** `access_token`, `refresh_token`, `expires_in` (seconds), `scope`, and optionally `refresh_token_expires_in`, `token_type`, `account` and `organization`.
  - The tool keeps `access_token`, `refresh_token`, `expires_at` and `scope`.
  - It also keeps `relogin_at`: now + `refresh_token_expires_in`, or 30 days when that is missing, as in Claude Code.
- **Errors:**
  - A bad code gives HTTP 400 `{"error": "invalid_grant", "error_description": "Invalid 'code' in request."}` (seen live on 2026-12-06). The user gets 3 tries.
  - A response with no `access_token` reports only its field names, never its values.

## 4. Token: refresh

```
POST https://platform.claude.com/v1/oauth/token
Content-Type: application/json

{"grant_type": "refresh_token", "refresh_token": "<token>", "client_id": "9d1c250a-…", "scope": "user:profile"}
```

- **When:** 5 minutes before the access token expires, and once after a 401 from usage or profile.
- **Same shape as Claude Code:** a JSON body that restates the scope. Earlier versions of this tool sent form-encoded data.
- **Rotation:** the refresh token can rotate, so the new record replaces the old one at once.
- **`relogin_at`:** only ever moves earlier: the earlier of the stored value and now + `refresh_token_expires_in`.
- **Lost reply:** if the server rotated the token but the reply was lost, the old refresh token is dead. The retry gets `invalid_grant` and the user must sign in again; no client can avoid this. That's why token requests get the longer 30 s read timeout.

## 5. Usage

```
GET https://api.anthropic.com/api/oauth/usage
Authorization: Bearer <access token>
anthropic-beta: oauth-2025-04-20
```

Response fields used (the shape comes from Claude Code's schema; anything else is ignored):

| Field | Meaning | Used as |
|---|---|---|
| `five_hour.utilization`, `.resets_at` | % of the 5-hour window used (0–100), reset time (ISO). `resets_at` is null while the window hasn't started (no message yet) | `five_hour` meter (`idle` when null). Some plans have no 5-hour limit; a missing or null `five_hour` hides the row |
| `seven_day.utilization`, `.resets_at` | the same for the 7-day window | `seven_day` meter |
| `limits[]` with `kind == "weekly_scoped"` | per-model weekly windows: `percent`, `percent_precise`, `resets_at` (ISO or Unix seconds), `scope.model.display_name`, plus `group`, `severity`, `is_active` | `fable_7d` and other models picked by `CLAUDE_MODEL_LIMITS` (default `Fable`), matched at the start of the name like Claude Code's `/^fable\b/i` |
| `extra_usage` | `is_enabled`, `used_credits`, `monthly_limit`, `utilization`, `currency`. Amounts are in **minor units** (cents for USD) | `Extra usage:` meter |
| `seven_day_opus`, `seven_day_sonnet`, `seven_day_oauth_apps` | other windows (often null) | not shown |

- **Status codes:**
  - **401:** refresh, then retry once.
  - **429:** **no retry.** Like Claude Code, the tool doesn't ask again for `Retry-After` seconds, or 5 minutes if there is none, capped at 1 hour.
  - **5xx:** retried by `net.py`.
  - **Other non-OK replies:** an error. Its text includes the body, cleaned into one line of at most 200 characters before it is shown.
- **Query variants:** Claude Code also uses `?skip_spend=1`, `?at_wall=1` and others. This tool uses the plain URL. `?skip_spend=1` can be set through `CLAUDE_USAGE_URL` if a plan ever needs it.
- **How often:** every 5 minutes by default (`--interval`). After a failure it tries again after 15 s, 30 s, … up to the interval.

## 6. Profile

```
GET https://api.anthropic.com/api/oauth/profile
Authorization: Bearer <access token>
anthropic-beta: oauth-2025-04-20
```

Response fields used. Claude Code requires only `account.uuid`, `account.email` and `organization.uuid`; everything else is optional.

| Field | Used as |
|---|---|
| `account.display_name`, else `account.full_name` | Account name |
| `account.email` | Email, masked as `a•••@example.com` unless `--show-email` |
| `organization.plan_display_name` | Plan, if it passes Claude Code's check: letters, digits, spaces and `. + -`, at most 40 characters |
| `organization.organization_type` | Plan fallback: `claude_max` → Max, `claude_pro` → Pro, `claude_team` → Team, `claude_enterprise` → Enterprise |
| `organization.name` | Organization |
| `organization.rate_limit_tier` | Kept, not shown |

- **Not used:** `account.uuid`, `account.created_at`, `organization.uuid`, `billing_type`, `seat_tier`, `has_extra_usage_enabled` and `subscription_created_at`.
- **When it's read:** after the first usage update, then every 24 hours, Claude Code's cache period. After a failure it tries again after 15 minutes, doubling up to 24 hours.
- **Status codes:** a 401 refreshes and retries once, and a 429 holds off as usage does.
- **Errors:** they **never include the response body**, because it holds personal data.
- **Privacy:** the name, email and organization are kept in memory only and shown only on the full-screen view. `--once` and the no-terminal output carry the plan name only.

## How much has been checked live

| Endpoint | Checked live | How |
|---|---|---|
| Authorize, short link | ✅ 2026-12-06 | Real sign-in in a browser |
| Token, code exchange | ✅ 2026-12-06 | The same sign-in succeeded. A wrong code gives 400 `invalid_grant`, and a random client ID gives "Client with id … not found". |
| Token, refresh | ⬜ not yet | The shape matches Claude Code 2.1.337 |
| Usage | ⬜ not yet confirmed | The shape matches Claude Code 2.1.337. Check with `python -m claude_usage --once --raw` |
| Profile | ⬜ not yet confirmed | The shape matches Claude Code 2.1.337 |

Update this table when an endpoint is confirmed against a real account.

## Testing without the real APIs

- Tests never reach these hosts. A guard in `tests/conftest.py` fails any connection that isn't to the local machine.
- `tests/support/fake_server.py` imitates endpoints 3–6: PKCE check, token rotation, `limits[]`, `extra_usage`, the profile, 401s and queued 429/5xx replies.
- `tests/support/fault_proxy.py` simulates bad networks in front of it.
