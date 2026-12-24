# Accessibility evidence inventory, Scan #1

_Generated 2026-04-22 12:00 UTC by Axcess._

> This is a raw, status-bearing evidence inventory, including review leads and informational records. Use the stakeholder audit export for the expert-reviewed remediation worklist; neither artifact certifies conformance.

## Scan metadata

- **Seed URL:** https://example.org/
- **Status:** completed
- **Started:** 2026-04-22T12:00:00
- **Finished:** 2026-04-22T12:30:00
- **Pages crawled:** 5
- **Image-analysis evidence records:** 4
- **axe-core failed-rule evidence:** 74 (scanned 5 of 5 pages)
- **Siteimprove Alfa outcomes:** 1 failed; 1 marked Not sure (evaluated 2 of 5 pages)
- **Errors:** 1

## Executive summary

Retained 1 critical, 2 minor, 1 informational image-analysis evidence record(s) across the crawled pages. Status and expert review determine whether any record belongs in a remediation worklist.

| Severity | Count |
| --- | ---: |
| critical | 1 |
| major | 0 |
| minor | 2 |
| info | 1 |

## Top 4 image-analysis records

### [critical] Finding #1, priority 9.10
- **Outcome:** Not sure: a person must decide; not a WCAG failure until then
- **Review status:** new
- **Classification:** essential
- **Alt adequacy:** missing
- **Image:** https://example.org/banner.png
- **OCR text:** 'BUY WIDGETS NOW'
- **VLM rationale:** Promotional banner with text as image.
- **Detector suggestion (verify before action):** This image contains essential text but has no alt attribute. Replace it with real HTML text or add alt="" plus visible text on the page. Minimum: set alt to the image's full visible text.
- **Occurrences:** 2
  - https://example.org/, alt='(missing)', above fold
  - https://example.org/about, alt='(missing)'
- **Review:** http://127.0.0.1:8765/findings/1

### [minor] Finding #3, priority 3.69
- **Outcome:** Not sure: a person must decide; not a WCAG failure until then
- **Review status:** new
- **Alt adequacy:** missing
- **Image:** https://example.org/hours.png
- **OCR text:** 'OPEN DAILY 9-5'
- **Detector suggestion (verify before action):** Image contains text but has no alt attribute. Add alt conveying the image's text, or mark it decorative with alt="".
- **Occurrences:** 1
  - https://example.org/contact, alt='(missing)'
- **Review:** http://127.0.0.1:8765/findings/3

### [minor] Finding #4, priority 3.10
- **Outcome:** Not sure: a person must decide; not a WCAG failure until then
- **Review status:** new
- **Alt adequacy:** inadequate
- **Image:** inline-svg://https://example.org/blog#0
- **Detector suggestion (verify before action):** Alt is missing or doesn't match the image's visible text. Update it to reflect the text in the image.
- **Occurrences:** 2
  - https://example.org/blog, alt='Company\rlogo'
  - https://example.org/, alt='Company\rlogo'
- **Review:** http://127.0.0.1:8765/findings/4

### [info] Finding #2, priority 1.69
- **Outcome:** For information: not a problem to fix
- **Review status:** new
- **Classification:** logo
- **Alt adequacy:** adequate
- **Image:** https://example.org/logo.png
- **OCR text:** 'Acme Corp'
- **VLM rationale:** Brand mark.
- **Detector suggestion (verify before action):** Good, logo alt names the brand. No action required.
- **Occurrences:** 1
  - https://example.org/, alt='Acme Corp'
- **Review:** http://127.0.0.1:8765/findings/2

## All image-analysis evidence

| # | Status | Outcome | Severity | Score | Classification | Adequacy | Image |
| ---: | --- | --- | --- | ---: | --- | --- | --- |
| 1 | new | Not sure: a person must decide; not a WCAG failure until then | critical | 9.10 | essential | missing | https://example.org/banner.png |
| 3 | new | Not sure: a person must decide; not a WCAG failure until then | minor | 3.69 | n/a | missing | https://example.org/hours.png |
| 4 | new | Not sure: a person must decide; not a WCAG failure until then | minor | 3.10 | n/a | inadequate | inline-svg://https://example.org/blog#0 |
| 2 | new | For information: not a problem to fix | info | 1.69 | logo | adequate | https://example.org/logo.png |

## WCAG DOM-engine findings

axe-core found 74 violation(s) across 5 page(s); Siteimprove Alfa returned 1 failed outcome(s) and 1 expert-review lead(s) across 2 page(s).

