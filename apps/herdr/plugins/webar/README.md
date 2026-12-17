# webar

A read-only Herdr plugin pane showing ongoing and remaining meetings today from
the existing work Outlook connection. The UI is English; meeting titles retain their original language. It refreshes every
minute and marks stale data explicitly when a fetch fails. Cyan highlights meeting
times, green marks ongoing meetings and the empty state, and amber marks errors.
At the top, a bar counts down to the next meeting that has not started:
`18m ████░░`. It is full an hour or more ahead, empties as the meeting nears
and turns amber in the last five minutes. It is hidden during a meeting and
when no meeting is left.
The compact view omits internal headings, counts, update timestamps and help footers. Calendar data and
credentials stay in memory; no calendar snapshots are saved or committed.

The account must match the `account` value in the plugin's user-owned
`settings.json`. That file is outside this repository. Authentication reuses `wsg
token` with the same scope as the previous next-meeting status provider; this
plugin performs only Graph GET requests. It does not send responses, change
events, or initiate a sign-in flow. The Windows timezone must be Stockholm
(`W. Europe Standard Time`).

Completed, cancelled, declined, all-day and free events are hidden, along with
recurring `🔒 Upptagen` and `🚗 Restid` blocks.
Single-instance blocks remain visible. Pagination is followed for the day with a
bounded request count and timeout. Graph timestamps are requested in UTC and
displayed in Windows local time, including daylight-saving transitions.

## Install and open

Run `scripts/configure-herdr.ps1` from the winit checkout to link the plugin.
Run `herdr plugin config-dir tomeo.webar` to locate the user config
directory. Add `settings.json` there with `{"account":"name@example.com"}` for
the intended existing account. Do not commit this user config.

## Automatic workspace following

The plugin keeps one shared Meetings/Site Watch/Vartex Pulse/PRs/Projects/On/Offboarding set and moves the live panes to
whichever workspace/tab becomes active. Existing and newly created workspaces
are covered on focus. This avoids starting duplicate fetchers for every tab.
Focus hooks are short-lived and serialized with a Windows file lock. A registry
under `HERDR_PLUGIN_STATE_DIR` stores terminal IDs only, scoped to the session.
It contains no calendar content, API payloads or credentials.

Linking the plugin registers the hooks. To enable the pair immediately in an
already-running session, invoke its idempotent action once:

```powershell
herdr plugin action invoke tomeo.webar.ensure
```

The same handler runs on server startup. It adopts restored panels only from the
plugin's own directory and known labels. Restored idle PowerShell panes resume
the declared provider command with plugin environment restored; shells with any
running child process are left alone. All work terminals and their processes
remain running, and moves never request keyboard focus.

