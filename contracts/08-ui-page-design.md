# Contract 08 — UI page design

This contract is the page design language of the single-page app: one page shape, one control
vocabulary, one set of colour tokens, one set of grid, dialog and loading rules. It applies to every
route-level page under `frontend/src/pages/`, new or edited. Read it before adding, restyling or
reviewing a page or a dialog, and whenever a page looks unlike the rest of the app.

**The reference page.** One existing page is nominated as the reference. Every number in this
contract is taken from it, and when this contract is silent you **MUST** copy what the reference page
does instead of inventing an answer. Open its `.tsx` and `.css` beside whatever you are building. The
numbers below (radii, paddings, font sizes, the geometry pins) are one working set; an adopting team
replaces them with its own reference page's numbers once, and from then on they are fixed.

## 1. Why this exists

An app whose pages are each designed from scratch reads as several products. In one app, before its
pages were brought onto one shape, the same page title started at eight different positions and page
padding ranged from `1rem` to `20px 24px 48px` to nothing. After the clean-up, pages added later
drifted straight back, because the rule lived in a plan document nobody read before writing a
screen.

A new page is a copy of the rule, not a ninth opinion. This matters most with coding agents: a page
written from scratch by an agent will be plausible, tidy and unlike every other page in the app,
unless the rule arrives before the first line.

## 2. The page skeleton

```tsx
import { PageHeader } from '../../components/PageHeader';
import { Button } from '../../shared/ui';

return (
  <div className="page-shell orders-page">
    <PageHeader
      title="Orders"
      description="Every order placed in the selected period, with its fulfilment status."
    >
      <Button variant="primary" onClick={createOrder}>New order</Button>
    </PageHeader>

    <section className="page-content">
      …
    </section>
  </div>
);
```

- The root element **MUST** carry the shared shell class (`page-shell`). A page-specific class may
  sit beside it for page-only rules; it **MUST NOT** re-declare padding, margin, `max-width`,
  background, border or radius. The shell owns those (for example `margin: 0; padding: 1.25rem;
  background: var(--background-color)`).
- The header **MUST** be the shared `<PageHeader>`. A page that needs an extra control beside the
  title (a saved-views menu) uses the header's own documented parts. No hand-rolled `<h1>` plus
  toolbar.
- Content **MUST** sit in one or more `page-content` containers (card surface, 1px border, 12px
  radius, 1rem padding). A page built from several cards gives each one the class.
- A layout class (a grid or flex layout) and `page-content` **MUST NOT** share one element. Lesson:
  combining them clipped panels to nothing. The surface and the layout are separate elements.
- **No page-level breadcrumb** when the app's navigation already shows where the user is.
- **No `max-width` with `margin: 0 auto` on the shell.** Auto-centring makes the left gutter depend
  on the window width, which defeats the fixed origin every page shares.

*Enforce with:* a source check over every page the router renders (take the population from the
router, not from the folder) that fails a page with no shell class, no `PageHeader`, no
`page-content`, a breadcrumb, or a shell rule that auto-centres. Pages already off the shape go on a
named list that may only shrink.

### 2.1 The acceptance test: measure, do not eyeball

At a fixed viewport with the standard navigation, the shell and the header **MUST** start at the
same coordinates on every page. For example, at 1680×950 with a 220px sidebar and a 120px top bar:
shell at x=220, y=120; header at x=240, y=140.

- A page that misses the pin has an inset of its own. Remove that inset; **never** add a
  compensating offset.
- Measure the rendered DOM (`getBoundingClientRect()` in a real browser). Reading the CSS is not
  verification (Contract 04): two rules that each look right can sum to a 12px shift.

*Enforce with:* a browser-mode test (Playwright, or Vitest in Chromium) that loads each route and
asserts the two rectangles. Until that exists for every route, keep a script that prints them and
run it by hand for each new page.

## 3. The control vocabulary

Compose every control from the shared UI library in `frontend/src/shared/ui/` (`Button`, `Input`,
`Select`, `Textarea`, `Table`, `Dialog`, `SegmentedControl`, …).

- A page **MUST NOT** hand-roll a control the library has, and **MUST NOT** restyle one.
- The table below is the primitives' specification. A primitive that renders differently is a defect
  in the primitive, never a reason for a page rule.
- A page that needs a control the library lacks **MUST** add it to the library first.
- While old pages are being converted, a primitive may carry a page's legacy classes so that the page
  looks exactly as it did. A new page never does.

