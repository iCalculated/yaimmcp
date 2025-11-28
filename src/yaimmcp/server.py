"""
iMessage MCP Server - Conversation-first design.

This MCP server provides tools to interact with iMessage using a conversation-centric
model rather than a contact-centric model. Key improvements over typical implementations:

1. Conversations are first-class objects with stable IDs
2. Messages are retrieved by conversation, not by contact
3. Proper pagination support
4. Clean handling of tapbacks/reactions
5. Verified message sending
"""

import asyncio
import subprocess
import importlib
import json
from datetime import datetime
from typing import Optional

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

from .db import IMMessageDB, Conversation, Message
from .contacts import AddressBook, Contact, get_conversations_for_contact


# Initialize the server
server = Server("yaimmcp")
db = IMMessageDB()
addressbook = AddressBook()


def format_conversation(conv: Conversation) -> str:
    """Format a conversation for display."""
    name = conv.display_name or conv.chat_identifier
    service_badge = f"[{conv.service}]" if conv.service != "iMessage" else ""
    group_badge = "[group]" if conv.is_group else ""

    last_msg = ""
    if conv.last_message_text:
        text = conv.last_message_text[:50]
        if len(conv.last_message_text) > 50:
            text += "..."
        last_msg = f"\n  Last: {text}"

    last_date = ""
    if conv.last_message_date:
        last_date = f" ({conv.last_message_date.strftime('%Y-%m-%d %H:%M')})"

    return f"[{conv.id}] {name} {service_badge}{group_badge}{last_date}{last_msg}"


def format_message(msg: Message, show_handle: bool = True) -> str:
    """Format a message for display."""
    sender = "You" if msg.is_from_me else msg.handle_id
    date_str = msg.date.strftime("%Y-%m-%d %H:%M:%S") if msg.date else "unknown"

    # Status indicators
    status = ""
    if msg.is_from_me:
        if msg.error:
            status = " [FAILED]"
        elif not msg.is_sent:
            status = " [sending...]"
        elif not msg.is_delivered:
            status = " [sent]"
        else:
            status = " [delivered]"

    text = msg.text or "[no text]"

    if show_handle:
        return f"[{date_str}] {sender}{status}: {text}"
    else:
        return f"[{date_str}]{status}: {text}"


