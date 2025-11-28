"""
Contact resolution for iMessage.

This module provides tooling to interact with the macOS AddressBook and map
contacts to iMessage conversations.

Key Features:
    - Look up contacts from the macOS AddressBook database
    - Map multiple handles (phone numbers, emails) to a single person
    - Find all conversations associated with a contact
    - Fallback to AppleScript if direct database access fails

The primary class is AddressBook, which provides both direct database access
and AppleScript fallback for contact lookup operations.
"""

import subprocess
import sqlite3
import os
from dataclasses import dataclass, field
from typing import Optional
from pathlib import Path


@dataclass
class Contact:
    """
    A unified contact with all their handles.

    Attributes:
        id: AddressBook record ID
        first_name: Contact's first name
        last_name: Contact's last name
        organization: Organization/company name
        phones: List of phone numbers
        emails: List of email addresses
    """
    id: str
    first_name: Optional[str]
    last_name: Optional[str]
    organization: Optional[str]
    phones: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        """
        Get the best display name for this contact.

        Returns name in order of preference: "First Last", first name only,
        last name only, organization, email, or phone number.
        """
        if self.first_name and self.last_name:
            return f"{self.first_name} {self.last_name}"
        elif self.first_name:
            return self.first_name
        elif self.last_name:
            return self.last_name
        elif self.organization:
            return self.organization
        elif self.emails:
            return self.emails[0]
        elif self.phones:
            return self.phones[0]
        return "Unknown"

    @property
    def all_handles(self) -> list[str]:
        """Get all phone numbers and emails for this contact."""
        return self.phones + self.emails


