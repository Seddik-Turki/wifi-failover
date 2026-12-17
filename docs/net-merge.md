# Check net-merge on Windows

Open [Merge Dashboard](http://127.0.0.1:48178/). **Proxy apps** covers HTTPS CONNECT clients. **System-wide** means the system worker recently reported Wintun running. **Recovering** means the Python proxy is available while its native child restarts. The combined traffic card measures physical adapters. The Merge chart counts managed flows.

## Verify a switch or restart

In PowerShell, check the router, both IPv4 capture routes and a direct HTTPS request. Use an administrator window to see SYSTEM tasks.

~~~powershell
(Invoke-RestMethod http://127.0.0.1:48178/api/status).engine
Get-ScheduledTask -TaskName 'WiFi Merge System Router' | Select-Object TaskName,State
Get-NetRoute -DestinationPrefix '0.0.0.0/1','128.0.0.0/1' | Format-Table InterfaceAlias,DestinationPrefix
curl.exe -4 --noproxy '*' --max-time 10 -sS -o NUL -w '%{http_code}' https://www.google.com/generate_204
~~~

Expect **system**, a running task, two routes on **net-merge** and HTTP 204. Check that the phone limit and today's usage survived. The legacy switching task should be disabled. Use HTTPS for this test because an ICMP ping can take a different path.

For a controlled handoff, start with two healthy links, a small phone allowance and a way to reconnect locally. With no important transfers running, disconnect one link and repeat the HTTPS check. Reconnect it, wait for health to recover and repeat with the other link. Test new requests each time. A connection already open on the lost link can break. Net-merge balances connections and can retry a failed dial on another adapter. It cannot move an established encrypted stream to another public IP.

## Recovery and limits

The SYSTEM task starts at boot and logon, including on battery. It waits for an authenticated policy from the signed-in user's controller. The controller starts via the WiFi Merge shortcut in Startup and supervises its proxy worker. A closed dashboard tab has no effect. Check Startup Apps if the controller fails to start. The system task retries after process failure at one-minute intervals.

The controller and router exchange signed requests and responses over loopback. The router matches adapter name, IPv4 address and Windows index against local discovery. It checks for updated policy roughly once a second. Quota grants share the controller's SQLite ledger with proxy traffic. If all detected links are paused or exhausted, captured traffic can stop until a limit changes or another link returns.

After three consecutive failed controller or discovery checks, the worker takes down capture. Windows can then use any normal route, including a phone **outside the quota**. Disable tethering if you need a hard billing cutoff. IPv6 capture is best effort. More specific routes, adapter-bound sockets, probes and some system traffic can bypass capture. Avoid concurrent VPNs, Internet Connection Sharing and Mobile Hotspot. The upstream tunnel can temporarily turn off forwarding and weak host send to keep its own sockets from looping.

To stop system routing, run the following from the repository root as administrator. Keep the user controller installed until this finishes.

~~~powershell
.\Install-SystemMerge.ps1 -Remove
~~~

Check that the two net-merge routes are gone. If activation failed, read the PowerShell error and check Task Scheduler history. Leave security protections enabled. Keep controller.key, system.key, the quota database and generated builds private.

## Implementation and validation

[net-merge](https://github.com/net-merge/net-merge/tree/884264a29b798b0e34f693e02918f3b59864210d) supplies the scheduler, pinned sockets and Wintun front end. Build-NetMerge.ps1 exports the pinned Git tree into build, adds the local Go entry point, inserts TCP and UDP quota checks, exposes the selected interface index, puts network recovery state in the router working directory and disables automatic Network Setup Service reconfiguration. It copies the upstream license and third-party notices. Wintun is downloaded separately with its license.

~~~powershell
.\Build-NetMerge.ps1
python tests/test_merge.py
# Optional, with Playwright, Edge and the dashboard running
python tests/merge_browser.py
python tests/quota_browser.py
~~~

The native test binds an unavailable source address first and falls back to a loopback listener, then checks blocked TCP and UDP reads and writes. Python tests cover shared grants, exhaustion, stale policy and counter recovery. Browser tests include simulated system mode. These tests do not install a driver or reboot the machine.

On December 16, 2026, six concurrent Google HTTP 204 checks through the installed proxy completed in 0.16–0.22 seconds. Both physical links carried managed payload. The native proxy worker restarted after a forced stop. This small check measured request completion time.

## Live Windows handoff

On December 17, 2026, the dashboard reported system-wide mode and both IPv4 capture routes pointed to net-merge. We compared each new HTTPS request's public exit address against separate Cloudflare trace requests pinned to Wi-Fi and USB. The test requests used no explicit proxy.

| Test | Observed result |
| --- | --- |
| Pause phone traffic in the dashboard | All four requests used Wi-Fi and took 0.17 seconds each. |
| Restore the 1 GB phone limit | The first eight requests used one exit. A later batch used both links. |
| Disconnect Wi-Fi | Both immediate requests used USB. Two of eight requests failed during the first recovery check. |
| Repeat with continuous requests | All 18 succeeded. The first four used USB. Wi-Fi carried traffic again before the backup reconnect command ran. The slowest request took 3.42 seconds. |
| Final check | All eight requests succeeded across both links. The 1 GB limit was still in place. |

Windows logged 0.91 seconds between Wi-Fi disconnection and reconnection on the repeat run. That interval measures the wireless connection only. HTTPS recovery can take longer. The test covered new requests during a short outage. It did not establish whether open streams survive, how a prolonged outage behaves, or what happens when the USB cable is unplugged. Installer rollback and full reboot recovery remain untested.
