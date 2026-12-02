import json
import sqlite3
import streamlit as st
from urllib.parse import urlparse
from uuid import uuid4

from langchain_core.messages import HumanMessage, AIMessage, ToolMessage
from chatbot import workflow, stream_chatbot, DB_PATH


st.set_page_config(page_title="Basic Chatbot", page_icon="💬")
st.title("💬 Basic Chatbot")


# Database helpers
def get_connection():
    return sqlite3.connect(DB_PATH, timeout=30)


def setup_database():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                thread_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)


def get_conversations():
    with get_connection() as conn:
        return conn.execute("""
            SELECT thread_id, title
            FROM conversations
            ORDER BY created_at DESC, rowid DESC
        """).fetchall()


def create_chat():
    thread_id = str(uuid4())

    with get_connection() as conn:
        conn.execute(
            "INSERT INTO conversations (thread_id, title) VALUES (?, ?)",
            (thread_id, "New Chat")
        )

    return thread_id


def update_title(thread_id, title):
    with get_connection() as conn:
        conn.execute(
            "UPDATE conversations SET title = ? WHERE thread_id = ?",
            (title, thread_id)
        )

def show_tool_details(container, name, args, result):
    with container:
        st.write(f"**Tool:** {name}")
        st.write("**Arguments:**")
        st.json(args)
        st.write("**Result:**")
        st.code(str(result), language=None)


def get_sources(messages):
    sources = []
    seen_urls = set()

    for message in messages:
        if not isinstance(message, ToolMessage):
            continue

        if "tavily" not in (message.name or "").lower():
            continue

        data = message.artifact

        if not isinstance(data, (dict, list)):
            try:
                data = json.loads(message.content)
            except (TypeError, ValueError):
                continue

        if isinstance(data, dict):
            results = data.get("results", [])
        elif isinstance(data, list):
            results = data
        else:
            continue

        for result in results:
            if not isinstance(result, dict):
                continue

            url = result.get("url")
            title = result.get("title") or url

            if not isinstance(url, str):
                continue

            parsed = urlparse(url)

            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                continue

            if url not in seen_urls:
                sources.append({
                    "title": str(title),
                    "url": url
                })
                seen_urls.add(url)

    return sources


# Initialize database and session
setup_database()

if "current_thread" not in st.session_state:
    conversations = get_conversations()

    if conversations:
        st.session_state.current_thread = conversations[0][0]
    else:
        st.session_state.current_thread = create_chat()


# Sidebar
with st.sidebar:
    st.title("💬 Conversations")

    if st.button("➕ New Chat", use_container_width=True):
        st.session_state.current_thread = create_chat()
        st.rerun()

    st.divider()
    st.subheader("Recent Chats")

    for thread_id, title in get_conversations():
        if st.button(
            title,
            key=thread_id,
            help=title,
            use_container_width=True,
            wrap=True
        ):
            st.session_state.current_thread = thread_id
            st.rerun()


# Load selected conversation
thread_id = st.session_state.current_thread
config = {"configurable": {"thread_id": thread_id}}

state = workflow.get_state(config)
messages = state.values.get("messages", [])



# Display chat history
tool_results = {
    msg.tool_call_id: msg
    for msg in messages
    if isinstance(msg, ToolMessage)
}

for i, message in enumerate(messages):
    if not isinstance(message, HumanMessage):
        continue

    with st.chat_message("user"):
        st.write(message.content)

    # Collect everything until the next user message
    turn_messages = []

    for next_message in messages[i + 1:]:
        if isinstance(next_message, HumanMessage):
            break
        turn_messages.append(next_message)

    if not turn_messages:
        continue

    tool_calls = [
        call
        for msg in turn_messages
        if isinstance(msg, AIMessage)
        for call in msg.tool_calls
    ]

    answers = [
        msg.content
        for msg in turn_messages
        if isinstance(msg, AIMessage) and msg.content
    ]

    if not tool_calls and not answers:
        continue

    with st.chat_message("assistant"):

        if tool_calls:
            failed_count = sum(
                getattr(tool_results[call["id"]], "status", "success") == "error"
                for call in tool_calls
                if call["id"] in tool_results
            )

            completed_count = sum(
                call["id"] in tool_results
                for call in tool_calls
            )

            label = f"{completed_count} tools executed"

            if failed_count:
                label += f" ({failed_count} failed)"

            with st.status(
                label,
                state="error" if failed_count else "complete",
                expanded=False
            ) as status:

                for call in tool_calls:
                    result = tool_results.get(call["id"])

                    if result:
                        show_tool_details(
                            status,
                            call["name"],
                            call["args"],
                            result.content
                        )
                    else:
                        st.warning(f"No result for {call['name']}")

        
        for answer in answers:
            st.write(answer)

        sources = get_sources(turn_messages)

        if sources:
            st.markdown("**Sources:**")

            for source_index, source in enumerate(sources, start=1):
                st.link_button(
                    f"{source_index}. {source['title']}",
                    source["url"],
                    key=f"source_{thread_id}_{i}_{source_index}"
                )


# Handle user input
if prompt := st.chat_input("Type your message..."):

    conversations = dict(get_conversations())

    if conversations.get(thread_id) == "New Chat":
        update_title(thread_id, prompt[:80])

    with st.chat_message("user"):
        st.write(prompt)

    with st.chat_message("assistant"):
        active_tools = {}
        tool_status = None
        completed = 0
        failed = 0
        response_text = ""
        response_placeholder = None

        try:
            for event in stream_chatbot(prompt, thread_id):

                if event["type"] == "token":
                    if response_placeholder is None:
                        response_placeholder = st.empty()

                    response_text += event["content"]
                    response_placeholder.markdown(response_text + "▌")

                elif event["type"] == "tool_start":
                    if tool_status is None:
                        tool_status = st.status(
                            "Running tools...",
                            state="running",
                            expanded=False
                        )

                    active_tools[event["id"]] = {
                        "name": event["name"],
                        "args": event["args"]
                    }

                    tool_status.update(
                        label=f"Running {len(active_tools)} tool(s)..."
                    )

                    response_placeholder = None
                    response_text = ""

                elif event["type"] == "tool_end":
                    tool = active_tools.pop(event["id"], None)

                    if tool and tool_status:
                        show_tool_details(
                            tool_status,
                            tool["name"],
                            tool["args"],
                            event["content"]
                        )

                        if event["status"] == "error":
                            failed += 1
                        else:
                            completed += 1

                        if not active_tools:
                            tool_status.update(
                                label=f"{completed} completed, {failed} failed",
                                state="error" if failed else "complete",
                                expanded=False
                            )

            if response_placeholder is not None:
                response_placeholder.markdown(response_text)

            st.rerun()

        except Exception:
            if tool_status is not None:
                tool_status.update(
                    label="Tool execution interrupted",
                    state="error"
                )

            st.error("Something went wrong. Please try again.")
