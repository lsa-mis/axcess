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
| The main button in the dark theme | Maize with navy words. |
| The lines between table columns | **Kept.** `test_every_table_has_lines_between_its_columns` checks them. |
| A box behind the report's large numbers | **None.** They stay on the page. |

Asked for on 2026-12-16, after seeing the new look in the app:

| Request | Done |
| --- | --- |
| Set the sidebar and the top bar apart again, with large light shadows and not with lines. | Both have a lighter fill than the page and a shadow that fades out before the content starts. The sidebar lies above the top bar. |
| The main button is too much. Keep the shape, make it flat. | One solid colour: no gradient, no light along the top, no shadow. |
| The shadow is too much and the numbers are slightly too big. Look at how the three handle desktop, then iterate. | The bars' shadow is less than half as strong, and a card's two wide layers are about half. The numbers are 40 px, the size of the page title (they were 56 px). See "How the three handle desktop". |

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
| Very round shapes, in steps. | Wise: 10 px fields, 16 and 24 px cards, 32 px large, full pills for buttons. | A pill is a button, a rounded rectangle is a field, a large radius is a card: shape says what a thing is. |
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
steps the surface lighter instead. Cash App publishes nothing about its
dark mode, and what others write about it disagrees, so nothing here rests
on it.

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
| A corner inside a corner is smaller by the gap between them. | Vercel's guidelines. | 20 px card, 12 px box inside it. |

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
  above a table, so they match the title and never exceed it.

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
| Card | 8 px, grey outline, small shadow | 20 px, hairline, wide layered shadow |
| Dark card | nearly the page's colour, outlined | clearly lighter, a thin light along its top |
| Button | 8 px rectangle, outlined | pill; the main one flat solid navy (maize in dark), the others a quiet fill |
| Text field | outline at 1.6 to 1.8:1 (**failed SC 1.4.11**) | 12 px, outline at 3:1 or more |
| Page title | 28 px semibold | 40 px extra bold, tight (32 px on a phone) |
| Report numbers | 30 px semibold | 40 px extra bold, tight (32 px on a phone), as large as the title |
| Sidebar, top bar | outlined, shadowed, gradient | lighter than the page, a wide faint shadow, no lines; the current place is a white card |
| A choice of a few | each screen drew its own | one shape: pills on a recessed track |
| Table | fill, lines and outline | white, soft header band, stripes, faint lines, row tint on hover |

### Where it is in the code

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
| 9 | UI tests (`make test`) | **Not run.** They run before a merge (AGENTS.md, Verification). |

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

### Left alone, for the developer to decide

These were there before and are outside this request:

- **Show at full width** in the page inspector does not look pressed when it is
  on. Its state is only in the code, for screen readers.
- On Coverage, the link with the number of occurrences is 21 px tall. This app
  asks for 44 px (SC 2.5.5, AAA).
- On Compare reports, the line under the title is 142 characters long on a wide
  screen. This app asks for 80 or fewer (SC 1.4.8, AAA).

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
- Cash App: [identity](https://www.fionnbreen.com/project/cash-app-identity)
- Material Design 3: [dividers](https://m3.material.io/components/divider/guidelines)
  (read through a search extract, not the full page)
- Nielsen Norman Group: [data tables](https://www.nngroup.com/articles/data-tables/),
  [aesthetic-usability effect](https://www.nngroup.com/articles/aesthetic-usability-effect/)
- Enders: [zebra striping](https://alistapart.com/article/zebrastripingmoredataforthecase/)
- Linear: [design refresh](https://linear.app/now/behind-the-latest-design-refresh),
  [how the interface was redesigned](https://linear.app/now/how-we-redesigned-the-linear-ui)
- Vercel: [web interface guidelines](https://vercel.com/design/guidelines)
- Emil Kowalski: [great animations](https://emilkowal.ski/ui/great-animations),
  [practical animation tips](https://emilkowal.ski/ui/7-practical-animation-tips)
- Josh Comeau: [designing shadows](https://www.joshwcomeau.com/css/designing-shadows/)
- Apple: [dark mode](https://developer.apple.com/design/human-interface-guidelines/dark-mode)
- Tuch and others, 2012:
  [visual complexity and first impressions](https://research.google/pubs/the-role-of-visual-complexity-and-prototypicality-regarding-first-impression-of-websites-working-towards-understanding-aesthetic-judgments/)
