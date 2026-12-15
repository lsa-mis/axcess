# Tool-comparison test pages

Two web pages with accessibility problems planted on purpose, and a list of
every planted problem. They exist to compare what accessibility tools report
(Axcess, Siteimprove, axe DevTools, WAVE) against a known answer.

**These are pages we wrote.** They show what each tool reports on problems we
chose. They do not measure how accurate a tool is on real websites. In any
report, give their score second and call it "on pages we wrote" (AGENTS.md,
"Building a check: real pages first").

## What is here

| File | What it is |
| --- | --- |
| `static.html` | A department home page. It has no script, so every planted problem is there when the page loads. |
| `dynamic.html` | A course planner for the same site. Most of its planted problems exist only after something happens. |
| `campus-map.html` | A small page shown inside a frame on `static.html`. It has one planted problem. |
| `answer-key.csv` | One row for each planted problem and each control. |
| `assets/` | Pictures, one sound clip and one silent video, all made by `tests/support/tool_comparison_assets.py`. |

The site, the university and the people named on the pages are made up. The
pages load nothing from the internet. On `dynamic.html`, the forms and the
"payment" only change what is on screen, and nothing typed there leaves the
page. The "Stay in touch" form on `static.html` is a real form: sending it
opens `static.html` again with what you typed in its address, after a "?".
The server that shows the pages receives that address, `http.server` prints
it in the terminal, and a server on the internet may keep it in its logs.
Type only made-up details into that form.

## Open the pages

```bash
python3 -m http.server 8012 --bind 127.0.0.1 --directory tests/fixtures/tool_comparison
```

Then open `http://127.0.0.1:8012/static.html` and
`http://127.0.0.1:8012/dynamic.html`. `--bind 127.0.0.1` keeps the pages on
this computer.

