"""Terminal CLI front-end for MayaKeeps (powered by CiteMem)."""
from __future__ import annotations

import sys
import webbrowser
from typing import Optional

from prompt_toolkit import PromptSession

from . import (
    background_worker,
    chatgpt,
    citemem_store,
    db,
    memory,
    openai_api,
    providers,
    search,
    session_close,
    timeparse,
    usage,
)


def _print_help() -> None:
    print(
        "\nCommands:\n"
        "  /facts               List quote-backed memories stored in CiteMem\n"
        "  /history <key>       Show full CiteMem revision history for a friend fact\n"
        "  /verify <key>        Confirm and verify a CiteMem fact\n"
        "  /forget <key>        Refute a CiteMem fact (preserves provenance)\n"
        "  /memory              Show CiteMem engine status & profiles\n"
        "  /sync                Run CiteMem extraction & profile refresh now\n"
        "  /todos               List open todos\n"
        "  /habits              List active habits\n"
        "  /remind              List pending reminders (or: /remind add <when> | <title>)\n"
        "  /login               Sign in with your ChatGPT subscription\n"
        "  /models              Show active model & provider settings\n"
        "  /help                Show this help\n"
        "  /bye                 End session, drain CiteMem, and exit\n"
    )


def _handle_command(conn, session_id: int, line: str) -> bool:
    parts = line.strip().split(None, 1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd in ("/bye", "/quit", "/exit"):
        return True
    if cmd == "/help":
        _print_help()
        return False
    if cmd == "/models":
        st = chatgpt.status()
        s = st["settings"]
        print(
            f"\nChat:       {s['chat_provider']} / {s['chat_model']}\n"
            f"Extraction: {s['extraction_provider']} / {s['extraction_model']}\n"
            f"Retrieval:  {st['embedding']['retrieval_mode']} ({st['embedding']['model']})\n"
            f"ChatGPT:    {'connected (' + st['email'] + ')' if st['connected'] else 'not connected'}\n"
            f"OpenAI API: {'connected' if st['openai']['connected'] else 'not set'}\n"
            f"Gemini API: {'connected' if st['gemini']['connected'] else 'not set'}\n"
        )
        return False
    if cmd == "/login":
        try:
            url = chatgpt.begin_login()
            print(f"\nOpening browser to sign in with ChatGPT...\n{url}\n")
            webbrowser.open(url)
        except chatgpt.ChatGPTError as exc:
            print(f"(login error: {exc})")
        return False
    if cmd == "/memory":
        st = citemem_store.memory_status()
        print(
            f"\nCiteMem v{st['schema_version']} | namespace={st['namespace']}\n"
            f"Sources: {st['total_sources']} (pending: {st['pending_sources']}) | "
            f"Friend facts: {st['friend_facts']} (verified: {st['verified_facts']}) | "
            f"Maya notes: {st['maya_notes']}\n"
            f"Retrieval: {st['retrieval_mode']} ({st['embedding']['model']})\n"
        )
        for p in st["profiles"]:
            flag = "STALE" if p["stale"] else "fresh"
            print(f"Profile [{p['subject']}] v{p['version']} ({flag}, {p['dependency_count']} deps):\n  {p['text']}\n")
        return False
    if cmd == "/sync":
        print("(syncing CiteMem...)")
        res = citemem_store.process_pending_once()
        print(
            f"(processed {res['processed_sources']} sources, "
            f"refreshed {res['profiles_refreshed']} profiles, "
            f"indexed {res['embeddings_indexed']} embeddings)\n"
        )
        return False
    if cmd == "/facts":
        recs = citemem_store.list_memories(subject="friend")
        if not recs:
            print("\n(No CiteMem facts stored yet. Chat a bit and run /sync or /bye.)\n")
            return False
        print("\nQuote-backed memories (CiteMem):")
        for r in recs:
            quote = r["evidence"][0]["quote"] if r["evidence"] else ""
            print(f"  - {r['key']} [{r['status']}, rev {r['revision']}]: {r['text']}")
            if quote and quote != r["text"]:
                print(f'      cited: "{quote}"')
        print()
        return False
    if cmd == "/history":
        if not arg:
            print("Usage: /history <key>")
            return False
        hist = citemem_store.memory_history("friend", arg)
        if not hist:
            print(f"No history for friend:{arg}")
            return False
        for h in hist:
            q = h["evidence"][0]["quote"] if h["evidence"] else ""
            print(f"  rev {h['revision']} [{h['status']}] {h['text']} (cited: \"{q}\")")
        print()
        return False
    if cmd == "/verify":
        if not arg:
            print("Usage: /verify <key>")
            return False
        try:
            rec = citemem_store.verify_memory("friend", arg)
            print(f"Verified friend:{arg} (rev {rec['revision']}).\n")
        except Exception as exc:
            print(f"(verify failed: {exc})\n")
        return False
    if cmd == "/forget":
        if not arg:
            print("Usage: /forget <key>")
            return False
        try:
            rec = citemem_store.refute_memory("friend", arg)
            print(f"Refuted friend:{arg} (rev {rec['revision']}). Profiles invalidated.\n")
        except Exception as exc:
            print(f"(forget failed: {exc})\n")
        return False
    if cmd == "/todos":
        rows = db.get_open_todos(conn, "user")
        if not rows:
            print("\n(No open todos.)\n")
        else:
            print("\nOpen todos:")
            for r in rows:
                due = f" (due {r['due_at']})" if r["due_at"] else ""
                print(f"  [{r['id']}] {r['content']}{due}")
            print()
        return False
    if cmd == "/habits":
        rows = db.get_active_habits(conn)
        if not rows:
            print("\n(No active habits.)\n")
        else:
            print("\nActive habits:")
            for r in rows:
                print(f"  [{r['id']}] {r['name']} ({r['schedule_kind']}, {r['priority']})")
            print()
        return False
    if cmd == "/remind":
        if arg.lower().startswith("add ") and "|" in arg:
            body = arg[4:]
            when_str, title = [x.strip() for x in body.split("|", 1)]
            dt = timeparse.parse(when_str)
            if dt is None:
                print("Enter a valid, unambiguous reminder date and time.")
                return False
            occurs = dt.isoformat()
            rid = db.add_reminder(conn, title, occurs, source_session_id=session_id)
            print(f"Added reminder [{rid}]: {title} at {occurs}\n")
        else:
            data = db.list_reminders(conn)
            if not data["pending"]:
                print("\n(No pending reminders.)\n")
            else:
                print("\nPending reminders:")
                for r in data["pending"]:
                    print(f"  [{r['id']}] {r['title']} ({r['occurs_at']})")
                print()
        return False

    print(f"Unknown command: {cmd}. Type /help for commands.\n")
    return False


def run(*, resume_session_id: Optional[int] = None) -> None:
    conn = db.get_conn()
    selected = chatgpt.settings()
    if not selected.get("configured"):
        print(
            "\nWelcome to MayaKeeps! No AI provider is configured yet.\n"
            "  • Run `mayakeeps-web` for 1-click 'Sign in with ChatGPT' onboarding, OR\n"
            "  • Set OPENAI_API_KEY in your environment, OR\n"
            "  • Type /login right here to sign in with ChatGPT.\n"
        )
    else:
        try:
            providers.check_health()
        except providers.LocalProviderUnavailable as exc:
            print(f"(warning: {exc})", file=sys.stderr)

    if resume_session_id is not None:
        row = db.get_session(conn, resume_session_id)
        if row is None:
            print(f"Session {resume_session_id} not found.", file=sys.stderr)
            sys.exit(1)
        db.reopen_session(conn, resume_session_id)
        session_id = resume_session_id
    else:
        session_id = db.start_session(conn)

    background_worker.start()
    prompt = PromptSession()
    print("MayaKeeps (powered by CiteMem) — type /help for commands, /bye to end.\n")

    try:
        while True:
            try:
                user_text = prompt.prompt("you: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not user_text:
                continue
            if user_text.startswith("/"):
                if _handle_command(conn, session_id, user_text):
                    break
                continue

            if not chatgpt.settings().get("configured"):
                print("(Connect ChatGPT with /login or set OPENAI_API_KEY first.)\n")
                continue

            ctx = memory.gather(conn, session_id, user_text)
            chat_messages = memory.build_chat_messages(ctx, user_text)
            user_msg_id, user_ts = db.add_message(conn, session_id, "user", user_text)

            try:
                citemem_store.ingest_message(user_msg_id, "user", user_text, user_ts)
                background_worker.nudge()
            except Exception as exc:
                print(f"(citemem ingest warning: {exc})", file=sys.stderr)

            print("maya: ", end="", flush=True)
            chunks: list[str] = []
            try:
                with usage.scope(conn, session_id, "conversation"):
                    for kind, payload in search.stream_with_search(chat_messages, providers.chat_stream):
                        if kind == "searching":
                            print(f"\n[searching: {payload}...]\nmaya: ", end="", flush=True)
                        else:
                            print(payload, end="", flush=True)
                            chunks.append(payload)
                print("\n")
            except Exception as exc:
                print(f"\n(error: {exc})\n", file=sys.stderr)
                print("(Your journal entry was saved.)")
                continue

            reply = "".join(chunks).strip()
            if reply:
                asst_id, asst_ts = db.add_message(
                    conn, session_id, "assistant", reply, in_reply_to=user_msg_id
                )
                try:
                    citemem_store.ingest_message(asst_id, "assistant", reply, asst_ts)
                    background_worker.nudge()
                except Exception as exc:
                    print(f"(citemem ingest warning: {exc})", file=sys.stderr)
    finally:
        print("(closing session & syncing CiteMem...)")
        try:
            session_close.close_session(conn, session_id)
        except Exception as exc:
            print(f"(session close warning: {exc})", file=sys.stderr)
        background_worker.stop()
        conn.close()
