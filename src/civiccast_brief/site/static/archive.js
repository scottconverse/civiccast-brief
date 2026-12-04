// Scheduled archive entries become visible without another static site build.
(() => {
  function refresh() {
    const now = Date.now();
    let next = Infinity;
    document.querySelectorAll('[data-publish-at]').forEach((row) => {
      const due = Date.parse(row.dataset.publishAt);
      row.hidden = !Number.isFinite(due) || now < due;
      if (Number.isFinite(due) && due > now) next = Math.min(next, due - now);
    });
    if (Number.isFinite(next)) setTimeout(refresh, Math.min(next, 2147483647));
  }
  refresh();
})();
