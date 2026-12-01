# Architecture

**Project:** Blockchain-based blind weight verification and dispatch-receipt reconciliation for PDS rice bags (MLS -> FPS)
**Status:** implemented and tested locally (Hyperledger Fabric 2.5.16 test-network)

## 1. Components

```
 Browser (Bootstrap 5 + vanilla JS, jsQR scanner)
        |  HTTP, session cookie, CSRF token
        v
 Flask backend (Python)  --SQLAlchemy-->  MySQL 8  (exact weights, users, audit log)
        |  HTTP + API key (127.0.0.1 only)
        v
 Node.js Fabric Gateway service (@hyperledger/fabric-gateway)
        |  gRPC + TLS, signs as the operator's Fabric identity
        v
 Hyperledger Fabric test-network:  Org1 (MLS/admin)  Org2 (FPS/auditor)  orderer  3 CAs
        channel: pdschannel     chaincode: pds (JavaScript, fabric-contract-api)
```

| Folder | Purpose |
|---|---|
| `backend/` | Flask app: models, services (business rules), routes, middleware, tests, Alembic migrations |
| `frontend/` | Jinja templates + static CSS/JS (Bootstrap and jsQR vendored, no CDN) |
| `fabric-gateway/` | Thin REST wrapper over the official Gateway SDK; wallet of enrolled identities |
| `fabric/chaincode/pds-contract/` | Smart contract and its unit tests |
| `fabric/scripts/` | Install/start/deploy/enrol scripts around the official `test-network` |
| `database/` | `schema.sql` snapshot (generated) |

The Fabric runtime itself (binaries, docker images, test-network) lives in `~/fabric` inside Ubuntu/WSL2.
The project source stays on `C:` and is reachable from Ubuntu as `~/pds`.

## 2. Fabric design

* **Organisations:** `Org1MSP` represents the MLS side (and the system admin identity), `Org2MSP` the FPS side (and the auditor identity).
* **Identities:** issued by Fabric CA with certificate attributes `pds.role` (`admin|mls|fps|auditor`) and `pds.location` (`MLS-01`, `FPS-01`, ...). One identity per location (e.g. `mls01op`) is shared by that location's users; the Flask backend decides *which* identity a logged-in user signs with.
* **Endorsement:** default channel policy (majority of orgs) - every transaction is endorsed by both organisations' peers.
* **Chaincode functions:** `RegisterBag`, `DispatchBag`, `ReceiveBag`, `RecordReconciliation`, `RecordCorrection`, `GrantRole`, `RevokeRole`, `GetBagStatus`, `GetTransactionHistory`, `GetRole`.
* **Access control inside the chaincode** (not just in Flask):
  * the caller's `pds.role` attribute must be allowed for the function, and valid for the caller's MSP (`mls`/`admin` only on Org1MSP, `fps` only on Org2MSP);
  * `DispatchBag` requires `pds.location` = the bag's origin MLS; `ReceiveBag` requires `pds.location` = the bag's destination FPS;
  * reads (`GetBagStatus`, `GetTransactionHistory`) are limited to the operator's own bags; admin/auditor read everything;
  * identities can be revoked on the ledger with `RevokeRole`.
* **Block size:** the orderer is configured for **50 transactions per block** (`BatchSize.MaxMessageCount: 50`, set by `fabric/scripts/configure-batch.sh` before the channel is created).
  A block is cut when 50 transactions are waiting **or** after `BatchTimeout` (5 s) - so when users submit one at a time, a block holds fewer than 50 and
  each action waits up to 5 s to commit. `node fabric-gateway/src/batch-test.js 50` submits 50 at once and shows them landing in a single block.
  Override with `BATCH_COUNT` / `BATCH_TIMEOUT` env vars when running `network-up.sh`.
  The admin bulk-registration endpoint preserves the write-ahead saga but submits independent `RegisterBag` proposals concurrently,
  bounded to eight workers, then settles every result before responding. Fabric confirmation is still required for each bag;
  unknown outcomes remain pending and use the existing recovery path.
* **State machine:** `REGISTERED -> IN_TRANSIT -> RECEIVED -> MATCHED | FLAGGED`. An FPS may append a receipt amendment within 10 minutes of the original receipt; the ledger returns the bag to `RECEIVED` until the updated reconciliation is recorded.
* **Duplicate / replay protection:** every write carries a unique `requestId`, stored on the ledger; reuse is rejected.
* **Tamper evidence:** history is the Fabric blockchain itself (hash-linked blocks, endorsed by both orgs). `GetTransactionHistory` returns every state of a bag with its transaction ID and is restricted by chaincode to the auditor. Nobody - including the admin - can edit past blocks; FPS receipt amendments are new transactions, not overwrites.

