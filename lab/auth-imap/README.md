# Authenticated read-only IMAP lab

The disposable lab delivers different attachments to Alice and Bob through Postfix.
Each client asks the existing Overnet agent to authorize a fresh TLS key. Stock
Thunderbird then connects to Dovecot with TLS client authentication and uses its own
attachment API to read and save the file. The test checks the filename, subject,
and every decoded byte for each account.

Run the lab on a Linux Docker host with BuildKit from the repository root.
Check out `overnet-perl` alongside this repository, or point
`OVERNET_POSTFIX_ADAPTER_DIR` at its `adapter-postfix-perl` directory.
It also uses `adapter-dovecot` from the sibling checkout, or the directory
named by `OVERNET_DOVECOT_ADAPTER_DIR`. The authenticated lab checks and prints
the SHA-256 of the plugin at the configured Dovecot path before serving mail.

```sh
bash scripts/auth-imap-lab.sh
```

To run the inbound retry lab and the Thunderbird login lab together through
Burner, use the top-level Overnet workspace with both repositories in `repos/`
and install Burner's Perl dependencies first.

```sh
OVERNET_MAIL_ROOT="$PWD/repos/email-server" OVERNET_BURNER_LIFECYCLE_TIMEOUT=4800 \
  perl repos/overnet-burner/bin/overnet-burner run --runner rex-local-provider \
  --scenario repos/email-server/lab/auth-imap/burner.yml
```

The provider runs both scripts in order and fails if either exits unsuccessfully.
The timeout allows for cold Docker builds. In the run directory Burner prints,
inspect `report.json` for run status and the health command's stdout under
`logs/provider/` for each mail assertion. This scenario measures functional
correctness and launches zero load workers.

## Concurrent delivery

From the top-level workspace, run the separate SQLite delivery workload with
Docker and Burner. The worker opens four SMTP connections and sends 25 distinct
messages per sender, split evenly between Alice and Bob. Two authenticated
IMAP readers monitor their own inboxes during delivery and refresh once more
after the Postfix queue drains.

```sh
OVERNET_MAIL_ROOT="$PWD/repos/email-server" OVERNET_BURNER_LIFECYCLE_TIMEOUT=2400 \
  perl repos/overnet-burner/bin/overnet-burner run --runner rex-local-workers \
  --scenario repos/email-server/lab/auth-imap/concurrent.yml
```

The run directory contains `report.json` with these fields.

- `extensions.mail_delivery` with the sent and SMTP-accepted counts, unique
  accepted messages delivered in total and by inbox, accepted messages missing
  there, extra copies of an ID, copies seen in the wrong inbox, and unexpected
  copies with no matching acceptance. One wrong-inbox copy can also be missing
  from the intended inbox.
- `metrics.operations.imap_visibility.latency_ms` with the time from the SMTP
  client's final acceptance reply to the first IMAP search that saw the UID
  in the intended inbox. This includes the readers' polling delay. A message
  already visible at acceptance has zero measured latency.
- `run.verdict` with the result. The zero-error threshold requires 100 successful
  sends, exactly 50 correct deliveries per inbox, no extra copies, and an empty
  queue. Latency is recorded as a baseline without a time threshold.

For an automated pass/fail check, use `jq -e '.run.verdict == "performance_passed"'`
on the report. Burner records individual observations in `metrics.jsonl`.

## Lab environment

The image builds against the pinned Overnet Perl core and its upstream Nostr
dependency pin. Tests run with a private loopback interface and no host mounts.
Both Thunderbird profiles, their private keys, and the two lab certificate
authorities are generated for the run and discarded with the container.

## Sign-in and mailbox selection

1. An operator provisions the mapping from an Overnet public key to a mailbox.
   The client generates a P-256 TLS key and opens the issuer's Unix socket.
   The fixed IMAP scope is `imaps://localhost:19993`. The socket resides in a
   service-owned directory under a trusted parent. A client independently knows
   the scope and socket location.
2. The issuer sends a random 256-bit nonce. The client asks the agent for a
   kind 22242 sign-in event using the shared Overnet authentication exchange.
   The challenge is `imap-client-cert-v1:<nonce hex>:<SHA-256 hex of DER SubjectPublicKeyInfo>`.
   Both sides compute it independently. The agent's approval binds the local
   identity, enrollment program, service locator, scope, and sign-in action.
3. On that same connection the issuer accepts one response within 60 seconds.
   The shared core verifier checks the signature, scope and challenge. The
   issuer selects the mailbox from its public-key map, then signs the approved
   public key in a five-minute, client-auth-only certificate. The identity key
   and TLS private key stay with the client.
4. Dovecot requires TLS and a valid client certificate and offers SASL EXTERNAL.
   Its local user database assigns a distinct worker UID to each mailbox.
   The read-only Store helper opens the protected configuration for that UID.
   Postfix and Dovecot share the same SQLite Store.

The harness launches the real Perl agent with an inherited socket pair. Its lab
host displays the identity, program, service, access and certificate lifetime on
a separate private terminal. The test answers both yes and no. A yes grants an
exact policy for that one agent request. A normal enrollment client can use an already authorized
agent on `OVERNET_AUTH_SOCK` with `enrollment.py enroll NEW_CLIENT_DIRECTORY`.
The stock CLI daemon needs a trusted caller binding before it can sign for this
program. The fixture's inherited channel supplies that binding in the lab.

The server certificate and client-issuing CA are separate. Thunderbird trusts
the lab server CA and imports its short-lived client key into a fresh private NSS
profile. Certificate expiry bounds new logins. An already authenticated IMAP
connection can remain open until it disconnects. Interactive certificate import,
renewal, revocation, and remote enrollment are outside this private prototype.

The test uses a temporary Thunderbird add-on solely to drive the built-in message
and attachment APIs. Sign-in is handled by Thunderbird and Dovecot. This run
covers the two synthetic accounts, read-only INBOX and SQLite. The existing
inbound retry tests cover both SQLite and PostgreSQL.

The exchange uses the [Overnet authentication specification](https://github.com/overnet-project/spec/blob/main/docs/auth.md).
Dovecot documents the [TLS client certificate settings](https://doc.dovecot.org/2.4.5/core/config/ssl.html).
