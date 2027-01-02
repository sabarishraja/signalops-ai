"""Reading a TXT record, for domain proof. Tests replace `txt`, so they never ask a real DNS server."""

import dns.exception
import dns.resolver

TIMEOUT = 5.0


class DnsDown(Exception):
    """DNS gave no usable answer. That says nothing about whether the record exists."""


def txt(name: str) -> list[str]:
    """Every TXT value at a full name. Empty when there is none."""
    try:
        # The final dot keeps the server's own search domains out of it.
        answers = dns.resolver.Resolver().resolve(name + ".", "TXT", lifetime=TIMEOUT, search=False)
        return [b"".join(answer.strings).decode("utf-8", "replace") for answer in answers]
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except (dns.exception.DNSException, OSError) as exc:
        raise DnsDown() from exc
