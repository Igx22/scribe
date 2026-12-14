// Follow a reader's clicks through a rendered judge report without a browser or extra libraries:
// the report's own inline script runs against a small DOM built from the report's own markup.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync(0, 'utf8');

const VOID = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr']);
let scrolls = [];

function compound(node, text) {
  const [, tag, rest] = text.match(/^([a-zA-Z][\w-]*)?(.*)$/);
  if (tag && node.tagName !== tag.toUpperCase()) return false;
  return [...rest.matchAll(/\.([\w-]+)|\[([\w-]+)\]/g)]
    .every(([, name, attr]) => name ? node.classList.contains(name) : attr in node.attrs);
}

class Element {
  constructor(tag, attrs, parent) {
    Object.assign(this, {tagName: tag.toUpperCase(), attrs, parentElement: parent, children: [], id: attrs.id || '',
                         open: 'open' in attrs, text: '', style: {}});
    const names = new Set((attrs.class || '').split(/\s+/).filter(Boolean));
    this.classList = {add: name => names.add(name), remove: name => names.delete(name), contains: name => names.has(name),
      toggle: (name, on = !names.has(name)) => { names[on ? 'add' : 'delete'](name); return on; }};
    this.dataset = Object.fromEntries(Object.keys(attrs).filter(name => name.startsWith('data-'))
      .map(name => [name.slice(5).replace(/-(\w)/g, (_, letter) => letter.toUpperCase()), attrs[name]]));
    if (parent) parent.children.push(this);
  }
  get hash() { return (this.attrs.href || '').startsWith('#') ? this.attrs.href : ''; }
  get nextElementSibling() {
    const siblings = this.parentElement ? this.parentElement.children : [];
    return siblings[siblings.indexOf(this) + 1] || null;
  }
  scrollIntoView(options) { scrolls.push({node: this, options}); }
  // A check may place an element by setting its rect; any other element lies in the middle of the window.
  getBoundingClientRect() { return this.rect || {left: 900, right: 940, top: 700, bottom: 720}; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  removeAttribute(name) { delete this.attrs[name]; }
  matches(selector) {
    return selector.split(',').some(one => {
      const parts = one.trim().split(/\s+/);
      if (!compound(this, parts.pop())) return false;
      let up = this.parentElement;
      while (parts.length) {
        const wanted = parts.pop();
        while (up && !compound(up, wanted)) up = up.parentElement;
        if (!up) return false;
        up = up.parentElement;
      }
      return true;
    });
  }
  closest(selector) {
    for (let node = this; node; node = node.parentElement) if (node.matches(selector)) return node;
    return null;
  }
  querySelectorAll(selector) {
    return this.children.flatMap(child => [...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector)]);
  }
}