## 3. What is stored where

| Data | MySQL (off-chain) | Fabric ledger (on-chain) |
|---|---|---|
| Bag ID, commodity, consignment, origin MLS, destination FPS | yes | yes |
| Bag lifecycle status | yes | yes |
| **Exact dispatch weight (kg)** | **yes** (access-controlled) | **no** |
| **Exact receiving weight (kg)** | **yes** (access-controlled) | **no** |
| **Random salt per weight** (128-bit) | **yes** (never exposed by any API) | **no** |
| **Commitment** = SHA-256 of (bag ID, weight to 3 decimals, salt), for dispatch and for receipt | yes | **yes** |
| Receipt amendment weights and salts | yes (append-only amendment records) | no |
| Receipt amendment commitments and prior-commitment links | yes | **yes** |
| Reconciliation result (`MATCHED`/`FLAGGED`), difference, tolerance used | yes | yes |
| Transaction IDs, block numbers, who/when | yes | yes |
| Role grants / revocations, admin corrections (text) | yes | yes |
| Users, password hashes (scrypt), sessions, locations | yes | no |
| Application audit log (hash-chained rows) | yes | no |

Why: a permissioned ledger is visible to all peers of the channel, so putting exact weights on it would reveal them.
A salted commitment hides a weight but still **binds** it to the ledger. The web app only returns reconciliation
reports to auditors; however, reconciliation values and transaction arguments are still visible to channel peers
who can inspect Fabric blocks. Hiding those from a peer requires a private-data collection or encrypted payloads.

### What the blockchain proves - and what it does not

* It proves **who recorded what, when, in what order**, and that the records were **not altered afterwards**
  (the *Verify against blockchain* button recomputes every commitment from MySQL and compares it with the ledger).
* It does **not** prove that a physical weighing was accurate. Scales, operators and transport are still human.
  A flagged bag is a quantity difference that needs further verification - never an automatic finding of theft or fraud.
* Trust assumption: the Flask backend computes the difference (it is the only component that holds both weights before
  they are revealed). The chaincode checks that the claimed result is consistent with the claimed difference/tolerance
  and that the bag is in the right state, but it cannot recompute the difference from hidden values. The integrity
  check lets an auditor re-derive it independently.

## 4. Blind verification - how it is enforced

The restriction is in the **server**, in layers:

1. `services/access.py` - the only way to load a weight row is `visible_dispatch / visible_receipt / visible_reconciliation`.
   FPS users can load only their own receipt weight; MLS users can load only their own dispatch weight; only auditors can load either side and the reconciliation.
2. `models/bag.py` has **no ORM relationship** from `Bag` to the weight tables, so a template or API cannot lazy-load a weight by accident.
3. `services/serializers.py` builds every API/page view from the `visible_*` results. FPS responses never include MLS weights, differences or reconciliation results; lifecycle status is shown as `RECEIVED`.
4. FPS dashboards and consignment views show only their own receipt data. The discrepancy report and integrity/history endpoints are auditor-only.
5. Row-level scoping everywhere (`access.bags_query_for`, `Bag.mls_id/fps_id` filters) - another location's bags are returned as *404*.
6. Privacy and RBAC tests scan FPS API responses, dashboards and consignment views for reconciliation leaks.

## 5. Request flows

MySQL and Fabric cannot be one atomic transaction, so every bag write (register, dispatch, receive, amendment, reconciliation) is a **write-ahead
saga** in `services/workflow.py`:

1. **Intent (one MySQL commit):** authenticate -> role/location check -> validate -> lock the bag row -> save the record (its `tx_id` stays empty)
   and a `blockchain_transactions` row with status `PENDING`. A crash after this point loses nothing.
