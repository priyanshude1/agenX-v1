# Learnings: interview record

My own explanation of each topic, in my words (kept even where wrong), then what was corrected. One section per stage. Add to it after every stage.

## Stage 1: Core (explained 2026-12-26)

### 1. Row-level security (RLS)
**My understanding:** The app tells Postgres which user is acting whenever it borrows a connection from the pool. Postgres then lets that user touch only their own rows, for every operation.
**Corrections:** Largely right. The ID is set per transaction, not per connection. With no ID set, a query returns zero rows instead of an error.

### 2. Limited database login
**My understanding:** A similar idea to RLS, based on the user logging in with Google so the app knows the user ID for later transactions.
**Corrections:** I mixed this up with Google sign-in. The limited login (`agenx_app`) is the app's own database account, which has no power to bypass RLS. The owner account that runs migrations sees everything, so connecting as the owner would make RLS useless. Google sign-in gives the user ID, RLS uses it to filter, and the limited login stops the app from skipping the filter.

### 3. Usage wrapper and caps
**My understanding:** An envelope around a provider that tracks usage and enforces daily and monthly limits per user. Limits are set in config. A provider is anything with a `complete` method. Real use is Anthropic, and tests use a fake. It makes things predictable.
**Corrections:** Right. Caps are in dollars, not tokens (tokens are only used to compute the cost). It checks before the call and records after, which is how the next call gets refused.

### 4. Audit log
**My understanding:** Records everything users did, including sign-ins and all database operations in their name.
**Corrections:** It records only security-relevant events (sign-in, link and unlink, token saved or deleted, link-code created), not every database operation. That is deliberate.

### 5. Google sign-in (OAuth)
**My understanding:** The browser goes to our app, which redirects to Google. The user verifies and consents. Google sends a code, which our app exchanges (with the client secret from `.env`) for an ID token and an access token. The ID token gives the identity. We also store the access token and refresh token, encrypted with Fernet.
**Corrections:**
- The ID token is the signed one (a JWT). The access token is an opaque string.
- At sign-in we store no tokens. Encrypted storage exists but is used only in the Gmail stages, and only for the refresh token. The 7-day expiry applies to those tokens.
- `sub` is Google's ID for the person. Our own user UUID comes from `find_or_create_user`, and RLS uses that.
- Missing step: after verifying, the app issues its own signed session cookie.

### 6. Telegram linking
**My understanding:** BotFather gives an HTTP API token. A signed-in user requests a one-time code valid for 10 minutes, then sends `/link CODE` to the bot. The chat ID is then linked to their user ID in the database.
**Corrections:** The flow is right. Extra details:
- Only a hash of the code is stored.
- The code is single-use, because redeeming deletes it atomically.
- The bot stops checking after 5 wrong tries in 10 minutes.
- Private chats only.
- One chat per user and one user per chat comes from the table constraints (primary key plus unique) and from deleting old pairings before inserting, not from deleting the code.
- The user ID is stored with the code from creation.

### 7. Encrypted tokens
**My understanding:** The refresh token must be stored to keep API access, so it is encrypted with Fernet, with the key in `.env`. Encryption works on bytes, so text is converted to base64 first and the output is decoded for storage. On reading, JSON dumps turns it back into JSON. Rotation works because all comma-separated keys can decrypt, and the newest key encrypts.
**Corrections:**
- `.encode()` converts text to bytes (UTF-8). Base64 is Fernet's output, not an input step.
- Reading uses `json.loads` (text to dict). `dumps` is for saving.
- The first key in the list encrypts, so put the new key first.
- The payload also holds the user ID and provider, so a ciphertext copied to another user's row is refused. Saves and deletes are audited without the token.

### 8. ID token vs access token vs refresh token
**My understanding:** I did not see the difference. I asked why the refresh token isn't used as the identity, and whether all are JWTs.
**Corrections:** Only the ID token is a JWT. It is meant for our app and holds the claims. The access token is an opaque pass for Google's APIs, valid about an hour. The refresh token is an opaque, long-lived secret used only to get new access tokens. It holds no user info, and whoever holds it has access. They arrive together in one JSON reply when the code is exchanged, server to server.

### 9. JWT, signatures and the session cookie
**My understanding:** I saw a JWT as unreadable and asked whether it is encrypted, how its content is read, how we know the signature is Google's, and why we issue our own cookie.
**Corrections:**
- It is base64url-encoded, not encrypted. Anyone can decode the header and payload. Never put secrets in a JWT.
- Google signs with its private key. We verify with its published public keys, picked by `kid`, and we check `iss`, `aud`, `exp` and `nonce`.
- We issue our own cookie because the ID token is short-lived, only the server holds it, and it carries Google's `sub` and not our UUID. Our cookie carries our UUID, is signed with `SESSION_SECRET` (readable but tamper-proof), and its lifetime is ours to control.

### 10. Hashing vs encoding vs encryption (my questions)
**My question:** If encoded values can be decoded, why hash the link codes?
**Corrections:** Hashing is one way and is not encoding. We hash link codes because we never need the original back. Encryption is for what we must reuse (refresh tokens). Encoding is only a format change and protects nothing. Signing proves nothing was changed (cookie, ID token). Caveat: our code space is small (about 10^12), so a stolen hash could be brute-forced offline. Short expiry and single use limit the damage. An HMAC with a secret key is the cheap fix, not yet done.

### 11. Tracing
**My understanding:** A LangSmith client with an API key records requests. A trace is made of runs (single steps). Today it is one run, `llm.complete`. In an agent loop, each model or tool call would be a run. The traced provider wraps the real provider. The text is stored only if enabled. `run.end` stops the run, and a trace result is returned with the model output. The traced provider sits inside the LLM wrapper, so cost and caps are tracked separately.
**Corrections:**
- Right on traces and runs, the wrapping and the layering (`LLMWrapper` -> `TracedProvider` -> `AnthropicProvider`).
- No trace result comes back. The answer is returned as usual, and the trace is a side copy sent to LangSmith in the background.
- It is an API key (Tracing Only), not an API.
- Missing: off by default, the prompt and answer are blanked unless `LANGSMITH_SEND_CONTENT=true` (model and token counts always go out), and a failing call is recorded and re-raised.
- Status: never run against real LangSmith, and nothing calls it yet.

### Recurring slips to watch
- Mixing up the identity layer (Google, session) with the access layer (database login, RLS).
- Treating encoding as protection, and mixing up which direction `dumps` and `loads` go.
- Describing what is planned (Gmail token storage) as already happening.