| Element | Rule |
|---|---|
| Radius | 12px cards, 10px table wrap, 8px buttons, inputs and toggles, 6px chips |
| Button | `padding: 7px 14px`, `font-size: 0.85rem`, `1px solid var(--border-color)`, and a soft neutral fill a shade off the card (`color-mix(in srgb, var(--text-primary) 7%, var(--card-background))`). Never the card's own colour: a button the colour of its background reads as a wireframe |
| Primary button | `background` and `border-color: var(--primary-color)`, `color: var(--btn-primary-text)`, `font-weight: 600` |
| Disabled | `opacity: 0.45; cursor: default`. **Disabled, not unmounted** (§7) |
| Segmented control | One `inline-flex` bordered group, `overflow: hidden`, children divided by `border-right`; the active child filled `--primary-color` with `--btn-primary-text` |
| Search | A `flex` row: `input[type=search]`, a submit and a clear. It commits on the button or Enter only, never per keystroke |
| Card | `var(--card-background)`, `1px solid var(--border-color)`, 12px radius, `box-shadow: 0 1px 3px var(--shadow-color)`, `padding: 14px 16px` |
| Error strip | `--error-bg` / `--error-text`, 8px radius, `role="alert"`, with a Dismiss |
| Body text | 0.85rem controls, 0.83rem grid, 0.78rem status and notes |

Text on a primary fill comes from its own token (`--btn-primary-text`), never a literal `#fff`.
Lesson: with white hard-coded, a high-contrast theme whose primary colour is yellow showed white
text on yellow.

*Enforce with:* an ESLint `no-restricted-syntax` rule that makes a raw `<button>`, `<input>`,
`<select>`, `<textarea>`, `<table>` or `role="dialog"` an error everywhere outside the library and
tests. Files that had one when the rule arrived go on a legacy list that only shrinks; a change that
converts a file deletes its line in the same change. A parity test per primitive, rendered in every
theme, holds the table above.

### 3.1 Section navigation

- A page's sections, and switches between views of the same data, **MUST** use the shared segmented
  control: a joined row of buttons with the selected one filled.
- **No underline tabs.** One control for "pick one of these few views" across the whole app,
  settings pages included. Lesson: underline tabs were approved from a mock-up and rejected once
  seen on real pages beside the segmented controls already in use; two mechanisms for one job read
  as two apps.
- Switching a section **MUST NOT** move the header or the controls above it (§7). If each section
  loads its own data, the section is a hydration scope (§8).

### 3.2 Filters and search

- **Column filters belong on the column headers** (a filter menu in the `<th>`), not in a filter bar
  above the table. A filter bar duplicates the headers and drifts from them.
- Free-text search stays a search box, and it commits on the button or Enter. Searching per
  keystroke issues a server query per character against a paged, server-filtered grid.
- **A filter or search MUST leave exactly the rows whose displayed cell matches**, on every column,
  including a column whose value is looked up from another table instead of stored on the row.
  Lesson: a "Country = NZ" filter kept rows showing other countries, because the filter resolved
  through the row's key while the cell was filled by a different lookup. Derive filter membership
  from the same resolver that fills the cell.
- An active filter **MUST** be visible on its header, and there **MUST** be one obvious way to clear
  all filters.

## 4. Grids

- The scroll container is the **wrap** (`overflow: auto`, `scrollbar-gutter: stable`, bordered, 10px
  radius). The sticky `thead` sticks to *its* top edge, not the page's.
- `thead th`: `--table-header-bg` / `--table-header-text`, left-aligned, `padding: 9px 10px`,
  weight 600.
- `tbody td`: `padding: 8px 10px`, `border-top: 1px solid var(--table-border)`, even rows
  `--table-stripe`, hover `--table-row-hover`.
- Numeric columns are right-aligned with `font-variant-numeric: tabular-nums`.
- **Paging, sorting and filtering MUST be server-side**, through the one shared pagination
  component and the one shared server-table hook. Sorting a page on the client sorts the page, not
  the data, and looks right until page 2.
- **A cap MUST surface.** If a read can return less than was asked, the response says so and the
  page shows it (Contract 05). A silent cap is indistinguishable from the end of the data.
- **Every page-size option MUST be honoured by the server.** Lesson: a grid offered 5,000 rows per
  page while the server clamped to 500 and the footer read "Showing 1–554 of 554". Fix the cap or
  the options; never paper over the mismatch with another control.
- **Selection.** The header tick selects the rows on the current page, and nothing else. For bulk
  work the user chooses a page size, ticks the header, and acts. The grid **SHOULD NOT** add a
  separate "select all N" control; a second selection mechanism is noise when the page size is
  real. The count of selected rows is shown next to the bulk actions, and bulk actions are rendered
  and disabled when nothing is selected (§7).
