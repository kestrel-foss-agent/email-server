# Required compatibility acceptance matrix

The [private login lab](../lab/auth-imap/README.md) exercises inbound Postfix
delivery, Overnet sign-in, read-only IMAP and attachment retrieval in stock
Thunderbird for two SQLite mailboxes. The [retry lab](../lab/inbound-mta/real-postfix.md)
covers attachment recovery with SQLite and PostgreSQL. The full Internet paths
in the matrix still require deployment and broader interoperability tests.

| Path | Required checks |
| --- | --- |
| Ordinary client to Internet | Authenticated submission, TLS policy, SMTP envelope, MIME preservation, delivery status |
| Internet to ordinary client | Inbound SMTP acceptance, authoritative persistence, ordinary IMAP retrieval |
| Native to Internet | Sender/address mapping, mature MTA handoff, attachments and per-recipient outcomes |
| Internet to native | Address resolution, durable offline delivery, raw MIME and threading metadata |
| Native to native | Same email semantics, authenticated identity, durability and replay/idempotency behavior |
| All sending paths | To/Cc/Bcc separation, no Bcc leakage, recipient isolation, partial and transient failure |
| All storage paths | Exact raw bytes, transactional accept/outbox, quotas, crash/retry recovery, restore |
| All client paths | Multipart/alternative, Unicode, binary attachment, encoded filename, large-message limit |

Use local test peers and deterministic fixtures. Do not send real email from CI.
Success is observable end-to-end delivery and retrieval, not merely queue insertion.
