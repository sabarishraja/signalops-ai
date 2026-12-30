"""The terms a company accepts when it registers. The text is the operator's own file; SignalOps ships none."""

import os
import re
from dataclasses import dataclass
from html import escape
from pathlib import Path

LONGEST = 200_000


@dataclass(frozen=True)
class Terms:
    version: str
    text: str

    @classmethod
    def from_env(cls) -> "Terms | None":
        """None when no terms are set. Raises RuntimeError for a file that cannot be used, so the server does not start without them."""
        name = os.getenv("SIGNALOPS_TERMS_FILE", "").strip()
        if not name:
            return None
        try:
            text = Path(name).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise RuntimeError(f"SIGNALOPS_TERMS_FILE cannot be read ({type(exc).__name__}).") from exc
        first, _, rest = text.partition("\n")
        found = re.fullmatch(r"Version:\s*([\w][\w .-]{0,39})", first.strip())
        if not found or not rest.strip() or len(rest) > LONGEST:
            raise RuntimeError('SIGNALOPS_TERMS_FILE must start with a line such as "Version: 2027-01", and the terms after it.')
        return cls(found.group(1).strip(), rest.strip())

    def body(self) -> str:
        """HTML: paragraphs are separated by empty lines, "# " starts a heading and "- " an entry in a list."""
        blocks = []
        for block in re.split(r"\n\s*\n", self.text.replace("\r\n", "\n")):
            lines = [line.strip() for line in block.splitlines() if line.strip()]
            if len(lines) == 1 and lines[0].startswith("# "):
                blocks.append(f"<h2>{escape(lines[0][2:])}</h2>")
            elif lines and all(line.startswith("- ") for line in lines):
                blocks.append("<ul>" + "".join(f"<li>{escape(line[2:])}</li>" for line in lines) + "</ul>")
            elif lines:
                blocks.append(f"<p>{escape(' '.join(lines))}</p>")
        return "\n        ".join(blocks)