@server.list_tools()
async def list_tools():
    """List available tools."""
    return [
        Tool(
            name="list_conversations",
            description="List iMessage conversations ordered by most recent activity. Returns conversation IDs that can be used with other tools.",
            inputSchema={
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of conversations to return (default: 30)",
                        "default": 30
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Number of conversations to skip for pagination (default: 0)",
                        "default": 0
                    },
                    "include_groups": {
                        "type": "boolean",
                        "description": "Whether to include group chats (default: true)",
                        "default": True
                    }
                }
            }
        ),
        Tool(
            name="get_messages",
            description="Get messages from a specific conversation. Use the conversation ID from list_conversations or search_conversations.",
            inputSchema={
                "type": "object",
                "properties": {
                    "conversation_id": {
                        "type": "integer",
                        "description": "The conversation ID (from list_conversations)"
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of messages to return (default: 50)",
                        "default": 50
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Number of messages to skip for pagination (default: 0)",
                        "default": 0
                    }
                },
                "required": ["conversation_id"]
            }
        ),
        Tool(
            name="search_conversations",
            description="Search for conversations by participant phone number, email, or display name.",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query (phone number, email, or name)"
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of results (default: 20)",
                        "default": 20
                    }
                },
                "required": ["query"]
            }
        ),
        Tool(
            name="search_messages",
            description="Search message content across all conversations or within a specific conversation.",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Text to search for in messages"
                    },
                    "conversation_id": {
                        "type": "integer",
                        "description": "Optional: limit search to a specific conversation"
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of results (default: 50)",
                        "default": 50
                    }
                },
                "required": ["query"]
            }
        ),
        Tool(
            name="send_message",
            description="Send a message to an existing conversation. Use the conversation ID from list_conversations. The message will be sent via the same service (iMessage/SMS) as the conversation.",
            inputSchema={
                "type": "object",
                "properties": {
                    "conversation_id": {
                        "type": "integer",
                        "description": "The conversation ID to send to"
                    },
                    "text": {
                        "type": "string",
                        "description": "The message text to send"
                    }
                },
                "required": ["conversation_id", "text"]
            }
        ),
        Tool(
            name="send_to_handle",
            description="Send a message directly to a phone number or email. This will create a new conversation or use an existing one. Use this when you know the exact phone/email but don't have a conversation ID.",
            inputSchema={
                "type": "object",
                "properties": {
                    "handle": {
                        "type": "string",
                        "description": "Phone number or email to send to"
                    },
                    "text": {
                        "type": "string",
                        "description": "The message text to send"
                    },
                    "service": {
                        "type": "string",
                        "enum": ["iMessage", "SMS"],
                        "description": "Service to use (default: iMessage)",
                        "default": "iMessage"
                    }
                },
                "required": ["handle", "text"]
            }
        ),
        Tool(
            name="get_conversation_info",
            description="Get detailed information about a specific conversation including all participants.",
            inputSchema={
                "type": "object",
                "properties": {
                    "conversation_id": {
                        "type": "integer",
                        "description": "The conversation ID"
                    }
                },
                "required": ["conversation_id"]
            }
        ),
        Tool(
            name="lookup_contact",
            description="Find a contact by name and see all their phone numbers and emails. Useful for finding all handles associated with a person.",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Name, phone number, or email to search for"
                    }
                },
                "required": ["query"]
            }
        ),
        Tool(
            name="get_contact_conversations",
            description="Get all conversations associated with a contact's handles. Pass a contact name to find all their conversation threads.",
            inputSchema={
                "type": "object",
                "properties": {
                    "contact_name": {
                        "type": "string",
                        "description": "The contact's name to look up"
                    }
                },
                "required": ["contact_name"]
            }
        ),
        Tool(
            name="resolve_handle",
            description="Find which contact a phone number or email belongs to.",
            inputSchema={
                "type": "object",
                "properties": {
                    "handle": {
                        "type": "string",
                        "description": "Phone number or email address"
                    }
                },
                "required": ["handle"]
            }
        ),
        Tool(
            name="reload",
            description="Hot-reload the server modules to pick up code changes without restarting.",
            inputSchema={
                "type": "object",
                "properties": {}
            }
        )
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict):
    """Handle tool calls."""
    global db, addressbook  # For hot-reload support

    if name == "list_conversations":
        limit = arguments.get("limit", 30)
        offset = arguments.get("offset", 0)
        include_groups = arguments.get("include_groups", True)

        conversations = db.list_conversations(
            limit=limit,
            offset=offset,
            include_groups=include_groups
        )

        if not conversations:
            return [TextContent(type="text", text="No conversations found.")]

        result = f"Found {len(conversations)} conversations:\n\n"
        for conv in conversations:
            result += format_conversation(conv) + "\n"

        result += f"\n(Use get_messages with a conversation ID to see messages)"

        return [TextContent(type="text", text=result)]

    elif name == "get_messages":
        conv_id = arguments.get("conversation_id")
        limit = arguments.get("limit", 50)
        offset = arguments.get("offset", 0)

        if conv_id is None:
            return [TextContent(type="text", text="Error: conversation_id is required")]

        messages = db.get_messages(
            conversation_id=conv_id,
            limit=limit,
            offset=offset
        )

        if not messages:
            return [TextContent(type="text", text=f"No messages found in conversation {conv_id}.")]

        # Messages are returned newest first, reverse for chronological display
        messages = list(reversed(messages))

        result = f"Messages from conversation {conv_id} (showing {len(messages)} messages):\n\n"
        for msg in messages:
            result += format_message(msg) + "\n"

        return [TextContent(type="text", text=result)]

    elif name == "search_conversations":
        query = arguments.get("query")
        limit = arguments.get("limit", 20)

        if not query:
            return [TextContent(type="text", text="Error: query is required")]

        conversations = db.search_conversations(query=query, limit=limit)

        if not conversations:
            return [TextContent(type="text", text=f"No conversations found matching '{query}'.")]

        result = f"Found {len(conversations)} conversations matching '{query}':\n\n"
        for conv in conversations:
            result += format_conversation(conv) + "\n"

        return [TextContent(type="text", text=result)]

    elif name == "search_messages":
        query = arguments.get("query")
        conv_id = arguments.get("conversation_id")
        limit = arguments.get("limit", 50)

        if not query:
            return [TextContent(type="text", text="Error: query is required")]

        results = db.search_messages(
            query=query,
            limit=limit,
            conversation_id=conv_id
        )

        if not results:
            return [TextContent(type="text", text=f"No messages found matching '{query}'.")]

        result = f"Found {len(results)} messages matching '{query}':\n\n"
        for conv, msg in results:
            conv_name = conv.display_name or conv.chat_identifier
            result += f"[Conversation: {conv_name} (ID: {conv.id})]\n"
            result += format_message(msg) + "\n\n"

        return [TextContent(type="text", text=result)]

    elif name == "send_message":
        conv_id = arguments.get("conversation_id")
        text = arguments.get("text")

        if conv_id is None:
            return [TextContent(type="text", text="Error: conversation_id is required")]
        if not text:
            return [TextContent(type="text", text="Error: text is required")]

        # Look up the conversation to get the chat_identifier
        conversations = db.list_conversations(limit=1000)
        conv = next((c for c in conversations if c.id == conv_id), None)

        if conv is None:
            return [TextContent(type="text", text=f"Error: Conversation {conv_id} not found")]

        # Send via AppleScript
        result = await send_imessage(conv.chat_identifier, text, conv.service)
        return [TextContent(type="text", text=result)]

    elif name == "send_to_handle":
        handle = arguments.get("handle")
        text = arguments.get("text")
        service = arguments.get("service", "iMessage")

        if not handle:
            return [TextContent(type="text", text="Error: handle is required")]
        if not text:
            return [TextContent(type="text", text="Error: text is required")]

        result = await send_imessage(handle, text, service)
        return [TextContent(type="text", text=result)]

    elif name == "get_conversation_info":
        conv_id = arguments.get("conversation_id")

        if conv_id is None:
            return [TextContent(type="text", text="Error: conversation_id is required")]

        # Get conversation details
        conversations = db.list_conversations(limit=1000)
        conv = next((c for c in conversations if c.id == conv_id), None)

        if conv is None:
            return [TextContent(type="text", text=f"Error: Conversation {conv_id} not found")]

        result = f"""Conversation Details:
ID: {conv.id}
Identifier: {conv.chat_identifier}
Display Name: {conv.display_name or '(none)'}
Service: {conv.service}
Type: {'Group chat' if conv.is_group else 'Direct message'}
Participants: {', '.join(conv.participants) if conv.participants else conv.chat_identifier}
Last Activity: {conv.last_message_date.strftime('%Y-%m-%d %H:%M:%S') if conv.last_message_date else 'unknown'}
"""
        return [TextContent(type="text", text=result)]

    elif name == "lookup_contact":
        query = arguments.get("query")

        if not query:
            return [TextContent(type="text", text="Error: query is required")]

        contacts = addressbook.search_contacts(query)

        if not contacts:
            return [TextContent(type="text", text=f"No contacts found matching '{query}'.")]

        result = f"Found {len(contacts)} contacts matching '{query}':\n\n"
        for contact in contacts:
            result += f"**{contact.display_name}**\n"
            if contact.phones:
                result += f"  Phones: {', '.join(contact.phones)}\n"
            if contact.emails:
                result += f"  Emails: {', '.join(contact.emails)}\n"
            result += "\n"

        return [TextContent(type="text", text=result)]

    elif name == "get_contact_conversations":
        contact_name = arguments.get("contact_name")

        if not contact_name:
            return [TextContent(type="text", text="Error: contact_name is required")]

        # Find the contact
        contacts = addressbook.search_contacts(contact_name)

        if not contacts:
            return [TextContent(type="text", text=f"No contact found matching '{contact_name}'.")]

        # Use the first matching contact
        contact = contacts[0]

        # Get all conversations for this contact's handles
        conversations = get_conversations_for_contact(contact, db)

        if not conversations:
            return [TextContent(type="text", text=f"No conversations found for {contact.display_name}.")]

        result = f"Conversations for {contact.display_name}:\n"
        result += f"(Handles: {', '.join(contact.all_handles)})\n\n"

        for conv in conversations:
            result += format_conversation(conv) + "\n"

        return [TextContent(type="text", text=result)]

    elif name == "resolve_handle":
        handle = arguments.get("handle")

        if not handle:
            return [TextContent(type="text", text="Error: handle is required")]

        contact = addressbook.find_contact_by_handle(handle)

        if contact is None:
            return [TextContent(type="text", text=f"No contact found for handle '{handle}'.")]

        result = f"Handle '{handle}' belongs to:\n\n"
        result += f"**{contact.display_name}**\n"
        if contact.phones:
            result += f"  Phones: {', '.join(contact.phones)}\n"
        if contact.emails:
            result += f"  Emails: {', '.join(contact.emails)}\n"

        return [TextContent(type="text", text=result)]

    elif name == "reload":
        try:
            # Reload the modules
            from . import db as db_module
            from . import contacts as contacts_module

            importlib.reload(db_module)
            importlib.reload(contacts_module)

            # Re-import classes and recreate instances
            from .db import IMMessageDB
            from .contacts import AddressBook, get_conversations_for_contact

            db = IMMessageDB()
            addressbook = AddressBook()

            return [TextContent(type="text", text="Modules reloaded successfully. New code is now active.")]
        except Exception as e:
            return [TextContent(type="text", text=f"Reload failed: {str(e)}")]

    else:
        return [TextContent(type="text", text=f"Unknown tool: {name}")]


