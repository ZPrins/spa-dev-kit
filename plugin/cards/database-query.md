---
name: database-query
paths: (Repository|Queries|Query|ReadModel|Reader|Store)\.cs$|\.sql$
---
Contract 05 — Performance (this file reads or writes the database):
- The recurring defect: loading the whole dataset to return one page. If one row costs the same as a
  hundred, it is this. Page, filter and sort in SQL.
- A query that "uses the index" can still read the whole table: a Sort under a LIMIT sorts every
  row. Judge by the plan of the SQL the code really sent, never by wall time on a small fixture.
- A list of values is ONE array parameter (`= ANY(@values)`), never a literal list built into the
  SQL text. Keep date bounds sargable: compare the column, do not wrap it in a function.
- No N+1: one query per page, not one per row.
- A whole-dataset computation must not cap rows at all; a display cap must never be silent.
- A cache key must distinguish every request whose response differs (the tenant included), and a
  cache hands out copies. Background work reads the database, never a cache.
- A speed claim carries a before and after on real data, taken on a quiet host. A small benchmark
  cannot rank two designs whose costs scale differently.
Full contract: docs/contracts/05-performance-and-scalability.md
