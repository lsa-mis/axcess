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
  ``hidden``     it says pause, or its name or code is that of a button that
                 starts and stops, but it was not visible at that moment, like
                 a control that shows only under the mouse. One that has no place on
                 the page counts when it is in the same box as the video
  ``shows``      it says pause, but it seems made to show another part of the page: a
                 link to one ("#pause-help"), a ``summary``, or a name that only
                 talks about it ("How to pause the video")
  ``subject``    its name, its place or what it points to says that it stops
                 something else, or does not say what (olympicfoods.co.uk has
                 "Pause slideshow" on the same background video), or it turns
                 something off ("Turn off animations"). A name that
                 holds the video's own does say it, if the rest of it raises no
                 doubt: "Pause the product walkthrough" is for the video that
                 github.com names "Product walkthrough" for screen readers.
  ``other``      another moving video is nearer to it
  ``name``       it is on or beside the video, or linked to it in the page code,
                 and has no name, or a name such as "Play" or "Unmute" that does
                 not say it can stop it
  ``elsewhere``  it is somewhere else on the page (pinecast.com has one
                 "Pause animations" button, in the header, for every movement)
  ``closed``     the same, and it was not visible: it may be in a closed menu (wwu.edu
                 has the setting "Animations Off" in one)

Why "unclear" and not "none" for all of these: a wrong failure costs trust in
every other result, and a person answers the question with one press. Why the
check does not press the button itself: it would change the page for the checks
that run after it.

What counts as a control: a real button; and, when its words or its code say that it starts
or stops something, whatever else the keyboard reaches, shows the hand under the mouse or
has an ``onclick``. The rules are the same whether it is visible or not, and for the mouse
only or not. Left out on purpose: "Pause" or "Play" alone, far from the video, and a text
that has none of the three. On the 61 real pages looked at, no such text near a video said
only that it pauses.

What it does not rule out: a cookie banner or a chat button over the control.
Both go away or move, and on olympicfoods.co.uk both cover the video's button
when the page opens.

A link clears a video only when it leads nowhere ("#"). One to another page is no
control ("Pause Café" is a page). One to a part of this page is unclear, also with
``role=button`` or ``aria-controls``: they say what it is called or meant for, not
what it does. On the real pages looked at, a third of the links with that role led
to another page.

A control that points to the media with ``aria-controls`` can be anywhere, and its name
can be about what the media shows ("Pause the product walkthrough"). It is unclear all the
same when the name is about a slideshow or, on a video, about a sound ("Stop sound"), and
when another text on it says that it stops something else.

A sound can also be turned down (WCAG 1.4.2), so a volume control that points to
it clears it, a slider too. No slider stops a video.

The name is worked out much as a browser does it. A drawing in the button can point to
its words with ``aria-labelledby``, as the button can. Hidden words are no part of the
name, nor words that ``aria-hidden`` keeps from screen readers.

A ``title``, a description, or words that people read on the button and that are not in
its name, can add a doubt, and never take one away: a button named "Unmute" with the title
"Mute" says both. The title decides only when the name has no letters, such as "❚❚".

A description next to the name "Pause" must be about a video too. Next to "Pause video" it
counts only when it says that something stops: others are about a key to press, or about
what the video shows. On the 61 real pages looked at, no button that pauses had one.