async def send_imessage(recipient: str, message: str, service: str = "iMessage") -> str:
    """
    Send a message via AppleScript.

    Returns a status message indicating success or failure.
    """
    # Escape special characters for AppleScript
    escaped_message = message.replace('\\', '\\\\').replace('"', '\\"')
    escaped_recipient = recipient.replace('\\', '\\\\').replace('"', '\\"')

    # Determine the service
    if service.lower() == "sms":
        service_type = "SMS"
    else:
        service_type = "iMessage"

    applescript = f'''
    tell application "Messages"
        set targetService to 1st service whose service type = {service_type}
        set targetBuddy to buddy "{escaped_recipient}" of targetService
        send "{escaped_message}" to targetBuddy
    end tell
    '''

    try:
        process = await asyncio.create_subprocess_exec(
            "osascript", "-e", applescript,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            error_msg = stderr.decode().strip()
            # Try alternative approach for group chats or if buddy fails
            return await send_imessage_alternative(recipient, message)

        return f"Message sent successfully to {recipient} via {service_type}"

    except Exception as e:
        return f"Error sending message: {str(e)}"


async def send_imessage_alternative(recipient: str, message: str) -> str:
    """
    Alternative sending method that uses chat identifier directly.
    This is more reliable for group chats and some edge cases.
    """
    escaped_message = message.replace('\\', '\\\\').replace('"', '\\"')
    escaped_recipient = recipient.replace('\\', '\\\\').replace('"', '\\"')

    # Try using the chat directly
    applescript = f'''
    tell application "Messages"
        set targetChat to first chat whose id contains "{escaped_recipient}"
        send "{escaped_message}" to targetChat
    end tell
    '''

    try:
        process = await asyncio.create_subprocess_exec(
            "osascript", "-e", applescript,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            error_msg = stderr.decode().strip()
            return f"Failed to send message to {recipient}. Error: {error_msg}\n\nTip: Try using send_to_handle with the exact phone number or email."

        return f"Message sent successfully to {recipient}"

    except Exception as e:
        return f"Error sending message: {str(e)}"


def main():
    """Main entry point for the MCP server."""
    import asyncio
    asyncio.run(run_server())


async def run_server():
    """Run the MCP server."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options()
        )


if __name__ == "__main__":
    main()
