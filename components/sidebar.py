"""Sidebar: mode, model settings, search settings and chat history."""
import streamlit as st

import config
from core.models import friendly_error, list_ollama_models
from database import db
from security.provider_urls import approved_url


def cached_models(url: str) -> list[str]:
    return list_ollama_models(url)


def sidebar(owner: int) -> dict:
    with st.sidebar:
        st.header("💬 GenAI Chat")
        if st.button("➕ New chat", width="stretch"):
            st.session_state.cid = None
        cfg = {"mode": st.radio("Mode", ["Chat", "Code Interpreter"])}
        with st.expander("Model settings"):
            cfg["provider"] = st.selectbox("Provider", ["Ollama", "OpenAI-compatible"])
            if cfg["provider"] == "Ollama":
                cfg["url"] = config.get("OLLAMA_BASE_URL")
                st.caption("Ollama URL is configured by the operator.")
                try:
                    approved_url(cfg["url"], "Ollama")
                    models = cached_models(cfg["url"])
                except Exception as error:
                    models = []
                    st.error(friendly_error(error))
                cfg["model"], cfg["key"] = st.selectbox("Model", models), ""
            else:
                cfg["url"] = config.get("OPENAI_BASE_URL")
                st.caption("Base URL is configured by the operator.")
                cfg["model"] = st.text_input("Model name", config.get("OPENAI_MODEL"))
                typed = st.text_input("API key (blank uses .env)", type="password")
                # The saved key is only ever sent to the URL it was set up for.
                same = cfg["url"] == config.get("OPENAI_BASE_URL")
                cfg["key"] = typed or (config.get("OPENAI_API_KEY") if same else "")
                st.caption("Your prompts are sent to this provider.")
            cfg["temperature"] = st.slider("Temperature", 0.0, 2.0, 0.7)
            cfg["max_tokens"] = st.number_input("Max tokens", 64, 32000, 2048)
        cfg["search"] = st.toggle("Web search")
        with st.expander("Search and code settings"):
            typed = st.text_input("Tavily key (blank uses .env)", type="password")
            cfg["search_key"] = typed or config.get("SEARCH_API_KEY")
            cfg["results"] = st.slider("Search results", 1, 10, 5)
            cfg["timeout"] = st.slider("Code timeout (seconds)", 5, 60, 15)

        term = st.text_input("Search history")
        for chat_id, title in db.list_chats(owner, term):
            if st.button(title, key=f"chat{chat_id}", width="stretch"):
                st.session_state.cid = chat_id
        cid = st.session_state.get("cid")
        if cid:
            with st.expander("Manage current chat"):
                title = st.text_input("New title", key=f"title{cid}")
                if st.button("Rename") and title.strip():
                    db.rename_chat(owner, cid, title)
                    st.rerun()
                if st.button("Clear messages"):
                    db.clear_chat(owner, cid)
                if st.button("Delete chat"):
                    db.delete_chat(owner, cid)
                    st.session_state.cid = None
                    st.rerun()
        with st.expander("Data"):
            st.caption("History is stored unencrypted on this computer.")
            if st.checkbox("Yes, delete my chats") and st.button("Delete my chat data"):
                db.delete_all(owner)
                st.session_state.cid = None
                st.rerun()
    return cfg
