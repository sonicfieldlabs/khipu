"""Whose account a memory record is.

A record of a listening may be a machine's account, a person's, or both. A person's account is
their own words about a sound: Khipu keeps it for them and shows it on their own pages. It is not
handed to an agent and it does not travel with what the Station shares.
"""

from __future__ import annotations


def is_persons_account(record) -> bool:
    """Whether every listening this record attributes is a person's.

    Read from the record itself, as its owner wrote it: the listener types of its Auditum, and
    Oída's own namespace for a linked human account. A record that mixes a person's listening
    with a machine's is not one: it is read through its owner's disclosure like any other."""
    if not isinstance(record, dict):
        return False
    auditum = record.get("auditum")
    listenings = auditum.get("listenings") if isinstance(auditum, dict) else None
    types = {
        item.get("listener_type")
        for item in listenings or []
        if isinstance(item, dict) and item.get("listener_type")
    }
    if types:
        return types == {"human"}
    modules = record.get("listening")
    return isinstance(modules, dict) and bool(modules) and set(modules) == {"oida.human"}


def note_of(value: dict) -> str | None:
    """The listener's own note on this arrival, or None.

    A note written or corrected after delivery stands, and one withdrawn stays withdrawn. With
    neither, it is the note sent with the delivery, and only when a person's page delivered it:
    what an agent sent as a note is not the listener's words and is never read as such."""
    written = value.get("note")
    if isinstance(written, dict):
        return written.get("text") or None
    if str(value.get("delivered_by") or "").startswith("agent:"):
        return None
    return (value.get("declared") or {}).get("note") or None
