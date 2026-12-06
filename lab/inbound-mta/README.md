# Persistent intake and local Store delivery prototype

**Isolated synthetic prototype. No deployed mail service, authentication,
Internet SMTP listener or real mail.**
The Perl/Sendmail::PMilter intake and one-recipient delivery command implement the
identity boundary using the existing Perl Store, without another mailbox authority.
The disposable multi-user CI lab has passed real Postfix/Milter/pipe integration
with SQLite and PostgreSQL 15. The recovery test also uses Dovecot 2.4.5 to
read the delivered attachment from each Store before and after Postfix retries.
The [CI history](real-postfix.md#verified-ci) records the earlier component checks.

## Components and trust

The [standalone Postfix adapter](https://github.com/overnet-project/overnet-perl/tree/1754e857f8cd05eac050b1bda9a778bdeaa2ff71/adapter-postfix-perl)
owns the intake and delivery framing. This lab's `intake.pl` binds it to
`store-delivery.pl`, which opens the existing Store and supplies its
`receive_delivery` method as the adapter's backend. The adapter can be tested
or reused without importing this server. This does not alter the Postfix
configuration or the authority for mailbox storage.

CI pins the reviewed adapter merge. For the lab, check out that revision of
`overnet-perl` next to this repo or set
`OVERNET_POSTFIX_ADAPTER_DIR` to an explicit `adapter-postfix-perl` checkout.
Set `OVERNET_DOVECOT_ADAPTER_DIR` to the `adapter-dovecot` directory if using
a checkout other than the sibling `overnet-perl`. CI pins both adapters to one
Overnet Perl revision. The inbound image builds the standalone plugin, and the
authenticated Thunderbird image inherits that same binary.
The build takes it as a local BuildKit build context, not a download at
container runtime.

- `intake.pl init LEDGER` explicitly provisions a new, private SQLite intake
  ledger. It refuses to replace an existing file. Normal service/delivery never
  creates a missing ledger.
- `intake.pl serve LEDGER SOCKET ROUTE...` uses Sendmail::PMilter on a local Unix
  socket. The supported synthetic routes are fixed ASCII addresses. Unknown
  recipients are rejected before custody. The Milter must be the sole intake
  path and sole modifying filter; it strips every sender-supplied token header.
- At EOM it records a fresh 256-bit OS-random token, exact callback-boundary
  bytes, immutable recipient set and original timestamp in one serialized SQLite
  transaction with FULL synchronous commits. The token primary key detects
  collisions; bounded retries generate another token. It adds a token header
  only after commit. No queue ID, Message-ID, content hash or receipt timestamp
  participates in token allocation.
- `intake.pl deliver LEDGER CONFIG RECIPIENT` reads one bounded CRLF queue stream
  from stdin with an absolute deadline. It requires one valid token, its existing
  ledger binding, the same bytes and an authorized envelope recipient. It calls
  `store-delivery.pl`, which exposes only `receive_delivery`, then succeeds only
  after the helper exits successfully and supplies the exact success marker.
  Every other outcome exits 75, including unknown Store recipients. It never
  constructs bounces or treats exception strings as permanent delivery errors.
- The trusted JSON config selects `{"engine":"sqlite","path":"/absolute/mail.db"}`
  or `{"engine":"postgres","dsn":"...","schema":"..."}`. Routes/mailboxes must
  already exist; no account provisioning command is exposed to message input.

The ledger retains immutable intake evidence, not user mailbox membership. Store
remains authoritative for receipts, UIDs, timestamps and retrieved bytes. The
ledger deliberately has no deletion/pruning API; production retention, quotas,
backpressure and lifecycle management are unresolved.

This is a trusted local interface, not a defense against a local process that
can write its ledger/config/queue or invoke the helper directly. Keep code,
configuration, sockets and directories restricted to the intended service users.
The separate Postfix `mail_owner` and pipe execution user must satisfy Postfix's
normal privilege checks. Do not alias them or disable checks to run this lab.

## Precisely defined byte boundary

Postfix does not expose original SMTP-wire bytes through Milter callbacks. It
hides its own prepended Received field, uses LF in folded header values, strips
whitespace before header colons, and normally strips a leading value space.

The intake requires protocol 6's HDR_LEADSPC capability and header add/change
actions. It retains header field case and leading value whitespace, converts
callback folding LF to CRLF, appends the header separator, and retains body
callback bytes unchanged. This bounded callback representation is the message
stored in both the ledger and Store. It is **not a claim of original-wire or
complete Postfix queue-file preservation**.

Delivery removes exactly the first, Postfix-generated Received field and the one
intake token field, then requires byte-for-byte equality with the immutable
ledger message. Sender Received fields, Bcc and all other MIME bytes remain data
and cannot choose recipients. No whole-message parsing/reserialization occurs at
delivery. Legal but non-reconstructible inputs, including pre-colon whitespace,
or changes by subsequent filters, defer rather than
silently accepting altered bytes. The input is capped at 64 KiB of message plus
16 KiB of local transport headers; headers are also capped at 512 and recipients
at 32. Enforce Postfix's message/header limits before the Milter too.

## Required Postfix topology, not a tested deployment recipe

A real-engine harness must configure protocol 6, fail-closed Milter behavior,
explicit synthetic recipient maps, one recipient per pipe invocation,
`eol=\r\n`, and no pipe flags that insert or rewrite content (`B D F O R . >`).
Disable aliases, automatic BCC, canonical/masquerade rewrites, subsequent filters,
non-SMTP pickup/sendmail/postdrop ingress, and all Internet delivery transports.
A newly injected message must always traverse token-stripping intake. Merely
setting `non_smtpd_milters` does not prove that all privileged injection paths are
covered. Do not enable this prototype outside the bounded lab.

Ordinary queued retries, restart and partial-recipient delivery preserve the
persisted token. A new byte-identical intake receives a different token. A crash
before queue acceptance may leave an unused ledger row; it cannot acknowledge
Store custody. A lost Store acknowledgement is retried with the same token and
retains the original Store receipt. A lost SMTP final 250 followed by a **new
sender submission** can create another token and delivery; this is not exactly-once
Internet delivery.

Current Postfix `postsuper -r` documentation says administrative requeue bypasses
both Milter settings. Its pickup path also prepends another Received header,
which is outside this adapter's one-transport-header boundary. Administrative
requeue is therefore unsupported and must defer for operator review; the
CI lab has verified this negative behavior. It must not guess which sender headers to
strip or create a replacement token.
Reinjection through the designated SMTP intake is a new delivery. Never recover
metadata from sender headers or guess a lost ledger binding from a queue ID.

Source initialization uses a random epoch plus independent random tokens, not a
rollback-prone counter. Restoring a ledger without a token causes deferral, not
recreation. Restoring Store or a queue/ledger snapshot independently can roll back
custody and is **unsupported**. Random IDs do not repair database rollback. Keep
ledger and Store crash/backup procedures coordinated; process tests do not prove
power-loss durability. Source replacement needs explicit operator planning.

## Verified real-engine CI

The [separate disposable inbound lab](real-postfix.md) has passed actual
Postfix/Milter/pipe assertions for SQLite and PostgreSQL using the existing
real-MTA lab's isolation pattern. Its linked CI evidence covers ordinary retry,
restart, partial recipients, lost Store acknowledgements and fail-closed probes.
The restart case stops Postfix, terminates the lab Milter supervisor without
its shutdown handler, and checks that the controller reclaims the listener
before retrying the existing queue. The controller does not remove the socket
while any process still holds its persistent listener lock.
Local component fixtures alone do not establish these real-engine results.

## Local verification

Install the normal Perl dependencies, the standalone adapter and its CPAN
dependencies, and Python 3 for the test harness. The runtime intake is Perl;
it does not need Python, pymilter, or libmilter. No root filesystem or OS
service changes are necessary for the component tests.

```
source scripts/postfix-adapter-dir.sh
cpanm "$adapter_dir"
python3 -B lab/inbound-mta/test-intake.py
python3 -B lab/inbound-mta/test-pipe-wrapper.py
prove -Ilib t/inbound-mta-contract.t t/inbound.t t/inbound-recovery.t
```

After building the existing pinned Dovecot lab and plugin, run:

```
python3 lab/inbound-mta/test-readback.py \
  --prefix /path/to/dovecot-245/runtime --plugin-dir /path/to/imap-plugin
```

That check follows intake delivery into real SQLite Store, then retrieves exact
MIME bytes through standalone Dovecot IMAP pipes. It verifies partial-recipient
retry, changed queue ID, unchanged replay UIDs, a new byte-identical intake,
independent recipient mailboxes and readback after reconnect.

The component checks exercise durable SQLite intake and real Store calls, plus
callback behavior through the installed library. They also cover a partial
pipe write that must defer before calling Store, and insist on one stable
replacement queue ID across requeue scans. They are not proof of Postfix queue,
master or pipe exit mapping. A multi-user isolated VM or container is required
for the full Postfix checks; installation of a Docker client alone
cannot provide the missing privilege boundary.

Official references:
- https://www.postfix.org/MILTER_README.html
- https://www.postfix.org/pipe.8.html
- https://www.postfix.org/postsuper.1.html
- https://metacpan.org/dist/Sendmail-PMilter
