# Single sign-on for registered companies

Date: 2026-12-25. Status: requested by the owner; details decided while building. Service mode only
(`SIGNALOPS_SIGNUPS=company`). Every other mode answers 404 and is unchanged.

## Goal

A company's people sign in through its own identity provider (Okta, Entra ID, Google Workspace or another OpenID Connect
provider with standard discovery) instead of emailed links.

## The threat

Anyone can register a company and point it at a provider they control, and that provider can sign any claim it likes.
So a provider's word counts only inside email domains the company is known to own:

- **Domains are approved** by the operator, in the console, after checking ownership by hand, or since 2027-01-02 by a DNS
  record (`2027-01-02-domain-proof-design.md`). A domain belongs to one company at
  most. Public mailbox domains are refused. Domains match exactly: approving `acme.com` says nothing about `eu.acme.com`.
- **The ID token's address must be in one of that company's approved domains**, checked again when the person comes back.
- **The operator's address never signs in through a customer's provider**, and a customer cannot require it to.
- **Only an owner of the company's first workspace sets it up.** Any member can create a workspace and so own one. If that
  were enough, a member could swap in their own provider and sign in as the owner. The first workspace cannot be deleted
  while the company has approved domains. If its last person deletes their account, the approvals go with it.

A company that owns a domain can already read the mail sent there, and so any emailed link. Its provider gains no more.

## Flow

    /signin: work email -> POST /api/auth/sso/lookup -> {sso: true}, nothing more
             Continue   -> POST /api/auth/sso/start  -> discovery; state row; cookie; provider's address
    provider -> GET /api/auth/sso/callback?code&state
             -> state (once, 10 minutes, this browser) -> code + PKCE for tokens -> verify ID token
             -> domain, operator, suspension -> person, membership, session -> /app

- **State** is random and stored as a hash beside the hash of a cookie. It is deleted when it is first presented. The nonce
  and the PKCE verifier are derived from the cookie, so the database holds nothing that finishes a sign-in.
- **The ID token** must be signed with RS256 or ES256 by a key from the provider's JWKS. `iss`, `aud`, `azp`, `exp`, `iat`,
  `nbf` and `nonce` are checked, with 60 seconds of clock skew.
- **Requests to a provider** reuse the pinned fetching in `providers.py`: https on port 443, public addresses only, no
  redirects, bounded size, and six seconds in total. Eight may run at once, so slow providers cannot use up the server.
- **Redirects** go only to `/app`, or to `/signin#sso=<code>` with a code from a fixed list. The reason in detail goes to the
  company's audit log, not to the page.

## Verified addresses

`email_verified` must be `true`. Two providers need more thought:

- **Entra ID leaves the claim out**, and a tenant's administrator can give a user any address. A missing claim is accepted
  only when the issuer is one Entra tenant (`https://login.microsoftonline.com/<tenant id>/v2.0`), which that company
  configured, and the address is in that company's approved domains. Shared issuers (`common`, `organizations`, personal
  accounts) are refused. If the optional `xms_edov` claim says the domain is not verified, that is refused too.
- **Google has one issuer for everybody**, and a personal Google account can carry a work address. The `hd` claim, which only
  Workspace accounts have, must be one of the company's approved domains.

## People

- Someone new joins the company's first workspace as a viewer. The owner may choose member, never owner. The limit of 50
  people applies. Open invitations from the same company are accepted first and decide the role.
- Existing people keep their roles.
- **Someone removed from the company, or who left, is not added again.** Otherwise removal would last until their next
  sign-in. An owner invites them back. Only a hash of the address is kept, and it survives deleting the account.
- Sessions from single sign-on last 24 hours, not 30 days, so turning someone off at the provider takes effect within a
  day. Removing them on the Team page is immediate.

## Requiring it

- An owner can turn on **Require single sign-on** after one sign-in has worked with the current settings. Emailed links,
  including invitation and registration links, are then refused for the approved domains. Sessions already open there end
  within 24 hours. People at other domains, such as invited clients, still use emailed links.
- Changing the issuer, client ID or secret turns the requirement off until a sign-in works again.
- The operator can turn it off from the console, for example when a client secret has expired.
- While a company is suspended its single sign-on is off, and the requirement stays.

## Storage

`company_domains`, `company_sso` (the client secret sealed with `SIGNALOPS_SECRET_KEY`), `sso_states`, `sso_removed`. The
secret must be typed again when the issuer or client ID changes, or an owner could send the old one to a server of theirs.

## Limits

- Tested against a fake provider with generated keys, not against Okta, Entra ID or Google.
- No SCIM, SAML, single logout or groups. A person is matched by email address, not by the provider's subject.
- API keys keep working. They are not a person signing in.

## Rejected

- Trusting the domain of whoever registered: anyone with one mailbox at a company could then speak for all of it.
- Proving domains by DNS record: better at scale, and a later step. Built on 2027-01-02: `2027-01-02-domain-proof-design.md`.