Browser extensions (axe DevTools, WAVE, Siteimprove's extension) can test a
page at that address. Siteimprove's platform crawls from the internet, so it
can reach the pages only if they are published. That is the developer's
decision. If they are ever published, keep them out of search results and
keep the notice at the top of each page.

## What the pages will do while you test

These are planted problems, so they are meant to get in the way:

- `static.html` reloads every 20 minutes (S03) and, where the browser allows
  it, plays six seconds of bell notes when it opens (S47).
- On `dynamic.html`, the Tab key cannot leave "Notes for the instructor"
  (D43). Click somewhere else with the mouse.
- Each choice in "Quick links" opens a new window (D36).
- The page says it is in German, so a screen reader reads it with a German
  voice (D01).
- At step 2, the registration form empties itself after two minutes (D46).

Nothing on either page flashes.

## What is planted

| Rows in the answer key | Count |
| --- | --- |
| Planted failures | 111 |
| Controls: built correctly, so a tool that reports a problem there has raised a false alarm | 18 |
| Advisory: best practice, or a call auditors disagree on. Listed, not scored | 4 |

The failures cover 50 of the 55 Level A and AA success criteria in WCAG 2.2.
84 belong to criteria from WCAG 2.0, 20 to criteria added in 2.1, and 7 to
criteria added in 2.2 (the `wcag_version` column), so a WCAG 2.1 comparison
can leave the last 7 out.

57 failures are on the static page (one of them inside the frame), 50 are on
the dynamic page, and 4 need both pages because they are about consistency
between pages.

On the dynamic page, 20 failures are there at load. The other 30 need
something to happen first:

| What has to happen | Failures |
| --- | --- |
| A click or a key press | 19 |
| Moving focus into a field or control | 4 |
| Pointing with the mouse | 3 |
| Typing | 3 |
| Waiting two minutes | 1 |

### Not planted

| Criterion | Why not |
| --- | --- |
| 1.2.2 Captions (Prerecorded), 1.2.3 Audio Description or Media Alternative (Prerecorded), 1.2.5 Audio Description (Prerecorded) | They need a video with a spoken sound track. No openly licensed recording was at hand, and computer speech from this Mac may not be licensed for a shared repository. The video here is silent on purpose. |
| 1.2.4 Captions (Live) | It needs a live broadcast. |
| 2.3.1 Three Flashes or Below Threshold | Left out for safety. Flashing content can cause seizures. |

## Reading the answer key

| Column | Meaning |
| --- | --- |
| `id` | The value of `data-seed` on the element. S is the static page, D the dynamic page, P a row that needs both pages. Ids are labels, and some numbers are unused. |
| `page`, `state` | Where the problem is, and what has to happen before it exists. |
| `where` | A CSS selector (element locator) for the element or elements. |
| `count` | How many elements the row covers. |
| `expected` | `fail`, `pass` (a control) or `advisory`. |
| `criterion`, `level`, `wcag_version` | The main success criterion, its level, and the WCAG version that added it. |
| `also_fails` | Other criteria the same problem fails. |
| `what_is_wrong` | The problem in a sentence or two. |
| `w3c_failure` | The W3C failure technique that describes the pattern, when there is one. |
| `how_to_see_it` | Steps a person can follow. |
| `build_check` | How the row was checked when the pages were built (see below). |
| `confirmed_by` | Empty. The person who confirms the row writes their name and the date. |

An element can carry more than one id, for example `data-seed="S12 S15"`,
when it has a planted failure of one kind and is a control for another.

## Using the key in a comparison

1. **A person walks the key first.** Before any tool's result is scored,
   someone follows `how_to_see_it` for each row and fills in `confirmed_by`.
   Until then a row is a claim, not a confirmed failure.
2. **The page decides.** If a row and what the page does disagree, mark the
   row disputed and do not score it.
3. **Match by id or by `where`, for the same criterion.** A tool's result
   matches a row when it is for the row's criterion, or one in `also_fails`,
   and its element carries the row's `data-seed` or is one the row's `where`
   selects. The criterion decides between two rows on one element. The
   `where` part is needed for the ten rows in the table below: their id is on
   a container, on only some of the elements the row covers, or on no
   element. For D02 and P04, which have no element, a result for that page
   (for P04, either page) and the row's criterion matches. A result that
   matches no row is not in the key. Judge it on its own: it may be a real
   problem nobody planted.
4. **Score "At load" and "After" rows apart.** A tool that needed a person to
   open a state gets credit for its rule, not for reaching the state.
5. **Keep the pages out of tuning.** Do not use them to adjust a check and
   then quote the score as independent.

Rows whose id is not on every element they cover, found on 15 December 2026
by comparing each row with the pages' `data-seed` attributes, those the
scripts add included. Matched by id alone, a tool that finds these problems
would be scored as missing them.

| Row | What it covers | Where its id is |
| --- | --- | --- |
| S07 | Every link and `.btn` on the page, 34 elements | On `<body>` only |
| S54 | The 3 inputs in `.phone` | On the `.phone` container |
| S59 | 10 form fields | On the `textarea` only |
| S66 | The 4 links in `.social` | On the `.social` container |
| S68 | The 2 elements with `id="contact"` | On one of them |
| D22 | The 3 tabs in `#tabs` | On the `#tabs` container |
| D23 | The 3 tabs and the 3 accordion heads | On the tabs only. The heads carry D29, a different problem |
| D44 | `#formMsg` and the inputs marked `bad` | On `#formMsg` only |
| D02 | The page, which has no `title` element | On no element |
| P04 | Both pages together | On no element |

## How the key was made, and its limits

- The failures were planted from W3C's list of documented failures
  (https://www.w3.org/WAI/WCAG22/Techniques/#failures) and from the wording
  of the criteria, not from what any tool detects. 63 of the 111 failure rows
  cite a failure technique.
- The pages and the key were written in one agent session that also knows how
  Axcess's checks work. No method fully removes that bias. A second person
  should review the key.
- `build_check` records how each row was checked on 2026-12-04, in the
  Chromium browser pane of the Claude desktop app, at 1440 by 900 and at
  320 by 900. 130 rows are "seen in the browser": a script or real keyboard
  and mouse input read the result. 3 rows are "read in the code": the
  20-minute reload (S03), the zoom lock that only phones follow (D03) and the
  shake handler (D51).
- Not done: no screen reader was used, no other browser was tried, and no
  tool, Axcess included, has been run on the pages.

## Changing the pages

- Keep ids stable and never reuse one.
- Change a page and its row in the answer key in the same change.
- Remake the pictures and the sound with
  `uv run python tests/support/tool_comparison_assets.py`. Add `--video` to
  record the video again.
- A page must not gain a problem that is not in the key. After a change, read
  the browser console and tab through the page. One such problem was found
  and removed while the pages were built: the "Find your advisor" window
  reopened every time it was closed.
