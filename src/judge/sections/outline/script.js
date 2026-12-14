// The outline in the left margin marks the entry the reader is in: the last one whose heading has reached the top
// of the window, and at the end of the page one whose heading is in the window. A section's tick stays darker while
// the reader is in one of its issues or sub-headings. A tap on the ticks opens or closes the headings, for a screen
// without a pointer to hover; a tap elsewhere or on a heading closes them.
{
  const outline = document.getElementById("outline");
  const ticks = [...outline.querySelectorAll(".outline-ticks i")];
  const rows = [...outline.querySelectorAll(".outline-row")];
  const targets = rows.map(row => document.getElementById(row.hash.slice(1)));
  // How far below the window's top edge a heading counts as reached; a link lands its heading well above it.
  const REACHED = 140;
  let queued = false;
  const mark = () => {
    queued = false;
    let current = 0;
    const tops = targets.map(target => target.getBoundingClientRect().top);
    tops.forEach((top, index) => {
      if (top <= REACHED) current = index;
    });
    // The last headings of a short report never reach the top. At the end of the page the entry is the heading the
    // reader followed a link to, if it is in the window, or else the last heading in the window.
    if (scrollY + innerHeight >= document.documentElement.scrollHeight - 2) {
      const named = rows.findIndex(row => row.hash === location.hash);
      const last = tops.findLastIndex(top => top < innerHeight);
      current = named > current && tops[named] < innerHeight ? named : Math.max(current, last);
    }
    let parent = current;
    while (parent > 0 && rows[parent].classList.contains("sub")) parent -= 1;
    rows.forEach((row, index) => {
      const here = index === current;
      row.classList.toggle("current", here);
      if (here) row.setAttribute("aria-current", "location");
      else row.removeAttribute("aria-current");
      ticks[index].classList.toggle("current", here);
      ticks[index].classList.toggle("parent", index === parent && !here);
    });
  };
  const refresh = () => {
    if (!queued) {
      queued = true;
      requestAnimationFrame(mark);
    }
  };
  addEventListener("scroll", refresh, {passive: true});
  addEventListener("resize", refresh);
  // A link to a heading already in the window at the end of the page scrolls nothing.
  addEventListener("hashchange", refresh);
  // An opened or closed group of turns moves every heading after it.
  addEventListener("toggle", refresh, true);
  addEventListener("click", event => {
    const node = event.target.closest ? event.target : null;
    if (node && node.closest(".outline-ticks")) outline.classList.toggle("open");
    else if (!node || !node.closest(".outline") || node.closest(".outline-row")) outline.classList.remove("open");
  });
  refresh();
}
