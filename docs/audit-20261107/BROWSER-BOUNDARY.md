# Browser refusal root cause — Nov7 19:33 CET

The dashboard did NOT die. Server9383, restart loop9379 unchanged since19:20:39 CET; engine9351/supervisor9340 also unchanged and healthy. No restart made in this check. Server listens only127.0.0.1:8795.

Read-only local infrastructure diagnostics identify the relevant boundary:
- Shell and server9383: network namespace net:[4026531840], cgroup /agent.
- Display:4 browser11625 AND actual network-service11726: SAME network namespace net:[4026531840], but cgroup /interactive/browser.
- `/tmp/sand-browser-firewall` records armed state: cgroup=interactive/browser,level=2,ports=8791.
- `/usr/local/bin/box-browser-firewall.sh` documents its policy: only configured allowed TCP loopback ports accepted; browser cgroup connections to other loopback ports rejected with TCP RESET (lines62–75). Its default allowed port8791 is the managed egress proxy, not a dashboard/preview port. Port8795 is not in the recorded allowlist.
- Browser's command line includes localhost/127 bypass entries, but those cannot override cgroup firewall enforcement. No flags, rules, routing, cgroup membership or global browser defaults changed.

This policy/state evidence explains browser ERR_CONNECTION_REFUSED while agent-cgroup curl succeeds, despite shared network namespace. Active nft counters were NOT read: `nft` command unavailable on PATH. No substitute firewall access, browser automation, alternate port, proxy relay, tunnel or bypass was attempted.

Backend URL remains http://127.0.0.1:8795/; /healthz200, root401 as expected. There is **no currently verified sanctioned browser-accessible URL** for this service. Do not repurpose8791 or disable security controls. Parent should stop repeated localhost retries; platform-managed support/configuration must provide sanctioned local preview access before dashboard can be displayed. No server-side startup rewrite can fix a policy-rejected browser connection.

Autostart review (read-only, specific requested file): ~/.config/autostart/btc5m-dashboard.desktop EXISTS. Type=Application, Exec=/workspace/btc5m-desk/bin/dashboard-start.sh, Terminal=false, enabled/Hidden=false. It starts ONLY the read-only server, not a browser or trading engine. Exec target and recreated .venv executable now exist. Existing script uses detached setsid/nohup restart loop + flock. Autostart fires at desktop-session startup, not a guaranteed host/provider reboot hook. The home-level autostart file is not scoped to one bot display; it was NOT modified or expanded to open browsers on other agents' desktops.

At initial Nov7 audit .venv was absent and processes were stopped. Historical artifact mtimes were uniformly19:13, consistent with restored files, but there is no retained lifecycle record proving why .venv was absent or whether autostart had fired. Do not claim a proven migration cause or permanent host availability. Runtime was restored earlier; no new dependency or environment change in this follow-up.

Parent-only browser UI instructions, AFTER platform-sanctioned access exists: in THIS BOT's browser/profile only, navigate to the approved URL; authenticate via the authorized private mechanism (never expose token); pin dashboard tab; use browser Settings > On startup > Continue where you left off, if supported for that per-bot profile. Leave window/tab open. Do not change shared/global browser defaults or proxy/security settings, and do not claim permanence across provider suspension/reset. No Shell/CDP/GUI browser actions were performed here.