- **Column chooser.** A grid with more than a handful of columns has a column chooser. It **SHOULD**
  offer every field that can be inferred from the row: the row's stored fields and the attributes of
  the records its keys point to (an order row can show its customer's region). Lesson: a page
  grouped rows by a field the grid could not display, so users could not see why lines did not
  group; a field the page's logic uses but the grid cannot show reads as a bug. Every column the
  chooser offers sorts and filters under the parity rule of §3.2.
- A grid **MUST** refuse a column id it does not know instead of rendering an empty column: a saved
  view that names a removed column should fail visibly in a test, not quietly on a user's screen.

*Enforce with:* review against every point above for a new or edited grid; a post-deploy sweep that
opens each grid and asserts that every offered column renders, sorts and filters.

## 5. Colour and status

### 5.1 Tokens

- Page CSS **MUST** use the theme tokens (`--card-background`, `--border-color`, `--text-primary`,
  `--text-secondary`, `--primary-color`, `--table-*`, `--error-*`, `--success-text`, …) defined in
  the one theme stylesheet. **No raw hex, `rgb()` or named colour for a themed surface.**
- **A token MUST be defined for every theme in the change that introduces it.** An undefined `var()`
  invalidates the whole declaration: `background: var(--nope)` silently falls back to transparent
  while a sibling `color: #fff` sticks. Lesson: that shipped white-on-white buttons, present,
  clickable and invisible, on two pages.
- A new token is a change to the design language. Prefer an existing token; add one only with the
  same care as a new primitive.
- Tokens scoped to one page (a map's or a chart's own palette) **MUST NOT** be used on a general
  page; they are usually defined for one theme only.

*Enforce with:* a unit test that parses the stylesheets and asserts every `var(--x)` resolves to a
token defined in every theme; a count of raw colour literals in page CSS that may only fall. (If
the count is taken with a regular expression, an issue reference (a hash followed by digits) in a
CSS comment matches a hex colour. Keep them out of CSS comments.)

### 5.2 Status colours

- Status colours are tokens with fixed meanings: error (red), warning (amber), success (green),
  neutral. A page **MUST NOT** pick its own red.
- **Colour is never the only signal.** A status has a word or an icon as well.
- A destructive action is solid red in a dialog footer only. On a page row or card it is a soft red
  fill with red text: never a solid red block in a list, and never an outline on the card colour.

### 5.3 Telling the user about the page's data

- What a user needs to know about the data on a page (it is stale, part of it failed validation, a
  cap was hit) **SHOULD** be reported through one shared page-status mechanism placed by
  `PageHeader`, not a strip each page invents. Pages report notices to it; the header shows one
  indicator and expands it on demand.
- Severity is set **per notice, where it is raised**, not by notice kind. A working rule: **red**
  when the data is incomplete or wrong in a way that could mislead a decision; **amber** when the
  data is consistent but stale or partial in a harmless way; no indicator when all is well.
- The error from a failed load stays the error strip (§9); a record panel's own notes stay in the
  panel.

*Enforce with:* a source check that fails a new ad-hoc `warning` / `banner` / `notice` class in a
page file, with an allowed list that only shrinks.

## 6. Dialogs

Before one app adopted a dialog frame, its ninety dialogs had thirty-one different widths, most had
no close control, and nearly half scrolled their title and buttons out of view.

A dialog **MUST** be the shared `Dialog` with a `size`, holding a `DialogHeader`, a `DialogBody` and
(unless it is a viewer with nothing to do) a `DialogFooter`. A question is the shared confirm dialog,
which is that frame at the small size. A page **MUST NOT** call `window.confirm`, `prompt` or
`alert`.

| Part | Rule |
|---|---|
| Size | `small` 440px (a question), `medium` 640px (a form), `large` 960px (data to read), `full` 94vw × 92vh (a diagram or guide viewer). Otherwise never wider than 92vw or taller than 86vh; centred. A dialog never sets its own width |
| Header | Title 1.05rem / 600, an optional one-line subtitle naming the record, and the × at top right: always, except on a blocking dialog. It never scrolls |
| Body | The only part that scrolls. `padding: 16px 20px`; 16px between fields; labels above fields |
| Footer | Buttons bottom right, 8px apart, the main action last. A rarely used action or a status line sits bottom left. It never scrolls |
| Button words | "Cancel" when there is something to discard, "Close" when there is not. The main action is a verb ("Save", "Delete view", "Import"), never "OK" or "Yes" |
| Destructive action | The danger variant, in the footer (§5.2) |
| Closing | × and Escape close. A click outside closes an informational dialog only, never a form with unsaved input |
| Help | One info tooltip after the label. Longer guidance is helper text under the field. A native `title` only on an icon-only button |

*Enforce with:* a unit test of the frame (its parts, the ×, focus trap and return); the raw
`role="dialog"` lint rule of §3; review that a new dialog sets `size`, no width of its own, and its
button words.

## 7. Behaviour rules

- **Nothing moves as you use the page.** Controls that depend on data are rendered and disabled,
  never unmounted; loading rows keep their space. A control that vanishes reads as the app losing a
  feature, and reflows everything around it. The `PageHeader`'s height **MUST NOT** grow after first
  paint, and its title **MUST NOT** collapse when actions are added. *Enforce with:* a browser-mode
  test that measures the header before and after its actions arrive.
- **Viewport lock only where the grid is the page.** A page whose whole content is one grid may fix
  its height to the viewport (`height: calc(100vh - var(--app-navbar-height))`) so that only the
  rows scroll. A page with charts or panels below the grid keeps normal page scrolling; locking it
  traps content.
- **The data scope is visible, and every request carries it.** Where the app has a tenant or
  workspace picker, it lives in the navigation; a page reads the selection from one context, sends
  it with every request, and remounts when it changes. Where scope is fail-closed (Contract 12), an
  unscoped request returns nothing and looks exactly like missing data. Any test or sweep that
  drives pages **MUST** select the scope first, or every screen renders empty and an empty grid
  reads as a pass.
- **Every page description is real.** `description` on `PageHeader` is the page's explainer (its
  info tooltip). It **MUST** be one factual sentence about what the page is for, not marketing and
  not empty.
