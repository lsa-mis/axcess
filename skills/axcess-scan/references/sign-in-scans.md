# Sign-in scans

Read this before you plan a sign-in scan. It says what happens, what the person does, what you do, and what each state of a sign-in means.

A sign-in scan checks pages behind a sign-in. Axcess has one pathway for every kind of sign-in: a password only, a password and a code, a phone approval, or single sign-on. The person signs in themselves, in a Chromium window that Axcess opens on their own computer. Axcess then scans with that signed-in browser.

## Who does what

| | The person | Axcess | You |
|---|---|---|---|
| Authorization | Confirms the sentence in their own message | Refuses to open a window without it | Show the sentence. Pass `--authorized` only after they confirm |
| Signing in | Types the password and any code into the website | Opens the window. Never sees the password | Never ask for, accept, repeat or type a password or code |
| Starting | Says "I'm signed in" | Checks pages with the signed-in browser | Run `sign-in start` only after they say so |
| The sign-in itself | | Keeps it in memory only, and deletes it when the scan ends | Never ask where it is stored or try to reuse it |

## The steps

1. `settings --pathway sign-in`. Show `authorization.label` and `authorization.hint`. The label is the sentence the person confirms: the site owner allows the scan, and they will sign in with a test account that has only the access it needs.
2. `plan --pathway sign-in --url <address> --authorized`. Show the `text`, then ask whether to start.
3. `sign-in open --plan-id <id>`. A window opens. Relay `sign_in.says`.
4. The person signs in, finishing every step the site asks for, then tells you.
5. `sign-in start --plan-id <id>`. The scan starts and gets a report number.
6. `watch --report <N>`, then `summary --report <N>`, as for any scan.

## What a sign-in scan needs

- **The person at the computer Axcess runs on.** The window opens there. From a session on another computer, `sign-in open` exits with 6 and opens nothing.
- **An `https://` address on a public host name,** with nothing after a `?` or `#` and no user name or password in it. The form's own message says which rule an address breaks.
- **A test account.** The authorization sentence says so. A sign-in scan acts as the person signed in, so the less that account can do, the less a scan can touch.

## How a sign-in scan differs from a public scan

These come from the form's defaults. `settings --pathway sign-in` shows the current ones.

- The form error check starts off, because pressing a form while signed in acts as that person.
- Reading text inside images starts off. Turning it on needs a second confirmation, `--save-images`, because Axcess then saves images from signed-in pages, and their text, on the computer. Show `confirmations.images` and ask before you pass it.
- The scan ignores robots.txt. That file is written for visitors who are not signed in, and the authorization sentence is the consent that replaces it.
- It goes slower: one request each second and four pages at once. If the site signs out part of the scan, Axcess goes back to one page at a time and says so in the report.
- The scan never visits pages on another website. The document check is the one thing that reaches other sites: it downloads the files that pages link to, also from other sites, through the signed-in browser. A site the person is also signed in to sees that download as them. Its hint in `settings` says this; say it if the document check is on.
- With "Show the scanning browser window" on, the scan runs in the visible window, and closing that window ends the scan.
- A sign-in scan cannot be continued after it stops. The sign-in is gone by then.

Some settings mean more behind a sign-in. `settings` gives each of those a `sign_in_note`. Say it whenever the person turns that setting on.

## What Axcess will not press

Tell the person this if they ask what a scan might do to their account. These are defaults in the code.

- It does not follow links whose address contains `/logout`, `/signout`, `/sign-out`, `/log-out`, `/delete` or `/remove`.
- When it opens menus, tabs and pop-up windows (Click-Through), it does not operate controls whose label says sign out, log out, delete, remove, unsubscribe, deactivate, close account, cancel subscription, subscribe, subscription or purchase, among others.
- The form error check never presses sign-in, payment, delete or search forms.

These are word matches, not guarantees. A control with an unusual label can still be pressed, which is one more reason for a test account.

## The states of a sign-in

`sign-in open`, `sign-in status` and `sign-in reopen` return `sign_in.state` and `sign_in.says`. Relay what `says`: the words are the form's own.

| State | What it means | What to do |
|---|---|---|
| `opening_browser` | The window is opening | Wait a moment, then run `sign-in status` |
| `awaiting_authentication`, `window_open` true | The window is open and waiting for the person | Wait for the person to say they are signed in |
| `awaiting_authentication`, `window_open` false | The person closed the window. Axcess has kept the sign-in. `minutes_left` says for how long | Start the scan, or run `sign-in reopen` if they were not finished |
| `cancelled` | The person cancelled. Axcess forgot the sign-in | Nothing. The plan is still saved, so `sign-in open` starts again |
| `expired` | Nobody used the kept sign-in in time | Run `sign-in open` again. The person signs in again |
| `failed` | The window could not open | See `troubleshooting.md` |
| `gone` | The sign-in ended, or Axcess was restarted | Run `sign-in open` again |

Axcess keeps one sign-in at a time. If another one is waiting, `sign-in open` exits with 4 and names it. Do not start that one from this plan: it has its own settings, which the person did not see here. Ask whether to cancel it with `sign-in cancel --sign-in-id <id>`.

## After the scan starts

Axcess cannot tell whether a sign-in worked until it loads pages. Watch the scan.

- If it ends as Failed and "Why it failed" says every page was a sign-in page, the sign-in did not carry into the scan. Some sites tie a sign-in to one browser window. It may help to try again with "Show the scanning browser window" on (`--set show_browser=on`), so the scan runs in the window the person signed in to. That is a suggestion, not a known fix.
- If some pages were sign-in pages, the report says how many. Give that number as it is.
- When the scan ends, Axcess deletes the sign-in. The report stays on the computer until the person deletes it in Axcess.

## If the person pastes a password or a code

Do not use it, and do not repeat it back. Say:

> Axcess never takes a password. You type it into the website, in the browser window Axcess opens on your computer. Since that password is now in this chat, it would be wise to change it.

Then carry on with the steps above.
