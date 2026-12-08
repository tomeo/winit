# Herdr information panels

A read-only Herdr plugin pane showing ongoing and remaining meetings today from
the existing work Outlook connection. The UI is English; meeting titles retain their original language. It refreshes every
minute and marks stale data explicitly when a fetch fails. Cyan highlights meeting
times, green marks ongoing meetings and the empty state, and amber marks errors.
The compact view omits internal headings, counts, update timestamps and help footers. Calendar data and
credentials stay in memory; no calendar snapshots are saved or committed.

The account must match the `account` value in the plugin's user-owned
`settings.json`. That file is outside this repository. Authentication reuses `wsg
token` with the same scope as the existing next-meeting status provider; this
plugin performs only Graph GET requests. It does not send responses, change
events, or initiate a sign-in flow. The Windows timezone must be Stockholm
(`W. Europe Standard Time`).

Completed, cancelled, declined, all-day and free events are hidden, along with
recurring `🔒 Upptagen` and `🚗 Restid` blocks, matching the status bar's filters.
Single-instance blocks remain visible. Pagination is followed for the day with a
bounded request count and timeout. Graph timestamps are requested in UTC and
displayed in Windows local time, including daylight-saving transitions.

## Install and open

Run `scripts/configure-herdr.ps1` from the winit checkout to link the plugin.
Run `herdr plugin config-dir tomeo.today-meetings` to locate the user config
directory. Add `settings.json` there with `{"account":"name@example.com"}` for
the intended existing account. Do not commit this user config.

Open it from a Herdr pane, passing that pane's current ID explicitly:

```powershell
herdr plugin pane open --plugin tomeo.today-meetings --entrypoint today --placement split --target-pane PANE_ID --direction right --no-focus
```

This creates a normal terminal split in that tab. It does not provide a global
sidebar across all workspaces. Ctrl+C exits the agenda process; the terminal pane
can then be closed normally. Repeated open commands create additional panes.

## Verify

```powershell
python apps/herdr/plugins/today-meetings/test_today_meetings.py
$env:HERDR_PLUGIN_CONFIG_DIR = herdr plugin config-dir tomeo.today-meetings
python apps/herdr/plugins/today-meetings/panel.py --once
```

The tests are offline. `--once` reads the real calendar and prints one snapshot;
its output can contain private meeting titles and must not be committed.

## Site Watch

The second pane lists public target URLs with a current problem outcome or an
open/acknowledged incident. It reads `/api/site-watch/status` through the existing
`wsg arena` session every 120 seconds, matching the status bar's polling interval.
It performs no probes or mutations and disables interactive Arena re-login.

Each site uses one line, such as `429 example.com`, with no scheme, heading or
count. Non-root paths are retained; `---` means no HTTP status was received.
Unreachable/content failures are red; degraded/redirect/blocked states are amber.
Blocked checks remain distinct from site failures. Maintenance and muted targets
are excluded. Healthy targets are hidden. Supplier incidents without target URLs
are outside this URL list. Query strings and fragments are omitted from URLs;
full diagnostics and status payloads are not stored. A failed fetch shows an
explicit warning and marks previously fetched results stale.

Open below the Meetings pane using its current returned ID:

```powershell
herdr plugin pane open --plugin tomeo.today-meetings --entrypoint sites --placement split --target-pane MEETINGS_PANE_ID --direction down --no-focus
```

This stacks the two panels within the right-hand column without splitting the
main work pane. To verify the new provider:

```powershell
python apps/herdr/plugins/today-meetings/test_site_watch.py
python apps/herdr/plugins/today-meetings/site_watch.py --once
```