class AddressBook:
    """
    Access to macOS AddressBook database.

    This class provides read-only access to the macOS AddressBook database,
    with automatic fallback to AppleScript if direct database access fails.
    """

    def __init__(self):
        """Initialize the AddressBook accessor."""
        # AddressBook database location
        self.sources_dir = Path.home() / "Library" / "Application Support" / "AddressBook" / "Sources"

    def _find_addressbook_db(self) -> Optional[Path]:
        """Find the AddressBook database file."""
        # Look for AddressBook-v22.abcddb in any source folder
        if not self.sources_dir.exists():
            return None

        for source in self.sources_dir.iterdir():
            if source.is_dir():
                db_path = source / "AddressBook-v22.abcddb"
                if db_path.exists():
                    return db_path

        return None

    def _normalize_phone(self, phone: str) -> str:
        """
        Normalize a phone number for comparison.

        Removes all non-digit characters and adds US country code (1) prefix
        to 10-digit numbers.

        Args:
            phone: Phone number string

        Returns:
            Normalized phone number with only digits
        """
        # Remove all non-digit characters
        digits = ''.join(c for c in phone if c.isdigit())
        # Handle US numbers - add 1 prefix if 10 digits
        if len(digits) == 10:
            digits = '1' + digits
        return digits

    def get_all_contacts(self) -> list[Contact]:
        """
        Get all contacts from AddressBook.

        Returns:
            List of Contact objects with their phone numbers and emails
        """
        db_path = self._find_addressbook_db()
        if db_path is None:
            return []

        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row

            # Query for all contacts with their phones and emails
            query = """
            SELECT
                r.Z_PK as record_id,
                r.ZFIRSTNAME as first_name,
                r.ZLASTNAME as last_name,
                r.ZORGANIZATION as organization
            FROM ZABCDRECORD r
            WHERE r.ZFIRSTNAME IS NOT NULL OR r.ZLASTNAME IS NOT NULL OR r.ZORGANIZATION IS NOT NULL
            """

            contacts = []
            cursor = conn.execute(query)

            for row in cursor:
                record_id = row['record_id']

                # Get phones for this contact
                phone_query = """
                SELECT ZFULLNUMBER as phone
                FROM ZABCDPHONENUMBER
                WHERE ZOWNER = ?
                """
                phones = [r['phone'] for r in conn.execute(phone_query, (record_id,)) if r['phone']]

                # Get emails for this contact
                email_query = """
                SELECT ZADDRESS as email
                FROM ZABCDEMAILADDRESS
                WHERE ZOWNER = ?
                """
                emails = [r['email'] for r in conn.execute(email_query, (record_id,)) if r['email']]

                contacts.append(Contact(
                    id=str(record_id),
                    first_name=row['first_name'],
                    last_name=row['last_name'],
                    organization=row['organization'],
                    phones=phones,
                    emails=emails
                ))

            conn.close()
            return contacts

        except Exception as e:
            # Fall back to AppleScript if direct DB access fails
            return self._get_contacts_via_applescript()

    def _get_contacts_via_applescript(self) -> list[Contact]:
        """
        Fallback method using AppleScript to get contacts.

        Used when direct database access fails or is unavailable.

        Returns:
            List of Contact objects retrieved via AppleScript
        """
        script = '''
        tell application "Contacts"
            set output to ""
            repeat with p in every person
                set pName to name of p
                set pPhones to ""
                set pEmails to ""

                repeat with ph in phones of p
                    set pPhones to pPhones & (value of ph) & "|"
                end repeat

                repeat with em in emails of p
                    set pEmails to pEmails & (value of em) & "|"
                end repeat

                set output to output & pName & "\\t" & pPhones & "\\t" & pEmails & "\\n"
            end repeat
            return output
        end tell
        '''

        try:
            result = subprocess.run(
                ['osascript', '-e', script],
                capture_output=True,
                text=True,
                timeout=30
            )

            if result.returncode != 0:
                return []

            contacts = []
            for line in result.stdout.strip().split('\n'):
                if not line:
                    continue
                parts = line.split('\t')
                if len(parts) >= 3:
                    name = parts[0]
                    phones = [p for p in parts[1].split('|') if p]
                    emails = [e for e in parts[2].split('|') if e]

                    # Split name into first/last
                    name_parts = name.split(' ', 1)
                    first_name = name_parts[0] if name_parts else None
                    last_name = name_parts[1] if len(name_parts) > 1 else None

                    contacts.append(Contact(
                        id=name,  # Use name as ID for AppleScript fallback
                        first_name=first_name,
                        last_name=last_name,
                        organization=None,
                        phones=phones,
                        emails=emails
                    ))

            return contacts

        except Exception:
            return []

    def search_contacts(self, query: str) -> list[Contact]:
        """
        Search contacts by name, phone, or email.

        Args:
            query: Search query (can be name, phone number, or email)

        Returns:
            List of matching Contact objects
        """
        query_lower = query.lower()
        query_digits = ''.join(c for c in query if c.isdigit())

        all_contacts = self.get_all_contacts()
        matches = []

        for contact in all_contacts:
            # Check name match
            if query_lower in contact.display_name.lower():
                matches.append(contact)
                continue

            # Check phone match (by digits)
            if query_digits:
                for phone in contact.phones:
                    phone_digits = ''.join(c for c in phone if c.isdigit())
                    if query_digits in phone_digits or phone_digits.endswith(query_digits):
                        matches.append(contact)
                        break
                else:
                    # Check email match
                    for email in contact.emails:
                        if query_lower in email.lower():
                            matches.append(contact)
                            break
            else:
                # Check email match
                for email in contact.emails:
                    if query_lower in email.lower():
                        matches.append(contact)
                        break

        return matches

    def find_contact_by_handle(self, handle: str) -> Optional[Contact]:
        """
        Find a contact that has the given phone/email.

        Args:
            handle: Phone number or email address

        Returns:
            Contact object if found, None otherwise
        """
        handle_lower = handle.lower()
        handle_digits = ''.join(c for c in handle if c.isdigit())

        for contact in self.get_all_contacts():
            # Check phones
            for phone in contact.phones:
                phone_digits = ''.join(c for c in phone if c.isdigit())
                # Match if digits are the same (ignoring country code differences)
                if phone_digits == handle_digits or phone_digits.endswith(handle_digits) or handle_digits.endswith(phone_digits):
                    if len(phone_digits) >= 7 and len(handle_digits) >= 7:  # Reasonable phone length
                        return contact

            # Check emails
            for email in contact.emails:
                if email.lower() == handle_lower:
                    return contact

        return None


def get_conversations_for_contact(contact: Contact, db) -> list:
    """
    Get all conversations that involve any of the contact's handles.

    Args:
        contact: The Contact to look up
        db: IMMessageDB instance

    Returns:
        List of Conversation objects
    """
    conversations = []
    seen_ids = set()

    for handle in contact.all_handles:
        conv = db.get_conversation_by_identifier(handle)
        if conv and conv.id not in seen_ids:
            conversations.append(conv)
            seen_ids.add(conv.id)

    return conversations
