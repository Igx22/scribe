# Research: paying with a ChatGPT plan

The measurements and reading behind the decisions
[The billing source stays out of cache keys and request hashes](0001-key-design-decisions.md#the-billing-source-stays-out-of-cache-keys-and-request-hashes)
and
[A spent plan limit never falls back to the API key](0001-key-design-decisions.md#a-spent-plan-limit-never-falls-back-to-the-api-key).
What users see is in the usage guide under [Payment and configuration](../USAGE.md#payment-and-configuration).
Measured results, OpenAI's documentation and what nobody measured are kept apart below.

## What was measured

One probe on 2026-12-13 with one ChatGPT Pro account, against the real service: a standalone
script signed in with ChatGPT and sent short Responses API requests with the tokens it
received. **This is one account on one day.** It shows what that account was allowed then,
not what another plan, another account or a later date allows. The script and the raw
answers are in `data/comparison/siwc-probe/`, which git ignores. The probe ran before the
feature was written.

| Check | Result |
| --- | --- |
| Sign-in in the browser: authorization code with PKCE, answered on `http://127.0.0.1:1455/auth/callback`, first registration as `dynamic_agent_client` | Works. OpenAI issues a client ID; the access token is issued for one hour and a refresh token comes with it |
| Scribe's default models in the account's model list | All three are listed: `gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6-luna` |
| Strict `json_schema` output | Accepted |
| Reasoning effort `xhigh` on `gpt-6.2-sol` and `max` on `gpt-6.3-astra` | Accepted |
| `web_search` with sources and a schema | Works |
| `input` as a string | Refused: HTTP 400 `{"detail": "Input must be a list"}` |
| `max_output_tokens` | Accepted and honored |
| `service_tier: priority` | Accepted and silently ignored |
| Final stream event of a request with web search | Arrives with an empty `output`; the answer is only in the `response.output_item.done` events |
| `usage` of a plan request | Carries an extra `attribution` block |
| Plan type and remaining limits | Found nowhere: not in the tokens, the response headers, the stream events or the model list |
| ID token signature | RS256 with a `kid`, so the standard library can verify it |

## Where OpenAI's documentation differs from the measurement

- **`max_output_tokens`.** OpenAI's
  [preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
  list it among the request fields to leave out. The probe's request carried it, was accepted,
  and the answer respected the limit. Scribe therefore keeps sending it; if the plan route
  refuses it with `subscription_sharing_unsupported_capability` naming that parameter, the
  request is sent once more without it. That refusal was never observed.

## Taken from OpenAI's documentation, not measured

Read on 2026-12-14; the code relies on each of these without having seen it happen.

- A refresh token is valid for 30 days, and each refresh returns a replacement with a fresh
  30 days ([token reference](https://developers.openai.com/siwc/token-sharing-open-source/token-reference)).
  A sign-in that no run refreshes for 30 days therefore expires.
- The refresh token rotates: a refresh replaces it, and `invalid_grant` or
  `refresh_token_reused` means the saved one is unusable and the user signs in again
  ([errors and recovery](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)).
- A reached plan limit answers HTTP 429 with `subscription_sharing_usage_limit_exceeded`;
  `subscription_sharing_usage_unavailable` and `subscription_sharing_user_unavailable` (HTTP 503)
  are temporary and may be retried; `subscription_sharing_user_not_eligible` means the account
  cannot use its plan in apps (same page).
- The plan route takes no audio and does not serve the transcription endpoint (preview
  limitations), which is why GPT-Transcribe keeps the API key.

## Not measured

- How much of a plan's limits one request, one recording or one judge report uses.
- A full-size request: a debate judge run with web search, or a whole recording through
  reconciliation and summaries. The probe sent short requests only.
- What the service does when the limit is reached.
- A token refresh, including two processes refreshing at once and the renewal after a request
  refused with HTTP 401.
- Signing in under WSL2 or over SSH, where the browser cannot reach the listener and the
  address is pasted.
- Whether a stream that runs for half an hour survives the expiry of its one-hour token.

## What the code does with the measured results

- The request is built as before and adapted only when it is sent on the plan
  (`openai_api.plan_body`): a string `input` becomes one user message and `service_tier` is
  left out.
- `openai_api.read_stream` collects the `response.output_item.done` items and uses them when
  the final event has an empty `output`; it drops `usage.attribution`, so a saved response has
  the same shape whichever billing source paid.
- Setup shows the account, the result of one short test request and the account's model list,
  and links to `https://chatgpt.com/settings/usage`, because the plan type and the remaining
  limits cannot be read.

## The sign-in during setup

<a id="d001"></a>

**D001. Sign in with ChatGPT in `./scribe.sh --setup`**

```plantuml
@startuml
skinparam shadowing false
skinparam defaultFontColor #172B36
actor "User" as user
participant "Terminal" as term
participant "Scribe\n(setup)" as scribe
participant "Browser" as browser
participant "OpenAI authorization\nserver" as auth
database "Credentials file\n(chatgpt.json)" as file

user -> term : ./scribe.sh --setup
term -> scribe : Start setup
group#DBEAFE #EFF6FF Ticket 5 additions
  scribe -> term : How will Scribe pay\nfor OpenAI text requests?
  user -> term : 1 (ChatGPT plan)
  term -> scribe : Answer
  scribe -> file : Create the installation ID once;\nread the client ID of an earlier sign-in
  scribe -> scribe : Listen on 127.0.0.1:1455;\nnew PKCE verifier, state and nonce
  scribe -> term : Print the authorization address
  scribe -> browser : Open the authorization address
  browser -> auth : Authorization request\n(PKCE challenge, state, nonce)
  user -> browser : Sign in and approve\naccess for "Scribe"
  auth --> browser : Redirect to\nhttp://127.0.0.1:1455/auth/callback
  note over scribe
    A callback or a pasted address with another
    state is refused, and the wait goes on.
  end note
  alt The browser reaches the listener
    browser -> scribe : Callback with the code and state
    scribe --> browser : Page: return to the terminal
  else The browser cannot reach it (WSL2, SSH)
    user -> term : Paste the address\nfrom the browser's address bar
    term -> scribe : Callback address
  else Nothing arrives within 10 minutes
    scribe --> term : Sign-in failed
  end
  scribe -> scribe : Check the answer for an error\nand the client ID
  scribe -> file : Save the client ID that OpenAI issued\n(first sign-in)
  scribe -> auth : Exchange the code and the PKCE verifier
  auth --> scribe : Access token (one hour),\nrefresh token, ID token
  scribe -> auth : Read the public signing keys
  auth --> scribe : Keys
  scribe -> scribe : Verify the ID token: signature, issuer,\naudience, expiry, nonce;\ncheck the permission to use the plan
  alt Every check passes
    scribe -> file : Save the tokens, their expiry,\nthe scopes and the e-mail (owner-only)
    scribe --> term : Signed in as (masked e-mail)
    scribe -> scribe : Send one short test request,\nlist the account's models
    scribe -> term : Saved SCRIBE_BILLING=chatgpt-plan in .env
  else The answer, the exchange or a check fails
    scribe --> term : Sign-in failed: no tokens are saved
  end
end
scribe -> scribe : Prepare the media tools\nand the local models
group#DBEAFE #EFF6FF Ticket 5 additions
  opt The sign-in failed
    scribe --> term : WARNING with the error;\nPayment is unchanged
  end
end
@enduml
```
