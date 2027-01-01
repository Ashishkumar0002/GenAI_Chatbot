# GenAI Chat
AI chat (Ollama or OpenAI-compatible), web search and a Docker Python interpreter.

## Setup (Python 3.11+)
Linux:

    python3 -m venv .venv && source .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env

Windows PowerShell:

    py -m venv .venv
    .venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    copy .env.example .env

First run `python create_user.py` privately in the terminal for each authorized user. Then `streamlit run app.py --server.address 127.0.0.1` and sign in. Tests: `python -m pytest`.

## Models
- Ollama: install from https://ollama.com, then `ollama pull llama3.2`.
- Hosted: choose OpenAI-compatible; the operator sets OPENAI_BASE_URL in the local environment; users select keys and model names.
  - OpenAI `https://api.openai.com/v1`
  - Gemini `https://generativelanguage.googleapis.com/v1beta/openai/`
  - Groq `https://api.groq.com/openai/v1`
  - OpenRouter `https://openrouter.ai/api/v1`
  - DeepSeek `https://api.deepseek.com`

## Web search
Get a key at https://tavily.com, set `SEARCH_API_KEY`, and turn on Web search.

## Code interpreter
Install and start Docker, then: `docker build -t genai-sandbox sandbox`
Run the app on your computer, not in a container.

## Privacy and security
- Saved chats created before required encryption remain unencrypted in `data/chat.db`. See the required encryption section below.
- Hosted models receive your prompts and recent history; Tavily receives your
  question. Their privacy policies apply.
- Every chat operation is owner-scoped after login. Legacy chats remain untouched and inaccessible; no automatic migration. Legacy content remains unencrypted at rest. Keep this prototype on localhost; do not expose it as a public service without a separate production authentication/network security review.
- Provider URLs are exact operator-configured values (OLLAMA_BASE_URL and OPENAI_BASE_URL). Hosted mode (default) enforces HTTPS and public IPs, rejects redirects and disables ambient proxies. Set GENAI_MODE=local only on a local installation to permit the explicit loopback Ollama URL. No arbitrary URL input is accepted. Remote URLs require publicly resolvable addresses and normal TLS verification. Configure the exact provider base path; keep it pinned to the expected service. The app does not support proxy routing.
- Containers reduce risk but are not a perfect boundary. Keep Docker updated.

- Temporary chat mode keeps content only in the active Streamlit session; sign-out/new chat or switching modes discards it. New saved chats optionally expire after 7/30/90 days on the owner's next history access. Existing history is not automatically assigned retention. POSIX database files are restricted to owner read/write; Windows requires a private directory with OS ACLs. Authenticated encryption protects new chat titles/messages/sources only; use OS disk encryption as well and keep on localhost.
- Context size must match the selected model; the app uses a conservative UTF-8 byte estimate with reserved output allowance, not an exact provider tokenizer. Oversized current requests fail rather than silently truncate. Provider rejection never removes the output cap.
- The sandbox accepts at most two simultaneous jobs per server process, rejecting additional requests; multi-process deployments require a shared limit. Results must conform to bounded text/PNG schema.

## Required encryption for saved chats (local only)

1. Keep the app stopped while installing the updated requirements. Generate a random 32-byte key privately with the Python command below (do not run in a recorded/shared terminal or paste the result in chat).
   `python -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`
2. Save the key in a trusted local secret manager or protected private environment file, never Git, screenshots, app widgets or shared chat. Set `GENAI_HISTORY_KEY` to this value in the app process environment. No key means saved chats are locked from the first run; sign-in and temporary chat remain available. Keep a secure offline backup of the key separately from the database.
3. Start on loopback as before. Sign-in is unchanged. The sidebar shows that new saved chats require encryption and identifies read-only legacy chats. Temporary mode still avoids history writes. Removing the key never creates plaintext chats. Without the correct key, saved history is locked; sign-in and temporary chat still work. Do not replace the key to rotate it. No recovery is possible without the original key.

AES-256-GCM with fresh random nonces authenticates owner/chat/field (and message ID/role). The app uses an encrypted verifier to reject a bad key before saved-history writes. Title, message content and sources in new encrypted chats are ciphertext; account names, chat/message IDs, owner IDs, roles, expiry times, counts and approximate payload lengths remain visible. Operator/process access to the key can read data; this is not end-to-end encryption or full-disk encryption. Providers still receive prompts. Keep the database and key separate and protect filesystem ACLs/backups. Ciphertext integrity failures stop the affected operation; this does not defend against arbitrary deletion or complete database replacement.

### Existing plaintext: migration requires separate approval
No existing chat is converted, reassigned or deleted automatically. Existing plaintext chats are read-only with a configured valid key: no app append, rename, clear, deletion, or automatic expiration occurs until separately authorized remediation. Delete-all applies only to encrypted chats. Old unowned tables are not read by the app. The synthetic tests verify coexistence, unchanged old records, wrong/missing-key refusal, encrypted storage and owner isolation, and rehearse copying a dummy owner/chat/messages into a new encrypted database without modifying the original. The rehearsal is not a complete migration tool. To remediate old history, obtain owner authorization, stop the app, create a restricted offline backup including SQLite sidecars, securely provision the key, and build a **new** database copy with a separately reviewed migration. Validate per-owner chat/message counts and content in that offline copy, verify encryption and successful search, inspect only synthetic or authorized data for plaintext residue, then explicitly approve switching the app's database path. Keep the original backup restricted and unchanged until separate retention/removal approval. An in-place UPDATE alone is insufficient because free pages, WAL, backups and old copies may retain plaintext. An owner-run, copy-only CLI is provided in migrate_history.py; follow HISTORY_MIGRATION.md after separate approval. No live migration has been performed; this is not a claim that the existing database is encrypted.
