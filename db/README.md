# db/

Everything the database needs that is not application code.

| Path | What | Used by |
|------|------|---------|
| `init/` | One-time setup when the Postgres volume is created (extensions) | `db` service, mounted at `/docker-entrypoint-initdb.d` |
| `migrations/` | Numbered schema migrations (from build-plan phase 1) | API at startup; copied into the backend image |

The database itself runs in Docker (`pgvector/pgvector:pg17`); its data lives in the
`pgdata` volume, not in this folder. `make unsetup ARGS=--volumes` deletes it.
