# Tasweya API

Tasweya (تسوية, Arabic for "settlement") takes payments through an external provider, then checks
that the provider actually paid the business the right amount.

## The problem

A customer pays QAR 125.50 online. Two days later the payment provider sends the business one bank
transfer covering hundreds of payments, minus fees, with a CSV file explaining it. Finance staff
often compare that file with the order system by hand. Underpayments, wrong fees and missing
payments are easy to overlook.

Tasweya compares every line automatically and gives staff a short list of differences to review:

| Difference | Meaning |
| --- | --- |
| `amount_mismatch` | The provider reported a different amount |
| `fee_mismatch` | The fee does not match the contract |
| `missing_settlement` | The payment is overdue and has not been paid to us |
| `duplicate` | The payment was listed more than once |
| `status_mismatch` | We never recorded the payment as successful |
| `unknown_reference` | The payment is not ours |

## How it works

```mermaid
flowchart LR
    Staff -->|REST + JWT| API[Tasweya API]
    API -->|create charge| Provider[Payment provider]
    Provider -->|signed webhook| API
    Provider -->|settlement CSV| Staff
    API --> DB[(PostgreSQL)]
```

1. An operator creates a payment. The API saves it and then calls the provider.
2. The provider reports success or failure with a signed webhook.
3. A successful payment is posted to a double-entry ledger.
4. An operator uploads the settlement file. Matching payments are settled and differences are listed.
5. Staff resolve each difference with a note. Auditors can check the full history.

The provider here is a small mock service in `mock_provider/`. No real money or customer data is used.

## Run it

You need [uv](https://docs.astral.sh/uv/). This uses SQLite, so there is no database to install.

```
cp .env.example .env
uv sync
uv run alembic upgrade head
uv run python -m scripts.seed
```

Start each service in its own terminal:

```
uv run uvicorn mock_provider.main:app --port 9000
uv run uvicorn app.main:app --port 8000
```

Then run the full story in a third terminal:

```
uv run python -m scripts.demo
```

```
3. Downloading the settlement file and uploading it for reconciliation
   3 payments settled
   amount_mismatch      expected   125.50  actual   120.50
   fee_mismatch         expected    17.00  actual    20.00
   duplicate            expected     0.00  actual  1500.00
   unknown_reference    expected        -  actual    75.00
   missing_settlement   expected    45.00  actual     0.00
```

Interactive API documentation is at http://127.0.0.1:8000/docs. Log in as `admin`, `operator` or
`auditor` with the demo passwords in `.env`.

To use PostgreSQL instead, copy `.env.example` to `.env` and run `docker compose up --build`.

## API

| Method and path | Purpose | Roles |
| --- | --- | --- |
| `POST /auth/token` | Log in | Public |
| `GET /users/me` | Show the current user | All |
| `POST /users` | Create a user | Admin |
| `POST /payments` | Create a payment (needs an `Idempotency-Key` header) | Admin, operator |
| `GET /payments`, `GET /payments/{id}` | View payments | All |
| `POST /webhooks/provider` | Receive provider events | Signed requests |
| `POST /reconciliation/batches` | Upload a settlement file | Admin, operator |
| `GET /reconciliation/batches/{id}` | View one result | All |
| `GET /reconciliation/exceptions` | List differences | All |
| `POST /reconciliation/exceptions/{id}/resolve` | Close a difference with a note | Admin, operator |
| `GET /ledger/trial-balance` | Check the books | All |
| `GET /audit`, `GET /audit/verify` | View and check the audit log | Admin, auditor |
| `GET /health/live`, `GET /health/ready` | Health checks | Public |

## Design decisions

- **Whole dirhams, not floats.** QAR 125.50 is stored as `12550`, so there are no rounding errors.
- **Safe retries.** Repeating an `Idempotency-Key` returns the same payment. The payment ID is also
  sent to the provider, which uses it to ignore repeated charges.
- **Save, then call.** The payment is committed before the provider is called, so a crash cannot
  leave a charge that the system knows nothing about.
- **Signed webhooks.** Each event has an HMAC-SHA256 signature and a timestamp. Old, altered or
  repeated events are not applied.
- **Double-entry ledger.** Every transaction must add up to zero before it is saved.
- **All-or-nothing files.** One invalid row rejects the whole settlement file and lists every error.
- **Tamper-evident audit log.** Each row includes the hash of the previous row, so editing or
  removing a row in the middle breaks the chain.

## Tests

```
uv run pytest --cov=app
```

Tests use an in-memory SQLite database. Set `TEST_DATABASE_URL` to an **empty** PostgreSQL database
to run them there, because the tests drop every table. GitHub Actions runs the linter, a migration
check and the tests on both databases.

## Importing old data

`uv run python -m scripts.import_legacy data/legacy_payments.csv` imports payments from an old
system's CSV export. Invalid rows go to `rejected_rows.csv` with a reason. Running it again does not
create duplicates.

## Limitations

- Only QAR is supported, and there are no refunds.
- Money received for unmatched rows is reported but not posted to a suspense account.
- Login attempts are recorded but not rate limited.
- The audit chain cannot detect removal of its newest rows, or a complete rewrite by someone with
  full database access. That needs a copy of the latest hash stored elsewhere.
- Settlement files are processed during the request. Very large files would need a background job.
