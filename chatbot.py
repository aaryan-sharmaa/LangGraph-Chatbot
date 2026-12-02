import sqlite3
from pathlib import Path
from typing import Annotated, TypedDict

from dotenv import load_dotenv
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_groq import ChatGroq
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import StateGraph, START, END
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from tools import tools

load_dotenv()

DB_PATH = Path(__file__).parent / "chatbot.db"

llm = ChatGroq(
    model="openai/gpt-oss-20b",
    temperature=0,
    max_tokens=2048,
    reasoning_effort="low"
)

llm_with_tools = llm.bind_tools(tools)


class ChatState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def chat_node(state: ChatState):
    response = llm_with_tools.invoke(state["messages"])
    return {"messages": [response]}


graph = StateGraph(ChatState)

graph.add_node("chat_node", chat_node)
graph.add_node("tools", ToolNode(tools))

graph.add_edge(START, "chat_node")

graph.add_conditional_edges(
    "chat_node",
    tools_condition
)

graph.add_edge("tools", "chat_node")

# SQLite checkpointing
connection = sqlite3.connect(DB_PATH, check_same_thread=False)
checkpointer = SqliteSaver(connection)

workflow = graph.compile(checkpointer=checkpointer)


# Stream chatbot responses
def stream_chatbot(prompt, thread_id):
    config = {"configurable": {"thread_id": thread_id}}

    for mode, data in workflow.stream(
        {"messages": [HumanMessage(content=prompt)]},
        config=config,
        stream_mode=["messages", "updates"]
    ):
        if mode == "messages":
            chunk, metadata = data

            if metadata.get("langgraph_node") == "chat_node":
                if isinstance(chunk.content, str) and chunk.content:
                    yield {"type": "token", "content": chunk.content}

        elif mode == "updates":
            if "chat_node" in data:
                messages = data["chat_node"].get("messages", [])

                for message in messages:
                    for tool_call in getattr(message, "tool_calls", []):
                        yield {
                            "type": "tool_start",
                            "name": tool_call["name"],
                            "args": tool_call["args"],
                            "id": tool_call["id"]
                        }

            if "tools" in data:
                messages = data["tools"].get("messages", [])

                for message in messages:
                    yield {
                        "type": "tool_end",
                        "name": message.name,
                        "content": str(message.content),
                        "id": message.tool_call_id,
                        "status": getattr(message, "status", "success")
                    }

