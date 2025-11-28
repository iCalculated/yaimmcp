# yaimmcp

**Yet Another iMessage MCP** - a conversation-first MCP server for iMessage.

Build AI assistants that can read and send iMessages on macOS with proper conversation tracking, pagination, and reliable message sending.

## Why This Exists

The existing iMessage MCP servers have several issues:
1. They conflate contacts with conversations
2. Sending messages often fails silently or goes to wrong threads
3. No proper pagination for message history
4. Garbled tapback/reaction handling
5. Can't query by conversation, only by contact

This implementation fixes these by treating **conversations as first-class objects**.

## Key Concepts

### Conversations vs Contacts
- A **conversation** is a message thread with a stable ID
- A **contact** can have multiple phone numbers/emails, each potentially a different conversation
- You send messages to *conversations*, not contacts

### Conversation IDs
Every conversation has a numeric ID (the chat ROWID from chat.db). Use these IDs to:
- Get messages from a specific conversation
- Send messages to the right thread
- Avoid the "which phone number?" problem

## Installation

### Prerequisites

- macOS (required for iMessage access)
- Python 3.10 or later
- [uv](https://github.com/astral-sh/uv) package manager

### Install via uv

```bash
# Clone the repository
git clone https://github.com/iCalculated/yaimmcp.git
cd yaimmcp

# Install dependencies
uv sync
```

## Configuration

### Claude Code

Add this MCP server to Claude Code using the `claude mcp add` command:

```bash
claude mcp add yaimmcp -- uv --directory /path/to/yaimmcp run yaimmcp
```

Or manually edit your MCP configuration (`~/.claude.json`):

```json
{
  "mcpServers": {
    "yaimmcp": {
      "command": "uv",
      "args": ["--directory", "/path/to/yaimmcp", "run", "yaimmcp"]
    }
  }
}
```

### Other MCP Clients

For other MCP clients, use the command:

```bash
uv --directory /path/to/yaimmcp run yaimmcp
```

## Available Tools

### Conversation Management

#### `list_conversations`
List conversations ordered by most recent activity.

**Parameters:**
- `limit` (int, default: 30) - Maximum number of conversations to return
- `offset` (int, default: 0) - Number of conversations to skip (for pagination)
- `include_groups` (bool, default: true) - Whether to include group chats

#### `get_conversation_info`
Get detailed information about a specific conversation including all participants.

**Parameters:**
- `conversation_id` (int, required) - The conversation ID

#### `search_conversations`
Find conversations by participant phone number, email, or display name.

**Parameters:**
- `query` (string, required) - Search term (phone, email, or name)
- `limit` (int, default: 20) - Maximum number of results

### Message Retrieval

#### `get_messages`
Get messages from a specific conversation.

**Parameters:**
- `conversation_id` (int, required) - The conversation ID
- `limit` (int, default: 50) - Maximum number of messages to return
- `offset` (int, default: 0) - Number of messages to skip (for pagination)

#### `search_messages`
Search message content across all conversations or within a specific conversation.

**Parameters:**
- `query` (string, required) - Text to search for in messages
- `conversation_id` (int, optional) - Limit search to a specific conversation
- `limit` (int, default: 50) - Maximum number of results

### Message Sending

#### `send_message`
Send a message to an existing conversation (recommended method).

**Parameters:**
- `conversation_id` (int, required) - The conversation ID to send to
- `text` (string, required) - Message text to send

#### `send_to_handle`
Send a message directly to a phone number or email address.

**Parameters:**
- `handle` (string, required) - Phone number or email address
- `text` (string, required) - Message text to send
- `service` (string, default: "iMessage") - Service to use ("iMessage" or "SMS")

### Contact Lookup

#### `lookup_contact`
Find a contact by name and see all their phone numbers and emails.

**Parameters:**
- `query` (string, required) - Name, phone number, or email to search for

#### `get_contact_conversations`
Get all conversations associated with a contact's handles.

**Parameters:**
- `contact_name` (string, required) - The contact's name to look up

#### `resolve_handle`
Find which contact a phone number or email belongs to.

**Parameters:**
- `handle` (string, required) - Phone number or email address

### Utility

#### `reload`
Hot-reload the server modules to pick up code changes without restarting.

## Example Workflow

1. **Find a conversation:**
   ```
   search_conversations("khalid")
   ```
   Returns: `[1627] Khalid Ali [iMessage] (2025-11-28 00:35)`

2. **Read messages:**
   ```
   get_messages(conversation_id=1627, limit=20)
   ```

3. **Send a reply:**
   ```
   send_message(conversation_id=1627, text="Hey!")
   ```

## Permissions

This server requires specific macOS permissions to function:

### Required Permissions

1. **Full Disk Access** - Required to read the iMessage database (`~/Library/Messages/chat.db`)
   - Go to System Settings → Privacy & Security → Full Disk Access
   - Add your terminal application (Terminal.app, iTerm2, or Claude Code)

2. **Accessibility Access** - Required for AppleScript message sending
   - Go to System Settings → Privacy & Security → Accessibility
   - Add your terminal application

### Granting Permissions

When you first run the server, macOS will prompt you to grant these permissions. If the server fails to access messages, check that both permissions are enabled for the application running the server.

## Known Limitations

- **Message sending uses AppleScript**: While generally reliable, AppleScript can be flaky in some edge cases
- **Some group chat formats**: Certain group chat configurations may not work perfectly with `send_message`
- **Read-only database access**: All database access is read-only; message sending goes through Messages.app via AppleScript
- **macOS only**: This server only works on macOS as it relies on the iMessage database and AppleScript
- **Messages app must be configured**: iMessage must be set up and signed in on the Mac

## Troubleshooting

### Messages not appearing
- Ensure Full Disk Access is granted
- Check that `~/Library/Messages/chat.db` exists and is accessible
- Try restarting the Messages app

### Cannot send messages
- Ensure Accessibility access is granted
- Verify Messages.app is running and signed in
- Check that the conversation ID or handle is valid

### Contacts not found
- Check that Contacts.app has data
- Try the `lookup_contact` tool to verify contact data is accessible

## Contributing

Contributions are welcome! Please feel free to submit issues or pull requests.

## License

MIT License - See [LICENSE](LICENSE) file for details.
