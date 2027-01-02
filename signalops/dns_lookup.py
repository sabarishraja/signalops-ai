"""Reading a TXT record, for domain proof. Tests replace `txt`, so they never ask a real DNS server."""

import dns.exception
import dns.name
import dns.resolver

TIMEOUT = 5.0


class DnsDown(Exception):
    """DNS gave no usable answer. That says nothing about whether the record exists."""


class Alias(Exception):
    """The name points elsewhere (CNAME), so somebody else may be writing the answer."""


def txt(name: str) -> list[str]:
    """Every TXT value at a full name itself, not at a name it points to. Empty when there is none."""
    try:
        # The final dot keeps the server's own search domains out of it.
        answers = dns.resolver.Resolver().resolve(name + ".", "TXT", lifetime=TIMEOUT, search=False)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except (dns.exception.DNSException, OSError) as exc:
        raise DnsDown() from exc
    if answers.canonical_name != dns.name.from_text(name):
        raise Alias()
    return [b"".join(answer.strings).decode("utf-8", "replace") for answer in answers]