| WCAG level | Count |
| --- | ---: |
| A | 45 |
| AA | 29 |
| AAA | 1 |
| best-practice | 5 |

**Scope reminder.** Each finding records its source. axe-core and Siteimprove Alfa are complementary automated methods, not conformance verdicts. Alfa `cantTell` outcomes are explicitly expert-review leads; manual evaluation remains required.

### Top 30 DOM-engine findings

### [critical] fixture-rule-12, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 12 synthetic check
- **Page:** https://example.org/
- **Target:** `#fixture-12`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-12
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-41

### [critical] fixture-rule-20, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 20 synthetic check
- **Page:** https://example.org/
- **Target:** `#fixture-20`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-20
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-52

### [critical] fixture-rule-24, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 24 synthetic check
- **Page:** https://example.org/
- **Target:** `#fixture-24`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-24
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-57

### [critical] fixture-rule-36, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 36 synthetic check
- **Page:** https://example.org/
- **Target:** `#fixture-36`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-36
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-73

### [critical] image-alt, SC 1.1.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Images must have alternative text
- **Page:** https://example.org/
- **Target:** `main > img.banner`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/image-alt
- **How to fix it:**
  1. Add alt text that says what the image means.
  2. In a link or button, say what it does.
  3. Only decoration? Use alt="".
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-5

### [critical] keyboard-trap-stuck, SC 2.1.2 (Level A)
- **Source:** Keyboard check
- **Outcome:** Measured: a person must confirm it on the page; not a WCAG failure until then
- **Rule:** Keyboard users must be able to leave the component.
- **Page:** https://example.org/
- **Target:** `#menu-trap`
- **Why it failed:** Measured focus exit behavior: 4 Tab attempts and 4 Shift+Tab attempts remained on #menu-trap (8 failed exit attempts total).
- **Docs:** https://www.w3.org/WAI/WCAG22/Understanding/no-keyboard-trap.html
- **How to fix it if it is confirmed:**
  1. Let Tab and Shift+Tab move focus out. Look for a script that blocks Tab.
  2. If it needs another key to leave, say so before and inside it.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-78

### [critical] fixture-rule-12, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 12 synthetic check
- **Page:** https://example.org/about
- **Target:** `#fixture-12`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-12
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/2#finding-42

### [critical] fixture-rule-16, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 16 synthetic check
- **Page:** https://example.org/about
- **Target:** `#fixture-16`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-16
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/2#finding-47

### [critical] fixture-rule-24, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 24 synthetic check
- **Page:** https://example.org/about
- **Target:** `#fixture-24`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-24
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/2#finding-58

### [critical] fixture-rule-36, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 36 synthetic check
- **Page:** https://example.org/about
- **Target:** `#fixture-36`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-36
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/2#finding-74

### [critical] fixture-rule-04, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 04 synthetic check
- **Page:** https://example.org/blog
- **Target:** `#fixture-04`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-04
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/5#finding-31

### [critical] fixture-rule-32, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 32 synthetic check
- **Page:** https://example.org/contact
- **Target:** `#fixture-32`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-32
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/3#finding-68

### [critical] label, SC 4.1.2 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Confirmed as a problem; risk accepted
- **Rule:** Form elements must have labels
- **Page:** https://example.org/contact
- **Target:** `input[type=text]`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/label
- **Status:** accepted_risk
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/3#finding-18

### [critical] fixture-rule-08, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 08 synthetic check
- **Page:** https://example.org/products
- **Target:** `#fixture-08`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-08
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/4#finding-36

### [critical] fixture-rule-28, SC 1.3.1 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 28 synthetic check
- **Page:** https://example.org/products
- **Target:** `#fixture-28`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-28
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/4#finding-63

### [serious] color-contrast, SC 1.4.3 (Level AA)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Elements must meet minimum color contrast
- **Page:** https://example.org/
- **Target:** `p > span.muted`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/color-contrast
- **How to fix it:**
  1. Change the text or background color to reach 4.5:1, or 3:1 for large text.
  2. Change it once, in the shared color setting.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-1

### [serious] color-contrast, SC 1.4.3 (Level AA)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Elements must meet minimum color contrast
- **Page:** https://example.org/
- **Target:** `footer small`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/color-contrast
- **How to fix it:**
  1. Change the text or background color to reach 4.5:1, or 3:1 for large text.
  2. Change it once, in the shared color setting.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-2

### [serious] fixture-rule-05, SC 2.4.7 (Level AA)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 05 synthetic check
- **Page:** https://example.org/
- **Target:** `#fixture-05`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-05
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-32

