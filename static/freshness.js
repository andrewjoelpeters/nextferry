// Keep aging the displayed snapshot even when subsequent requests fail.
function renderSnapshotAge(warning) {
    const age = Date.now() - Number(warning.dataset.snapshotTime);
    const stale = age >= 2 * Number(warning.dataset.pollSeconds) * 1000;
    const minutes = Math.floor(age / 60000);
    const elapsed = minutes === 0 ? 'less than a minute' :
        minutes === 1 ? '1 minute' : minutes + ' minutes';
    const message = stale ? warning.dataset.subject + ' last updated ' + elapsed + ' ago.' : '';
    if (warning.textContent !== message) warning.textContent = message;
    warning.hidden = !stale;
}

function setSnapshotTime(warning, timestamp, interval) {
    const time = Date.parse(timestamp);
    const seconds = Number(interval);
    if (!Number.isFinite(time) || !Number.isFinite(seconds) || seconds <= 0) {
        delete warning.dataset.snapshotTime;
        warning.hidden = true;
        return;
    }
    warning.dataset.snapshotTime = time;
    warning.dataset.pollSeconds = seconds;
    renderSnapshotAge(warning);
}

document.addEventListener('htmx:afterSwap', (event) => {
    const { target, xhr } = event.detail;
    if (target.id === 'sailings-content' && target.isConnected) {
        setSnapshotTime(target.parentElement.querySelector('.snapshot-warning'),
            xhr.getResponseHeader('X-Snapshot-Time'), xhr.getResponseHeader('X-Poll-Seconds'));
    }
});

function refreshSnapshotWarnings() {
    document.querySelectorAll('.snapshot-warning[data-snapshot-time]').forEach(renderSnapshotAge);
}
setInterval(refreshSnapshotWarnings, 15000);
document.addEventListener('visibilitychange', refreshSnapshotWarnings);
