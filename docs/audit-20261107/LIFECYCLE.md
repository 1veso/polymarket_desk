# Dashboard refusal follow-up — Nov 7 19:24 CET

At19:24:39 and19:24:44 CET, existing dashboard server PID9383 and loop9379 were still alive, unchanged since19:20:39 (before worker's previous final answer). Both locks remain held. Loop is detached with its own session9379 and reparented to PID53, not the initiating shell/worker. Thus that worker exit did NOT terminate the dashboard.

Bind from ss: **127.0.0.1:8795**, IPv4 localhost only, python PID9383 fd5. No public bind. `curl --noproxy '*' http://127.0.0.1:8795/healthz` returned200, remote127.0.0.1:8795; clean root returned401 as required. This is HTTP/API reachability evidence, NOT browser verification.

Logs/dashboard.log shows expected dashboard SIGTERM at19:20:39 followed immediately by listening19:20:39. There are no subsequent exits, tracebacks, or new startup lines explaining a19:24 connection refusal. Requests are intentionally not logged. Root cause of parent's browser refusal remains undetermined; do NOT invent a server crash. Local inspected Chrome11625 and server9383 share network namespace net:[4026531840]. Existing browser launcher includes managed proxy/bypass settings; none were changed or worked around, and no browser session was driven.

Durable current start method remains `bin/dashboard-start.sh`: setsid+nohup detached restart loop with its own flock, starts server, waits for healthz. Loop restarts server after exit,3s delay. `bin/dashboard-stop.sh` intentionally stops only dashboard loop/server. Host suspend/reboot or restored box state remains outside this process-level persistence guarantee; no boot/recovery routine or autostart was changed.

Trading desk PID9351/supervisor9340 stayed alive and fresh during the check, exactly1 trading service, no halts. NO process restart or source edit was made for this follow-up because no ongoing server lifecycle fault was observed. Parent should recheck its actual browser using the sanctioned UI and clean localhost URL; curl cannot establish browser success.
