function revealTarget() {
  const id = location.hash.slice(1);
  // A claim's link names its quotation, which can lie in several pieces of one turn.
  const claim = id.endsWith("-quote") ? id.slice(0, -"-quote".length) : null;
  for (const piece of document.querySelectorAll("mark.quoted")) {
    piece.classList.toggle("aimed", claim !== null && piece.dataset.claims.split(" ").includes(claim));
  }
  for (const link of document.querySelectorAll("a.came")) link.classList.remove("came");
  const target = document.getElementById(id);
  if (!target) return;
  const links = returning ? linksTo(returning, target) : [];
  returning = null;
  const opened = open(links[0] || target);
  for (const link of links) link.classList.add("came");
  if (links.length) links[0].scrollIntoView({block: "center"});
  else if (opened) target.scrollIntoView();
}
function open(node) {
  let opened = false;
  for (let parent = node.parentElement; parent; parent = parent.parentElement) {
    if (parent.tagName === "DETAILS" && !parent.open) {
      parent.open = true;
      opened = true;
    }
  }
  return opened;
}
// A link back from the transcript names a record or a section. The links that lead to the turn, or
// to a passage that covers it, are looked for in that place: in the named element, then in what
// follows it up to the next named element, then the same way around each enclosing element.
let returning = null;
function linksTo(turn, place) {
  const number = Number(turn.slice("TURN".length));
  const leads = link => {
    const [first, last] = (link.dataset.passage || "").split("-").map(Number);
    return link.dataset.turn === turn || (first <= number && number <= last);
  };
  for (let node = place; node && node !== document.body; node = node.parentElement) {
    const found = [];
    for (let part = node; part; part = part.nextElementSibling) {
      if (part !== node && part.id) break;
      found.push(...[part, ...part.querySelectorAll("a[data-turn]")].filter(link => link.dataset.turn && leads(link)));
    }
    if (found.length) return found;
  }
  return [];
}
addEventListener("click", event => {
  const link = event.target.closest ? event.target.closest(".turn a.backlink") : null;
  if (!link) return;
  returning = link.closest(".turn").id;
  if (link.hash === location.hash) {
    event.preventDefault();
    revealTarget();
  }
});
addEventListener("hashchange", revealTarget);
addEventListener("DOMContentLoaded", revealTarget);

// Pointing at quoted words shows the link back to their claim, which stays up long enough to be reached.
let closing;
function quoteStarts(node) {
  const piece = node.closest ? node.closest("mark.quoted, .quotestart") : null;
  if (!piece) return [];
  if (piece.matches(".quotestart")) return [piece];
  return piece.dataset.claims.split(" ").map(claim => document.getElementById(claim + "-quote"));
}
function closeBacklinks() {
  for (const start of document.querySelectorAll(".quotestart.open")) start.classList.remove("open");
}
function pointAt(event) {
  const starts = quoteStarts(event.target);
  if (!starts.length) return;
  clearTimeout(closing);
  closeBacklinks();
  for (const start of starts) start.classList.add("open");
}
addEventListener("mouseover", pointAt);
addEventListener("click", pointAt);
addEventListener("mouseout", event => {
  if (quoteStarts(event.target).length) closing = setTimeout(closeBacklinks, 400);
});

// Pointing at a link to a record, a turn or a quotation, at a link back from the transcript or at an agreement tag, or
// moving the focus to it, shows the record's name and short text by the link. Words under a recognition marker and a
// chess piece name their tip in data-tip.
const TIPPED = "a.record, a.agreed-tag, a.turnref, a.backlink, [data-tip]";
const tipBox = () => document.getElementById("record-tip");
// Grey words fill much of the transcript, so their tip waits until the pointer rests on them.
const RESTING = 300;
let resting;
function tipFor(link) {
  // A link to a quotation names its turn in data-turn; a link back to a position's grade reasons shows the position.
  return RECORD_TIPS[link.dataset.tip || link.dataset.turn || link.hash.slice(1).replace(/-reasons$/, "")];
}
function showTip(event) {
  const link = event.target.closest ? event.target.closest(TIPPED) : null;
  const tip = link && tipFor(link);
  clearTimeout(resting);
  if (!tip) return;
  // Words that wrap over lines are placed by the line under the pointer.
  const lines = link.getClientRects ? [...link.getClientRects()] : [];
  const place = lines.find(line => event.clientY >= line.top && event.clientY <= line.bottom) || link.getBoundingClientRect();
  if (link.matches(".asr")) resting = setTimeout(() => placeTip(place, tip), RESTING);
  else placeTip(place, tip);
}
function placeTip(place, tip) {
  const box = tipBox();
  const [head, status, text] = ["head", "status", "text"].map(part => box.querySelectorAll(".tip-" + part)[0]);
  head.textContent = tip.head;
  status.textContent = tip.status;
  status.classList.toggle("unconfirmed", !tip.confirmed);
  text.textContent = tip.text;
  box.classList.add("shown");
  // Below the link, unless the window ends first and there is room above; never past either side.
  const width = box.offsetWidth || 0, height = box.offsetHeight || 0;
  const below = place.bottom + 6 + height <= innerHeight || place.top < height + 6;
  box.style.left = scrollX + Math.max(8, Math.min(place.left, innerWidth - width - 8)) + "px";
  box.style.top = scrollY + (below ? place.bottom + 6 : place.top - height - 6) + "px";
}
function hideTip(event) {
  if (event && !(event.target.closest && event.target.closest(TIPPED))) return;
  clearTimeout(resting);
  tipBox().classList.remove("shown");
}
addEventListener("mouseover", showTip);
addEventListener("focusin", showTip);
addEventListener("mouseout", hideTip);
addEventListener("focusout", hideTip);
addEventListener("hashchange", () => hideTip());
