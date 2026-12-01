# Blockchain-Based Blind Weight Verification for the Public Distribution System

Tracks individual rice bags from **Mandal Level Stock point (MLS, one per mandal) -> Fair Price Shop (FPS, a village or ward ration shop)**.
Each bag has one permanent QR code. The MLS records the gross weight at dispatch; the FPS independently records its own gross
weight without seeing the MLS weight or reconciliation report. The auditor alone can view MATCHED/FLAGGED results in the app.
An FPS operator can correct a receipt within 10 minutes; each correction is recorded as a new, auditable blockchain event.

> A flagged bag means *"the two measurements differ by more than the tolerance - verify further"*. It is never treated as proof of theft or fraud,
> and the blockchain does not verify physical weight; humans still weigh the bags.

**Stack:** Hyperledger Fabric 2.5 (test-network, JavaScript chaincode, Fabric CA, Gateway SDK) · Node.js gateway service ·
Python Flask + SQLAlchemy + Alembic · MySQL 8 · Bootstrap 5 + vanilla JS · jsQR browser scanner · Docker / WSL2.

## Quick start

Full instructions: **[docs/setup-guide.md](docs/setup-guide.md)** · design and data placement: **[docs/architecture.md](docs/architecture.md)**.

```bash
# Ubuntu (WSL2) - once; first cd to the extracted project folder under /mnt/<drive>/...
cd "/mnt/c/path/to/Blockchain PDS"  # replace with the actual WSL path; use /mnt/d/... if extracted on D:
ln -sfn "$PWD" ~/pds
bash ~/pds/fabric/scripts/install-fabric.sh
bash ~/pds/fabric/scripts/reset-fabric.sh        # network + channel + chaincode + identities
```
```powershell
# Windows PowerShell, from the extracted project root - once
python scripts\make_env.py
python -m venv backend\.venv ; backend\.venv\Scripts\pip install -r backend\requirements.txt
cd fabric-gateway ; npm install ; cd ..
docker compose up -d mysql
cd backend ; .venv\Scripts\flask --app wsgi db upgrade ; .venv\Scripts\flask --app wsgi seed ; cd ..

# every session
powershell -ExecutionPolicy Bypass -File scripts\start.ps1     # then open http://localhost:5000
```

Demo users (all six currently share `SEED_PASSWORD` from your `.env`): `admin`, `mls01.operator`, `mls02.operator`, `fps01.operator`, `fps02.operator`, `auditor1`. This shared-password arrangement is demo-only and is **not production-ready**. Separate account passwords and stronger authentication are future security requirements.

## Roles

| Role | Can do | Cannot do |
|---|---|---|
| Admin | create users/locations, register bags, QR labels, set tolerance, manage operations and record administrative corrections | view reconciliation reports; edit/delete receipt, dispatch or ledger history |
| MLS operator | see own MLS bags, scan, enter gross weight and dispatch; see own dispatch weight | view receipt weights or reconciliation reports; touch other MLS locations |
| FPS operator | see incoming bags, scan, enter own weight, confirm receipt, and correct it within 10 minutes | view MLS weights or reconciliation reports; touch other FPS bags |
| Auditor | read-only: all bags, weights, MATCHED/FLAGGED results, tx IDs, history, audit log and integrity checks | change anything |

## Where the pieces are

```
backend/            Flask app (models, services, routes, middleware, tests, migrations)
frontend/           templates + static (Bootstrap, jsQR vendored)
fabric-gateway/     Node.js Gateway SDK service + wallet (git-ignored keys)
fabric/chaincode/   pds-contract (JavaScript) + tests
fabric/scripts/     install / network / deploy / enrol / reset scripts (run in Ubuntu)
database/schema.sql MySQL schema snapshot       scripts/  env, reset, health check, e2e demo
docs/               architecture.md, setup-guide.md
```

## Tests (all run locally)

| Suite | Command | Result at last run |
|---|---|---|
| Backend: required scenarios, security, page rendering, reliability/recovery, dashboard counters, consignment tracking, bulk registration, privacy and RBAC | `cd backend ; .venv\Scripts\python -m pytest -q` | **162 passed** in the latest verified run (SQLite + in-memory fake ledger; includes MySQL concurrency tests) |
| Chaincode | `cd fabric\chaincode\pds-contract ; npm test` | **16 passed** (fake ledger stub, not a network) |
| Live Fabric via Gateway SDK | `cd fabric-gateway ; node src\smoke-test.js` | needs the running network; last run before the latest changes |
| Full scenario on the running stack (real Fabric) | `backend\.venv\Scripts\python scripts\e2e_demo.py --bag BAG-9001` | 23/23 checks (run on the latest code) |

The backend total is **162 tests**; this includes the 23 consignment tests and four MySQL concurrency tests. The four MySQL tests run only when the local MySQL test database is available.

There is **no automated real-Fabric test inside `pytest`**. Real-network behaviour (including a transaction whose commit status is
unknown) was verified by running scripts against the live network; see `docs/architecture.md` section 5b.

The complete live demonstration was verified locally on the running stack:

`50.5 kg dispatch -> 47.5 kg receipt -> 3.000 kg difference -> FLAGGED`

The end-to-end checks also verify QR generation, blind FPS access before receipt,
location authorization, duplicate-operation rejection, Fabric history, commitment
integrity, and the hash-chained audit log.

## Local verification status

The application is implemented and tested against the project requirements:

- Flask authentication, role-based access control, and location scoping
- Server-enforced blind weight verification for FPS operators
- MySQL persistence with Alembic migrations
- Hyperledger Fabric test-network integration through the official Gateway SDK
- JavaScript chaincode with identity, state-transition, and replay checks
- QR generation and browser scanning
- Admin configuration, corrections, reports, and auditor integrity checks
- Consignment list and tracking dashboards with role-scoped bag counts and reconciliation summaries

See [docs/setup-guide.md](docs/setup-guide.md) for the complete Windows,
WSL2, Docker, Fabric, database, and application startup procedure.

## Create a submission ZIP

From the project root, run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\package-submission.ps1
```

The script writes `Blockchain PDS-submission.zip` next to the project folder. It includes the source, documentation, lockfiles, and `.env.example`, while excluding `.env`, Fabric wallet credentials, virtual environments, `node_modules`, and local caches. Do not zip the working folder manually. Your instructor will need the prerequisites and setup steps in [docs/setup-guide.md](docs/setup-guide.md); the Fabric test-network is installed separately in WSL2.

## Security notes

Never commit `.env` or `fabric-gateway/wallet/` (both git-ignored). Demo passwords and the Fabric test-network are for development only.
See the security and limitation sections in [docs/architecture.md](docs/architecture.md).
