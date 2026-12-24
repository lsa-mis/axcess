"""Whether a page gives people a way to stop a video or a sound that starts by itself.

Used by the motion check (``probe.py``), inside the page. The check used to know
one kind of button only, one that points to the video with ``aria-controls``. No
page of the labelled set (``tests/real_pages/motion_pages.py``) has one of those:
their buttons lie on the video or beside it and point to nothing, so each page
that did it right was reported as a failure.

``PAUSE_CONTROL_JS`` defines ``pauseControl(media, others, all)``. Its answer:

- ``clear``: a button that says pause or stop, that people can see and the
  keyboard can reach, and that points to the media or lies on or beside it.
  Nothing is reported.
- ``none``: nothing on the page looks like a way to stop it. A failure.
- ``unclear``: something may be the way to stop it, and only pressing it would
  tell. Reported Not sure, with ``why`` and the control's name:

  ``keyboard``   it says pause, but the keyboard cannot reach it
                 (umdearborn.edu: text in a ``span``, for the mouse only)
  ``hidden``     it says pause, but was not visible at that moment, like a
                 control that shows only under the mouse
  ``shows``      it says pause, but it seems made to show another part of the page: a
                 link to one ("#pause-help"), a ``summary``, or a name that only
                 talks about it ("How to pause the video")
  ``subject``    its name, its place or what it points to says that it stops
                 something else, or does not say what (olympicfoods.co.uk has
                 "Pause slideshow" on the same background video). A name that
                 holds the video's own does say it, if the rest of it raises no
                 doubt: "Pause the product walkthrough" is for the video that
                 github.com names "Product walkthrough" for screen readers.
  ``other``      another moving video is nearer to it
  ``name``       it is on or beside the video, or linked to it in the page code,
                 and has no name, or a name such as "Play" or "Unmute" that does
                 not say it can stop it
  ``elsewhere``  it is somewhere else on the page (pinecast.com has one
                 "Pause animations" button, in the header, for every movement)

Why "unclear" and not "none" for all of these: a wrong failure costs trust in
every other result, and a person answers the question with one press. Why the
check does not press the button itself: it would change the page for the checks
that run after it.

What it does not rule out: a cookie banner or a chat button over the control.
Both go away or move, and on olympicfoods.co.uk both cover the video's button
when the page opens.

A link clears a video only when it leads nowhere ("#"). One to another page is no
control ("Pause Café" is a page). One to a part of this page is unclear, also with
``role=button`` or ``aria-controls``: they say what it is called or meant for, not
what it does. On the real pages looked at, a third of the links with that role led
to another page.

A control that points to the media with ``aria-controls`` can be anywhere, and can
have a name of its own ("Pause the product walkthrough"). One whose name is about a
slideshow is unclear all the same.

A sound can also be turned down (WCAG 1.4.2), so a volume control that points to
it clears it, a slider too. No slider stops a video.

The name is worked out much as a browser does it, so hidden words are no part of it.
A ``title`` next to a name can add a doubt, and never take one away: a button named
"Unmute" with the title "Mute" says both. The title decides only when the name has no
letters, such as "❚❚".

Names are read in English and in the main words of a few other languages; only the
English and the German ones have been seen on a real page ("Video anhalten" on
hoherhahn.de).
"""

from __future__ import annotations

from typing import Any

