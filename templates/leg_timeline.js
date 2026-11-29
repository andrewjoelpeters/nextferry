function sailingTimeline(events) {
    const list = document.createElement("dl");
    if (events.length > 1) list.className = "leg-timeline";
    for (const event of events) {
        const row = document.createElement("div");
        row.className = "leg-event";
        if (event.kind) row.classList.add(event.kind);
        if (event.title) row.title = event.title;
        const label = document.createElement("dt");
        const time = document.createElement("dd");
        label.textContent = event.label;
        time.textContent = event.time || "";
        row.append(label, time);
        list.append(row);
    }
    return list;
}