### [serious] fixture-rule-09, SC 2.4.7 (Level AA)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 09 synthetic check
- **Page:** https://example.org/
- **Target:** `#fixture-09`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-09
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-37

### [serious] fixture-rule-21, SC 2.4.7 (Level AA)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 21 synthetic check
- **Page:** https://example.org/
- **Target:** `#fixture-21`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-21
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-53

### [serious] fixture-rule-25, SC 2.4.7 (Level AA)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 25 synthetic check
- **Page:** https://example.org/
- **Target:** `#fixture-25`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-25
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-59

### [serious] fixture-rule-33, SC 2.4.7 (Level AA)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Fixture rule 33 synthetic check
- **Page:** https://example.org/
- **Target:** `#fixture-33`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/fixture-rule-33
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-69

### [serious] link-name, SC 4.1.2 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Links must have discernible text
- **Page:** https://example.org/
- **Target:** `nav > a:nth-child(1)`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/link-name
- **How to fix it:**
  1. Say where the link goes: with text, alt text on its image, or aria-label.
  2. Remove an empty link that repeats the one beside it.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-6

### [serious] link-name, SC 4.1.2 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Links must have discernible text
- **Page:** https://example.org/
- **Target:** `nav > a:nth-child(2)`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/link-name
- **How to fix it:**
  1. Say where the link goes: with text, alt text on its image, or aria-label.
  2. Remove an empty link that repeats the one beside it.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-7

### [serious] link-name, SC 4.1.2 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Links must have discernible text
- **Page:** https://example.org/
- **Target:** `nav > a:nth-child(3)`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/link-name
- **How to fix it:**
  1. Say where the link goes: with text, alt text on its image, or aria-label.
  2. Remove an empty link that repeats the one beside it.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-8

### [serious] link-name, SC 4.1.2 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Links must have discernible text
- **Page:** https://example.org/
- **Target:** `nav > a:nth-child(4)`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/link-name
- **How to fix it:**
  1. Say where the link goes: with text, alt text on its image, or aria-label.
  2. Remove an empty link that repeats the one beside it.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-9

### [serious] link-name, SC 4.1.2 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Links must have discernible text
- **Page:** https://example.org/
- **Target:** `nav > a:nth-child(5)`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/link-name
- **How to fix it:**
  1. Say where the link goes: with text, alt text on its image, or aria-label.
  2. Remove an empty link that repeats the one beside it.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-10

### [serious] link-name, SC 4.1.2 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Links must have discernible text
- **Page:** https://example.org/
- **Target:** `nav > a:nth-child(6)`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/link-name
- **How to fix it:**
  1. Say where the link goes: with text, alt text on its image, or aria-label.
  2. Remove an empty link that repeats the one beside it.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-11

### [serious] link-name, SC 4.1.2 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Links must have discernible text
- **Page:** https://example.org/
- **Target:** `nav > a:nth-child(7)`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/link-name
- **How to fix it:**
  1. Say where the link goes: with text, alt text on its image, or aria-label.
  2. Remove an empty link that repeats the one beside it.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-12

### [serious] link-name, SC 4.1.2 (Level A)
- **Source:** Rule check (axe)
- **Outcome:** Mostly sure: look at it on the page, then fix it
- **Rule:** Links must have discernible text
- **Page:** https://example.org/
- **Target:** `nav > a:nth-child(8)`
- **Why it failed:** Fix any of the following: the rule's check failed.
- **Docs:** https://dequeuniversity.com/rules/axe/4.10/link-name
- **How to fix it:**
  1. Say where the link goes: with text, alt text on its image, or aria-label.
  2. Remove an empty link that repeats the one beside it.
- **Status:** new
- **Review:** http://127.0.0.1:8765/app/scans/1/pages/1#finding-13

### All DOM-engine findings