The panels stay in a right column, Meetings at the top. Each panel is only as
tall as its lines need, and panels with more lines than fit share the rest of the
column evenly; when everything fits, Projects takes what is left.
Herdr keeps a split at 10% or more, so a nearly empty panel can end up a row or two
taller than needed. Meetings divides the column, so manual height changes are undone
too. The column is only as
wide as the longest line of any panel needs (plus Herdr's pane frame), at least
16 and at most 48 columns or 40% of the tab; longer lines wrap or are cut. Each
panel stores one width and one row count per session in the plugin state directory and
resizes the shared column when its content or terminal size changes, so manual
widening is undone. With existing
complex splits it attaches to the rightmost work pane rather than rebuilding the
layout. Moving out of or into a zoomed tab is deferred, respecting Herdr's zoom
restriction; changing workspace/tab again after unzooming reconciles it.

Manual pane opening is still supported, but repeated manual open commands create
additional panes; automatic focus events do not. Disable the plugin to disable
its focus hooks. It does not create background daemons.

## Verify

```powershell
python apps/herdr/plugins/webar/test_today_meetings.py
python apps/herdr/plugins/webar/test_follow.py
python apps/herdr/plugins/webar/test_fit.py
$env:HERDR_PLUGIN_CONFIG_DIR = herdr plugin config-dir tomeo.webar
python apps/herdr/plugins/webar/panel.py --once
```

The tests are offline. `--once` reads the real calendar and prints one snapshot;
its output can contain private meeting titles and must not be committed.

## Site Watch

The second pane lists public target URLs whose latest check shows a problem, or
that have an open/acknowledged incident and no passing latest check. A target
whose latest check passed is hidden even if Arena has not closed its incident
yet. It reads `/api/site-watch/status` through the existing
`wsg arena` session every 120 seconds.
It performs no probes or mutations and disables interactive Arena re-login.

Each site uses one line, such as `520 example.com 2h`, with no scheme, heading or
count. The last part is how long the problem has been known: from the Arena
incident's opening when there is one, otherwise from when the panel first saw
it (kept in memory only; `≥` when it was already there at panel start). Non-root paths are retained; `---` means no HTTP status was received.
Unreachable/content failures are red; degraded/redirect states are amber.
Blocked checks (bot protection or 429, typical for Shopify) are hidden like in
Arena, where they count neither as down nor as an alarm; an open incident on
such a target is still shown. Maintenance and muted targets
are excluded. Healthy targets are hidden. Supplier incidents without target URLs
are outside this URL list. Query strings and fragments are omitted from URLs;
full diagnostics and status payloads are not stored. A failed fetch shows an
explicit warning and marks previously fetched results stale.

The automatic handler stacks this below Meetings. For manual placement, use the
current Meetings pane ID:

```powershell
herdr plugin pane open --plugin tomeo.webar --entrypoint sites --placement split --target-pane MEETINGS_PANE_ID --direction down --no-focus
```

This stacks the two panels within the right-hand column without splitting the
main work pane. To verify the new provider:

```powershell
python apps/herdr/plugins/webar/test_site_watch.py
python apps/herdr/plugins/webar/site_watch.py --once
```

## Vartex Pulse

The third pane, titled Vartex Pulse and below Site Watch, shows the Pulse verdict: `✓ Order flow OK`
when every area is within limits, otherwise one line per area, worst first
(`×` needs attention, `?` status unknown), with Pulse's own short summary
wrapped beneath.
Order-channel warnings name each affected instance and show Pulse's own reason
instead of only an aggregate count. Missing or stale observations remain unknown.

For the process check areas (E37 to Garp, Garp to Ongoing,
Ongoing to Garp) it instead names each failing job (its Windows service or scheduled task name) and how long it has
failed, time first in white on red, such as `13m Ongoing_Hästveda`, from `/api/sync-apps`. Pulse keeps
no history, so the panel remembers when it first saw each failure in
`pulse-since.json` in its state folder; a failed scheduled task counts from its
last run. Third-party advisories get no heading: each affected service
is one grey line led by its status, cut to three capitals in white on red,
such as `DEG Cloudflare`. It is the same verdict as Pulse's fullscreen
board: general flow stops only. Pulse's per-order matching exceptions are not
shown.

It reads `https://pulse.vartex.se/api/summary` every 120 seconds with the
existing `wsg arena token` as a bearer token; Pulse checks the token with Arena
and applies its normal address rules. Interactive re-login is disabled. Nothing
is stored. A failed fetch shows a warning and marks the last result stale.

```powershell
python apps/herdr/plugins/webar/test_pulse.py
python apps/herdr/plugins/webar/pulse.py --once
```

Panes from earlier versions labelled `Pulse` are adopted and renamed to
`Vartex Pulse`; other custom labels are left alone.

## Open PRs

The fourth pane, titled PRs and below Vartex Pulse, lists every open pull
request ready for review (drafts excluded) in the `Vartex-AB` and
`Wesports-Scandinavia-AB` GitHub organizations, one line each with no gaps:
short repository name and PR number, short author and as much of the title as
fits, such as `ar#568 ti Guard retir…`. Short names are listed in `REPO_SHORT`
and `AUTHOR_SHORT` in `pulls.py`; others fall back to the repository without its
`wesports-` prefix and the first five characters of the author.
PRs are grouped by repository, oldest first. With none open it shows
`✓ No open PRs`.

It asks GitHub's search API for the open PRs of both organizations through the existing
`gh` sign-in every 300 seconds, with prompts disabled. Nothing is stored. A failed fetch shows a warning and marks the last
counts stale.

```powershell
python apps/herdr/plugins/webar/test_pulls.py
python apps/herdr/plugins/webar/pulls.py --once
```

## Active projects

The fifth pane, titled Projects and below PRs, lists Tommy's projects from
`~/.codex/PROJECTS.md`, next to the global TODO, grouped under its
`## Category` headings:

```markdown
## WSG
- wesports-data
- 🔥 Merx

## VTX
- Vartex Service
```

Tommy adds and removes projects himself, or asks an agent to. `- 🔥 name` marks
a priority project, shown first in its group as `🔥 Merx`; the rest follow by
name behind a folder in grey, as `📁 Peddle`. Set `"categories"` in the plugin's `settings.json` to read another file.

Without that file the pane falls back to the bracketed tags of the open items
(`- [ ] TODO-… - [Project] title`) under `## Today` and `## Pågår` in
`~/.codex/TODO.md`, one line per tag.

The files are checked every 30 seconds and reread only when one has changed. Set
`"todo"` in the plugin's `settings.json` to read another file. The private TODO
is never read; nothing is written or stored.

```powershell
python apps/herdr/plugins/webar/test_projects.py
python apps/herdr/plugins/webar/projects.py --once
```

## On/Offboarding

The sixth pane, titled On/Offboarding and at the bottom, lists the people Tommy
is onboarding or offboarding from `~/.codex/ONOFFBOARDING.md`, next to the
global TODO. Each open item is one line in that file:

```markdown
- [ ] on 2027-02-08 Anna Exempel [Company] TODO-ID
- [ ] off ? Bo Exempel [Company] waiting for confirmation
```

`on` is someone starting and `off` someone leaving; the date is the first or
last day, or `?` when it is not known. The pane shows direction, date and name
only, such as `on  27-02-08 Anna Exempel`, dated items first by date. The year
is left out for dates in the current year. Check an item off with `[x]` when
everything is done; status and details stay in TODO.md.

The file is checked every 30 seconds and reread only when it has changed. Set
`"boarding"` in the plugin's `settings.json` to read another file. Nothing is
written or stored.

```powershell
python apps/herdr/plugins/webar/test_boarding.py
python apps/herdr/plugins/webar/boarding.py --once
```
