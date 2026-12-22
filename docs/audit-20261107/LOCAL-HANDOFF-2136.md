# Local-only handoff status — Nov7 21:36:08.886 CET

NOT a completed visual handoff. No new screenshot or video is supplied: the real managed browser still lacks sanctioned access to the local dashboard. Historical Nov2 images are not reused as current evidence. No browser/CDP/headless mirror, external URL, tunnel, policy/routing change or support contact was attempted.

## Existing platform preview: what is actually supported
`/home/box/reference/app-ui.md` line11 explicitly documents: click the bot's name in chat header (Cmd+Shift+I) -> per-agent info pane -> live computer preview; click preview for full-screen computer view. This is an interactive viewer of the existing desktop, NOT a documented application-port proxy or a replacement dashboard origin. It will show whatever the desktop currently shows; it cannot make a browser-local TCP rejection disappear. `GetDynamicTools` search for preview/Screenshot/record/computerUse exposed no such tool in this executor. Parent retains its own computerUse.

Recent-changes has no relevant preview/firewall change note. Previously consulted official computer-and-apps/troubleshooting documentation supplies no approved same-host port-preview URL. No new provisioning UI is invented.

Recorded policy unchanged: /tmp/sand-browser-firewall identifies interactive/browser level2 and allowed loopback port8791 only. Existing dashboard port8795 remains outside it. This known boundary was not probed again through the browser or worked around. Prior namespace/cgroup evidence and confidence limits remain in HISTORICAL-BROWSER-COMPARISON.md. Current local backend is healthy; browser accessibility has not been restored.

## Local launch and reopening
From the virtual PC terminal:

    cd /workspace/btc5m-desk && bin/dashboard-start.sh
    cd /workspace/btc5m-desk && bin/dashboard-status.sh

Already running: server9383, detached restart loop9379. Bind127.0.0.1:8795 only. Clean backend URL:

    http://127.0.0.1:8795/

Authentication remains required. Credential exists only in `/workspace/btc5m-desk/.env` as DASHBOARD_TOKEN; do NOT print it in chat, command logs, screenshots or recording. An existing authenticated browser session could use the clean URL, but current managed routing still rejects the connection before HTTP. Parent must use only an approved private fill/navigation mechanism after legitimate platform preview/access is available, then ensure clean address bar before capturing.

Process-level persistence: existing setsid/nohup/flock restart loop. Existing XFCE autostart starts the server only. No promise of permanence across host hibernation/rebuild; no routines or shared desktop defaults changed.

## Actual recording plan (conditional, NOT executed)
ffmpeg is installed at /usr/bin/ffmpeg. After parent confirms that THIS BOT's display:4 shows the accessible, authenticated REAL dashboard with changing server/market values:
1. Parent computerUse makes native screenshot at390x844 and/or1440x900; save to docs/dashboard/ with actual capture date.
2. Capture30s of THIS BOT's desktop only, with actual confirmed display dimensions WIDTHxHEIGHT; no address-bar token, credentials or other desktop content:

    ffmpeg -f x11grab -framerate 15 -video_size WIDTHxHEIGHT -i :4.0 -t 30 -c:v libx264 -pix_fmt yuv420p -movflags +faststart /workspace/btc5m-desk/docs/dashboard/live-local-20261107.mp4

3. Parent computerUse shows account figures, current market/countdown and decision stream during recording. Account balances change ONLY on genuine paper events; don't manufacture a trade or claim cash must tick every second. If no new decision arrives, say so and show actual timestamps/market updates. No simulated data, slideshow, frozen screenshot animation or error-page recording.
4. Review video and screenshot before delivery. Pin tab/session restore only in this bot's own profile if supported, not shared/global defaults.

Capture is blocked until step0 (sanctioned real browser access). No recording started.

## Refreshed focused operational check (current, not Nov2 cutoff)
Exact as-of21:36:08.886 CET Nov7; source JSON `current-2135.json` (filename denotes requested check, payload carries exact time), reproducible read-only script `refresh_current.py`. Historical FINDINGS.md/outbox-derived counts remain unchanged.

- Exactly1 paper engine PID81203, supervisor9340, started21:16:40 CET by existing supervisor (not this executor). Heartbeat age973ms; statusrunning/scanning; Binance receive age714ms; TWAP3536ms; no open incident/halts, working orders0/open positions0.
- Account cash/equity998.40352, realized net-1.59648; reconciliationproblems[]. All trades retained. v1 PROVISIONAL +7.85881 (5W/3L), v2-9.45529 (12W/10L). Net already includes fees. 1000+7.85881-9.45529=998.40352.
-127 settled windows:10 observed covv3,9 eligible,45 undeterminable;57 below coverage threshold,15 missing opening reference;1 of10 observed ineligible from market-check notes. Thus127=45undeterminable+57coverage failures+15missing reference+9eligible+1observed/ineligible. 41orders/31fills total.
- Since initial Nov7 audit19:17: Binance4 silence-timeout disconnect transitions; RTDS4 deliberate no-fresh-TWAP watchdog reconnects; CLOB6 (4silence-watchdog,1server1013,1abnormal close). These are feed transitions, NOT10/14 independent root-cause incidents; retry counts while already disconnected can be suppressed.
- Latest transitions: RTDS21:35:46.801, CLOB21:35:46.864, Binance21:35:53.380 CET. At21:35:42 initial read all feeds were stale; by exact as-of fresh again without our restart. No attempt to display stale data as LIVE.
- Saved largest post-audit receipt gap: RTDS271.277s21:12:10.011–21:16:41.288; Binance273.830s21:12:08.902–21:16:42.732. These aggregates are NOT complete exact fresh-data outage intervals.
- Existing supervisor logged5 heartbeat-stale recoveries since19:17:20:15:34,20:19:08,20:28:14,21:08:19,21:16:36 CET (70,89,228,99,266s stale). Each recovery reports0 working orders cancelled; no halts cleared. Recurrent suspension/stall cause remains undeterminable from retained stacks/logs, not claimed repaired. No speculative engine change/restart.
- Dashboard healthz200 and root401. Engine fingerprintd5a0f99feccf, B/Cpaper/A disabled; strategy/risk/covv3 untouched. Existing regression suite65 tests last passed20:00 CET; no new runtime source edits in this follow-up.

## Remaining blockers, explicitly
1. Approved managed-browser access to SAME-HOST127.0.0.1:8795; no documented alternative application preview URL found. Desktop preview is available but is not an access exemption.
2. Parent's actual browser authentication/GUI review after legitimate access change.
3. Only then actual current screenshot +30s recording. Therefore visual handoff is still incomplete, despite healthy backend.