A control is visible when the boxes around it leave something of it to be seen. They
leave nothing in a closed panel, on the slides that a slideshow does not show, and in
a box that keeps its text for screen readers only.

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
  // Works a fact about an element out once. A page has many buttons and many videos, and it
  // stands still while the script looks.
  const once = fact => {
    const known = new Map();
    return el => known.has(el) ? known.get(el) : known.set(el, fact(el)).get(el);
  };
  const up = n => n.assignedSlot || n.parentElement || n.getRootNode().host || null;
  // A form with a field called "matches" has lost the matches() that all rules below use.
  const usable = el => typeof el.matches === 'function';
  const above = el => {
    const out = [];
    for (let n = el; n; n = up(n)) if (usable(n)) out.push(n);
    return out;
  };
  const everything = (root, out = []) => {
    for (const el of root.querySelectorAll('*')) {
      if (usable(el)) out.push(el);
      if (el.shadowRoot) everything(el.shadowRoot, out);
    }
    return out;
  };
  const byIds = (el, ids) => squash(ids).split(' ').filter(Boolean)
    .map(id => el.getRootNode().getElementById?.(id) || document.getElementById(id))
    .filter(Boolean);
  const notHidden = el => el.checkVisibility({visibilityProperty: true});
  const QUIET = '[aria-hidden=true i]';
  // A text of more letters is not the name of a button.
  const LONG = 80;
  const INPUTS = 'input:is([type=button], [type=submit], [type=reset], [type=image])';
  // The words an attribute points to. They can be hidden as a whole: then all of them count.
  const wordsBy = (el, attribute) => squash(byIds(el, el.getAttribute(attribute))
    .map(n => wordsOf(n, !notHidden(n), true)).join(' '));
  const labelledBy = el => wordsBy(el, 'aria-labelledby');
  // What stands for the words in an element: a text it points to, a label, or the name of a
  // picture that is not there for decoration only.
  const standsFor = (el, pointedTo) => (!pointedTo && labelledBy(el)) ||
    squash(el.getAttribute('aria-label')) ||
    (el.matches(':is(img, svg):is([role=presentation], [role=none])') ? ''
      : el.matches('img') ? el.getAttribute('alt') ?? el.title
      : el.matches(INPUTS) ? (el.type === 'image' && el.alt) || el.value
      : el.matches('svg') ? el.querySelector(':scope > title')?.textContent ||
        el.getAttribute('title') || '' : null);
  // The words in an element, as a browser takes them for a name. Hidden ones do not count,
  // nor do those with aria-hidden, which people may see and screen readers skip: icons
  // that are words in a font, such as "chevron_right". "all" is for a text that is hidden
  // as a whole. In a text that something points to, nothing points further. Left out:
  // words that only a style sheet writes.
  const wordsOf = (el, all, pointedTo) => {
    const style = getComputedStyle(el);
    if (!all && style.display === 'none') return '';
    const own = standsFor(el, pointedTo), silent = !all && style.visibility !== 'visible';
    if (own !== null) return silent ? '' : ` ${own} `;
    const parts = el.shadowRoot ? el.shadowRoot.childNodes
      : el.matches('slot') ? el.assignedNodes({flatten: true}) : el.childNodes;
    const inside = all || pointedTo ? n => wordsOf(n, all, pointedTo) : shownWords;
    const words = [...parts].map(n => n.nodeType === 3 ? (silent ? '' : n.data)
      : usable(n) && (all || !n.matches(QUIET)) ? inside(n) : '').join('');
    return style.display === 'inline' && !el.matches('br') ? words : ` ${words} `;
  };
  const shownWords = once(el => wordsOf(el));

  const letters = words => new RegExp('(^|[^\\p{L}])(' + words + ')($|[^\\p{L}])', 'iu');
  const STOPS = letters('(?<!un[- ])pauses?|stops?|pausa|paus|pauze|pauza|stopp|pausen|pausieren|' +
    'anhalten|stoppen|arr[êe]ter|pausar|detener|parar|ferma|interrompi|pauzeren|pausera|' +
    'stoppa|pys[äa]yt[äa]|keskeyt[äa]|tauko|zatrzymaj|wstrzymaj');
  // About a sound. Only some of these say that it can be stopped or turned down:
  // "Unmute" (or "Un-mute"), "Volume up", "Play audio" and "Sound" do not. A slider
  // goes both ways, whatever its name says.
  const SOUND = letters('mute|unmute|sound|audio|music|volume');
  const MUTES = letters('(?<!un[- ])mute');
  const VOLUME = letters('volume');
  const LOUDER = letters('up|louder|increase|raise|on|unmute|un[- ]mute');
  const OFF = letters('off|disable|reduced?');
  const quiets = (says, slider) => MUTES.test(says) || (OFF.test(says) && SOUND.test(says)) ||
    (VOLUME.test(says) && (slider || !LOUDER.test(says)));
  // What a name must say, next to pause or stop, to be about a video: one of
  // these, or nothing else at all ("Pause", "Play/Pause"). "Pause slideshow" and
  // "Pause announcements" are about something else.
  const PICTURE = new RegExp('[vw][ií]d[eé]o|' + letters('film|movie|animations?|animated|' +
    'motions?|movement|moving').source, 'iu');
  // The words of the second kind go with a sound just as well: "Pause background music".
  const VIDEO = new RegExp(PICTURE.source + '|' +
    letters('clip|media|playback|autoplay|background').source, 'iu');
  const BARE = ['play', 'start', 'resume', 'unpause', 'toggle', 'click', 'tap', 'press', 'here',
    'to', 'and', 'or', 'the', 'this', 'button'];
  // An icon's name in a font, such as "pause_circle", is one word.
  const wordsIn = text => text.toLowerCase().split(/[^\p{L}\p{N}_]+/u).filter(Boolean);
  const onlySays = (text, ...kinds) => wordsIn(text)
    .every(word => BARE.includes(word) || kinds.some(kind => kind.test(word)));
  const aboutVideo = (text, ...kinds) => PICTURE.test(text) ||
    (VIDEO.test(text) && !SOUND.test(text)) || onlySays(text, STOPS, ...kinds);
  // "Sound on", "Toggle music", and not "Music Therapy" (a course on uwe.ac.uk).
  const aboutSound = name => SOUND.test(name) && onlySays(name, SOUND, LOUDER, OFF);
  // A name that only talks about stopping: "How to pause the video", "Stop-motion films",
  // a question. The weaker words do so before "pause" ("About the pause button"). After it
  // they say what it pauses: "Pause video: aerial view of the campus". After "stop" they
  // may not: "First stop: watch the video".
  const TALKS = letters('how|why|learn|help|stop-motion|stop motion(?= \\p{L})');
  const MAY_TALK = letters('watch|see|view|about|do|don|not|never');
  const PAUSE = letters('pauses?');
  const talks = text => text.includes('?') || TALKS.test(text) ||
    MAY_TALK.test(text.split(PAUSE)[0]);
  // A slideshow, as pages call one in a name, a class, an id or a label.
  const SLIDES = /carousel|slider|slides|slide[ -]show|swiper|slick|splide|marquee|(?<!s)ticker/i;
  // How to find the name a page gives the media itself. Not its text, which is for browsers
  // that cannot play it. The name can hold any word, and be a question ("Why work here?").
  const ownName = once(media => {
    const name = labelledBy(media) || squash(media.getAttribute('aria-label')) ||
      squash(media.getAttribute('title'));
    const words = name.split(/[^\p{L}\p{N}?]+/u).filter(Boolean)
      .map(word => word.replaceAll('?', '\\?')).join('[^\\p{L}\\p{N}?]+');
    return words && new RegExp('(?<![\\p{L}\\p{N}])' + words + '(?![\\p{L}\\p{N}])', 'giu');
  });
  // What a text says besides that: "Pause the" of "Pause the product walkthrough".
  const besides = (text, media) => ownName(media) ? text.replace(ownName(media), ' ') : text;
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
  // which says what a video is doing, nor "display", "player" or the font Playfair.
  const CODE = /[Pp]ause(?!d)|(^|[^A-Za-z])play(?!er|list|ground|fair)|Play(?!er|list|ground|fair)/;
  const codeOf = el => [el, ...el.querySelectorAll('*')]
    .map(n => n.id + ' ' + (n.getAttribute('class') || '')).join(' ');
  // "Animations Off" (a setting on wwu.edu), "Reduce motion". Not sure enough to clear a
  // video: "Kick-off video" has the same words.
  const turnsOff = text => OFF.test(text) && VIDEO.test(text);
  // Words of a control that stops something, or that starts and stops it.
  const mayStop = text => STOPS.test(text) || turnsOff(text) || MAY_STOP.test(text) ||
    SIGN.test(text);

  const REAL = 'button, summary, ' + INPUTS +
    ', input[type=checkbox], [role=button], [role=switch], [role=checkbox]';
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

  // A checkbox is often hidden, with its label drawn as the control.
  const faces = el => [el, ...(el.labels || [])];
  // The name, but for the title, which a browser takes when there is nothing else.
  const givenName = el => labelledBy(el) || squash(el.getAttribute('aria-label')) ||
    squash([...(el.labels || [])].filter(n => !n.matches(QUIET))
      .map(n => squash(wordsOf(n)) || n.title).join(' ')) ||
    squash(wordsOf(el, !notHidden(el)));
  const nameOf = el => givenName(el) || squash(el.getAttribute('title'));
  // What a screen reader says after the name.
  const describedAs = el => wordsBy(el, 'aria-describedby') ||
    squash(el.getAttribute('aria-description'));
  // The same, as a sign of what a control is for. A long one is none: the buttons of a
  // cookie banner can have all of its text.
  const noteOn = el => {
    const text = describedAs(el);
    return text.length <= LONG ? text : '';
  };
  // What people read on a control, whatever its name is.
  const readOn = el => squash(faces(el).map(n => notHidden(n) ? n.innerText : '').join(' '));
  // Hidden words in a control without a name: a sign of what it is for.
  const unseen = el => givenName(el) ? '' : squash(faces(el).flatMap(n => [n.textContent,
    ...[...n.querySelectorAll('img[alt]')].map(img => img.alt)]).join(' '));

  // What a clip and a clip-path leave of a box, and of all that is in it or sticks out of
  // it: the left, right, top and bottom edge. Other shapes are not read: on the 61 real
  // pages looked at, each of them left something to be seen.
  const clipsOf = (style, {left, right, top, bottom, width, height}) => {
    const out = [], rect = /^rect\((.*)\)$/.exec(style.clip)?.[1].split(', ');
    if (rect && /absolute|fixed/.test(style.position)) {
      const [t, r, b, l] = rect.map((v, i) => v === 'auto' ? [0, width, height, 0][i]
        : parseFloat(v));
      out.push([left + l, left + r, top + t, top + b]);
    }
    const inset = /^inset\(([^)]*?)( round .*)?\)$/.exec(style.clipPath)?.[1];
    if (inset) {
      const size = (v, all) => parseFloat(v) * (v.endsWith('%') ? all / 100 : 1);
      const [t, r = t, b = t, l = r] = inset.split(' ');
      out.push([left + size(l, width), right - size(r, width),
        top + size(t, height), bottom - size(b, height)]);
    }
    return out;
  };
  // What is left of one side of an element, [from, to], in a box that cuts it off. What is
  // outside a box that scrolls can be scrolled into it, but it does not show "now".
  const cut = (side, from, to, overflow, now) => overflow === 'visible' ? side
    : !now && /auto|scroll/.test(overflow) && (side[1] <= from || side[0] >= to) ? [from, to]
    : [Math.max(side[0], from), Math.min(side[1], to)];
  // The part of an element that the boxes around it leave to be seen: across, and down.
  // "now" leaves out what is beside the window or a box that scrolls: the motion check asks
  // which slide of a slideshow shows. A page is read downwards, so that way all counts.
  const shownPart = (el, now) => {
    const r = el.getBoundingClientRect();
    let across = [r.left, r.right], down = [r.top, r.bottom], placed = el;
    const crop = (left, right, top, bottom, style) => {
      across = cut(across, left, right, style?.overflowX, now);
      down = cut(down, top, bottom, style?.overflowY);
    };
    for (const box of above(el)) {
      const style = getComputedStyle(box), edge = box.getBoundingClientRect();
      if (style.display === 'contents') continue;
      for (const sides of clipsOf(style, edge)) crop(...sides);
      // Its overflow cuts off only what it places: an absolute button can have its place
      // from a box further out.
      if (box === el || (/absolute|fixed/.test(getComputedStyle(placed).position) &&
        placed.offsetParent !== box)) continue;
      placed = box;
      // The page itself scrolls. In a span and in a drawing, overflow does nothing.
      if (box.matches('html, body') || !(box instanceof HTMLElement) ||
        style.display === 'inline') continue;
      const {clientLeft: left, clientTop: top} = box;
      crop(edge.left + left, edge.right - box.offsetWidth + left + box.clientWidth,
        edge.top + top, edge.bottom - box.offsetHeight + top + box.clientHeight, style);
    }
    // People can scroll to the right and down, but nothing that is fixed to the window.
    if (getComputedStyle(placed).position === 'fixed' && !placed.offsetParent) {
      crop(0, innerWidth, 0, innerHeight);
    } else crop(now ? 0 : -scrollX, now ? innerWidth : Infinity, -scrollY, Infinity);
    return [across, down];
  };
  const seen = once(el => el.checkVisibility({opacityProperty: true, visibilityProperty: true}) &&
    shownPart(el).every(([from, to]) => to - from > 1));
  // An "a" without a link says that its tabIndex is 0, and the Tab key skips it.
  const reachable = el => el.tabIndex >= 0 && el.checkVisibility({visibilityProperty: true}) &&
    !el.matches(':disabled, [aria-disabled=true], a:not([href], [tabindex])') &&
    !above(el).some(n => n.matches('[inert]'));

  const edgesOf = once(el => el.getBoundingClientRect());
  // Pixels between two elements; 0 when they touch or overlap.
  const gap = (a, b) => {
    const p = edgesOf(a), q = edgesOf(b);
    return Math.hypot(Math.max(p.left - q.right, q.left - p.right, 0),
      Math.max(p.top - q.bottom, q.top - p.bottom, 0));
  };
  // Room for a row of controls under a video. The farthest real one seen is 37
  // pixels away (github.com).
  const NEAR = 64;
  // How far up from a control the first box is that also holds the media.
  const steps = (el, media) => {
    const line = above(media);
    return above(el).findIndex(n => line.includes(n));
  };
  const beside = (media, el, everyMedia) => {
    if (media.tagName !== 'VIDEO') return false;
    const place = faces(el).find(seen) || faces(el).find(n => n.checkVisibility());
    if (place) return gap(media, place) <= NEAR;
    // Not laid out, so nowhere: the video's own only if they share a box that holds no
    // other media.
    const box = above(el)[steps(el, media)];
    return !!box && !box.matches('html, body, main') &&
      !everyMedia.some(m => m !== media && above(m).includes(box));
  };

  // Everything a person might press to stop something: the real buttons, and what else the
  // keyboard reaches, shows the hand under the mouse or has an onclick, when it has a sign
  // that it stops something. A longer text is no name. What is in a control, or in the
  // label of one, is a part of it. What holds a link, a real button, a frame or the video
  // itself is a card or a box around them.
  const pressable = () => {
    const all = everything(document), found = new Set(), boxes = new Set();
    // A web component is no box around its own button: it can have the words for it.
    const over = n => n && (n.parentElement || over(n.getRootNode().host));
    for (const el of all.filter(n => n.matches(REAL + ', a[href], video, audio, iframe'))) {
      for (let n = el; n && !boxes.has(n); n = over(n)) boxes.add(n);
    }
    for (const el of all) {
      if (isReal(el) || el.matches(SLIDER)) found.add(el);
      else if (!boxes.has(el) &&
        (el.tabIndex >= 0 || el.onclick || getComputedStyle(el).cursor === 'pointer')) {
        const isPart = above(el).some(n => found.has(n) || leadsAway(n) ||
          (n.matches('label') && n.control && n.control !== el));
        if (isPart) continue;
        const name = nameOf(el);
        if (name.length > LONG) continue;
        const code = codeOf(el);
        const sign = CODE.test(code) || (!name && SOUND.test(code)) ||
          [name, unseen(el), squash(el.getAttribute('title')), noteOn(el)]
            .some(text => mayStop(text) || quiets(text) || aboutSound(text));
        if (sign) found.add(el);
      }
    }
    return [...found];
  };

  const RANK = ['keyboard', 'hidden', 'shows', 'subject', 'other', 'name', 'elsewhere',
    'closed'];
  // Why this control does not clear the media: null when it does, undefined when
  // it has nothing to do with it.
  const doubt = (media, el, others, everyMedia) => {
    // What it points to: the media itself, or a box that holds it.
    const targets = byIds(el, el.getAttribute('aria-controls'));
    const line = above(media);
    const linked = targets.some(t => line.includes(t));
    if (!linked && targets.some(t => everyMedia.some(m => above(m).includes(t)))) return undefined;
    // The title, what people read on it, and a description can add a doubt. The title
    // decides only for a name without words.
    const name = nameOf(el), title = el.getAttribute('title') || '', read = readOn(el);
    const wordless = !/\p{L}/u.test(name), main = wordless ? name + ' ' + title : name;
    const stopping = text => STOPS.test(text) ? text : '', told = describedAs(el);
    const texts = [name, title, read, stopping(told)], says = texts.join(' ');
    const clues = [name, title, read, unseen(el), noteOn(el)], signs = clues.join(' ');
    const isAudio = media.tagName === 'AUDIO';
    // A slider can set a sound's volume. One that says something else ("Seek") is
    // not for that.
    const slider = el.matches(SLIDER);
    if (slider && !(isAudio && (wordless || SOUND.test(says)))) return undefined;
    // Not a word of the video's own name: "Play How we stop climate change" stops nothing.
    const stops = STOPS.test(besides(main, media)) || (isAudio && quiets(main, slider));
    const hints = STOPS.test(besides(signs, media)) || (isAudio
      ? SOUND.test(signs) || (!name && SOUND.test(codeOf(el))) : turnsOff(signs));
    const names = text => VIDEO.test(text) || saysItsName(text, media);
    const face = faces(el).find(seen);
    // Wherever it is and whatever it points to, it may be for help text or a slideshow.
    const rest = texts.map(text => besides(text, media));
    // The "slider" of a sound's volume is no slideshow.
    const topic = isAudio && VOLUME.test(says)
      ? rest.join(' ').replace(/slider/gi, '') : rest.join(' ');
    const other = showsMore(el) || rest.some(talks) ? 'shows'
      : SLIDES.test(topic) ? 'subject' : null;
    // The name of a control that points to the media can be about what the media shows ("Pause
    // the product walkthrough"), and its other texts can use the same words. "Stop sound" is
    // not about a video.
    const direct = targets.includes(media), named = direct ? wordsIn(main) : [];
    const own = {test: word => named.includes(word) && !SOUND.test(word)};
    const agrees = text => aboutVideo(text, own) || aboutVideo(besides(text, media), own) ||
      (isAudio && SOUND.test(text));
    // People may read "Pause announcements" on a button with the name "Pause", or hear it.
    // Whatever describes "Pause" alone says what it is for, unless the control points to the
    // media: then only a text that says that something stops can speak against it.
    const against = () => other || ([main, direct ? stopping(title) : title, stopping(read),
      direct || names(main) ? stopping(told) : told].every(agrees) ? null : 'subject');
    if (direct && stops) return !face ? 'hidden' : !reachable(el) ? 'keyboard' : against();
    // A sound has no place on the page, so nothing can be beside it.
    if (isAudio && linked) return !face ? 'hidden' : stops ? 'elsewhere' : 'name';
    if (!isAudio && (linked || beside(media, el, everyMedia))) {
      const sign = clues.some(mayStop) || CODE.test(codeOf(el));
      if (!face) return sign ? 'hidden' : undefined;
      // It points to something else, with no video in it: what the page says counts
      // for more than how near it is.
      if (hints && targets.length && !linked) return 'subject';
      if (!stops) {
        return turnsOff(main) ? 'subject'
          : sign || (!name && !above(el).some(n => n.matches(APART))) ? 'name' : undefined;
      }
      if (!reachable(el)) return 'keyboard';
      const why = against();
      if (why) return why;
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
    const fits = hints &&
      (isAudio || (names(signs) && !others.some(m => beside(m, el, everyMedia))));
    return !fits ? undefined : face ? 'elsewhere' : 'closed';
  };
  const pauseControl = (media, others, everyMedia, controls) => {
    let best = {answer: 'none'};
    for (const el of controls) {
      const why = doubt(media, el, others, everyMedia);
      if (why === undefined) continue;
      const found = {name: nameOf(el).slice(0, 80), code: el.outerHTML.slice(0, 200),
        beside: beside(media, el, everyMedia)};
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
    "closed": (
        "{it} is somewhere else on the page, but it was not visible when the page was checked. "
        "It may be in a closed menu."
    ),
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
