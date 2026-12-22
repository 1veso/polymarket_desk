# What actually changed since Nov2 — comparison completed Nov7 20:00 CET

## Evidence, not an assumed rollout date

| Question | Nov2 retained evidence | Nov7 current evidence | What can be concluded |
|---|---|---|---|
| Did dashboard render? | Real PNG files in docs/dashboard, ledger-matching values; memory/journal22:09 CET says active Chrome tab | Parent's managed browser ERR_CONNECTION_REFUSED; backend healthy | Historical success is real; current browser path fails before HTTP |
| Same browser launch path? | dashboard/tools_shot.mjs starts separate google-chrome --headless=new with temporary profile, no managed browser launcher or proxy/cgroup setup in that script | Display:4 managed Chrome11625/network-service11726, managed proxy and browser cgroup | Screenshots do NOT prove the current managed browser path ever worked under this exact policy; journal says desktop worked but does not retain startup config |
| Runtime architecture | docs/verification/host_lifecycle.txt dated Nov2 20:37:26 CET: shell cgroup /system.slice/pod-xj5hohlzgjbfzogil2csldux64-1bb54378; boot13:22:31 CET | Shell/server /agent; actual browser network-service /interactive/browser; same net namespace net:[4026531840] | A different runtime/cgroup arrangement is positively recorded. Do not invent old browser cgroup, namespace, proxy flags or firewall rules—they were not saved |
| Browser version | No Nov2 version record found in project docs/logs; screenshots contain no Chrome build evidence | Installed google-chrome-stable156.0.8078.47-1 | Cannot prove a particular Chrome upgrade caused the change |
| Image version | No Nov2 image-version record retained | ea33472 in platform script version and supervisor startup records | Current version known, old unknown; cannot date upgrade |
| Firewall | No old rule snapshot | Recorded armed state /tmp/sand-browser-firewall: browser cgroup level2, ports8791 only; source rule rejects other loopback TCP SYN with reset | Strong evidence for current refusal boundary, NOT proof of its historical introduction date |
| Server bind/lifecycle | Nov2 dashboard logs listening127.0.0.1:8795; separate restart loop and autostart | Same address/port and authentication; server9383/loop9379 unchanged since19:20:39 CET | No current port/bind drift or worker-exit shutdown fault found |
| Missing Python environment | Nov2 scripts/tests used .venv/bin/python | Initially absent Nov7; restored19:18, services recovered | Concrete ordinary startup fault was fixed. Official docs explicitly say Python virtualenvs are not saved during computer update/Recover/Reset. Which action happened here is unknown |

Current firewall script file mtime: Nov5 22:36:37 CET; image-script-version file mtime Nov5 22:42:21 CET; armed-state-file mtime Nov7 19:13:22.401 CET. These are **file/build/restore timestamps, not proof of rollout or enforcement introduction**. Current kernel btime reports19:14:27 CET, later than that state-file timestamp, demonstrating why artifact timestamps alone cannot establish precise sequence. Do not label this a proved Nov6 upgrade on this user's machine.

## Current failure mechanism and confidence

High confidence: server is alive and accepts ordinary agent-group requests; actual managed browser network-service is in a separately constrained cgroup; recorded policy allows8791, not8795; platform source specifically emits TCP RESET for other browser loopback connections. This matches ERR_CONNECTION_REFUSED while backend healthz200 and unauthenticated root401. HTTP authentication failure would produce401, not connection refused; stale market data would render a warning, not TCP refusal. No server exception or exit at the reported browser-failure time is logged. Therefore rewriting dashboard binding/startup/authentication is not a justified fix for this symptom.

Limit: live nft counters/rules were not available via nft command on PATH. No packet tracing, firewall mutation, cgroup change, routing change or blocked-browser probe was performed. We cannot claim an exact captured packet attribution. Earlier wording 'root cause identified' should be read as strong policy/state diagnosis, not a proved deployment-change timestamp or captured packet trace.

