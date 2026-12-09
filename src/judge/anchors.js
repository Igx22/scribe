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
