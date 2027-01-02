# A company proves its email domain with a DNS record

Date: 2027-01-02. Phase 3 of the enterprise plan. Service mode only, like the rest of single sign-on.

Single sign-on works only for email domains a company is known to own. Until now the operator checked that by hand and
the company waited. Whoever can change a domain's DNS already decides where its mail goes, so a record there is at least as good a proof.

## Approaches

| Chosen | Turned down |
| --- | --- |
| A TXT record at `_signalops.<domain>`, looked up when an owner presses **Check** | A file on the website: whoever edits the website is not always trusted with everyone's sign-in |
| | An email to `admin@<domain>`: on a domain with open registration, a stranger may hold that address |
| `dnspython`, a small library with no dependencies, using the server's own resolver | DNS over HTTPS: a new outside service would learn which companies are signing up |

## How it works

1. In **Settings → Single sign-on** an owner of the company's first workspace enters a domain. SignalOps shows a record:
   `_signalops.acme.com`, type TXT, value `signalops-verify=<code>`.
2. They add it at their DNS provider and press **Check**. Nothing checks by itself.
3. If the record is there, the domain is approved, exactly as if the operator had done it. The audit log says it was proven by DNS.

## Rules

- **The code** is random, belongs to one company and one domain, and lasts 14 days. Asking again shows the same code.
- **A code works once.** It is deleted when it proves the domain and when the operator removes the domain, so a record
  left in DNS proves nothing later, for example after the domain was sold.
- **One company for each domain**, as before. Whoever proves it first has it. Only someone who has just proven a domain is
  told that another company here uses it, so the page does not reveal customers.
- **The record must be at the name itself.** A name that points elsewhere (CNAME) is refused. Otherwise, with a wildcard
  alias to a hosting company, another customer of that company could answer for the domain.
- Mailbox domains such as `gmail.com` are refused, and domains match exactly.
- A company can have five open codes and make 30 checks an hour, and four lookups run at once on the server. A lookup ends after five seconds, outside any transaction.
  The code is read again before the domain is approved, because it can change meanwhile.
- Only owners of the first workspace can ask, check or cancel. API keys cannot.
- The operator can still approve and remove domains by hand.

## Storage

`domain_codes`, a new table (database version 5). The previous release ignores it.

## Limits

- Ownership is checked once. A domain that is sold later stays approved until the operator removes it.
- DNS answers are not checked with DNSSEC. They are as trustworthy as the server's resolver.