function parse(source) {
  const root = new Element('#root', {}, null);
  const token = /<!--[\s\S]*?-->|<(\/?)([a-zA-Z][\w:-]*)((?:"[^"]*"|'[^']*'|[^>"'])*)>/g;
  let node = root;
  for (let found; (found = token.exec(source));) {
    if (!found[2]) continue;
    const tag = found[2].toLowerCase();
    if (found[1]) {
      // The generated markup closes every element it opens, so an end tag always meets its own element.
      assert.equal(node.tagName, tag.toUpperCase(), `</${tag}> closes <${node.tagName.toLowerCase()}>`);
      node = node.parentElement;
      continue;
    }
    const attrs = Object.fromEntries([...found[3].matchAll(/([^\s"'=\/]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"']+)))?/g)]
      .map(part => [part[1].toLowerCase(), part[2] ?? part[3] ?? part[4] ?? '']));
    const element = new Element(tag, attrs, node);
    if (tag === 'script' || tag === 'style') {
      const end = new RegExp(`</${tag}\\s*>`, 'ig');
      end.lastIndex = token.lastIndex;
      const close = end.exec(source);
      element.text = source.slice(token.lastIndex, close.index);
      token.lastIndex = end.lastIndex;
    } else if (!VOID.has(tag) && !/\/\s*$/.test(found[3])) {
      node = element;
    }
  }
  assert.equal(node, root, `<${node.tagName.toLowerCase()}> is left open`);
  return root;
}

const root = parse(html);
const named = new Map(root.querySelectorAll('[id]').map(node => [node.id, node]));
const document = {
  body: root.querySelectorAll('body')[0],
  querySelectorAll: selector => root.querySelectorAll(selector),
  getElementById: id => named.get(id) || null,
  // The window shows 800 of these pixels from scrollY 2000: the page goes on below it.
  documentElement: {scrollHeight: 10000},
};
const location = {hash: ''};
const listeners = {};
const timers = [];
const frames = [];
const context = {document, location, innerWidth: 1000, innerHeight: 800, scrollX: 0, scrollY: 2000,
  addEventListener: (type, handler) => (listeners[type] ||= []).push(handler),
  setTimeout: handler => timers.push(handler), clearTimeout: number => { if (number) timers[number - 1] = null; },
  requestAnimationFrame: handler => frames.push(handler)};
for (const script of root.querySelectorAll('script')) vm.runInNewContext(script.text, context);

const fire = (type, event = {}) => (listeners[type] || []).forEach(handler => handler(event));
function go(hash) {
  scrolls = [];
  location.hash = hash;
  fire('hashchange');
}
// A browser follows a link after its click handlers, and a link to the current address moves nothing.
function click(node) {
  const event = {target: node, prevented: false, preventDefault() { this.prevented = true; }};
  fire('click', event);
  const link = node.closest('a');
  if (!event.prevented && link && link.hash && link.hash !== location.hash) go(link.hash);
  return event;
}
const marked = selector => document.querySelectorAll(selector);
const shown = node => { for (let up = node.parentElement; up; up = up.parentElement) if (up.tagName === 'DETAILS') assert.ok(up.open, node.id + ' stays folded'); };
const number = turn => Number(turn.id.slice('TURN'.length));
const leadsTo = (link, turn) => {
  const [first, last] = (link.dataset.passage || '').split('-').map(Number);
  return link.dataset.turn === turn.id || (first <= number(turn) && number(turn) <= last);
};

fire('DOMContentLoaded');
const turns = marked('.turn');
assert.ok(turns.length, 'the report shows no turns');
// The way back finds a link by the turn it names, so every link into the transcript names its turn.
for (const link of marked('a').filter(link => link.hash)) {
  const target = document.getElementById(link.hash.slice(1));
  const turn = target && target.closest('.turn');
  if (turn) assert.equal(link.dataset.turn, turn.id, `a link to ${link.hash} does not name ${turn.id}`);
}
let returns = 0;
for (const turn of turns) {
  for (const backlink of turn.querySelectorAll('a.backlink')) {
    const name = `${turn.id} → ${backlink.hash}`;
    // The reader arrives at the turn, then goes back through the chip that names a place citing it.
    go('#' + turn.id);
    shown(turn);
    click(backlink);
    const came = marked('a.came');
    assert.ok(came.length, `${name}: no link to the turn is marked in that place`);
    for (const link of came) assert.ok(leadsTo(link, turn), `${name}: marks a link to ${link.attrs.href}`);
    // The chip names a place: the reader lands in that table row and that section, not at another citation.
    const place = document.getElementById(backlink.hash.slice(1));
    for (const frame of ['tr', 'section']) {
      const around = place.closest(frame);
      if (around) for (const link of came) assert.ok(link.closest(frame) === around, `${name}: lands outside the ${frame} the chip names`);
    }
    assert.ok(scrolls.length === 1 && scrolls[0].node === came[0] && scrolls[0].options.block === 'center',
              `${name}: the reader is not brought to the first marked link`);
    shown(came[0]);
    // The same chip again: the address stays, so the script itself must repeat the return.
    scrolls = [];
    assert.ok(click(backlink).prevented, `${name}: a repeated click is left to the browser`);
    assert.equal(marked('a.came').length, came.length, `${name}: a repeated click loses the marks`);
    assert.equal(scrolls.length, 1, `${name}: a repeated click does not bring the reader back`);
    // Arriving there any other way marks nothing.
    go(backlink.hash);
    assert.equal(marked('a.came').length, 0, `${name}: a plain visit keeps the marks`);
    returns += 1;
  }
}
assert.ok(returns, 'no turn names a place that cites it');

let quotations = 0;
for (const start of marked('.quotestart')) {
  const claim = start.id.slice(0, -'-quote'.length);
  const pieces = marked('mark.quoted').filter(piece => piece.dataset.claims.split(' ').includes(claim));
  assert.ok(pieces.length, claim + ': no quoted words follow the quotation anchor');
  // Every link to the quotation aims at its words, and leaving it clears the aim.
  const links = marked('a[data-turn]').filter(link => link.hash === '#' + start.id);
  assert.ok(links.length, claim + ': nothing links to the quoted words');
  click(links[0]);
  const aimed = marked('mark.quoted').filter(piece => piece.classList.contains('aimed'));
  assert.ok(aimed.length === pieces.length && aimed.every(piece => pieces.includes(piece)),
            claim + ': the link aims at other words than the quoted ones');
  shown(start);
  go('#' + claim);
  assert.equal(marked('mark.quoted').filter(piece => piece.classList.contains('aimed')).length, 0,
               claim + ': the aim stays after the reader leaves the quotation');
  // Pointing at the quoted words opens the link back to the claim; moving away closes it after a delay.
  fire('mouseover', {target: pieces[0]});
  assert.ok(start.classList.contains('open'), claim + ': pointing at the words shows no link back');
  fire('mouseout', {target: pieces[0]});
  assert.ok(start.classList.contains('open'), claim + ': the link back closes before it can be reached');
  timers.splice(0).forEach(handler => handler && handler());
  assert.ok(!start.classList.contains('open'), claim + ': the link back stays open');
  quotations += 1;
}
assert.ok(quotations, 'no claim quotation is anchored in the transcript');

// An agreement names the turns where it was stated and accepted. The reader follows the first one into the
// folded transcript, where its group opens, and comes back through the turn's link to that agreement.
let agreements = 0;
for (const row of marked('tr').filter(row => /^AGR\d+$/.test(row.id))) {
  const link = row.querySelectorAll('a.turnref')[0];
  assert.ok(link, `${row.id}: the agreement links to no turn`);
  for (const group of marked('details')) group.open = false;
  go('#' + row.id);
  click(link);
  const turn = document.getElementById(link.hash.slice(1)).closest('.turn');
  assert.equal(turn.id, link.dataset.turn, `${row.id}: the link lands on another turn`);
  shown(turn);
  const back = turn.querySelectorAll('a.backlink').filter(chip => chip.hash === '#' + row.id);
  assert.equal(back.length, 1, `${row.id}: ${turn.id} has no link back to the agreement`);
  click(back[0]);
  assert.equal(location.hash, '#' + row.id, `${row.id}: the link back leads elsewhere`);
  const came = marked('a.came');
  assert.ok(came.length && came.every(mark => mark.closest('tr') === row && leadsTo(mark, turn)),
            `${row.id}: the way back marks no link to ${turn.id} in the agreement`);
  agreements += 1;
}
// Pointing at a link to a record, a turn or a quotation, at a link back from the transcript or at an agreement tag, or
// focusing it, shows that record's tip by the link; leaving it hides the tip. Grey words and chess pieces name their tip
// in data-tip, and grey words show it only once the pointer has rested on them.
const tip = document.getElementById('record-tip');
const tipPart = part => tip.querySelectorAll('.tip-' + part)[0].textContent;
const tips = vm.runInNewContext('RECORD_TIPS', context);
let tipped = 0, untipped = 0, waited = 0;
for (const link of marked('a.record, a.agreed-tag, a.turnref, a.backlink, [data-tip]').filter(link => link.hash || link.dataset.tip)) {
  const key = link.dataset.tip || link.dataset.turn || link.hash.slice(1).replace(/-reasons$/, '');
  const name = link.dataset.tip || link.hash;
  const expected = tips[key];
  const [enter, leave] = tipped % 2 && link.tagName === 'A' ? ['focusin', 'focusout'] : ['mouseover', 'mouseout'];
  // A link back to a section names no record and shows no tip.
  if (!expected && link.matches('a.backlink') && !/^[A-Z]+\d+/.test(key)) {
    fire(enter, {target: link});
    assert.ok(!tip.classList.contains('shown'), `${name}: a link back to a section shows a tip`);
    fire(leave, {target: link});
    untipped += 1;
    continue;
  }
  assert.ok(expected, `${name}: no tip for ${key}`);
  fire(enter, {target: link});
  if (link.matches('.asr')) {
    assert.ok(!tip.classList.contains('shown'), `${name}: grey words show their tip before the pointer rests`);
    timers.splice(0).forEach(handler => handler && handler());
    waited += 1;
  }
  assert.ok(tip.classList.contains('shown'), `${name}: pointing at the link shows no tip`);
  assert.deepEqual([tipPart('head'), tipPart('status'), tipPart('text')], [expected.head, expected.status, expected.text],
                   `${name}: the tip shows another record`);
  assert.equal(tip.querySelectorAll('.tip-status')[0].classList.contains('unconfirmed'), !expected.confirmed,
               `${name}: the tip marks the judge's check wrongly`);
  // The tip stays inside the window: below the link when there is room, otherwise above it.
  assert.ok(parseFloat(tip.style.left) <= 1000 - 8 && parseFloat(tip.style.top) >= 2000, `${name}: the tip leaves the window`);
  fire(leave, {target: link});
  assert.ok(!tip.classList.contains('shown'), `${name}: the tip stays after the reader leaves the link`);
  tipped += 1;
}
assert.ok(tipped, 'no link names a record');
assert.ok(waited, 'no grey words show a tip');
// Grey words left before the pointer rests show nothing.
const grey = marked('.asr')[0];
fire('mouseover', {target: grey});
fire('mouseout', {target: grey});
timers.splice(0).forEach(handler => handler && handler());
assert.ok(!tip.classList.contains('shown'), 'grey words passed over show their tip');

// The outline marks the entry whose heading last reached the top of the window, and the section of an issue or a
// sub-heading as its parent. A tap on its ticks opens it; a tap on a heading closes it and leads there.
const outline = document.getElementById('outline');
const rows = outline.querySelectorAll('.outline-row');
const ticks = outline.querySelectorAll('.outline-ticks i');
const flush = () => frames.splice(0).forEach(handler => handler());
assert.ok(rows.length > 1 && rows.length === ticks.length, 'the outline has no tick for each heading');
flush();
assert.ok(rows[0].classList.contains('current'), 'at the top of the report the title is not marked');
const headings = rows.map(row => document.getElementById(row.hash.slice(1)));
headings.forEach((heading, index) => assert.ok(heading, `${rows[index].hash}: the outline leads nowhere`));
let entries = 0;
rows.forEach((row, index) => {
  const name = row.hash;
  // The reader scrolls until this heading has passed the line where a heading counts as reached.
  headings.forEach((heading, other) => { heading.rect = {top: other <= index ? 100 - 300 * (index - other) : 300 + 50 * other}; });
  fire('scroll');
  flush();
  const current = rows.filter(one => one.classList.contains('current'));
  assert.ok(current.length === 1 && current[0] === row, `${name}: the outline marks ${current.map(one => one.hash)}`);
  assert.equal(row.attrs['aria-current'], 'location', `${name}: the current heading is not announced`);
  assert.equal(rows.filter(one => 'aria-current' in one.attrs).length, 1, `${name}: another heading is announced as current`);
  assert.ok(ticks[index].classList.contains('current') && ticks.filter(one => one.classList.contains('current')).length === 1,
            `${name}: the tick of the heading is not the only one marked`);
  let section = index;
  while (rows[section].classList.contains('sub')) section -= 1;
  const parents = ticks.filter(one => one.classList.contains('parent'));
  assert.deepEqual(parents, section === index ? [] : [ticks[section]], `${name}: the tick of its section is marked wrongly`);
  // On a touch screen the reader taps the ticks, then the heading.
  click(ticks[index]);
  assert.ok(outline.classList.contains('open'), `${name}: a tap on the ticks does not open the outline`);
  click(row);
  assert.ok(!outline.classList.contains('open'), `${name}: the outline stays open after a heading was chosen`);
  assert.equal(location.hash, name, `${name}: the heading leads elsewhere`);
  entries += 1;
});
// At the end of the page the last two headings are in the window but short of the line: the last one is marked,
// unless the reader followed a link to the one before it.
const last = rows.length - 1;
headings.forEach((heading, index) => { heading.rect = {top: index < last - 1 ? -100 * (last - index) : 300 + 100 * (index - last)}; });
fire('scroll');
flush();
assert.ok(rows[last - 2].classList.contains('current'), 'before the end of the page a heading short of the line is marked');
document.documentElement.scrollHeight = 2800;
go('');
flush();
assert.ok(rows[last].classList.contains('current'), 'at the end of the page the last heading is not marked');
go(rows[last - 1].hash);
flush();
assert.ok(rows[last - 1].classList.contains('current'), 'at the end of the page the heading the reader chose is not marked');
document.documentElement.scrollHeight = 10000;
headings.forEach(heading => delete heading.rect);
// A second tap on the ticks or a tap elsewhere closes the outline.
click(ticks[0]);
click(ticks[0]);
assert.ok(!outline.classList.contains('open'), 'a second tap on the ticks leaves the outline open');
click(ticks[0]);
click(document.getElementById('verdict'));
assert.ok(!outline.classList.contains('open'), 'a tap outside the outline leaves it open');

console.log(`${tipped} tips (${waited} after a rest, ${untipped} section links without), ${returns} returns, ${quotations} quotations and ${agreements} agreements followed, ${entries} outline entries marked`);