No security bypass attempted: did not rerun old headless/CDP screenshot script, move to proxy port8791, alter managed proxy/firewall/browser flags, expose a tunnel/mirror, or retry via alternate hostnames/addresses. Server remainslocalhost only. No trading or shared-host restart.

## Official research and corroboration

Loaded recent-changes: no applicable dated localhost/firewall change note; only unrelated1Password rollout note. Cannot attribute a platform change from that source.

Official documents read:
1. https://docs.x.ai/grok-bot/computer-and-apps — 'Project folders such as node_modules or a Python virtual environment are not saved; reinstall them after a computer update, Recover, or Reset.' Also distinguishes shared cloud computer from user's local device.
2. https://cursor.com/docs/grok-bot/settings — app and computer update separately; a full computer update rebuilds the computer and removes installed apps/packages.
3. https://cursor.com/docs/grok-bot/security — Enterprise Network Controls supports destinations/IP ranges+ports. **It does NOT establish that those controls can override this managed local-browser firewall**, so do not promise an Enterprise upgrade or an admin allowlist entry fixeslocalhost.
4. https://docs.x.ai/grok-bot/troubleshooting — for website connection failures, Update/Recover/Reset do not change the network path. If documented alternatives do not fit, contact support with address/error screenshot. Support workflow: account menu > Support > Send Feedback; include current conversation ID. Support email support@x.ai. No email/message was sent.

Search limit respected:2 web searches+1 public X search,4 page reads. No supported self-service same-host browser-loopback provisioning/preview procedure was found. Public Tailscale and external hosting recipes are outside this user's constraints and were not acted on.

Public corroboration only (NOT authoritative release notes):
- https://x.com/lesmonova/status/2118890030509015264 — Nov7 **03:15:25 CET** reports updated firewall rules explicitly denying local loopback.
- https://x.com/skinnynoizze/status/2118831898705485934 — Nov6 **23:24:25 CET** reports localhost refusal.
- Search also returned AI-generated replies claiming a Nov6 update; excluded as proof of release timing or an Enterprise remedy.
These establish other users observed similar symptoms aroundNov6–7, not what action/version caused this account's change.

## Safe resolution boundary / exact support action

Backend URL: **http://127.0.0.1:8795/**. It is healthy but NOT currently verified reachable by the managed browser. There is no sanctioned replacement URL established by research. Do not make the user repeat localhost retries or reset the working trading computer.

Ask platform support to confirm the current image's browser-loopback policy and provide/approve the supported **same-host local preview access to127.0.0.1:8795** without public exposure or weakening security controls. Supply this comparison, browser error screenshot from parent, conversation ID and version info copied through UI. Do not include.env, tokens, cookie headers, financial database or unredacted request URLs.

Suggested unsent feedback:
Subject: Same-host dashboard stopped opening in managed browser; localhost TCP refused
Body: A read-only token-authenticated dashboard on my Grok Bot cloud computer rendered on Nov2. On Nov7 the managed display:4 Chrome browser reports ERR_CONNECTION_REFUSED at http://127.0.0.1:8795/, while same-host agent requests return healthz200 and unauthenticated root401. Server and actual browser network-service share net namespace but are in /agent versus /interactive/browser cgroups. Current recorded managed firewall allows loopback8791 only; image script versionea33472; installed Chrome156.0.8078.47-1. Old browser/firewall configuration was not retained, so exact introduction date is unknown. Please confirm whether a platform change caused this and provide supported private same-host preview access, without a public tunnel or bypass. The financial paper process must not be interrupted. I can provide conversation ID, app version and an error screenshot.

Parent must use DraftExternalMessage if offering an email send; no send authorization exists. User can instead use Send Feedback directly. Browser verification should occur only after a legitimate platform-supported change. Then parent can authenticate through the private mechanism and pin/session-restore the tab in THIS BOT's browser profile. Until then the browser view is not restored; no claim otherwise.