# Statements for the inside of a script's own function, so the page never gets
# a global of Axcess's. Looks through open shadow roots, where web components
# keep their buttons.
PAUSE_CONTROL_JS = r"""
  const squash = s => (s || '').replace(/\s+/g, ' ').trim();
  const up = n => n.assignedSlot || n.parentElement || n.getRootNode().host || null;
  const above = el => { const out = []; for (let n = el; n; n = up(n)) out.push(n); return out; };
  const everything = (root, out = []) => {
    for (const el of root.querySelectorAll('*')) {
      out.push(el);
      if (el.shadowRoot) everything(el.shadowRoot, out);
    }
    return out;
  };
  const byIds = (el, ids) => squash(ids).split(' ').filter(Boolean)
    .map(id => el.getRootNode().getElementById?.(id) || document.getElementById(id))
    .filter(Boolean);
  // The words in an element, as a browser takes them for a name: without the hidden
  // ones, unless all of it is hidden.
  const notHidden = el => el.checkVisibility({visibilityProperty: true});
  const textOf = el => squash(notHidden(el) ? el.innerText ?? el.textContent : el.textContent);
  const labelledBy = el => squash(byIds(el, el.getAttribute('aria-labelledby'))
    .map(n => n.getAttribute('aria-label') || textOf(n)).join(' '));

  const letters = words => new RegExp('(^|[^\\p{L}])(' + words + ')($|[^\\p{L}])', 'iu');
  const STOPS = letters('(?<!un[- ])pause|stop|pausa|paus|pauze|pauza|stopp|pausen|pausieren|' +
    'anhalten|stoppen|arr[êe]ter|pausar|detener|parar|ferma|interrompi|pauzeren|pausera|stoppa|' +
    'pys[äa]yt[äa]|keskeyt[äa]|tauko|zatrzymaj|wstrzymaj');
  // About a sound. Only some of these say that it can be stopped or turned down:
  // "Unmute" (or "Un-mute"), "Volume up", "Play audio" and "Sound" do not. A slider
  // goes both ways, whatever its name says.
  const SOUND = letters('mute|unmute|sound|audio|music|volume');
  const MUTES = letters('(?<!un[- ])mute');
  const VOLUME = letters('volume');
  const LOUDER = letters('up|louder|increase|raise|on|unmute|un[- ]mute');
  const OFF = letters('off');
  const quiets = (says, slider) => MUTES.test(says) || (OFF.test(says) && SOUND.test(says)) ||
    (VOLUME.test(says) && (slider || !LOUDER.test(says)));
  // What a name must say, next to pause or stop, to be about a video: one of
  // these, or nothing else at all ("Pause", "Play/Pause"). "Pause slideshow" and
  // "Pause announcements" are about something else.
  const VIDEO = new RegExp('[vw][ií]d[eé]o|' + letters('film|movie|clip|media|playback|autoplay|' +
    'background|animations?|animated|motions?|movement|moving').source, 'iu');
  const BARE = ['play', 'start', 'resume', 'unpause', 'toggle', 'click', 'tap', 'press', 'here',
    'to', 'and', 'or', 'the', 'this', 'button'];
  const aboutVideo = name => VIDEO.test(name) || name.toLowerCase().split(/[^\p{L}\p{N}]+/u)
    .every(word => !word || BARE.includes(word) || STOPS.test(word));
  // A name that only talks about stopping: "How to pause the video", "Stop-motion films",
  // a question. The weaker words do so before "pause" ("About the pause button"). After it
  // they say what it pauses: "Pause video: aerial view of the campus". After "stop" they
  // may not: "First stop: watch the video".
  const TALKS = letters('how|why|learn|help|stop-motion|stop motion(?= \\p{L})');
  const MAY_TALK = letters('watch|see|view|about|do|don|not|never');
  const PAUSE = letters('pause');
  const talks = text => text.includes('?') || TALKS.test(text) ||
    MAY_TALK.test(text.split(PAUSE)[0]);
  // A slideshow, as pages call one in a name, a class, an id or a label.
  const SLIDES = /carousel|slider|slides|slide[ -]show|swiper|slick|splide|marquee|(?<!s)ticker/i;
  // The name a page gives the media itself. Not its text, which is for browsers
  // that cannot play it.
  const titleOf = media => labelledBy(media) || squash(media.getAttribute('aria-label')) ||
    squash(media.getAttribute('title'));
  // What a name says besides that: "Pause the" of "Pause the product walkthrough".
  // The video's own name can hold any word, and be a question ("Why we work here?").
  const besides = (text, media) => {
    const own = titleOf(media).split(/[^\p{L}\p{N}?]+/u).filter(Boolean)
      .map(word => word.replaceAll('?', '\\?')).join('[^\\p{L}\\p{N}?]+');
    return own ? text.replace(
      new RegExp('(?<![\\p{L}\\p{N}])' + own + '(?![\\p{L}\\p{N}])', 'giu'), ' ') : text;
  };
  const saysItsName = (text, media) => besides(text, media) !== text;
  // A button that starts and stops can keep one name, whatever the video does.
  // "Toggle navigation" is a menu.
  const MAY_STOP = new RegExp('(^|[^a-z])((auto)?play|playback|resume|un[- ]?pause)([^a-z]|$)|' +
    '^toggle$|' +
    '^(toggle )?(background |hero )?(video|animation|motion)s?' +
    '( (controls?|button|toggle|on|off))?$', 'i');
  // The signs for play, pause and stop, as a name of their own.
  const SIGN = /^[^\p{L}]*([\u23ef\u23f8\u23f9\u25b6\u25ba\u275a\u2016]|\|\|)[^\p{L}]*$/u;
  // Developers name these in English on sites in any language. Not "paused",
  // which says what a video is doing, nor "display" or "player".
  const CODE = /[Pp]ause(?!d)|(^|[^A-Za-z])play(?!er|list|ground)|Play(?!er|list|ground)/;
  const codeOf = el => el.id + ' ' + (el.getAttribute('class') || '');

  const REAL = 'button, summary, input[type=button], input[type=submit], input[type=image], ' +
    'input[type=checkbox], [role=button], [role=switch], [role=checkbox]';
  const SLIDER = 'input[type=range], [role=slider]';
  const leadsAway = el => el.matches('a[href]') &&
    !/^\s*(#|javascript:|$)/i.test(el.getAttribute('href'));
  const showsMore = el => el.matches('summary') ||
    (el.matches('a[href]') && /^\s*#\s*\S/.test(el.getAttribute('href')));
  const isReal = el => !leadsAway(el) && el.matches(REAL + ', a[href]');
  // The parts of a page with their own unnamed icons: menus, search, cookies.
  const APART = 'header, nav, dialog, [role=banner], [role=navigation], [role=dialog], ' +
    '[role=alertdialog], [aria-modal=true]';
  // Not the whole page: a theme can say there that the site has a slider somewhere.
  const isShow = el => !el.matches('html, body') && SLIDES.test([labelledBy(el), el.id,
    ...['class', 'aria-label', 'aria-roledescription'].map(a => el.getAttribute(a))].join(' '));

  const labelOf = el => labelledBy(el) || squash(el.getAttribute('aria-label')) ||
    squash([...(el.labels || [])].map(textOf).join(' '));
  const nameOf = el => labelOf(el) || textOf(el) ||
    squash(el.matches('input[type=button], input[type=submit]') ? el.value : '') ||
    squash(el.getAttribute('alt')) ||
    squash([...el.querySelectorAll('img[alt], svg title')]
      .filter(n => !notHidden(el) || notHidden(n.matches('img') ? n : n.parentElement))
      .map(n => n.getAttribute('alt') || n.textContent).join(' ')) ||
    squash(el.getAttribute('title'));
  // Hidden words in a control that has no others: no name, but a sign of what it is for.
  const unseen = el => labelOf(el) || textOf(el) ? '' : squash([el.textContent,
    ...[...el.querySelectorAll('img[alt]')].map(n => n.alt)].join(' '));
  // A checkbox is often hidden, with its label drawn as the control.
  const faces = el => [el, ...(el.labels || [])];
  const drawn = el => faces(el).some(n => n.checkVisibility());
  const seen = el => {
    if (!el.checkVisibility({opacityProperty: true, visibilityProperty: true})) return false;
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    if (r.width <= 1 || r.height <= 1 || r.right + scrollX <= 0 || r.bottom + scrollY <= 0) {
      return false;
    }
    return !(s.clip === 'rect(0px, 0px, 0px, 0px)' || s.clipPath === 'inset(50%)');
  };
  const reachable = el => el.tabIndex >= 0 && el.checkVisibility({visibilityProperty: true}) &&
    !el.matches(':disabled, [aria-disabled=true]') &&
    !above(el).some(n => n.matches('[inert]'));

  // Pixels between two elements; 0 when they touch or overlap.
  const gap = (a, b) => {
    const p = a.getBoundingClientRect(), q = b.getBoundingClientRect();
    return Math.hypot(Math.max(p.left - q.right, q.left - p.right, 0),
      Math.max(p.top - q.bottom, q.top - p.bottom, 0));
  };
  // Room for a row of controls under a video. The farthest real one seen is 37
  // pixels away (github.com).
  const NEAR = 64;
  const beside = (media, el) => media.tagName === 'VIDEO' &&
    gap(media, faces(el).find(seen) || el) <= NEAR;
  // How far up from a control the first box is that also holds the media.
  const steps = (el, media) => {
    const line = above(media);
    return above(el).findIndex(n => line.includes(n));
  };

  // Everything a person might press to stop something: the real buttons, and what
  // only looks like one (it says pause and shows the hand under the mouse).
  const pressable = () => everything(document).filter(el => {
    if (isReal(el) || el.matches(SLIDER)) return true;
    const own = squash([...el.childNodes].filter(n => n.nodeType === 3)
      .map(n => n.textContent).join(' '));
    const says = [own.length <= 60 ? own : '', el.getAttribute('aria-label'),
      el.getAttribute('title')].join(' ');
    return (STOPS.test(says) || /[Pp]ause(?!d)/.test(codeOf(el))) &&
      getComputedStyle(el).cursor === 'pointer' &&
      !above(el).some(n => leadsAway(n) || isReal(n)) &&
      !everything(el).some(isReal);
  });

  const RANK = ['keyboard', 'hidden', 'shows', 'subject', 'other', 'name', 'elsewhere'];
  // Why this control does not clear the media: null when it does, undefined when
  // it has nothing to do with it.
  const doubt = (media, el, others, everyMedia) => {
    // What it points to: the media itself, or a box that holds it.
    const targets = byIds(el, el.getAttribute('aria-controls'));
    const line = above(media);
    const linked = targets.some(t => line.includes(t));
    if (!linked && targets.some(t => everyMedia.some(m => above(m).includes(t)))) return undefined;
    // The title can add a doubt. It decides only for a name without words.
    const name = nameOf(el), title = el.getAttribute('title') || '', says = name + ' ' + title;
    const wordless = !/\p{L}/u.test(name), main = wordless ? says : name;
    const inside = unseen(el), signs = says + ' ' + inside;
    const isAudio = media.tagName === 'AUDIO';
    // A slider can set a sound's volume. One that says something else ("Seek") is
    // not for that.
    const slider = el.matches(SLIDER);
    if (slider && !(isAudio && (wordless || SOUND.test(says)))) return undefined;
    const stops = STOPS.test(main) || (isAudio && quiets(main, slider));
    const hints = STOPS.test(signs) || (isAudio && SOUND.test(signs));
    const names = text => VIDEO.test(text) || saysItsName(text, media);
    const face = faces(el).find(seen);
    // Wherever it is and whatever it points to, it may be for help text or a slideshow.
    const rest = [name, title].map(text => besides(text, media));
    // The "slider" of a sound's volume is no slideshow.
    const topic = isAudio && VOLUME.test(says)
      ? rest.join(' ').replace(/slider/gi, '') : rest.join(' ');
    const other = showsMore(el) || rest.some(talks) ? 'shows'
      : SLIDES.test(topic) ? 'subject' : null;
    if (targets.includes(media) && stops) {
      return !face ? 'hidden' : !reachable(el) ? 'keyboard' : other;
    }
    // A sound has no place on the page, so nothing can be beside it.
    if (isAudio) {
      if (linked && face && !stops) return 'name';
      return hints && drawn(el) ? 'elsewhere' : undefined;
    }

    if (!drawn(el)) {
      // Not laid out, so nowhere: the media's own only if they share a box that
      // holds no other media.
      const box = above(el)[steps(el, media)];
      const own = box && !box.matches('html, body, main') &&
        !everyMedia.some(m => m !== media && above(m).includes(box));
      return hints && own ? 'hidden' : undefined;
    }
    if (linked || beside(media, el)) {
      // It points to something else, with no video in it: what the page says counts
      // for more than how near it is.
      if (hints && targets.length && !linked) return 'subject';
      if (!face) return hints ? 'hidden' : undefined;
      if (!stops) {
        const code = [el, ...el.querySelectorAll('*')].map(codeOf).join(' ');
        const mayStop = hints || MAY_STOP.test(name) || MAY_STOP.test(inside) ||
          SIGN.test(name) || CODE.test(code) ||
          (!name && !above(el).some(n => n.matches(APART)));
        return mayStop ? 'name' : undefined;
      }
      if (!reachable(el)) return 'keyboard';
      if (other) return other;
      const about = text => aboutVideo(text) || aboutVideo(besides(text, media));
      if (!about(main) || !about(title)) return 'subject';
      // "Pause" alone, on a slideshow that lies over the video, or pointing to one
      // that holds it, is the slideshow's.
      if (!names(main) && [...above(el), ...targets].some(isShow)) return 'subject';
      const here = steps(el, media), room = gap(media, face);
      return others.some(m => {
        const there = steps(el, m);
        if (there !== here) return there < here;
        // One button for videos that lie on one another is a button for both.
        return gap(m, face) < room || (gap(m, face) === room && gap(m, media) > 0);
      }) ? 'other' : null;
    }
    // Far from this video, a name must say what it stops, and no other video may
    // be beside it.
    return hints && names(signs) && !others.some(m => beside(m, el))
      ? 'elsewhere' : undefined;
  };
  const pauseControl = (media, others, everyMedia, controls) => {
    let best = {answer: 'none'};
    for (const el of controls) {
      const why = doubt(media, el, others, everyMedia);
      if (why === undefined) continue;
      const found = {name: nameOf(el).slice(0, 80), code: el.outerHTML.slice(0, 200),
        beside: beside(media, el)};
      if (why === null) return {answer: 'clear', ...found};
      if (best.answer === 'none' || RANK.indexOf(why) < RANK.indexOf(best.why)) {
        best = {answer: 'unclear', why, ...found};
      }
    }
    return best;
  };
"""


