# Production releases

The CI workflow deploys pushes to main after all four checks pass. It saves the tested Worker, static site, and browser check together for 90 days. The collector must publish the requested revision through R2 before Wrangler receives the release. A successful run also verifies a subsequent snapshot and the public board, map, and timetable.

## Credentials and host configuration

The production GitHub environment uses a Cloudflare Workers deploy token in `CLOUDFLARE_API_TOKEN` and the account identifier in `CLOUDFLARE_ACCOUNT_ID`. The token needs permission to list deployments and publish the existing Worker and assets. The application’s WSDOT and R2 credentials stay in the collector service environment.

The push-based deployment uses `GCP_WORKLOAD_IDENTITY_PROVIDER` and `GCP_DEPLOY_SERVICE_ACCOUNT`. Restrict federation to this repository, its owner, this workflow on main, and the production environment. For the current repository the provider condition is:

```
assertion.repository_id == '1023244271' &&
assertion.repository_owner_id == '28466543' &&
assertion.ref == 'refs/heads/main' &&
assertion.workflow_ref == 'andrewjoelpeters/nextferry/.github/workflows/test.yml@refs/heads/main' &&
assertion.sub == 'repo:andrewjoelpeters/nextferry:environment:production'
```

Grant the deploy identity ordinary OS Login for the collector, IAP tunnel access to its SSH port, the Compute read permissions required by gcloud, and Service Account User on the VM's attached service account if applicable. Allow TCP 22 from IAP's forwarding range to the collector. Confirm the owner's OS Login administrator access before enabling OS Login on this instance. See [Google's OS Login setup](https://cloud.google.com/compute/docs/oslogin/set-up-oslogin) and [IAP permissions](https://cloud.google.com/iap/docs/using-tcp-forwarding).

Install the reviewed helper on the collector:

```sh
sudo install -o root -g root -m 0755 deploy/update-collector /usr/local/bin/nextferry-release
```

Using visudo, allow the deploy identity's OS Login POSIX username to execute this helper as `andrewjoelpeters`. The helper validates a full SHA reachable from main before changing files. The existing collector account needs uv on PATH and noninteractive permission to stop and start `nextferry-collector.service`. Keep its existing database, environment file, and systemd working directory in place.

## Recovery

In GitHub Actions choose **CI → Run workflow**, use the main branch and enter the numeric run ID of a previous successful production push. The workflow deploys that run's saved bundle and exact collector SHA. A run can be retried after credentials or network issues are fixed.

If dependency sync or service startup fails, the VM helper restores its previous checkout and starts the service. A later publication or browser failure marks the deployment failed. Inspect the failed step and use the previous successful run to restore both components. Before the first automated release, or after artifact expiry, use the existing manual process: activate the previous merge commit on the VM, rebuild the Worker from that same commit, run Wrangler, and check fresh live data. Recovery preserves SQLite data and requires backward-compatible schema changes.

## Arrival alerts

The collector creates its VAPID signing key in the existing persistent SQLite database.
Preserve this database across releases and backups. The public key and dated sailing
IDs travel with the live snapshot. The Worker saves browser subscriptions under
`private-alerts/` in the existing R2 bucket. Keep direct public bucket access
disabled and serve only the Worker’s public live routes. The collector lists the
private prefix once per feed cycle, reads subscriptions for inbound trips, and
replaces accepted or invalid subscriptions with empty markers until expiry.
This uses the existing VM, Worker, and R2 quotas with no additional service.

## Live data freshness

The **Production data freshness** workflow probes the public board cache on Railway
and the public R2 snapshot and outlook on Cloudflare every five minutes. An unhealthy
probe runs again after one minute. Both failures are recorded in the corresponding
workflow job. Enable failed GitHub Actions notifications for the account responsible
for this workflow. GitHub can delay or drop scheduled runs during high load, and
pauses scheduled workflows in inactive public repositories. Use a dedicated external
monitor if a firm detection deadline is required.

A refresh stuck for three minutes makes its process exit unsuccessfully. Railway
uses its restart-on-failure setting. On the VM, confirm the collector unit has
`Restart=on-failure` or `Restart=always`, a restart delay, and a start limit. If
needed, use a systemd drop-in with these values and reload the daemon. The
production workflow checks restart policy before activating the collector.

```ini
[Unit]
StartLimitIntervalSec=15min
StartLimitBurst=3

[Service]
Restart=on-failure
RestartSec=15s
```

Capture the affected service logs before reactivating a deployment. After recovery,
verify that two public timestamps advance. Repeated completed refresh failures
point to the endpoint or publishing error in the logs. The watchdog only expires
when a refresh stops making progress.
