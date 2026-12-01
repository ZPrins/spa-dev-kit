---
name: api-endpoint
paths: (Controller|Endpoints?|Dto|Request|Response)\.cs$|/src/api/.*\.tsx?$
---
Contract 10 — API design (this file is part of the HTTP boundary):
- The committed OpenAPI document is the contract between backend and frontend. Every operation
  declares what it answers; regenerate the document and the TypeScript types in the same change.
- Respond with a DTO, never an entity. One casing policy; it does not rename dictionary keys.
- Errors are one problem-details shape from one handler, carrying the correlation id. The client
  reads fields, never matches on message text.
- "Not yours" answers exactly as "not found" (Contract 12).
- Every list is paged with a server-enforced maximum; the total comes from a count, and a capped
  read says so in the response.
- A breaking change (a removed or renamed field, a changed status code) is a VISIBLE change: it
  needs the owner's sign-off and a stated plan for existing clients.
- Handlers stay thin: bind, authorize, call the application layer, map the result.
- The frontend calls the API through the one typed client. No hand-written URL in a page.
Full contract: docs/contracts/10-api-design.md