| # | Source | Outcome | Impact | WCAG SC | Level | Rule | Page |
| ---: | --- | --- | --- | --- | --- | --- | --- |
| 41 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-12` | https://example.org/ |
| 52 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-20` | https://example.org/ |
| 57 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-24` | https://example.org/ |
| 73 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-36` | https://example.org/ |
| 5 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.1.1 | A | `image-alt` | https://example.org/ |
| 78 | Keyboard check | Measured: a person must confirm it on the page; not a WCAG failure until then | critical | 2.1.2 | A | `keyboard-trap-stuck` | https://example.org/ |
| 42 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-12` | https://example.org/about |
| 47 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-16` | https://example.org/about |
| 58 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-24` | https://example.org/about |
| 74 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-36` | https://example.org/about |
| 31 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-04` | https://example.org/blog |
| 68 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-32` | https://example.org/contact |
| 18 | Rule check (axe) | Confirmed as a problem; risk accepted | critical | 4.1.2 | A | `label` | https://example.org/contact |
| 36 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-08` | https://example.org/products |
| 63 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | critical | 1.3.1 | A | `fixture-rule-28` | https://example.org/products |
| 1 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 1.4.3 | AA | `color-contrast` | https://example.org/ |
| 2 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 1.4.3 | AA | `color-contrast` | https://example.org/ |
| 32 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-05` | https://example.org/ |
| 37 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-09` | https://example.org/ |
| 53 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-21` | https://example.org/ |
| 59 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-25` | https://example.org/ |
| 69 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-33` | https://example.org/ |
| 6 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 7 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 8 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 9 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 10 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 11 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 12 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 13 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 14 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 15 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 16 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 17 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 4.1.2 | A | `link-name` | https://example.org/ |
| 3 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 1.4.3 | AA | `color-contrast` | https://example.org/about |
| 19 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 1.4.6 | AAA | `color-contrast-enhanced` | https://example.org/about |
| 27 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-01` | https://example.org/about |
| 38 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-09` | https://example.org/about |
| 54 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-21` | https://example.org/about |
| 70 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-33` | https://example.org/about |
| 64 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-29` | https://example.org/blog |
| 4 | Rule check (axe) | Checked, not a problem | serious | 1.4.3 | AA | `color-contrast` | https://example.org/contact |
| 48 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-17` | https://example.org/contact |
| 43 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | serious | 2.4.7 | AA | `fixture-rule-13` | https://example.org/products |
| 25 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 1.3.1 | A | `fixture-empty-help` | https://example.org/ |
| 33 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-06` | https://example.org/ |
| 39 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-10` | https://example.org/ |
| 49 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-18` | https://example.org/ |
| 65 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-30` | https://example.org/ |
| 20 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | n/a | n/a | `page-has-heading-one` | https://example.org/ |
| 75 | AI review | Not sure: a person must decide; not a WCAG failure until then | moderate | 2.4.4 | A | `semantic:2.4.4` | https://example.org/ |
| 34 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-06` | https://example.org/about |
| 50 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-18` | https://example.org/about |
| 60 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-26` | https://example.org/about |
| 66 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-30` | https://example.org/about |
| 21 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | n/a | n/a | `page-has-heading-one` | https://example.org/about |
| 76 | AI review | Not sure: a person must decide; not a WCAG failure until then | moderate | 2.4.4 | A | `semantic:2.4.4` | https://example.org/about |
| 26 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 1.3.1 | A | `fixture-empty-help` | https://example.org/blog |
| 44 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-14` | https://example.org/blog |
| 71 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-34` | https://example.org/blog |
| 24 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | n/a | n/a | `region` | https://example.org/blog |
| 28 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-02` | https://example.org/contact |
| 55 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | 3.3.2 | A | `fixture-rule-22` | https://example.org/contact |
| 77 | AI review | Confirmed as a problem; fix planned | moderate | 2.4.4 | A | `semantic:2.4.4` | https://example.org/contact |
| 22 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | n/a | n/a | `page-has-heading-one` | https://example.org/products |
| 23 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | moderate | n/a | n/a | `region` | https://example.org/products |
| 29 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-03` | https://example.org/ |
| 45 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-15` | https://example.org/ |
| 61 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-27` | https://example.org/ |
| 72 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-35` | https://example.org/ |
| 30 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-03` | https://example.org/about |
| 40 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-11` | https://example.org/about |
| 46 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-15` | https://example.org/about |
| 62 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-27` | https://example.org/about |
| 67 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-31` | https://example.org/about |
| 51 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-19` | https://example.org/blog |
| 35 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-07` | https://example.org/contact |
| 56 | Rule check (axe) | Mostly sure: look at it on the page, then fix it | minor | 2.5.8 | AA | `fixture-rule-23` | https://example.org/products |
| 79 | Rule check (Alfa) | Mostly sure: look at it on the page, then fix it | n/a | 1.1.1 | A | `sia-r2` | https://example.org/ |
| 80 | Rule check (Alfa) | Not sure: a person must decide; not a WCAG failure until then | n/a | 2.5.8 | AA | `sia-r111` | https://example.org/about |
