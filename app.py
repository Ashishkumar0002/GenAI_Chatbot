"""Entry point: streamlit run app.py"""
import base64
import logging

import streamlit as st

from components.sidebar import sidebar
from core.models import friendly_error, stream_chat
from database import db
from security.chat_crypto import HistoryLocked
from security.validation import clean_message, safe_markdown
from services.chat_service import build_messages
from services.code_executor import run_code
from services.web_search import search


def show(message: dict) -> None:
    with st.chat_message(message["role"]):
        st.markdown(safe_markdown(message["content"]))
        for i, source in enumerate(message["sources"], 1):
            st.markdown(f"{i}. [{source['title']}](<{source['url']}>)")
        if message["role"] == "assistant":
            with st.expander("Copy response"):
                st.code(message["content"], language="markdown")


def code_page(timeout: int) -> None:
    st.subheader("Python interpreter")
    code = st.text_area("Code", "print(2 + 2)", height=250, max_chars=20000)
    if st.button("Run", type="primary"):
        with st.spinner("Running in the sandbox..."):
            result = run_code(code, timeout)
        (st.success if result["ok"] else st.error)("Done" if result["ok"] else "Failed")
        st.code(result["output"] or "(no output)")
        for image in result["images"]:
            st.image(base64.b64decode(image))


def chat_page(cfg: dict, owner: int) -> None:
    cid = st.session_state.get("cid")
    ephemeral = cfg["ephemeral"]
    history = st.session_state.get("ephemeral_messages", []) if ephemeral else (db.get_messages(owner, cid) if cid else [])
    for message in history:
        show(message)
    if cid and not ephemeral and not db.chat_is_encrypted(owner, cid):
        st.warning("This legacy plaintext chat is read-only. Start a new encrypted chat.")
        return
    typed = st.chat_input("Send a message")
    if not history:
        st.title("GenAI Chat")
        st.write("Chat with local or hosted models, with optional web search.")
        for idea in ("Explain Python decorators", "Plan a study week"):
            if st.button(idea):
                typed = idea
    if not typed:
        return
    try:
        prompt = clean_message(typed)
    except ValueError as error:
        st.warning(str(error))
        return
    if not cfg["model"]:
        st.warning("Choose a model in Model settings first.")
        return
    user_message = {"role": "user", "content": prompt, "sources": []}
    if ephemeral:
        st.session_state.ephemeral_messages = (history + [user_message])[-200:]
    else:
        if not cid:
            cid = st.session_state.cid = db.create_chat(owner, prompt, cfg["retention_days"])
        db.add_message(owner, cid, "user", prompt)
    show({"role": "user", "content": prompt, "sources": []})

    sources = []
    if cfg["search"]:
        try:
            with st.spinner("Searching the web..."):
                sources = search(prompt, cfg["search_key"], cfg["results"])
        except Exception as error:
            logging.warning("Search failed: %s", type(error).__name__)
            st.warning("Web search failed. Answering without it.")

    text, failed = "", False
    with st.chat_message("assistant"):
        box = st.empty()
        try:
            messages = build_messages(st.session_state.ephemeral_messages if ephemeral else db.get_messages(owner, cid), sources, cfg["context_tokens"], cfg["max_tokens"])
            with st.spinner("Generating..."):
                for piece in stream_chat(cfg, messages):
                    text += piece
                    box.markdown(safe_markdown(text))
        except Exception as error:
            logging.warning("Model failed: %s", type(error).__name__)
            failed = True
            st.error(str(error) if isinstance(error, ValueError) and str(error).startswith("Request exceeds context budget") else friendly_error(error))
        finally:
            # Also keeps a partial answer if you press Stop.
            if text:
                if ephemeral:
                    st.session_state.ephemeral_messages = (st.session_state.ephemeral_messages + [{"role":"assistant", "content":text, "sources":sources}])[-200:]
                else:
                    db.add_message(owner, cid, "assistant", text, sources)
    if not failed:
        st.rerun()


def main() -> None:
    st.set_page_config(page_title="GenAI Chat", page_icon="💬")
    st.session_state.setdefault("cid", None)
    owner = st.session_state.get("owner_id")
    if not owner:
        st.title("GenAI Chat login")
        with st.form("login", clear_on_submit=True):
            username = st.text_input("Username")
            password = st.text_input("Password", type="password")
            if st.form_submit_button("Sign in"):
                owner = db.authenticate(username, password)
                if owner:
                    st.session_state.clear()
                    st.session_state.owner_id = owner
                    st.rerun()
                st.error("Invalid username or password.")
        return
    if st.sidebar.button("Sign out"):
        st.session_state.clear()
        st.rerun()
    try:
        cfg = sidebar(owner)
        if cfg["mode"] == "Chat":
            chat_page(cfg, owner)
        else:
            code_page(cfg["timeout"])
    except HistoryLocked as error:
        st.error(str(error))
    except Exception as error:
        logging.error("Unexpected: %s", type(error).__name__)
        st.error("Something went wrong. Check the database folder and restart.")


if __name__ == "__main__":
    main()
