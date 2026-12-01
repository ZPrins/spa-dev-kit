---
name: ui-page
paths: /pages/(?!.*\.(test|spec)\.).*\.(tsx|jsx|css)$
---
Contract 08 — UI page design (this file is a route-level page):
- Root carries the shared shell class; the header is the shared `PageHeader` with a real one-sentence
  `description`; content sits in the shared content container. The page root declares NO padding,
  margin or max-width of its own.
- Open the reference page beside what you are building and copy it. When the contract is silent,
  the reference page is the answer.
- Compose controls from the shared UI library. No raw `<button>`, `<input>`, `<select>`, `<table>`
  or `role="dialog"`, and no restyling a primitive.
- Sections switch with the shared segmented control. No underline tabs.
- Grids: paging, sorting and filtering are server-side; filters live on the column headers; a filter
  leaves exactly the rows whose displayed cell matches; a cap is never silent.
- Colours come from theme tokens, defined for every theme. An undefined `var()` kills the whole
  declaration: that has shipped invisible white-on-white buttons.
- Nothing moves as you use the page: controls are disabled, never unmounted. Every first-load
  request is behind ONE hydration gate, and the gate settles on failure too.
- Every page has a designed empty state and error state. Measure geometry; do not eyeball it.
Full contract: docs/contracts/08-ui-page-design.md
