# UI overhaul: the Wise, Cash App and GoFundMe look, made accessible

> For contributors who change the Axcess review app. It records why the
> app looks the way it does since December 2026, what was measured in the
> apps that inspired it, and how far the work has got. The reasons for one
> component are in the comment beside that component.

## The request

The developer's, 2026-12-15: study why the Wise, Cash App and GoFundMe apps
look so good, find their design patterns (large shadows, fewer lines, bold
and compact large text), learn how they handle light, dark and tables, keep
WCAG 2.2 Level AA, then plan and build it. Later the same day: research
sleek interfaces widely, and make the app as pretty as it can be without
giving up WCAG AA.

### What the developer decided

Asked on 2026-12-15, because each of these went against an earlier recorded
decision:

| Question | Decision |
| --- | --- |
| The line and pointer under the report tabs | Removed. |
| The main button in the dark theme | Maize with navy words. New scan is light blue since 2026-12-16 (below). |
| The lines between table columns | **Kept.** `test_every_table_has_lines_between_its_columns` checks them. |
| A box behind the report's large numbers | **None.** They stay on the page. |

Asked for on 2026-12-16, after seeing the new look in the app:

| Request | Done |
| --- | --- |
| Set the sidebar and the top bar apart again, with large light shadows and not with lines. | Both have a lighter fill than the page and a shadow that fades out before the content starts. The sidebar lies above the top bar. |
| The main button is too much. Keep the shape, make it flat. | One solid colour: no gradient, no light along the top, no shadow. |
| The shadow is too much and the numbers are slightly too big. Look at how the three handle desktop, then iterate. | The bars' shadow is less than half as strong, and a card's two wide layers are about half. The numbers went from 56 px to 40 px (28 px since the next request). See "How the three handle desktop". |
| The title and the numbers are too large and too bold. | Title 32 px, numbers 28 px, both bold. They were 40 px extra bold, all four alike, so nothing led. Screens that set the old size by hand now use the shared `big-number`. |
| Everything is too rounded. Keep the rest, and put each component's corners back to what they were before the overhaul. | 8 px for cards, buttons, fields and most tags; 5 px for a part inside another shape (a menu's option, a chip on its track). See "Corners" under "The design". |
| New scan in its old colours. | Navy with a white plus in the light theme, light blue with dark words in the dark theme. It had a maize plus, and was maize in dark. Since 2026-12-19 every main button is light blue in dark too (the developer's choice). |
| Should the box of scans under an open site be lighter or darker in dark? | Lighter, as a thing that stands up is in dark, and as it is in the light theme. The new dark colours had turned it darker than the shade round it, and it read as a hole. |
| Research the best palette for the dark theme. | From navy to ink: half the blue in every surface, and a little darker. See "The dark colours". |
| Is the separation between an open site and its scans too low in dark? | Yes: 1.13:1. The shade round the box is now darker than the card (`surface-well`), so the box stands 1.43:1 off it. It is what the light theme does: a darker shade, a brighter box. Light is unchanged. |

## What makes those apps look good

Measured on 2026-12-15 from code the companies publish: Wise's component
package (`@transferwise/components` 46.174.2) and token package
(`@transferwise/neptune-tokens` 8.27.2), and the style sheets that
gofundme.com, cash.app and wise.com send to a browser. We took ideas from
these, not code, colours or fonts.

| Pattern | Evidence | Why it works |
| --- | --- | --- |
| One very large number or title, then small quiet text. | Wise: display text 40 to 64 px at weight 800, body 14 px. Cash App: balance about four times its label (screenshot). | Size says what matters before anything is read. |
| Large text is tight. | Wise: -0.02em at 26 to 40 px, only -0.006em at 14 px; display line height 0.85. Cash App's site: -0.02em and -0.03em are its most used values. | Fonts are spaced for reading sizes. Enlarged, the gaps look loose, so closing them makes a word one shape. Small text is left alone, because tight small text is hard to read. |
| Tone, not outlines, separates things. | Cash App: white cards on a grey page, no borders (screenshot). Wise: borders are 12% opacity. | Every outline is one more shape to look past. |
| Shadows are wide but very faint. | Wise cards: `0 2px 12px` and `0 2px 32px`, both at 4%. GoFundMe's strongest: `0 6px 14px` at 10%. | A wide faint shadow reads as light. A dark one reads as dirt. |
| Very round shapes, in steps. | Wise: 10 px fields, 16 and 24 px cards, 32 px large, full pills for buttons. | A pill is a button, a rounded rectangle is a field, a large radius is a card: shape says what a thing is. **Tried here and taken back:** the developer found it too round. |
| One loud colour, used rarely. | Wise: green only on the main action. GoFundMe: one lime card a screen. | Colour still means something when most of the screen is neutral. |

**The shadows are not what they seem.** The heavy shadows in two of the
inspiration pictures belong to the presentation (phones floating on a
backdrop). The apps' own are almost invisible; the floating look comes from
white cards on a tinted page with no outlines.

### Light and dark

| | Light | Dark |
| --- | --- | --- |
| Wise page, card | white, white | `#121511`, `#1e211d` |
| Wise card shadow | 4%, wide | **none** |
| Wise main action | bright green with dark green text | the same pair |
| Wise links and icons | dark green | **bright green** |
| Depth comes from | page tint and a faint shadow | a lighter surface |

A shadow cannot show on a page that is already near black, so dark mode
steps the surface lighter instead. "How they handle dark", below, has the
numbers.

### What sleek sites do

Measured on 2026-12-15 in a browser on the public pages of Linear, Stripe,
Vercel, Attio, Ramp, Mercury's demo, Raycast, Family, Notion Calendar and
Radix. The screenshots are in `artifacts/inspo/research/` on the developer's
computer (not in git).

| Pattern | Evidence | Used here as |
| --- | --- | --- |
| Shadows come in layers, tinted with the brand's own dark colour. | Stripe: two layers, 60 and 100 px wide. Attio: five, with a 1 px ring at 6%. Notion: four, none above 4%. | Two to four navy layers for each shadow (`--shadow-*`). |
| A hairline ring keeps a soft shadow's edge crisp. | Attio 6%, Vercel 8% light and 14.5% dark. | `--edge`, 7% light and 6% dark. |
| In dark, surfaces get lighter as they rise, with a thin light along the top. | Linear 3 to 4% white, Raycast 6 to 8%. Apple's guidelines also ask for lighter raised surfaces. | Three dark tones and an inset top light. No shadow on cards. |
| A little colour in the page itself, not only in its parts. | Attio: a pale blue wash behind its product picture. Stripe: a bold band of colour. | `--wash`: pale blue and a trace of maize that fade into the page. |
| The sidebar is quieter than the content. | Linear made its sidebar dimmer, its icons smaller and its separators fewer in its latest redesign. | No line, lighter words, thinner icons. It was also the page's own colour at first; since 2026-12-16 it stands above the page (see Decisions). |
| Movement is short and starts fast. | 100 to 200 ms, easing out. Emil Kowalski: under 300 ms, a press shrinks to 0.97. | 120 to 200 ms, one easing (`--ease`), none with reduced motion. |
| A corner inside a corner is smaller by the gap between them. | Vercel's guidelines. | 8 px track, 5 px chip on it; a part that fills a card's corner takes 7 px, the card's 8 less its 1 px edge. |

Why "calm" looks good: in Tuch and others' 2012 study, people judged pages of
low or medium visual complexity as more beautiful, within a fraction of a
second, and pages that looked the way they expected did better too (read from
the abstract and search extracts, not the full paper). Fewer outlines is the
simplest way to lower complexity without hiding anything.

### How the three handle desktop

Looked at on 2026-12-16: their public pages at 1440 px, at rest and scrolled,
measured in a browser, and pictures of the signed-in web apps published by
Mobbin (Wise), SaaSFrame (GoFundMe's organizer dashboard) and a designer of
GoFundMe's design system (GoFundMe Pro). Those pictures have no dates, so the
live apps may differ by now. They are in `artifacts/inspo/research/desktop/` on
the developer's computer. Sizes read off a picture are marked "about".

| | Sidebar against the page | Top bar | Numbers |
| --- | --- | --- | --- |
| Wise, signed in | No line and no shadow. Since the rebrand it is the page's own white; before, it was a pale grey, 1.09:1. | No line or shadow. The help site has a 1 px line at 12%. | One balance alone on its page: about 42 px. Several side by side: about 22 px, under a 30 px title. |
| GoFundMe | Organizer dashboard: no line, no shadow. Pro: white beside a pale grey page (1.10:1), no shadow. | No shadow at rest. Once the page scrolls: `0 6px 14px` at 10%. Pro: a thin, soft one. | The title is the largest thing on the page. |
| Cash App | No picture of its signed-in web app was found. | Public pages: see-through, no shadow. | Public pages: 40 px, regular weight. |

What it means here:

- On a desktop, colour separates the parts and a shadow only hints at it. The
  heavy depth belongs to phone apps, where one card fills the screen.
- Axcess's bars are already 1.07:1 lighter than the page, so their shadow could
  drop from 13% to 5%. They keep one, because the developer asked for it and
  because a white card scrolling under a near-white bar needs an edge.
- A number is huge only when the page is about that number. A report has three
  above a table, so they sit a step under the title: 28 px under 32 px, as Wise's
  22 px sit under its 30 px.

### Desktop, a second look

2026-12-16, at the developer's request. More signed-in pages on Mobbin, the
GoFundMe Pro release notes and Cash App's help pages.

| Pattern | Evidence | Used here as |
| --- | --- | --- |
| The chosen one of a few carries a tick as well as a fill. | GoFundMe Pro's switches. Material 3 does the same. | A tick in the chosen option of every switch that holds a choice: Settings, the trend chart, New scan. A tab has none: it is a place, not a choice. |
| Title, then tabs, as one block over the content. | GoFundMe Pro. | Already so on a report. |
| Filters sit right of the search field and open a panel. | Cash App's Activity page, Wise's filter drawer. | Already so on Issues ("Filter issues"). |
| A settings row: name and a short line on the left, the control on the right. | Wise's settings. | Already so on Settings. |

### How they handle dark

Looked at on 2026-12-16. Wise: its signed-in web account at desktop width, its
iPhone app, its developer site and its published colours. Cash App: its help
site, at 1440 px. GoFundMe: it has no dark theme. No sign was found that Cash
App's signed-in web pages have one. For tables and sidebars, six other signed-in
web apps at desktop width: Deel, Databricks, WorkOS, Attio, Midday and Jobber.
The pictures are in `artifacts/inspo/research/dark/` on the developer's
computer. Ratios are measured from pixels or styles.

"Step" is how much lighter a card is than the page: the contrast ratio, then
points of lightness (CIELAB L*, 0 is black and 100 is white).

| | Step, page to card | What shows a card's edge |
| --- | --- | --- |
| Wise on the web, signed in | 1.32:1, 12 points | Its lighter fill only |
| Wise's developer site | 1.31:1, 11 points | Its lighter fill only |
| Cash App's help site | 1.35:1, 14 points | Its lighter fill only |
| Deel | 1.17:1, 6 points | An outline |
| WorkOS | 1.07:1, 4 points | An outline |
| Midday, Jobber, Databricks | none | An outline |
| Axcess before | 1.16:1, 7 points | Its lighter fill only: too little |
| **Axcess now** | **1.26:1, 11 points** | Its lighter fill only |

So a dark theme either takes a large step or draws an outline. Axcess draws
none, so it needed the large step.

Wise's signed-in pages at desktop width, piece by piece:

| Wise, dark, desktop | Axcess |
| --- | --- |
| Page `#121512`, cards `#2B2D2A`, a chip on a card one more equal step up (1.37:1). No shadow and no outline anywhere. | The same three steps, in ink (below). No shadow on cards. |
| Balance, headings and names are plain off-white (18:1 on the page). | The report's numbers and Settings' bold words are off-white now. They were light blue, the colour of a link. |
| Green only for something to press, or the place you are in. Links are green and underlined. | Light blue only for those two. |
| The main button is the brand's bright fill with dark words (10:1). | Maize with navy words (9.9:1), except New scan, which is light blue. |
| Quiet buttons are a lighter fill on whatever they sit on. | Quiet buttons are a step lighter than a card. They were a card's own colour and read as plain words on the page. |
| The current place in the sidebar is a pill in the card's colour. | One step lighter than the sidebar, with a bar at its left. Unchanged. |
| The sidebar has no fill and no line. | It keeps its lighter fill and dark shadow, as the developer asked. Deel, Databricks and Attio do the same: 5 to 8 points lighter than the page. |

**Dark tables at desktop width.** Databricks, WorkOS and Jobber draw a line under
each row and no stripes; Databricks marks columns only in the heading, and
Midday draws every cell. Links keep the accent colour in a table and all
other words are off-white. A status is a small icon or dot with its word beside
it. Axcess keeps stripes and faint column lines (the developer's decision),
with a stripe one small step from the row: 1.11:1.

**What was not copied, because it fails WCAG.** Cash App's grey text is 4.3:1 on
its cards and Midday's column headings are 3.8:1. Level AA asks for 4.5:1 (SC
1.4.3). Midday outlines its fields and checkboxes at 1.4:1 and WorkOS its search
field at 1.6:1. Level AA asks for 3:1 (SC 1.4.11).

**What was rejected.**

- Fully grey surfaces, as Wise and Cash App have. They no longer looked like the
  light theme's navy. A trace of it stays: "The dark colours", next.
- Pure black (Cash App's page). White words on it glare more for readers with
  astigmatism.
- Removing the sidebar's fill, as Wise does. The developer asked for the sidebar
  to stand apart.

### The dark colours

The developer asked on 2026-12-16 for the best palette for the dark theme. It
was navy. It is now **ink**: a very dark grey with a trace of the brand's navy.

Fifteen other dark themes were put on one scale with ours. "Blue" is how much
colour a card holds (OKLCH chroma: 0 is grey). The step is as above.

| | Page | Card | Blue in the card | Step |
| --- | --- | --- | --- | --- |
| U-M Library design system | `#001324` | `#00274C` | 0.080 | 1.25:1 |
| Catppuccin Mocha | `#11111B` | `#1E1E2E` | 0.030 | 1.14:1 |
| **Axcess, navy (before)** | `#090E16` | `#1D2634` | **0.029** | 1.27:1 |
| Telegram | `#0E1621` | `#17212B` | 0.024 | 1.12:1 |
| GitHub, dimmed | `#212830` | `#262C36` | 0.020 | 1.06:1 |
| GitHub | `#0D1117` | `#151B23` | 0.018 | 1.09:1 |
| **Axcess, ink (now)** | `#07090D` | `#1E2329` | **0.014** | 1.26:1 |
| Material 3 | `#141218` | `#211F26` | 0.013 | 1.14:1 |
| Slack | `#1A1D21` | `#22252A` | 0.010 | 1.10:1 |
| Wise on the web | `#121512` | `#2B2D2A` | 0.006 | 1.32:1 |
| Radix slate, Atlassian, iOS, Linear | `#000000` to `#18191A` | `#18191B` to `#1F1F21` | 0.002 to 0.004 | 1.07 to 1.23:1 |
| Fluent 2, Adobe Spectrum, Notion | `#111111` to `#1F1F1F` | `#1B1B1B` to `#333333` | 0 | 1.08 to 1.30:1 |

GitHub, Radix, Atlassian, Fluent, Adobe, Material and Catppuccin are their
published values. Slack, Telegram, iOS and Notion come from one article's
table and Linear from another person's samples, so those may be out of date.

What was wrong with navy: the light blue of a link, New scan and the open tab
was one more blue among blues, and a table showed five shades of navy at once.
Atlassian and Linear both say they took blue out of their own dark themes.
Atlassian's reason is its brand; Linear's is a more neutral look.

How it was chosen: the same lightness with different amounts of blue, side by
side on Reports, Issues and New scan.

| Tried | Result |
| --- | --- |
| Navy (0.029), as it was | Links compete with the background. |
| Full Michigan navy (0.052) | The most brand, and links stand out least. |
| Plain grey (0.006) | Links stand out. It no longer looks like Axcess. |
| **Ink (0.014), and a little darker** | **Links stand out, a trace of navy stays, and text gains contrast.** |

The rest of the palette did not change: light blue, maize, the tags' reds,
oranges and greens, and Coverage's blues. This is a choice by eye, backed by
those measurements. No study was found that says which dark hue reads best, or
that compares black with dark grey in a controlled way.

| | Navy | Ink |
| --- | --- | --- |
| Lowest text contrast in the dark theme | 7.05:1 | 7.31:1 |
| Lowest outline contrast | 3.47:1 | 3.60:1 |
| Text on a card | 13.3:1 | 13.9:1 |
| Blue links on a card | 9.0:1 | 9.4:1 |

### Tables

Wise's own `Table` component: a tinted frame (16 px radius, 8 px padding)
holds a white panel (10 px radius); no line between columns; a line between
rows at 8% opacity; 16 px above and below each row; a rounded tint on
hover; the first line of a cell bold and the second small and grey; amounts
on the right. On a phone each row is a list item: picture, two lines of
text, amount.

Why few lines: Material Design 3 says to use dividers only where open space
cannot group the items. The limit: those lists have two or three columns and
Axcess tables have seven or eight. Nielsen Norman Group says light borders,
zebra stripes and a hover highlight all help a reader keep their place in a
large table, and in Enders's 2008 study readers preferred alternate-row
stripes. So Axcess keeps its stripes and its column lines (the developer's
decision), makes both fainter, and adds the hover tint.

### Where copying them would fail WCAG

| Their choice | Measured | Here |
| --- | --- | --- |
| Bright green or lime as text or icon on white | 1.5:1 | Maize never carries meaning on a light surface. |
| Grey third-level text | 5.3:1 (AA only) | All text stays at 7:1. |
| Display line height 0.85 | letters touch when a title wraps | 1.1 for titles. |
| Cards told apart only by tone | nothing left in Windows High Contrast | A clear border that high contrast draws. |

## The design

Navy and maize stay, and so does Atkinson Hyperlegible. Green is other
companies' identity, and navy with maize is already the same kind of pair:
one very dark colour and one very bright one (9.9:1).

| Part | Before | After |
| --- | --- | --- |
| Page | `#F7F9FC` | `#F0F3F8` with a soft light at the top, so white cards stand out without a grey outline |
| Card | 8 px, grey outline, small shadow | 8 px, hairline, wide layered shadow |
| Dark card | nearly the page's colour, outlined | clearly lighter, a thin light along its top |
| Button | 8 px rectangle, outlined | 8 px rectangle; the main one flat solid navy (in dark: light blue, since 2026-12-19; maize before), the others a quiet fill, no outline |
| Text field | outline at 1.6 to 1.8:1 (**failed SC 1.4.11**) | 8 px, outline at 3:1 or more |
| Page title | 28 px semibold | 32 px bold, tight, at every width |
| Report numbers | 30 px semibold | 28 px bold, tight, a step under the title |
| Sidebar, top bar | outlined, shadowed, gradient | lighter than the page, a wide faint shadow, no lines; the current place is a white card |
| A choice of a few | each screen drew its own | one shape: chips on a recessed track |
| Table | fill, lines and outline | white, soft header band, stripes, faint lines, row tint on hover |

### Large text

| Class | Size and weight | For |
| --- | --- | --- |
| `page-title` | 32 px bold | The one `h1` of a screen. As tall as a button (44 px), so it lines up with the button beside it. |
| `big-number` | 28 px bold | Every large number: over a table, in Coverage, in What changed, the scan's percent. |
| `section-title` | 18 px bold | The heading of a card or section. |

Bold is the heaviest weight in the app, and nothing on a screen is as large as
its title. Do not set these sizes by hand: some screens did, and their numbers
would have outgrown the title when it changed. Tried and taken back, because
the title and three numbers of one size left nothing in the lead: 56 px, then
40 px extra bold.

### Corners

The same as before the overhaul, by the developer's decision (2026-12-16).

| Corner | Class | For |
| --- | --- | --- |
| 8 px | `rounded-xs` | Cards, dialogs, menus, buttons, fields, page numbers, pictures, most tags, the track of a switch |
| 5 px | `rounded-2xs` | A part inside another shape: a menu's option, a chip on its track. Also checkboxes, key caps, short code, and the How sure, report number and What changed tags |
| 7 px | `rounded-[7px]` | A part that fills a card's corner: the card's 8 px less its 1 px edge |
| 12 px | `rounded-xl` | The search window (Ctrl or Cmd+K) only |
| Full round | `rounded-full` | What was round before: "At page load", small counts, progress bars, the presets in Settings, and the buttons "Issue guidance" and "What do these terms mean?" |

- Tried and taken back: pill buttons and tags, 12 px fields and 20 px cards, as
  Wise has. Everything looked too round.
- A button and a field now have the same corners, so the outline tells them
  apart: a field has one at 3:1 or more, a button has a fill and none.
- One difference from before: every switch is one shared shape, so Scan type
  and the New scan choices have the report tabs' corners (8 px track, 5 px
  chips). They had 6 px and 8 px, a round chip in a squarer track.

### Where it is in the code

- `surface-lifted` is the fill of a quiet button while pointed at and, in dark, of
  a chosen option. Never use `border` as a fill under words: the contrast
  settings turn it light.
- `fg-accent` is for words that are only stressed, `umich-blue` for what can be
  pressed and for the chosen one. They differ in dark.
- Colours, shadows, edges and movement are variables in `src/styles.css`, with
  the reason beside each. `tailwind.config.ts` only names them.
- Shared classes: `ax-panel` (a box that is a card on the page and a tint
  inside a card), `ax-page` (the page's fill), `ax-bar` (the sidebar's
  and top bar's fill), `ax-table` (every table line),
  `ax-pop` (menus), `btn-quiet`, `segments` and `segment`, `page-title`,
  `section-title`, `big-number`.
- The `ax-` names matter. Tailwind reads `!panel` in a script as "make the
  class `panel` important" and then writes an `!important` copy of it. That
  hid the pager's current page until the class was renamed.
- Use `border-edge` for the edge of a card, chip or button. Use
  `border-border-strong` around a field. Never swap them.

### Problems found in the old interface, now fixed

1. At 320 px, the fill behind the chosen report tab covered both rows of tabs
   and hid "Compare reports".
2. The blue line under the sorted column never showed, because the column line
   replaced it.
3. Table rows never had lines, not even in the Most contrast setting or
   Windows High Contrast: a border on a row does nothing when a table's cells
   have separate borders.
4. Field outlines were below 3:1 in the light theme (SC 1.4.11, AA).
5. Windows High Contrast showed no difference between the chosen report tab,
   or the current page number, and the others (SC 1.4.11).

### Speed

Measured on 2026-12-16 against a build from before the overhaul, on the same
made-up reports: the pages open at the same speed (the numbers are under
"What was checked").

Scrolling was slower until the same day. The light behind the page used
`background-attachment: fixed`, which makes the browser redraw the page at every
step of a scroll. It is now a layer of its own (`.ax-page::before`), and looks
the same. Do not bring `background-attachment: fixed` back, and check scrolling
when you add anything behind the whole page.

### Accessibility rules it must keep

1. Text: 7:1 on every surface it lands on, light and dark (SC 1.4.6, AAA).
   AA asks 4.5:1 (SC 1.4.3).
2. Field outlines, checkboxes and focus rings: 3:1 (SC 1.4.11, AA).
3. Outlines come back for readers who need them: "More" and "Most" in
   Settings > Contrast, and Windows High Contrast.
4. Tight letter spacing gives way to Settings > Text spacing (SC 1.4.12, AA).
5. 44 px targets (SC 2.5.5, AAA); no sideways scroll at 320 px (SC 1.4.10, AA).
6. The only new movement is a menu or dialog sliding in by 6 px and a button
   shrinking by 3% while pressed. Both stop with reduced motion (SC 2.3.3, AAA).
7. Nothing fades in, so words are at full contrast from the first frame.

`audits/contrast_helper.py` reads the colours from `styles.css` and checks
rules 1 and 2 in every theme.

## Steps

| # | Step | Status |
| --- | --- | --- |
| 1 | Research and this plan | Done |
| 2 | Colour, shadow, radius and type tokens; contrast checker reads them | Done |
| 3 | Shared parts: card, button, chip, field, tabs, page title, numbers | Done |
| 4 | Tables | Done |
| 5 | Sidebar and top bar | Done |
| 6 | One-off boxes on each screen | Done |
| 7 | Research into sleek interfaces, then layered shadows, page light, hairlines and movement | Done |
| 8 | Check: screens in light and dark, 1440 and 320 px, contrast settings, Windows High Contrast | Done, below |
| 9 | Second look at desktop, dark themes, and a WCAG AA pass over every screen (2026-12-16) | Done, below |
| 10 | Calmer title and numbers, and the old corners back (2026-12-16) | Done, below |
| 11 | Speed check, New scan's old colours, and the box of scans in dark (2026-12-16) | Done, below |
| 12 | Dark colours from navy to ink (2026-12-16) | Done, below |
| 13 | Merge `main`, `code-refactor` and `visible-browser-minimize` into this branch, and run the tests (2026-12-17) | Done, below |
| 14 | The page inspector's two bars, and the breadcrumb (2026-12-17) | Built, below. The View bar was put back the same day, without its line of text |
| 15 | Page state: a short box beside the views, and one stepper across page states (2026-12-17) | Built, below. Tests written, not yet run |
| 16 | The drawer row as a toolbar (2026-12-18) | Built, then taken back the same day: the grey buttons are restored (below) |
| 17 | New scan's Checks in three parts, one scroll bar style, steady Reports columns, Images column widths (2026-12-18) | Built, below. Tests not yet run |
| 18 | The drawer row's look decided; HTML view's Previous / Next and Copy page code in the View bar (2026-12-18) | Built, below. Tests written, not yet run |
| 19 | One element in both views; the drawer row in HTML view; icons on the drawer buttons (2026-12-18) | Done, below. Inspector UI tests run and pass |

### The merge, and its tests (2026-12-17)

This branch holds `main`, `code-refactor` and `visible-browser-minimize`. It
also held `screen-reader-pass` for a day. The developer took that out on
2026-12-17: this branch was built again from the commit before that merge, with
the later fixes that do not need it. `screen-reader-pass` now has this branch
merged into it, so it is the branch that holds both, with the fixes that belong
to the screen reader work. Not a revert of the merge: merging this branch into
`screen-reader-pass` would then have removed that work there too.

Run on this branch without the screen reader work:

- UI tests: 1,166 passed and 1 was skipped. 2 failed, each a fault in the test:
  one looked for the copy's note where it was before it moved into the View bar,
  and one asked too soon whether a choice had stayed. Both pass since they were
  corrected.
- Unit tests: 3,157 passed and 1 was skipped.
- Ruff, mypy, ESLint and TypeScript found nothing.

Run on 2026-12-16 and 17 while the branch held the screen reader work, and not
run again since:

- Integration tests. One failed, and it was a real fault from
  `visible-browser-minimize`: a page that answered with an error and no content
  lost its status (`_empty_error_answer` in `crawler/js_fetcher.py`). Fixed, with
  tests. The tests that use the page fetcher ran again on this branch and passed.
- The 4 integration tests that open a browser window on the screen
  (`test_login_scan_starts_from_the_kept_sign_in_after_the_window_closed`, shown
  and minimized), with the developer's go-ahead. All passed.
- The public site's check.

### The page inspector's bars and the breadcrumb (2026-12-17)

The developer marked up a picture of the page inspector and asked how Wise,
GoFundMe and NN/g would design it before the changes were made.

| Asked for | What the research says | Built |
| --- | --- | --- |
| "Reports > site > Report #100 > issue type" | NN/g: a trail shows the hierarchy, widest first, and each crumb is a link to a page above this one. | That order. The site's crumb opens Reports with that site's reports listed, so it is a place of its own. The number lost its grey tag: the arrows set it apart now. |
| Page state in the view bar | NN/g: controls near what they act on. | In the same line as Page view and HTML view, first rather than last: everything after it depends on it. Its words are never cut. When the line is full, the tools for the flagged element go to a second line. |
| View buttons like the ones below, with a white border | GoFundMe Pro and Wise put filled controls straight on a white card. | The View bar is the same white card as the bar under it, with 8px of white around the controls in both. |
| White between the dropdown buttons, or no white border at all | Both keep one track for a choice where one is always on (GoFundMe Pro's "Give once / Monthly", Wise's SegmentedControl), and space separate buttons apart with no box (GoFundMe Pro's amounts, GoFundMe's "Edit, Copy link, Message team", Wise's Chips). NN/g: use space first, a box only when space is not enough. | Both: the grey box is gone, each button stands alone, and the 8px between them is the card's own white. |
| Remove "A copy the scan saved. It can look different from the live page." | NN/g: "Important information should always be on the page", not only in a tooltip. | The line is gone. "Saved copy" stands beside the views, and its "?" says how the copy can differ. A page loaded from the live site just now keeps its line. |

Put back the same day: the developer found the Page state part of the View bar
odd and asked for the bar as it was, with only the line of text removed. So the
bar is a grey outlined box again, with Page state on a row of its own, and the
second, third and fifth rows above say what was tried, not what is there. "Saved
copy" went with them: that the page is a copy is now only in the "?", which the
developer chose after being told the tradeoff. The breadcrumb and the dropdown
buttons stay as built.

Seen in Chromium at 1440, 1280, 768 and 320 px, in light and dark, and at 1440 px
with Windows High Contrast colours: nothing scrolls sideways.

Not found: Wise publishes no written guidance on these controls (its component
pages showed only their titles), so what is said of Wise comes from its
published style sheets. GoFundMe's design system is not public; what is said of
it comes from pictures of its own screens.

### Page state: a short box, and one stepper across page states (2026-12-17)

The developer asked how NN/g and complex desktop apps would handle the Page
state list, and for several options. Six were drawn on the app's own parts,
with the developer's page and with a busy page of 8 page states
(`artifacts/page-inspector-options/`, kept out of git): tabs that scroll to
the right, a short box beside the views, the clicks as numbered steps, a list
beside the page, a stepper that goes through every occurrence, and the short
box attached to the page. The developer chose the short box with the stepper.

| Found | Where |
| --- | --- |
| Tab labels should be 1 or 2 words, and a tab row that overflows hides its last tabs | NN/g, "Tabs, Used Right" |
| Playwright and Cypress list the steps beside the page, and choosing one shows the page at that step | Playwright Trace Viewer, Cypress open mode |
| axe DevTools steps through every place of one issue with two arrows | Deque's documentation |
| In 57 to 73 of every 100 lists there are 2 choices, in 15 to 22 there are 5 to 8, and the longest has 35 | The two reports databases on the developer's computer, counted read-only |
| The last click alone tells the choices of a list apart in 95 to 99 of every 100 lists, and is about 20 letters long, not about 40 | The same |
| In 62 to 81 of every 100 lists, the issue shows only after a click | The same |

Built:

- The Page state list is on the views' row, after them. The closed box names
  only the last click; the open list adds each choice's count and every
  click on a second line. Two page states that end with the same click say
  every click. A line under the bar that said every click ("To get here,
  click “Open Maizey Chat”, then “Expand to full screen”.") was removed on
  2026-12-18, the developer's decision: with the list closed, only the last
  click shows.
- Previous element and Next element go through every flagged element of the
  page, in the Page state list's order, and change the page state when they
  leave one. Focus stays on the button; the copy opens on the element the
  stepper was going to (the last one after Previous); the number on the
  highlight is the page's. HTML view steps the same way.
- The page states not on screen are counted in the background from their
  saved copies. The page as it loaded is counted only from a saved copy: the
  server now says whether one exists (`saved_copy`), so counting never loads
  the live site.
- A saved copy is fetched once, not again every 5 seconds, since it never
  changes.

Tradeoffs told to the developer: the stepper and the list both change the
page state (the repo's "One control, one job" rule); the developer chose
both. The buttons keep "element", not "occurrence", because one element can
hold several occurrences (FlaggedStepper). With several flagged elements,
the stepper still wraps to a second row in a 1440 px window.

Checked on 2026-12-17, in one hidden browser on a made-up report: pictures
at 1440 px (light and dark) and 320 px (no sideways scroll); the number on
the highlight matches the stepper; and where focus goes, traced with focus
events, when Next and Previous cross page states in both views. That trace
found focus falling to the page in HTML view: for one render the new
page state's code was numbered from the old place, which made Next look like
the last element and disabled it. DomSource now resets its place while
rendering, and the trace shows the pressed button keeping focus both ways.
`make lint`, `make typecheck` and the build pass. The new and changed UI
tests are written but have not been run. Not checked: a screen reader,
Firefox.

Found, not changed (existing behaviour): when Next reaches the last element,
or Previous the first, the button is disabled while it has focus, and
Chromium moves focus to the page (SC 2.4.3 Focus Order, Level A).

### The drawer row as a toolbar (2026-12-18)

The developer found the row of drawer buttons over the page copy (**Issue
guidance**, **Scan evidence**, **AI analysis assistant**, **Manual review**,
**Element information**) still ugly, and asked how other apps draw a row of
buttons like it before changing it.

| Found | Where |
| --- | --- |
| Subtle buttons "are best used in spaces where it's already clear items can be interacted with", such as toolbars | Atlassian, Button |
| An ActionBar's buttons have no border or background until hovered, keep 8px from a bordered box's edge, and all have the same kind of content | GitHub Primer, ActionBar guidelines |
| A toolbar's buttons are subtle by default; many minor actions use subtle or transparent buttons "to avoid a busy layout" | Microsoft Fluent 2, Button usage and the Toolbar source |
| macOS toolbar items have no bezel | Apple, Human Interface Guidelines, Toolbars |
| Weak signifiers cost readers time and certainty; keep some sign that a thing can be pressed | NN/g, "Flat UI Elements Attract Less Attention and Cause Uncertainty" |
| WCAG does not ask for a visible edge on a button its words identify, but encourages one for readers with cognitive disabilities | Understanding SC 1.4.11 Non-text Contrast |
| VS Code's panel (Problems, Output, Terminal) is a row of underlined tabs | VS Code |

Built: the app's ghost buttons, 4px apart. Each has an icon, its words and
the arrow, 6px apart, with 10px at each side (the developer chose this from
three drawn spacings: with 8px and 12px the row was 1,028px wide and its last
button went to a second line in a 1366px window; now it is 986px and fits),
in the quiet text colour, with a light fill under the pointer; the
open one is navy (light blue in dark), like the chosen view above. The icons
are the ones the app already uses for each subject: a light bulb for a rule's
guidance, the scanning eye for what the scan recorded, sparkles for AI, the
clipboard for manual checks, "i" for information. Not built: underlined tabs
(a tab row says one is always chosen, and the line under the report tabs was
removed), pills (too round), and the grey buttons as they were.

The cost, told to the developer: no edge at rest, which WCAG allows and the
W3C still encourages. The icon, the arrow, the row and the hover fill are
what say "button".

Checked in one hidden browser on a made-up report: pictures at 1440 px in
light and dark, closed and with one drawer open, and at 320 px, where the
buttons wrap one to a line and nothing scrolls sideways. `make lint`, `make
typecheck` and the build pass. The UI tests that cover the row find its
buttons by name, which has not changed; they have not been run.

**Taken back (2026-12-18).** Reviewers on the developer's team found the
borderless buttons did not look enough like buttons for most people to tell
them apart from the text around them, and chose the grey buttons as they were.
The developer asked for them back. The row is again the app's quiet
(secondary) buttons: a grey fill and an edge, 8px apart, words and the arrow,
with no icons, as on 2026-12-17. This is the cost the toolbar section above
names (NN/g's weak signifiers, and the edge Understanding SC 1.4.11
encourages). Measured in one hidden browser on a made-up report, with a
fifth button added for AI analysis assistant: the five are 961px wide and fit
on one line in a 1366px window; at 1280px the last one goes to a second
line, as it did before the toolbar. Pictures at 1440px, closed and with Scan
evidence open, in light and dark, match the picture the team chose.
`make lint`, `make typecheck` and the build pass; the UI tests have not been
run (they find the buttons by name, which has not changed).

### Checks in parts, scroll bars, and two tables' columns (2026-12-18)

**Checks in three parts.** The developer asked whether New scan's Checks
group, thirteen settings in one ruled run, should be split, and how other
tools do it.

| Found | Where |
| --- | --- |
| "Group related settings under section headers"; sub-options go in an expander under their setting | Microsoft, Guidelines for app settings |
| Group settings "in smaller relevant groups" with "headings between groups"; a separate screen only for "15 or more settings"; a dependent setting goes below the one it depends on | Android, Settings |
| The crawl settings come in labelled blocks (Resource Links, Page Links, Crawl Behaviour) | Screaming Frog |
| The rule engine version, the standard and best practices sit together, apart from scan size | Deque axe Monitor, Basic Settings |
| Chunked content is easier to scan, understand and remember | NN/g, "How Chunking Helps Content Processing" |

Built: **Standard**, **Checks on each web page** (the developer's wording)
and **Documents**, each a fieldset whose legend holds a level 3 heading with
an icon in a small tinted square (SettingsGroup's new `section` look), 32px
apart. The forms question moved to the end of its part, in a padded row.
Not built: Documents as a fifth disclosure, small uppercase headings (some
screen readers spell short uppercase words), a tinted panel per part.

**One scroll bar style.** The wide tables' bar became every scroll bar's
style, the page's own included. Its grey passed 3:1 only on white, so it is
now a steel blue (#6E83A3) with 3.25:1 or more on every surface, light or
dark, and the accent colour under the pointer.

**Reports columns.** The sizing rows now hold every site in the list, so
the columns are the same on every page; a badge's screen-reader-only words
had also given the table an up-and-down scroll bar.

**Images columns.** Text in the image and Current alt text are 19% of the
table each: a quarter, then a fifth, pushed "Suggest alt text" onto two
lines at 1280px.

Checked in one hidden browser, with scroll bars shown where they mattered:
New scan at 1280 px in light and dark and at 320 px, nothing scrolling
sideways; Reports on 31 made-up sites at 1600 and 1100 px, column widths
equal on pages 1 to 3 and no up-and-down overflow; Images at 1280, 1600 and
1920 px. `make lint`, `make typecheck` and the build pass. The UI tests
were updated or added and have not been run.

### The drawer row's look, and HTML view's tools in the View bar (2026-12-18)

**The drawer row.** After the grey buttons came back, the developer asked
whether they could look like buttons and still be cleaner. Three options
were drawn on the page, in light and dark: white buttons with the soft
shadow, like Next element and Hide highlights in the View bar; an edge and
no fill; white buttons on a light grey strip. The developer first chose the
white buttons, then, before they were committed, kept the grey ones, and then
asked for the buttons to copy the colour and shadow of Search in the sidebar.
That is the white buttons' look: inside a card a quiet button is otherwise a
light blue-grey tint, and a new class, `btn-raised` (styles.css), gives the
drawer row the page's look instead. Measured in a hidden browser: the drawer
buttons' fill, shadow and edge are the same as Search's, and as Next
element's, in light and in dark; the open one is still navy (light blue in
dark). Other quiet buttons inside cards keep the tint.

**HTML view's tools.** In HTML view, Previous element, Next element and Copy
page code were in a row above the code, at its right edge, while Page view's
Previous / Next are in the View bar. The developer asked for them in the bar.
They are now after the views and the Page state list, in the same place as
Page view's, and Copy page code is where Hide highlights is in Page view
(SC 3.2.3 Consistent Navigation, Level AA). This follows the developer's
move of HTML view's notes into the bar on 2026-12-15. `DomSource` still owns
them and draws them into the bar through a portal (`controlsIn`), so how they
work has not changed. The line count ("17 lines") stays above the code.

Checked in one hidden browser on a made-up report: at 1440 px the two views'
bars match; Next element moves the code's cursor to the next flagged element
and keeps focus; Tab from Copy page code goes into the code; at 320 px the
buttons wrap one to a line and nothing scrolls sideways. `make lint`, `make
typecheck` and the build pass. A check that the buttons are in the bar, not
the code's panel, was added to `test_header_and_view_notes`
(`tests/ui/test_inspector_review.py`); it has not been run.

### One element in both views, the drawer row in HTML view, and icons (2026-12-18)

The developer asked whether the drawer row (Issue guidance, Scan evidence,
AI analysis assistant, Manual review, Element information) should be in HTML
view too, and whether icons would help. Built on request, not committed.

**One element.** Each view had its own place among the flagged elements:
Page view said "26 of 26" while HTML view said "24 of 26", and Manual review
and Element information were always about Page view's element. Showing the
row in HTML view as it was would have let a review be saved for one element
while the code showed another. Now HTML view opens on Page view's element
(`DomSource`'s `start`), and its Previous / Next move Page view's copy too
(`onMove`, `goToPageMark`). Page view's panel stays laid out behind HTML
view, invisible, with no height and `inert`, instead of `hidden`, because a
hidden frame has no layout and Element information would measure the
element as having no size. Across page states, HTML view now waits for the
copy to open on the element, as Page view does. The two views share the
element only while both found the same number of flagged elements (each
finds them in document order); otherwise HTML view steps on its own and
leaves out the drawers about the element.

**The row in HTML view.** Written once (`analysisBar`) and drawn at the top
of the open view's card, so no id is in the page twice. Tab from Copy page
code now reaches the row before the code, as in Page view, where Tab from
Hide highlights reaches the row before the copy.

**Icons.** The ones the app already uses for each subject, before the words,
hidden from screen readers. W3C COGA pattern 4.2.7, "Use Icons that Help the
User", asks for familiar icons on controls, one meaning each, and warns
against pages dense with icons; NN/g's "Icon Usability" finds most icons
ambiguous, so the words stay. 6px between icon, words and arrow, 10px at
each side: the five buttons are 1,011px wide and fit on one line in a 1366px
window (1,012px of room); at 1280px the last one wraps, as before. While
Manual review says "Not saved yet" the row is wider and wraps at 1366px too,
as it did without icons.

Checked in one hidden browser on made-up reports: HTML view opens on Page
view's element and the code's cursor is on it; Previous in HTML view moves
Element information to the other element, with its measured size; Page view
comes back on that element; an unsaved review keeps its notes and "Not saved
yet" across the change of view; across page states in HTML view the count,
the code's cursor and Element information's locator agree both ways, and the
pressed button keeps focus; Page view's region is not in the accessibility
tree while HTML view shows. Found, not changed (existing behaviour): Previous
on the first element is disabled while it has focus, and focus falls to the
page (SC 2.4.3 Focus Order, Level A), as with Next on the last one.

**HTML view's two lines removed (the developer's request, the same day).**
"Page code (DOM), as the browser built it" and "2 flagged elements are
marked in the code below." are gone from the View bar, so in HTML view it is
one line, as in Page view. The count is in the stepper; the code is still
named "Page code (DOM)" for screen readers. Lost: that this is the code as
the browser built it, not the file the site sent (it could go in the "?"
beside the views, if the developer wants it kept). The notes that say
something is wrong stay: no flagged element found in this code, and "Cut
short". `test_header_and_view_notes` now checks the two lines are gone.

Tests: a new `test_both_views_are_on_one_element`
(`tests/ui/test_inspector_review.py`); the four places in
`tests/ui/test_inspector_stepping.py` that pressed Tab from Copy page code
into the code now press it from the control just before the code.

Run before the merge the developer asked for: every `tests/ui/test_inspector_*.py`,
`test_page_inspector.py`, `test_routes.py`, `test_accessibility_axe.py` and
`test_control_text_purpose.py`: 290 passed, 5 failed. One was the new test,
which read the drawer row before HTML view had drawn it. Four were Page state
tests from row 15, written then and not run until now: they read the box's
whole text, which also holds every choice laid out unseen to set its width,
and expected no space before the full stop in each choice's name, where
Chromium puts one that a screen reader does not say. The tests now read the
visible text (`use_inner_text`) and allow the space; the code did not
change. All five pass.

### What was checked on 2026-12-15

On made-up reports in a hidden browser, against the new build:

- Contrast: 3,480 pairs of colours, none below its limit. Lowest text 7.29:1
  in light and 7.07:1 in dark; lowest outline 3.07:1 and 3.33:1. The same
  checker found 16 failures in the old stylesheet.
- axe, with its Level A, AA and AAA rules and best practices: 18 screens, each
  in light, dark and the Most contrast setting of both. No violations. Then
  ten more states (open menus, dialogs, the page inspector, page details, an
  opened site) in light and dark. This found one miss, now fixed: blue words on
  a blue tint were 6.4:1 in a highlighted row in the dark theme. The contrast
  checker now checks tags on highlighted rows too.
- No sideways scroll on Reports, Issues and New scan at 320 px.
- Keyboard focus: a 3 px ring on every control looked at, in both themes.

On 2026-12-16, after the sidebar, top bar and main button changed:

- Contrast: 9,336 pairs, none below its limit. The count grew because every text
  pair is now also checked inside the bars' shadows, where words only pass
  through while scrolling. The limit there is AA's 4.5:1; the lowest is 6.84:1
  in light and 5.50:1 in dark.
- axe, on the same 18 screens and four settings: no violations.
- A first version of the shadow, 88 px wide, dimmed the page title and the first
  number in the dark theme. It now ends before the content starts.
- The browser's imitation of Windows High Contrast showed that the plus sign on
  New scan was navy on black in the dark theme, and it is all that shows on the
  collapsed sidebar. It now takes the button's own text colour there.

Not checked: a person using a screen reader, real Windows High Contrast (the
browser's imitation of it was used), and Safari or Firefox.

### WCAG A and AA failures found and fixed on 2026-12-16

Found by checking 29 screens at 320 px (what 400% zoom gives on a 1280 px
screen), with the text spacing that SC 1.4.12 names, and with the Tab key. axe reports none of these; it lists
the names on plain elements only as "needs review".

| Where | What failed | Fix |
| --- | --- | --- |
| Reports, 320 px | SC 2.4.11 Focus Not Obscured (Minimum). Tab moved to "Issue types", "Pages" and "Open latest scan" while each was wholly behind the fixed Site column. | A table scrolls until the focused control shows in full. On a phone, where the fixed column leaves under 126 px, it scrolls away with the rest. |
| An image's page; Images, grouped by issue type; Rule check issues by rule, 320 px | SC 1.4.10 Reflow. The page was 361 px wide; WCAG numbers and rule names were cut off by the card. | One shared group header whose words wrap. Status lists go under their label when there is no room. |
| Coverage, 320 px | SC 1.4.10. The page was 388 px wide, with badges drawn over the check names. | The badge takes its own line; names and facts stack. |
| Top bar's trail, Issues' scan notes, Compare reports' lists | SC 1.4.12 Text Spacing. With wider spacing, words were cut off or ran out of their card. | The trail is measured again, notes wrap, and a list's chosen value takes a second line. |
| Report tabs and the phone's top bar | SC 1.4.12. The fill stopped short of the chosen tab's last letter, "New scan" covered the end of "axcess", and "Reports" became "Repor…". | The fill is measured again; the word "axcess" gives way to the logo's mark; the bar's gap is smaller on a phone. |
| A page's details, scan status labels, manual checks of a sign-in scan | SC 4.1.2 Name, Role, Value, Level A. Names sat on plain `div` and `span` elements, which cannot have one, so a screen reader could leave them out. One was the occurrence a link moves focus to. | `article` and `section` elements, and hidden real text ("Scan status: "). |
| Page inspector, **Show at full width** | SC 1.4.1 Use of Color, Level A. It looked the same on and off. | Filled, with a tick, when on. |

Also brought to this app's own Level AAA rules: 44 px targets for the older
breadcrumbs, Coverage's occurrence links and the "pages with this image" buttons
(SC 2.5.5), and 80 characters or fewer for the line under Compare reports' title
(SC 1.4.8).

How it was checked, on made-up reports in a hidden browser:

- Contrast: 9,408 pairs, none below its limit. Lowest text 7.29:1 in light and
  7.05:1 in dark; lowest outline 3.07:1 and 3.47:1.
- Contrast with the pointer on each control: 600 controls in both themes at each
  contrast setting, none below 4.5:1. This was never checked before. The open
  tab could not be measured this way (its fill is a separate element); the
  contrast checker has its colours.
- axe: 29 screens in light, then 18 screens in light, dark and the Most contrast
  setting of both, and 20 open menus, dialogs and drawers. No violations. It first
  caught a mistake in this round: in dark with Most contrast, the chosen option
  in Settings was white on a light fill (2.25:1), because a line colour was used
  as a fill. The fill now has its own colour, `surface-lifted`, and the contrast
  checker covers it.
- At 320 px on all 29 screens, with normal and with wide text spacing: no page
  scrolls sideways and no words are cut off, except table cells and long crumbs
  cut with dots on purpose. The same at 1280 px with wide spacing.
- Tab key through all 29 screens at 1280 and 320 px: no control hidden.

Not checked: a person using a screen reader, real Windows High Contrast (the
browser's imitation was used), Safari and Firefox. The sign-in scan's own report
pages were not opened, because the made-up reports have none.

### What was checked after the title, numbers and corners changed

2026-12-16, on the same made-up reports:

- Corners: about 3,000 on 29 screens, with menus open on four of them, against
  a build from before the overhaul. They match, apart from the switches named
  under "Corners", one difference of 1 px, and parts the overhaul added or
  redrew. This found the focus ring on a fold-out section's header had turned
  square; it has its 8 px back.
- Title and numbers, on 16 screens: nothing is as large as the title or bolder.
- At 320 px: no words cut off on those 16 screens, with normal and with wide
  text spacing (checked before the corners changed), and no sideways scroll on
  the four opened after.

Not run again: axe and the contrast checker. No colour changed.

### What was checked after the dark colours changed

2026-12-16, on the same made-up reports:

- Contrast: 10,488 pairs, none below its limit. Lowest dark text 7.31:1, lowest
  dark outline 3.60:1. In a bar's shadow, 5.77:1. The light theme is unchanged.
- axe in the dark theme, with its Level AAA rules on: 29 screens, then eight
  screens at each of the two stronger contrast settings. No violations. Reports
  again with a site open, after its shade changed: light, dark, and dark at 390 px.
- By eye: eight screens, with a site opened on Reports and the filter menu open
  on Issues.

Not checked: the colour-vision settings by eye (the contrast checker covers
them), and a dark screen on real low-cost or OLED displays.

### Speed, before the overhaul and after it

2026-12-16, six screens in a hidden browser without a graphics card, each
opened with nothing saved from an earlier visit. "Slow" has the processor
slowed four times. Times are the middle of five (slow: three) runs.

| | Before the overhaul | Now |
| --- | --- | --- |
| Download: scripts, styles, fonts (compressed) | 390, 14 and 184 kB | 390, 15 and 184 kB |
| Largest part of the page shown | 404 to 736 ms | 412 to 744 ms |
| The same, slow | 612 to 1,032 ms | 620 to 1,036 ms |
| Work for a 2.5 second scroll, slow: Issues | 158 ms | 153 ms (615 ms before the light was moved) |
| The same, Coverage | 158 ms | 158 ms (1,091 ms) |
| The same, Settings | 163 ms | 153 ms (1,657 ms, and it dropped frames) |

Moving the light changed no pixel of the sidebar or the top bar by more than 2
of 255 levels, at three scroll places in both themes, at 1440 and 390 px (leaving
out the menu button, which the pointer rested on in one picture of a pair).

### The public site follows the app (2026-12-31)

The developer asked for the public site (`site/`) to be refreshed with this
design, on its own branch from `main`. The site is Astro with Starlight, so
it cannot share the app's Tailwind classes; it copies the app's values into
its own tokens in `site/src/styles/theme.css`, which says where each one
comes from. What it took:

| Part | On the site |
| --- | --- |
| Page | `#f0f3f8` with the app's light at the top (`body::before`, not a fixed background); dark is the ink `#07090d` |
| Header and sidebar | the page under a 65% veil of the card colour and the bars' faint shadow, no line; the line under a page's title and beside "On this page" are gone too |
| Current page in the sidebar | a white card with the small shadow and a 4 px bar, as in the app; in dark the light blue at 20% |
| Cards | every box on every page: card colour, hairline, 8 px corner, card shadow (`Card.astro`, `Steps.astro` and each page's boxes) |
| Buttons | the main one flat (`--ax-action`); the others the quiet button, white with the small shadow on the page and a link-colour tint inside a card |
| Headings | title 32 px bold and tight; a guide's h2 24 px, h3 20 px, so nothing outweighs the title |
| Tables | a white card, soft header band, faint stripes, the column lines kept |
| Home page | its own palette (`--h-*`) is now aliases of the shared tokens; the sections no longer alternate grey and white bands |

Kept as they were, because they were recorded decisions: the home page's
layout (2026-10-03) and its lighter, larger hero heading (2026-10-06), the
round number circles, and the line above the footer. The pictures of macOS
and Windows windows on Get started keep their own 12 px corners, since they
show those systems, not Axcess. "More contrast" in the reader's system brings
real outlines back (`prefers-contrast: more`), and Windows High Contrast
draws every hairline, which is a real border.

Checked by building the site and looking at the home page, Get started, What
it checks, Questions and Reading your report in light and dark at 1440 px and
390 px, in forced colours, with more contrast, and without scripts. Every
text colour was measured on every surface it lands on (7:1 or more; the
quiet button's dark hover fill only ever holds full-strength text, 7.8:1).
The site's tests (`make site-test`) have not been run yet.

### Left alone, for the developer to decide

- Outlines on cards and buttons. The developer asked for them back on
  2026-12-16, then kept that change to corners only. They are still off, except
  in the contrast settings and Windows High Contrast.
- The older Findings page cuts long cells with dots. The whole words are on the
  page each row opens.
- The top bar is empty on Reports, Settings and Coverage at desktop width. Wise
  puts its account menu there. Axcess has nothing that belongs there yet.

## Sources

- Wise: [components](https://www.npmjs.com/package/@transferwise/components),
  [type case study](https://nessgrixti.com/portfolio/wise-typography/),
  [rebrand interview](https://the-brandidentity.com/interview/how-the-ragged-edge-and-wise-teams-came-together-to-craft-a-pivotal-rebrand-for-the-worlds-money)
- GoFundMe: [rebrand case study](https://www.lancebarrera.com/gofundme-rebrand),
  [design system, with GoFundMe Pro](https://www.lancebarrera.com/gofundme-design-system),
  [organizer dashboard](https://www.saasframe.io/examples/gofundme-dashboard)
- Wise signed in on the web, on Mobbin:
  [account](https://mobbin.com/explore/screens/1e993687-25cd-4c48-9e6b-42762db4f1b9),
  [one balance](https://mobbin.com/explore/screens/d1fa0412-38fe-4fa9-8bcd-3fe8d52dc910),
  [before the rebrand](https://mobbin.com/explore/screens/38a08ae6-d0d9-49fa-98d5-affdcfbeb924)
- Wise in dark: [signed in on the web](https://mobbin.com/explore/screens/d9223593-f3c2-4a80-819e-959b17c68b82),
  [developer site](https://docs.wise.com/),
  [the setting's name and place](https://github.com/darkreader/darkreader/pull/16029)
  (from the Dark Reader extension; Wise has published nothing found about it)
- Wise on the web, more: [payment](https://mobbin.com/explore/screens/1aa82fa3-cde8-49e9-840a-66567f8d8940),
  [filters](https://mobbin.com/explore/screens/a764307a-8324-4fc5-961d-96449d15ed5b),
  [settings](https://mobbin.com/explore/screens/b84d215c-c0ab-492e-8725-6144f15f078b)
- GoFundMe Pro: [what is new, first half of 2026](https://pro.gofundme.com/c/blog/new-on-gofundme-pro-h1-2026/)
- Cash App: [identity](https://www.fionnbreen.com/project/cash-app-identity),
  [help: account activity](https://cash.app/help/6540-view-cash-app-account-activity)
- Dark web apps at desktop width, on Mobbin:
  [Deel](https://mobbin.com/explore/screens/2a8fb1a1-425b-49d9-acbd-f97f2d6a113b),
  [Databricks](https://mobbin.com/explore/screens/c2906fac-d2b5-461d-a72a-0d01d690e233),
  [WorkOS](https://mobbin.com/explore/screens/1ab3749b-a6fe-4970-8c29-670228b23c29),
  [Attio](https://mobbin.com/explore/screens/e1d995d2-5338-40c8-a45e-c4ef66b9da13),
  [Midday](https://mobbin.com/explore/screens/2bceab44-fef4-4246-a6de-13e9a72bcf6b),
  [Jobber](https://mobbin.com/explore/screens/ef1dc589-8552-457d-a35e-ac87efff11d1)
- Material Design 3: [dividers](https://m3.material.io/components/divider/guidelines)
  (read through a search extract, not the full page)
- Nielsen Norman Group: [breadcrumbs](https://www.nngroup.com/articles/breadcrumbs/),
  [common region](https://www.nngroup.com/articles/common-region/),
  [tooltips](https://www.nngroup.com/articles/tooltip-guidelines/),
  [data tables](https://www.nngroup.com/articles/data-tables/),
  [aesthetic-usability effect](https://www.nngroup.com/articles/aesthetic-usability-effect/)
- Enders: [zebra striping](https://alistapart.com/article/zebrastripingmoredataforthecase/)
- Dark colours: [GitHub Primer](https://github.com/primer/primitives),
  [Radix](https://github.com/radix-ui/colors),
  [Catppuccin](https://github.com/catppuccin/palette),
  [U-M Library](https://design-system.lib.umich.edu/visual-elements/colors/),
  [a table of twelve apps](https://themeandcolor.com/blog/app-dark-mode-colors),
  [Atlassian on fewer blue tints](https://community.developer.atlassian.com/t/a-visual-refresh-of-our-ui-foundations-is-coming/84949),
  [Linear on a more neutral look](https://linear.app/now/how-we-redesigned-the-linear-ui),
  [Linear's colours, sampled](https://github.com/rebuildup/my-web-2026/pull/299),
  [a review of the studies](https://csarko.sh/research/check-your-eyes-before-your-theme)
- Linear: [design refresh](https://linear.app/now/behind-the-latest-design-refresh),
  [how the interface was redesigned](https://linear.app/now/how-we-redesigned-the-linear-ui)
- Vercel: [web interface guidelines](https://vercel.com/design/guidelines)
- Emil Kowalski: [great animations](https://emilkowal.ski/ui/great-animations),
  [practical animation tips](https://emilkowal.ski/ui/7-practical-animation-tips)
- Josh Comeau: [designing shadows](https://www.joshwcomeau.com/css/designing-shadows/)
- Apple: [dark mode](https://developer.apple.com/design/human-interface-guidelines/dark-mode)
- Tuch and others, 2012:
  [visual complexity and first impressions](https://research.google/pubs/the-role-of-visual-complexity-and-prototypicality-regarding-first-impression-of-websites-working-towards-understanding-aesthetic-judgments/)