_WHY = {
    "keyboard": "{it} seems to be for the {thing}, but the Tab key does not reach it.",
    "hidden": (
        "{it} seems to be for the {thing}, but it was not visible when the page was checked. "
        "It may show under the mouse, or when the Tab key reaches it."
    ),
    "shows": "{it} {where}, but it may only show another part of the page.",
    "subject": "{it} {where}, but it may stop something else.",
    "other": "{it} is near the {thing}, but nearer to another one that moves.",
    "name": "{it} {where}, but its name does not say that it can stop the {thing}.",
    "elsewhere": "{it} is somewhere else on the page. It may stop the {thing} too.",
}


def thing_of(kind: str) -> str:
    """What to call it in a sentence: "video" or "sound"."""
    return "sound" if kind == "audio" else kind


def what_was_found(kind: str, control: dict[str, Any]) -> str:
    """What may stop this video or sound, and what a person does to find out."""
    thing = thing_of(kind)
    name = str(control.get("name") or "").strip()
    it = f"A control named \u201c{name}\u201d" if name else "A control with no name"
    # One that is linked to a video can be far from it, and a sound has no place at all.
    if control.get("beside"):
        where = f"is on or beside the {thing}"
    else:
        where = f"is linked to the {thing} in the page code"
    # For WCAG 1.4.2, turning a sound down is enough.
    if kind == "audio":
        use, stops = "Use it", "stops or gets quieter"
    else:
        use, stops = "Press it", "stops"
    why = "{it} {where}."
    if name or control.get("why") != "name":
        why = _WHY.get(str(control.get("why")), why)
    return (
        f"{why.format(it=it, where=where, thing=thing)} {use}, with the mouse and then with "
        f"the keyboard alone, and see whether the {thing} {stops}."
    )
