function revealTarget() {
  const id = location.hash.slice(1);
  // A claim's link names its quotation, which can lie in several pieces of one turn.
  const claim = id.endsWith("-quote") ? id.slice(0, -"-quote".length) : null;
  for (const piece of document.querySelectorAll("mark.quoted")) {
    piece.classList.toggle("aimed", claim !== null && piece.dataset.claims.split(" ").includes(claim));
  }
  const target = document.getElementById(id);
  if (!target) return;
  let opened = false;
  for (let parent = target.parentElement; parent; parent = parent.parentElement) {
    if (parent.tagName === "DETAILS" && !parent.open) {
      parent.open = true;
      opened = true;
    }
  }
  if (opened) target.scrollIntoView();
}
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