2. **Send** the transaction as the operator's Fabric identity and get its **verified** outcome (`ledger.submit_tx`).
3. **Settle (one MySQL commit)**, idempotent:
   * `COMMITTED` (ledger said VALID) -> fill in `tx_id`/block, advance the bag state, audit-log.
     For a receipt this **also creates the reconciliation row in the same commit**, so a bag can no longer be left in `RECEIVED`.
     For an amendment, the original receipt stays immutable; a new salted commitment is written to Fabric and its previous commitment is linked in ledger history. The backend then recalculates reconciliation and records the new result as a separate transaction.
   * `FAILED` (rejected at endorsement or invalidated at commit - certainly not on the ledger) -> the intended record is removed again.
   * `UNKNOWN` (timeout / lost connection: the commit status was never seen) -> **nothing is rolled back and nothing is resent.**
     The record stays `PENDING`, the API answers **202 `PENDING_CONFIRMATION`** (never "success"), and further actions on that bag are refused with 409.

**Resolving unknown outcomes** (`resolve_pending`): runs automatically when the bag is viewed, before the next write on it, and from the admin
button / `POST /api/admin/bags/<id>/resolve-pending`. It asks the ledger, first by transaction id (`/tx-status`, which reads the peer's `qscc`
system chaincode: VALID / INVALID / NOT_FOUND) and, if the id was never received, by comparing the **on-chain bag state** with the saved record
(the weight commitment is unique per attempt). Confirmed -> completed; INVALID -> undone; not on the ledger -> stays pending.
Only an administrator can **abandon** a pending operation, and only if it is older than `PENDING_ABANDON_MINUTES` (default 15) *and* the ledger
positively does not have it. Delayed block commits are absorbed by a short poll (`LEDGER_CONFIRM_POLLS` x `LEDGER_CONFIRM_INTERVAL`) before an
operation is reported as pending.

**Receipt correction:** an FPS can append corrections for 10 minutes from the original confirmed receipt (`receipt_records.received_at`).
The backend and chaincode both enforce the deadline. Failed submissions do not replace the current receipt; confirmed amendments
retain their own weight, salt and commitment in append-only MySQL rows, while Fabric records each new commitment and its predecessor.
The reconciliation is recomputed using the original tolerance and written to Fabric again. Result fields remain hidden from non-auditors in the app.

**Reconciliation on-chain write** (`RecordReconciliation`) follows the same pattern; `POST /api/admin/bags/<id>/retry-chain-sync` is idempotent:
it rebuilds a missing reconciliation row from the current confirmed receipt and original tolerance, checks the ledger for a result that is
already there, and otherwise writes it once.

Other writes (`GrantRole`, `RecordCorrection`) use the simpler path: on an unknown outcome the local change is not saved and a `PENDING`
transaction row is kept, with an error telling the user the outcome is unknown.

### 5b. How this was verified
* Unit tests use an in-memory **fake** ledger that models on-chain state and the outcome cases (`backend/tests/test_reliability.py`).
* Against the **real Fabric network**: a second gateway with a 300 ms commit wait (`COMMIT_STATUS_TIMEOUT_MS`, default 60 000) produces genuine
  "unknown" outcomes for register, dispatch, receive and reconciliation; each was then completed from the ledger. The decoded blocks show exactly one
  transaction per operation (no duplicates).
* `audit_chain_head` (below) was tested with 40 concurrent requests against real MySQL.

**Audit chain:** `audit_chain_head` is a single row holding the newest entry hash. `audit.log()` locks it (`SELECT ... FOR UPDATE`) before reading the
previous hash, so concurrent requests queue instead of sharing a `prev_hash`. Entry format and hash calculation are unchanged.
Lock order everywhere is bag row -> `blockchain_transactions` row -> audit head, so `audit.log()` must be the last thing before a commit.

**QR scan:** QR = `http://<PUBLIC_BASE_URL>/b/BAG-0001` (nothing else). Not logged in -> `/login?next=...` -> back to the bag. The same URL renders the
dispatch form for the right MLS operator, the blind receipt form for the right FPS operator, the read-only audit report for the auditor.

## 6. Security controls

* Passwords: scrypt with per-password salt; policy (>=10 chars, upper/lower/digit); lock for 15 min after 5 failures; constant-ish time for unknown users.
* Sessions: Flask-Login, HttpOnly + SameSite=Lax cookies, `session_protection=strong`, 30 min lifetime, session cleared on login (fixation), disabled users logged out immediately.
* CSRF: Flask-WTF on all POST/PUT/PATCH (token in a meta tag, sent as `X-CSRFToken`).
* CSP: `script-src 'self'; style-src 'self'` - no inline scripts or styles; `X-Frame-Options: DENY`; `no-store` caching.
* SQL injection: SQLAlchemy parameterised queries only; inputs validated (bag-ID regex, weight parser with Decimal, length limits).
* Open redirect: `next` accepts only same-site relative paths.
* Gateway: bound to 127.0.0.1, API key (timing-safe compare), function whitelist, wallet private keys never leave the machine and are git-ignored.
* Audit: every login, view, denial, rejection, admin action and ledger error is written to `audit_logs`; entries are hash-chained so edits/deletions are detectable.

