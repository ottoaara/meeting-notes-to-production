from pathlib import Path
import extract_msg


def parse_msg(path: Path) -> str:
    """Extract readable text from an Outlook .msg email file."""
    with extract_msg.openMsg(str(path)) as msg:
        parts = [
            f"From: {msg.sender or 'Unknown'}",
            f"Date: {msg.date or 'Unknown'}",
            f"Subject: {msg.subject or '(no subject)'}",
            "",
            msg.body or "(no body)",
        ]
        return "\n".join(parts)
