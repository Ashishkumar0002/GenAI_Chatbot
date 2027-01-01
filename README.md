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
- Chats are stored unencrypted in `data/chat.db`.
- Hosted models receive your prompts and recent history; Tavily receives your
  question. Their privacy policies apply.
- Every chat operation is owner-scoped after login. Legacy chats remain untouched and inaccessible; no automatic migration. Data remains unencrypted at rest. Keep this prototype on localhost; do not expose it as a public service without a separate production authentication/network security review.
- Provider URLs are exact operator-configured values (OLLAMA_BASE_URL and OPENAI_BASE_URL). Hosted mode (default) enforces HTTPS and public IPs, rejects redirects and disables ambient proxies. Set GENAI_MODE=local only on a local installation to permit the explicit loopback Ollama URL. No arbitrary URL input is accepted. Remote URLs require publicly resolvable addresses and normal TLS verification. Configure the exact provider base path; keep it pinned to the expected service. The app does not support proxy routing.
- Containers reduce risk but are not a perfect boundary. Keep Docker updated.

- Temporary chat mode keeps content only in the active Streamlit session; sign-out/new chat or switching modes discards it. New saved chats optionally expire after 7/30/90 days on the owner's next history access. Existing history is not automatically assigned retention. POSIX database files are restricted to owner read/write; Windows requires a private directory with OS ACLs. No encryption at rest is claimed; use OS disk encryption and keep on localhost.
- Context size must match the selected model; the app uses a conservative UTF-8 byte estimate with reserved output allowance, not an exact provider tokenizer. Oversized current requests fail rather than silently truncate. Provider rejection never removes the output cap.
- The sandbox accepts at most two simultaneous jobs per server process, rejecting additional requests; multi-process deployments require a shared limit. Results must conform to bounded text/PNG schema.