- **Caps surface** (§4, Contract 05).

### 7.1 Time zones

- Everything a user sees, exports or imports **MUST** be in one configured business time zone (a
  product setting), not the browser's zone and not UTC. "Today", "overdue" and "this month" mean the
  business day.
- A **calendar date** (an order date, a due date) has no zone and **MUST** be rendered as that date
  everywhere; only an **instant** (created at, last signed in) is converted. Never run a calendar
  date through `new Date(...).toLocaleDateString()`: west of UTC it shows the day before.
- A calendar date is compared with the business date, never with a UTC instant. Lesson: a "due
  today" count read zero for half of every business day, because a date stored as UTC midnight was
  compared with the UTC time of a job that had run at 07:00 business time on the following day.
- Chart time axes need the zone set explicitly. Lesson: a chart library left on its default placed
  gridlines on the *viewer's* midnights while labelling them UTC.
- Honour the setting as given. Do not second-guess a fixed offset with daylight-saving logic of
  your own.

*Enforce with:* a lint rule against `toLocaleDateString` / `toLocaleString` / `toISOString().slice`
outside one date-formatting module; backend review of every `UtcNow.Date`.

## 8. A page paints once

Every first-load request a page issues **MUST** be behind **one** gate. The page shows its loading
overlay until all of them have settled, then reveals fully hydrated.

Gating on one request while others are still in flight makes the page arrive in pieces: the panel
that answered first appears, the rest are appended behind it, and the layout jumps each time.

Use one shared hydration boundary component (here `PageHydrationBoundary`). The page passes its own
requests through `ready`; each panel below registers a slot (`usePageHydrationSlot(settled)`).
Content stays mounted behind the overlay (`visibility: hidden`, never `display: none` or an
unmount), so the requests still run in parallel. The gate delays the paint, not the fetches.

Four things the gate depends on. Each has gone wrong in practice.

1. **A request belongs in the gate when its result changes the layout**: rows, panels, options, or a
   scope that decides which rows are visible at all. A query the user re-triggers over a region that
   keeps its space (a paged table under a veil, a chart) gets its own in-place indicator instead. A
   poller that only decorates rows already drawn is never in the gate; it would make every page load
   wait on a poll that repeats anyway.
2. **A wave settles on failure as well as on success.** Set the flag in a `finally`, not on the
   success path. A loader that sets its loaded flag only where the request returned keeps the page
   behind its overlay for good on the day the endpoint dies.
