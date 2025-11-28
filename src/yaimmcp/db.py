"""
Database access for iMessage chat.db with conversation-first design.

This module provides read-only access to the iMessage database (chat.db) on macOS.
It exposes conversations as first-class objects with stable IDs, proper pagination,
and clean handling of reactions/tapbacks.

Key Features:
    - Read-only database access (no risk of corruption)
    - Conversation-centric design (not contact-centric)
    - Proper handling of Apple's timestamp format
    - Support for extracting text from attributed bodies
    - Clean tapback/reaction representation
"""

import os
import sqlite3
import plistlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional


# Apple's epoch starts at 2001-01-01
APPLE_EPOCH = datetime(2001, 1, 1).timestamp()


def apple_time_to_datetime(apple_time: int) -> Optional[datetime]:
    """
    Convert Apple's nanosecond timestamp to datetime.

    Args:
        apple_time: Nanoseconds since Apple epoch (2001-01-01)

    Returns:
        datetime object or None if timestamp is invalid
    """
    if apple_time is None or apple_time == 0:
        return None
    # Apple stores time in nanoseconds since 2001-01-01
    return datetime.fromtimestamp(APPLE_EPOCH + apple_time / 1_000_000_000)


def extract_text_from_attributed_body(data: bytes) -> Optional[str]:
    """
    Extract plain text from NSAttributedString stored in attributedBody.

    The format is NSKeyedArchiver which embeds the string in a specific location.
    This is used when the message.text field is NULL but attributedBody contains
    the actual message content.

    Args:
        data: Raw bytes from the attributedBody field

    Returns:
        Extracted text string or None if extraction fails
    """
    if not data:
        return None

    try:
        # The text is typically stored as a UTF-8 string after the header
        # Look for the NSString marker and extract the text that follows
        # Format: ...NSString...<length byte><text>...

        # Try to find readable text by looking for common patterns
        # The string usually appears after 0x01 0x2B (or similar markers)
        text_start = data.find(b'\x01+')  # 0x01 0x2B pattern
        if text_start != -1:
            # Length is encoded in the next bytes
            text_start += 2
            # Read until we hit non-printable characters or known terminators
            end = text_start
            while end < len(data):
                byte = data[end]
                # Stop at control characters (except common ones)
                if byte < 32 and byte not in (9, 10, 13):  # tab, newline, carriage return
                    break
                # Stop at the attribute dictionary marker
                if data[end:end+2] == b'\x86\x84':
                    break
                end += 1

            if end > text_start:
                try:
                    return data[text_start:end].decode('utf-8')
                except UnicodeDecodeError:
                    pass

        # Fallback: try to find any readable UTF-8 substring
        # Look for the longest ASCII/UTF-8 sequence
        import re
        # Find sequences of printable characters
        matches = re.findall(rb'[\x20-\x7e\xc0-\xff]{10,}', data)
        if matches:
            longest = max(matches, key=len)
            try:
                return longest.decode('utf-8')
            except UnicodeDecodeError:
                pass

    except Exception:
        pass

    return None


def datetime_to_apple_time(dt: datetime) -> int:
    """
    Convert datetime to Apple's nanosecond timestamp.

    Args:
        dt: Python datetime object

    Returns:
        Nanoseconds since Apple epoch (2001-01-01)
    """
    return int((dt.timestamp() - APPLE_EPOCH) * 1_000_000_000)


@dataclass
class Conversation:
    """
    Represents an iMessage conversation thread.

    Attributes:
        id: Unique conversation ID (chat.ROWID from database)
        chat_identifier: Primary identifier (phone number or email)
        display_name: Custom conversation name or None
        service: Service type (iMessage, SMS, or RCS)
        participants: List of participant handle IDs
        last_message_text: Text of most recent message
        last_message_date: Timestamp of most recent message
        is_group: Whether this is a group chat
    """
    id: int
    chat_identifier: str
    display_name: Optional[str]
    service: str
    participants: list[str]
    last_message_text: Optional[str]
    last_message_date: Optional[datetime]
    is_group: bool


