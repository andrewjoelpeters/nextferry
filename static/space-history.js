function spaceHistoryChart(s) {
  const points = (s.points || []).map(([t, n]) => [Number(t), Number(n)]);
  if (points.length < 2) return "";
  const clock = t => new Date(t * 1000).toLocaleTimeString("en-US", {
    hour: "numeric", minute: "2-digit", timeZone: "America/Los_Angeles",
  });
  const [lastTime, lastCount] = points.at(-1);
  const projected = s.state === "filling" && Number.isFinite(s.fill);
  const start = points[0][0],
    end = Math.max(lastTime + 1, s.departure || 0, s.fill || 0);
  const top = Math.max(
    20,
    Math.ceil(Math.max(...points.map((p) => p[1])) / 20) * 20,
  );
  const x = (t) => 34 + (336 * (t - start)) / (end - start),
    y = (n) => 74 - (58 * n) / top;
  const broken = new Set(s.breaks || []);
  const gapBefore = i => !i || points[i][0] - points[i - 1][0] > 420 || broken.has(points[i][0]);
  const isolated = points.slice(0, -1).map(([t, n], i) => gapBefore(i) && gapBefore(i + 1)
    ? `<circle cx="${x(t)}" cy="${y(n)}" r="2" fill="#256493"/>` : "").join("");
  const path = points
    .map(
      ([t, n], i) =>
        (gapBefore(i) ? "M" : "L") +
        x(t) +
        " " +
        y(n),
    )
    .join(" ");
  const line = projected
    ? `<g data-live-space><path d="M${x(lastTime)} ${y(lastCount)} L${x(s.fill)} 74" stroke="#a6470a" stroke-dasharray="4 4"/><circle cx="${x(s.fill)}" cy="74" r="4" fill="#a6470a"/></g>`
    : "";
  return `<svg class="plot" viewBox="0 0 380 102" role="img" aria-label="Spaces remaining, from ${points[0][1]} to ${lastCount}"><g fill="#44546a" font-size="11"><text x="2" y="20">${top}</text><text x="2" y="78">0</text></g><g fill="none" stroke-width="2"><path d="M34 16H370 M34 74H370" stroke="#cfdae4" stroke-width="1"/><path d="${path}" stroke="#256493"/>${line}</g>${isolated}<circle cx="${x(lastTime)}" cy="${y(lastCount)}" r="3" fill="#256493"/><g fill="#44546a" font-size="11"><text x="34" y="97">${clock(start)}</text><text x="370" y="97" text-anchor="end">${clock(end)}</text></g></svg>`;
}

customElements.define("space-history", class extends HTMLElement {
  connectedCallback() {
    if (!this.firstElementChild) {
      this.innerHTML = spaceHistoryChart(JSON.parse(this.dataset.series));
    }
  }
});