3. **Record which input a wave settled for, never a bare done flag.** A chained wave (the customer
   list picks a customer, then that customer's orders load) runs once before its input exists and
   returns early; a flag set on that pass reports the wave finished before it started. Stamp it
   (`ordersCustomerId === String(selectedCustomerId)`), so the empty pass records the empty input,
   which does not satisfy a chosen one.
4. **Between the list arriving and the effect that picks from it there is one render** in which the
   selection is still unset and therefore matches its own unset stamp. Exclude it explicitly
   (`!(customers.length > 0 && !customerId)`), or the gate opens onto a page with nothing loaded.
   Of the four, this one bites most often.

Further rules:

- A page that switches scope paints once per scope. Pass a `resetKey` (the tenant, the active
  section) and derive `ready` from the key, so `ready` is already false in the render in which the
  key changes.
- For a TanStack Query result, ask one shared helper (`queryHasSettled(query, { enabled })`) instead
  of reading `isLoading` / `isFetching`. Both are false for the render before the observer starts
  fetching, which is point 4 again in a different costume.
- A page with no boundary is correct only if it has **one** wave already batched behind a single
  flag (`Promise.all` plus an early return). Keep the list of such pages explicit.
- A React Query key **MUST NOT** be reused by another component with a different cached shape; the
  second reader crashes on the first one's data. A test client with `gcTime: 0` hides this.

*Enforce with:* a single-paint test per page that drives the requests to settle in different orders
and asserts the content stays hidden until the last one, including a run in which one request
**fails**, which must still paint. A source check that every routed page renders a boundary or is on
the named one-wave list, which may only shrink.

## 9. Empty states, error states and error containment

- Every page and every grid **MUST** have a designed **empty state** (the shared `EmptyState`: what
  is absent and, where there is one, the action that would fill it) and a designed **error state**
  (the shared error strip, `role="alert"`, with Retry where a retry can work). An empty grid with no
  message is indistinguishable from a failed load, a filter that matches nothing, and a missing
  scope.
- "No rows match your filters" and "there is no data yet" are different states and **SHOULD** say
  so.
- An error state **SHOULD** show the correlation id from the error body (Contract 09, Contract 10)
  so a user can quote it.
- **A crashed component takes down its region, not the app.** A route-level error boundary wraps
  the routed content inside the layout, so the navigation stays and the region shows an error panel
  (`role="alert"`). The panel **MUST** clear when the path or the scope changes, and is withheld
  while a stale-chunk reload after a deploy is pending. *Enforce with:* a unit test of the boundary.

## 10. Accessibility

The target is **WCAG 2.2 AA**. The manual bar every page and dialog **MUST** meet:

- fully operable by keyboard, in a sensible tab order;
- visible focus on every interactive element;
- focus trapped inside an open dialog and returned to the opener on close;
- every form field labelled; errors announced (`role="alert"` or `aria-live`);
- colour never the only signal (§5.2);
- an icon-only button has an accessible name.

Most of this is met by composing the library's primitives instead of raw elements, which is one more
reason for §3.

*Enforce with:* `eslint-plugin-jsx-a11y` in lint and axe in the end-to-end suite. Until both run,
the keyboard pass is part of review.

## 11. Definition of Done for a new page

In addition to Contract 04:

1. The root has the shell class; the header is `PageHeader` with a real `description`; content is in
   `page-content`.
2. Measured at the standard viewport: shell and header at the pinned coordinates (§2.1).
3. Rendered in **every theme**: every surface, border and text colour resolves and nothing is
   invisible. Light and dark are the minimum a person checks by eye; take the full list from the
   theme registry, not from memory.
4. Rendered at 900px wide or less: the header stacks and the title does not collapse.
5. No page-owned padding, margin or `max-width` on the root, no breadcrumb, no filter bar
   duplicating the column-header menus, no underline tabs.
6. Verified for more than one tenant or scope on an installation that has several, not once.
7. One paint: every layout-changing first-load request is behind a single hydration boundary, with
   the single-paint test of §8.
8. Empty state and error state designed and seen, by forcing each.
9. Keyboard pass done (§10).

A page that cannot follow a rule documents why in its CSS, next to the deviation. A VISIBLE change
carries its `Owner-Sign-Off:` (Contract 03); screenshots of the page beside the reference page are
the usual evidence.

## How to adopt this contract

- **Nominate the reference page**, name it at the top of this file, and replace the example numbers
  (radii, paddings, type sizes, the §2.1 pins and viewport) with its measurements.
- Name your own shell and content classes, the theme stylesheet, the shared UI library folder, the
  hydration boundary and the server-table hook, and list your themes.
- Decide the business time zone setting (§7.1) and whether the app has a tenant or workspace scope
  (Contract 12).
- Turn these into checks first, cheapest to dearest: every `var()` resolves in every theme (§5.1);
  the raw-control lint rule with a shrinking legacy list (§3); the page-shape source check (§2);
  then the geometry measurement (§2.1) and a single-paint test for each page (§8).
- Put the short version of this contract where an agent meets it without choosing to: a skill or a
  rule card triggered by editing anything under `frontend/src/pages/`.
- Record existing pages that are off the shape on a named list and let it only shrink; do not
  loosen a rule to fit them.