@dataclass
class Message:
    """
    Represents a single message.

    Attributes:
        id: Unique message ID (message.ROWID from database)
        guid: Global unique identifier for this message
        text: Message text content
        date: Timestamp when message was sent
        is_from_me: True if sent by current user
        is_delivered: True if message was delivered
        is_read: True if message has been read
        is_sent: True if message was successfully sent
        handle_id: Sender's handle (phone/email) if not from current user
        associated_message_guid: GUID of message being reacted to (for tapbacks)
        associated_message_type: Type code (0=normal, 2000-2005=reactions)
        error: Error code (0 if no error)
    """
    id: int
    guid: str
    text: Optional[str]
    date: datetime
    is_from_me: bool
    is_delivered: bool
    is_read: bool
    is_sent: bool
    handle_id: str
    associated_message_guid: Optional[str]
    associated_message_type: int
    error: int


@dataclass
class Handle:
    """
    Represents a contact handle (phone/email).

    Attributes:
        id: Unique handle ID (handle.ROWID from database)
        identifier: Phone number or email address
        service: Service type (iMessage, SMS, or RCS)
    """
    id: int
    identifier: str
    service: str


class IMMessageDB:
    """
    Read-only access to iMessage database.

    This class provides safe, read-only access to the macOS iMessage database
    (chat.db). All connections are opened in read-only mode to prevent any
    accidental corruption of the database.

    Args:
        db_path: Optional path to chat.db (defaults to ~/Library/Messages/chat.db)
    """

    def __init__(self, db_path: Optional[str] = None):
        """
        Initialize the database connection.

        Args:
            db_path: Optional custom path to chat.db
        """
        if db_path is None:
            db_path = os.path.expanduser("~/Library/Messages/chat.db")
        self.db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        """Create a read-only connection to the database."""
        conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def list_conversations(
        self,
        limit: int = 50,
        offset: int = 0,
        include_groups: bool = True
    ) -> list[Conversation]:
        """
        List conversations ordered by most recent activity.

        Args:
            limit: Maximum number of conversations to return
            offset: Number of conversations to skip
            include_groups: Whether to include group chats
        """
        conn = self._connect()
        try:
            # Get conversations with their last message
            query = """
            SELECT
                c.ROWID as chat_id,
                c.chat_identifier,
                c.display_name,
                c.service_name,
                c.style,
                (SELECT m.text
                 FROM message m
                 JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
                 WHERE cmj.chat_id = c.ROWID
                 ORDER BY m.date DESC LIMIT 1) as last_message_text,
                (SELECT m.date
                 FROM message m
                 JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
                 WHERE cmj.chat_id = c.ROWID
                 ORDER BY m.date DESC LIMIT 1) as last_message_date,
                (SELECT GROUP_CONCAT(h.id, ', ')
                 FROM handle h
                 JOIN chat_handle_join chj ON h.ROWID = chj.handle_id
                 WHERE chj.chat_id = c.ROWID) as participants
            FROM chat c
            WHERE 1=1
            """

            if not include_groups:
                query += " AND c.style != 43"  # 43 = group chat

            query += """
            ORDER BY last_message_date DESC NULLS LAST
            LIMIT ? OFFSET ?
            """

            cursor = conn.execute(query, (limit, offset))
            conversations = []

            for row in cursor:
                # style 43 = group chat, 45 = 1:1
                is_group = row['style'] == 43
                participants = row['participants'].split(', ') if row['participants'] else []

                conversations.append(Conversation(
                    id=row['chat_id'],
                    chat_identifier=row['chat_identifier'],
                    display_name=row['display_name'],
                    service=row['service_name'] or 'iMessage',
                    participants=participants,
                    last_message_text=row['last_message_text'],
                    last_message_date=apple_time_to_datetime(row['last_message_date']),
                    is_group=is_group
                ))

            return conversations
        finally:
            conn.close()

    def get_conversation_by_identifier(self, identifier: str) -> Optional[Conversation]:
        """
        Find a conversation by chat_identifier (phone/email).

        This finds the most recently active conversation for the given identifier.
        """
        conn = self._connect()
        try:
            # Normalize the identifier (remove spaces, handle +1 prefix)
            normalized = identifier.strip().replace(" ", "").replace("-", "")

            query = """
            SELECT
                c.ROWID as chat_id,
                c.chat_identifier,
                c.display_name,
                c.service_name,
                c.style,
                (SELECT m.date
                 FROM message m
                 JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
                 WHERE cmj.chat_id = c.ROWID
                 ORDER BY m.date DESC LIMIT 1) as last_message_date,
                (SELECT GROUP_CONCAT(h.id, ', ')
                 FROM handle h
                 JOIN chat_handle_join chj ON h.ROWID = chj.handle_id
                 WHERE chj.chat_id = c.ROWID) as participants
            FROM chat c
            WHERE c.chat_identifier = ?
               OR c.chat_identifier = ?
               OR c.chat_identifier LIKE ?
            ORDER BY last_message_date DESC
            LIMIT 1
            """

            cursor = conn.execute(query, (
                identifier,
                normalized,
                f"%{normalized}%"
            ))
            row = cursor.fetchone()

            if row is None:
                return None

            is_group = row['style'] == 43
            participants = row['participants'].split(', ') if row['participants'] else []

            return Conversation(
                id=row['chat_id'],
                chat_identifier=row['chat_identifier'],
                display_name=row['display_name'],
                service=row['service_name'] or 'iMessage',
                participants=participants,
                last_message_text=None,
                last_message_date=apple_time_to_datetime(row['last_message_date']),
                is_group=is_group
            )
        finally:
            conn.close()

    def get_messages(
        self,
        conversation_id: int,
        limit: int = 50,
        offset: int = 0,
        before_date: Optional[datetime] = None
    ) -> list[Message]:
        """
        Get messages from a conversation.

        Args:
            conversation_id: The chat ROWID
            limit: Maximum messages to return
            offset: Number of messages to skip
            before_date: Only get messages before this date
        """
        conn = self._connect()
        try:
            query = """
            SELECT
                m.ROWID as message_id,
                m.guid,
                m.text,
                m.attributedBody,
                m.date,
                m.is_from_me,
                m.is_delivered,
                m.is_read,
                m.is_sent,
                m.error,
                m.associated_message_guid,
                m.associated_message_type,
                h.id as handle_identifier
            FROM message m
            JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
            LEFT JOIN handle h ON m.handle_id = h.ROWID
            WHERE cmj.chat_id = ?
            """

            params = [conversation_id]

            if before_date:
                query += " AND m.date < ?"
                params.append(datetime_to_apple_time(before_date))

            query += """
            ORDER BY m.date DESC
            LIMIT ? OFFSET ?
            """
            params.extend([limit, offset])

            cursor = conn.execute(query, params)
            messages = []

            for row in cursor:
                text = row['text']

                # If text is None, try to extract from attributedBody
                if text is None and row['attributedBody']:
                    text = extract_text_from_attributed_body(row['attributedBody'])

                # Handle tapbacks - decode the associated_message_type
                assoc_type = row['associated_message_type']
                if assoc_type >= 2000 and assoc_type <= 2005:
                    # This is a reaction
                    reaction_map = {
                        2000: "Loved",
                        2001: "Liked",
                        2002: "Disliked",
                        2003: "Laughed at",
                        2004: "Emphasized",
                        2005: "Questioned"
                    }
                    reaction = reaction_map.get(assoc_type, f"Reacted ({assoc_type})")
                    text = f"{reaction} a message"
                elif assoc_type >= 3000 and assoc_type <= 3005:
                    # Removed reaction
                    text = "Removed a reaction"

                messages.append(Message(
                    id=row['message_id'],
                    guid=row['guid'],
                    text=text,
                    date=apple_time_to_datetime(row['date']),
                    is_from_me=bool(row['is_from_me']),
                    is_delivered=bool(row['is_delivered']),
                    is_read=bool(row['is_read']),
                    is_sent=bool(row['is_sent']),
                    handle_id=row['handle_identifier'] or '',
                    associated_message_guid=row['associated_message_guid'],
                    associated_message_type=assoc_type,
                    error=row['error']
                ))

            return messages
        finally:
            conn.close()

    def search_conversations(
        self,
        query: str,
        limit: int = 20
    ) -> list[Conversation]:
        """
        Search for conversations by participant identifier or display name.
        """
        conn = self._connect()
        try:
            search_query = """
            SELECT DISTINCT
                c.ROWID as chat_id,
                c.chat_identifier,
                c.display_name,
                c.service_name,
                c.style,
                (SELECT m.date
                 FROM message m
                 JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
                 WHERE cmj.chat_id = c.ROWID
                 ORDER BY m.date DESC LIMIT 1) as last_message_date,
                (SELECT GROUP_CONCAT(h.id, ', ')
                 FROM handle h
                 JOIN chat_handle_join chj ON h.ROWID = chj.handle_id
                 WHERE chj.chat_id = c.ROWID) as participants
            FROM chat c
            LEFT JOIN chat_handle_join chj ON c.ROWID = chj.chat_id
            LEFT JOIN handle h ON chj.handle_id = h.ROWID
            WHERE c.chat_identifier LIKE ?
               OR c.display_name LIKE ?
               OR h.id LIKE ?
            ORDER BY last_message_date DESC
            LIMIT ?
            """

            pattern = f"%{query}%"
            cursor = conn.execute(search_query, (pattern, pattern, pattern, limit))

            conversations = []
            seen_ids = set()

            for row in cursor:
                if row['chat_id'] in seen_ids:
                    continue
                seen_ids.add(row['chat_id'])

                is_group = row['style'] == 43
                participants = row['participants'].split(', ') if row['participants'] else []

                conversations.append(Conversation(
                    id=row['chat_id'],
                    chat_identifier=row['chat_identifier'],
                    display_name=row['display_name'],
                    service=row['service_name'] or 'iMessage',
                    participants=participants,
                    last_message_text=None,
                    last_message_date=apple_time_to_datetime(row['last_message_date']),
                    is_group=is_group
                ))

            return conversations
        finally:
            conn.close()

    def search_messages(
        self,
        query: str,
        limit: int = 50,
        conversation_id: Optional[int] = None
    ) -> list[tuple[Conversation, Message]]:
        """
        Search message content across conversations.

        Returns tuples of (conversation, message).
        """
        conn = self._connect()
        try:
            search_query = """
            SELECT
                c.ROWID as chat_id,
                c.chat_identifier,
                c.display_name,
                c.service_name,
                c.style,
                m.ROWID as message_id,
                m.guid,
                m.text,
                m.date,
                m.is_from_me,
                m.is_delivered,
                m.is_read,
                m.is_sent,
                m.error,
                m.associated_message_guid,
                m.associated_message_type,
                h.id as handle_identifier
            FROM message m
            JOIN chat_message_join cmj ON m.ROWID = cmj.message_id
            JOIN chat c ON cmj.chat_id = c.ROWID
            LEFT JOIN handle h ON m.handle_id = h.ROWID
            WHERE m.text LIKE ?
            """

            params = [f"%{query}%"]

            if conversation_id:
                search_query += " AND c.ROWID = ?"
                params.append(conversation_id)

            search_query += """
            ORDER BY m.date DESC
            LIMIT ?
            """
            params.append(limit)

            cursor = conn.execute(search_query, params)
            results = []

            for row in cursor:
                conv = Conversation(
                    id=row['chat_id'],
                    chat_identifier=row['chat_identifier'],
                    display_name=row['display_name'],
                    service=row['service_name'] or 'iMessage',
                    participants=[],
                    last_message_text=None,
                    last_message_date=None,
                    is_group=row['style'] == 43
                )

                msg = Message(
                    id=row['message_id'],
                    guid=row['guid'],
                    text=row['text'],
                    date=apple_time_to_datetime(row['date']),
                    is_from_me=bool(row['is_from_me']),
                    is_delivered=bool(row['is_delivered']),
                    is_read=bool(row['is_read']),
                    is_sent=bool(row['is_sent']),
                    handle_id=row['handle_identifier'] or '',
                    associated_message_guid=row['associated_message_guid'],
                    associated_message_type=row['associated_message_type'],
                    error=row['error']
                )

                results.append((conv, msg))

            return results
        finally:
            conn.close()
