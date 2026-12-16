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

Then: `streamlit run app.py`. Tests: `python -m pytest`.

## Models
- Ollama: install from https://ollama.com, then `ollama pull llama3.2`.
- Hosted: choose OpenAI-compatible and set base URL, key and model name.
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
- The app has no login. Keep it on localhost.
- Containers reduce risk but are not a perfect boundary. Keep Docker updated.
