// An old static page must stop displaying a placement after its agreed expiry.
for (const placement of document.querySelectorAll('[data-sponsor-start][data-sponsor-end]')) {
  const start = Date.parse(placement.dataset.sponsorStart);
  const end = Date.parse(placement.dataset.sponsorEnd);
  const update = () => {
    const now = Date.now();
    placement.hidden = !(Number.isFinite(start) && Number.isFinite(end) && start <= now && now < end);
    const next = now < start ? start : end;
    if (Number.isFinite(next) && now < next) setTimeout(update, Math.min(next - now + 20, 2147483647));
  };
  update();
}
