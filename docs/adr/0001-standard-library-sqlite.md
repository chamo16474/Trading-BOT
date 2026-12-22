# ADR-0001: Use the standard library's sqlite3, not SQLAlchemy

**Status:** Proposed; implemented and awaiting the owner's review
**Date:** 2026-12-22
**Deciders:** Owner

## Context
The architecture fixes SQLite and gives the full schema as SQL. It mentions SQLAlchemy only in an import rule.
One process writes, and order rows must be committed before a network call.

## Decision
Use `sqlite3` with plain SQL and numbered migration files.

## Options considered

| | `sqlite3` | SQLAlchemy with Alembic |
|---|---|---|
| Complexity | Low: the schema is the SQL in the specification | Medium: the schema is repeated as models |
| Transactions | Explicit `BEGIN IMMEDIATE` | Managed by sessions, easier to misread |
| Dependencies | None | Two more to pin and scan |
| Move to PostgreSQL | Rewrite `persistence/` | Mostly configuration |

## Trade-offs
Commit order is a safety property here, so visible transactions matter more than portability.

## Consequences
- The schema and the document can be compared line by line.
- Moving to PostgreSQL would mean rewriting one package.
- Phase 5 must run database calls so that they do not block the event loop for long.