## 6b. Shop identity privacy

Every MLS and FPS has three identifiers:

| Field | Example | Who sees it |
|---|---|---|
| `shop_code` | `FPS-6SCHX` | Random (CSPRNG), unique, permanent. The only identifier of the *other* party an MLS operator sees. |
| `name`, `village` (FPS), `mandal`, `district` | Fair Price Shop 0123 - Avanthipuram; Avanthipuram, Miryalaguda mandal, Nalgonda | Admin and auditor; an operator only for their **own** shop. |

Hierarchy: District -> Mandal -> Village/ward. An MLS (Mandal Level Stock point) serves one mandal; an FPS is a ration shop in a village or ward and is normally supplied by the MLS point of its own mandal.
| `code` (ledger ID) | `FPS-01` | Admin and auditor. Used in Fabric certificates (`pds.location`) and chaincode checks; never shown to operators. |

What each role receives is decided in `services/serializers.py::bag_view`, an allow-list per role: fields an operator may not see are never put in the response, so no page, JSON call or browser tool can reveal them.

* **MLS** sees its own shop and a neutral consignment reference (`CNS-...`). It does not see the FPS shop code, name, district, ledger ID or FPS operator, even after receipt.
* **FPS** sees its own shop and the neutral consignment reference. It sees nothing about the origin MLS (no name, district, shop code or ledger ID) and, after its receipt is confirmed, the dispatch weight without the dispatcher's identity.
* **Admin** manages the directory (`/admin/locations`); shop codes are generated server-side and cannot be set or changed by a client. **Auditor** has the same directory read-only.
* `/consignments` and `/consignments/<reference>` provide read-only consignment tracking. Admin and auditor receive the complete mapping and reconciliation view; MLS and FPS receive SQL-scoped consignments and role-filtered bag data.
* A bag at another location is rejected with exactly the same 404 as a bag that does not exist, for reads and for dispatch/receive, so bag IDs cannot be probed. Ledger error text is scrubbed of ledger IDs for operators.
* QR codes contain only the bag URL, and printed labels show only the bag ID and commodity.
* Names, districts and shop codes are never sent to Fabric. New bags get a random consignment ID (`CONS-XXXXXXXX`) with no route in it.

Limitations:

* **The shop code is permanent** for administrative identity and is shown only for the operator's own shop. Neither operator can correlate bags by the other party's shop code. The consignment reference groups the bags of one consignment only.
* **Geography can reveal the source.** Because an FPS is normally supplied by its own mandal's MLS point, an FPS operator who knows their mandal can guess the source even though the app never shows it. Hiding the origin only adds protection where stock can come from MLS points in other mandals.
* The privacy applies to the web application. Anyone with MySQL, gateway-key, Fabric-wallet or peer access sees ledger IDs and routes. Operators must not be given those.
* **History on the ledger is not rewritten.** Bags registered before this feature carry consignment IDs that include ledger IDs (e.g. `CONS-20261104-MLS-01-FPS-01`). Those are no longer shown to operators, but they remain in the Fabric blocks.
* Information outside the system (paperwork, vehicle routes, people talking) is out of scope.
* **All six demo accounts currently share one password** from `SEED_PASSWORD`, including the admin and auditor accounts. This shared-password arrangement is for local demonstration only and is not production-ready. Separate account passwords, password rotation, and stronger authentication are future security requirements.

## 7. Known limitations (prototype)

* Fabric `test-network` is a single-machine development network (one peer per org, solo-like ordering via Raft single node, test passwords).
* One shared Fabric identity per location; disabling an individual web user does not revoke the shared Fabric certificate.
* The Flask development server is used; use Gunicorn/Waitress behind HTTPS for anything real. Browser camera scanning on a phone requires HTTPS.
* MySQL is the system of record for exact weights - an attacker with direct DB access can alter weights, but cannot do so *undetected*
  (commitments on the ledger and the audit-log hash chain expose it).
