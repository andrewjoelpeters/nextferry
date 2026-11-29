function spaceHistoryChart(s) {
  const points = (s.points || []).map(([t, n]) => [Number(t), Number(n)]);
  if (points.length < 2) return "";
  const clock = t => new Date(t * 1000).toLocaleTimeString("en-US", {
    hour: "numeric", minute: "2-digit", timeZone: "America/Los_Angeles",
  });
  const [lastTime, lastCount] = points.at(-1);
  const filling = s.state === "filling" && Number.isFinite(s.fill) && s.fill >= lastTime;
  const rate = s.evidence?.spaces_per_minute;
  const tight = s.state === "tight" && Number.isFinite(s.evidence?.full_if_delayed) && s.evidence.full_if_delayed > s.departure;
  const room = s.state === "space" && Number.isFinite(rate) && rate >= 0;
  const projected = (filling || room || tight) && s.departure > lastTime;
  const projectedTime = filling ? s.fill : tight ? s.evidence.full_if_delayed : s.departure;
  const projectedCount = filling || tight ? 0 : Math.max(0, lastCount - rate * (s.departure - lastTime) / 60);
  const start = points[0][0],
    end = projected ? Math.max(s.departure, projectedTime) : lastTime + (start === lastTime ? 1 : 0);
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
    ? `<g data-live-space><path d="M${x(lastTime)} ${y(lastCount)} L${x(projectedTime)} ${y(projectedCount)}" fill="none" stroke="#a6470a" stroke-width="2" stroke-dasharray="4 4"/><circle cx="${x(projectedTime)}" cy="${y(projectedCount)}" r="3.5" fill="#a6470a"/></g>`
    : "";
  const baseline = projected
    ? `<g data-live-space><rect x="${x(lastTime)}" y="14" width="${370-x(lastTime)}" height="60" fill="#fbf3e9"/><path d="M${x(s.departure)} 14V74" stroke="#7f756a" stroke-dasharray="2 3"/></g>`
    : "";
  const summary = `Reported spaces: ${points[0][1]} at ${clock(start)}, ${lastCount} at ${clock(lastTime)}.`;
  const forecastLabel = filling && projected ? "Est. full " + clock(s.fill) : tight ? "If delayed: full " + clock(projectedTime) : "Projected";
  const minutes = (s.evidence?.last_observed - s.evidence?.first_observed) / 60;
  const detail = Number.isFinite(minutes) && minutes >= 5 && Number.isFinite(rate)
    ? `Over ${Math.round(minutes)} min: ${rate === 0 ? "flat trend" : "about " + (rate < 0.1 ? "0.1 or fewer" : Number(rate.toFixed(1))) + " spaces/min used"}.` : "";
  const withheldReason = s.state === "unknown" && s.remaining !== null ? ({
    insufficient_history: "Waiting for a longer run of readings.",
    departure_estimate_elapsed: "The departure estimate has passed.",
    outside_room_forecast_window: "Room forecasts begin within 15 minutes of departure.",
  })[s.evidence?.reason] : "";
  return `<figure class="space-figure">
    <figcaption>Drive-on spaces <span class="space-legend">Reported</span>${projected ? `<span data-live-space class="space-legend projection">${forecastLabel}</span>` : ""}</figcaption>
    <svg class="plot" viewBox="0 0 380 102" role="img" aria-label="${summary}">
      ${baseline}<g fill="#44546a" font-size="11"><text x="2" y="20">${top}</text><text x="2" y="78">0</text></g>
      <path d="M34 16H370 M34 74H370" stroke="#cfdae4" fill="none"/>
      <path d="${path}" fill="none" stroke-width="2.2" stroke="#256493"/>${line}${isolated}
      <circle cx="${x(lastTime)}" cy="${y(lastCount)}" r="3" fill="#256493"/>
      <g fill="#256493" font-size="11" font-weight="600"><text x="${x(lastTime) > 340 ? x(lastTime)-4 : x(lastTime)+4}" text-anchor="${x(lastTime) > 340 ? "end" : "start"}" y="${Math.max(12,y(lastCount)-6)}">${lastCount} reported</text></g>
      <g fill="#44546a" font-size="11"><text x="34" y="97">${clock(start)}</text>
      <text x="${projected ? x(s.departure) : 370}" y="97" text-anchor="end" ${projected ? "data-live-space" : ""}>${projected ? "Departure " : ""}${clock(projected ? s.departure : end)}</text></g>
    </svg>
    ${projected && detail ? `<small data-live-space>${detail}</small>` : ""}
    ${withheldReason ? `<small data-live-space>${withheldReason}</small>` : ""}
    <small>Vehicles waiting before the tollbooth are outside this count.</small>
  </figure>`;

}

customElements.define("space-history", class extends HTMLElement {
  connectedCallback() {
    if (!this.firstElementChild) {
      this.innerHTML = spaceHistoryChart(JSON.parse(this.dataset.series));
    }
  }
});
