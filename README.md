# Wi-Fi Merge and Failover for Windows

Use several Wi-Fi adapters and tethered phones at once. **Merge Browser** spreads independent HTTPS connections across available paths. **Merge Download** fetches different byte ranges of one compatible file concurrently and reassembles it locally. Both work without a relay subscription. The [original failover mode](#legacy-failover-mode) remains available separately.

![Merge dashboard with two Wi-Fi adapters and two phones, simulated example](docs/merge.png)

The screenshot shows synthetic data. See [live transfer measurements and test coverage](docs/merge-validation.md) for what was verified with real hardware.

## Start merging

Use Windows 11 x64 with Windows PowerShell 5.1 or PowerShell 7, the .NET Framework 4.x compiler, Microsoft Edge and Python 3.11+ with pythonw and Tk. No third-party Python package is required at runtime. Run the following from the repository root as your ordinary Windows user.

1. Join each Wi-Fi adapter to an authorized network. A USB Wi-Fi adapter provides another radio. Independent internet uplinks work best. Connecting both radios to one congested router may offer little benefit.
2. Enable tethering on each phone. Each needs its own Windows adapter with an IPv4 address and gateway. Check that mobile data is the intended upstream. A Bluetooth PAN exposing one Windows interface counts as one path.
3. Review the scripts, then run the installer. No need to install the legacy worker.

~~~powershell
Get-NetAdapter | Format-Table Name, InterfaceDescription, Status
.\Install-Merge.ps1
~~~

Open **Merge Browser** on the desktop to browse through a separate Edge profile. **Merge Dashboard** opens [the local monitor](http://127.0.0.1:48178/). **Merge Download** accepts a direct HTTPS URL and an optional SHA-256. Choose a fresh filename on a drive supporting hard links, such as NTFS. The downloader checks the strong ETag, exact ranges, size and optional hash before publishing the file. It refuses redirects, changed files and servers that ignore ranges. It does not import cookies. For the command line, use the same running proxy with the following syntax.

~~~powershell
python merge/download.py "$url" "new-file.bin" --workers 6 --sha256 "$publisherHash"
~~~

Set the URL and publisher hash first. Omit the hash option if none is available. Each worker requests 512 KiB at a time and faster connections pick up more work. A file smaller than a chunk has one data request. A failed connection can retry its chunk twice. Avoid installing an update during a transfer.

### Choose phone limits

Select **Daily limit** on a phone card. Enter whole decimal MB, choose **Unlimited**, or set zero to pause proxy forwarding on that phone. The choice takes effect immediately and persists in a local SQLite database across reconnects and restarts. Each Windows adapter ID has its own limit. A new driver or USB port may create a new identity. Two phones reusing the same Windows adapter share its settings. Check the card after a swap.

New phone adapters default to 5 MB per day for initial testing. Re-run the installer to change the default for adapters without an explicit saved setting. Supply all custom aliases on each install. Wi-Fi is unmetered unless you explicitly mark a radio as a phone, for example when it joins a mobile hotspot.

~~~powershell
# Choose one example. Use the actual Windows names on your computer.
.\Install-Merge.ps1 -MobileMB 500 -Phone 'Wi-Fi 2','Ethernet 4'
.\Install-Merge.ps1 -MobileMB -1
~~~

The second example defaults to unlimited. The scanner automatically recognizes standard Wi-Fi, Bluetooth, RNDIS and common Apple tether descriptions. Use -Phone for unrecognized tethers. Usage resets at local midnight. The proxy counts both directions including TLS records and reserves up to 256 KiB ahead per phone for crash recovery. Restarting can count unused reserved bytes. Hitting the limit can close an existing tunnel. **This is a forwarding limit, not a carrier billing cap.** Buffered packets, retries, pings, DNS, direct apps, other proxies and legacy failover traffic can consume additional mobile data.

### How it works

The engine binds each outbound TCP socket to a source address and Windows interface index. It distributes new tunnels using recent throughput and active tunnel counts, temporarily deprioritizes failed paths and retries other links. A scanner refreshes every four seconds. ICMP probes to 1.1.1.1 run while the dashboard requests status and briefly afterwards. Tiles distinguish adapter-wide rates from proxy rates. The chart covers 90 one-second samples. Ping is the latest reply, jitter averages differences between consecutive successful replies, and loss counts misses over up to 20 probes. ICMP filtering can affect these readings.

This is application-level aggregation. One existing TLS stream stays on its original link. Sites using one HTTP/2 connection may see little change. Some services dislike changing public IPs. Use your ordinary browser for those. Transparent bonding of arbitrary encrypted streams requires a cooperating remote endpoint. Small files can be slower because of extra handshakes and slow chunks.

The HTTP CONNECT proxy listens on 127.0.0.1 port 48179 for public IPv4 destinations on port 443. Other compatible apps can opt in by setting their HTTPS proxy to http://127.0.0.1:48179. Plain HTTP, UDP, IPv6, DNS resolution and apps ignoring the proxy use normal routing. The installer leaves Windows routes, firewall and default browser settings alone. Both listeners are local to the laptop and assume trusted local users. The dashboard checks the host, origin and JSON type on quota changes. Local programs can access the proxy and API.

### Startup and removal

The installer copies runtime files to %LOCALAPPDATA%\WiFiMerge and creates a per-user Startup shortcut. It starts after sign-in, including after a restart when Windows allows startup apps. Closing the dashboard leaves merging running. Check Startup Apps if it fails to return. To update, close active downloads and rerun the installer with your preferred defaults. To stop it and remove its shortcuts, close Merge Browser and run the following command.

~~~powershell
.\Install-Merge.ps1 -Remove
~~~

The local Edge profile, binaries and quota database remain for recovery. Delete that folder manually only if you are done with its data. For foreground diagnostics with the installed engine stopped, run .\Build-Merge.ps1 followed by python merge/engine.py. Check the two loopback ports if startup fails.

## Legacy failover mode

Keep Windows on Wi-Fi while a download is progressing. Use a tethered phone when the internet connection fails, then return to Wi-Fi after it stabilizes. Open the local dashboard to see the active path, recent switches and independent quality measurements for both links.

![Dark dashboard showing an active Wi-Fi connection, a Bluetooth standby connection and a recent download](docs/dark.png)

[Light theme](docs/light.png) · [Narrow layout](docs/mobile.png) · [Test notes](docs/validation.md)

The screenshots use a recorded dashboard response with substitute network and device labels. The chart has gaps when the dashboard was idle.

### What changes on the laptop in failover mode

| Component | Behavior |
| --- | --- |
| Routing worker | A Windows PowerShell 5.1 task starts at boot as SYSTEM, including on battery. It adjusts the active Wi-Fi IPv4 default-route metric when a handoff is needed. |
| Dashboard | A .NET Framework Windows service runs as LocalService, starts automatically and listens only on [127.0.0.1:48177](http://127.0.0.1:48177/). Closing the page leaves routing active. |
| Phone | Windows must already have a Bluetooth PAN or USB tether with an IPv4 gateway. You may need to rejoin the PAN after reboot, sleep or loss of Bluetooth range. |
| Storage | Installed files, a small current status file and two rotating health logs live under `%ProgramFiles%\Ooredoo Automatic Switch`. The name is retained for upgrade compatibility. No particular carrier is required. |

This is IPv4 failover. Existing TCP connections can stall or reconnect when the external address changes. The combined chart adds observed traffic on both interfaces. It does not bond links into a single faster connection. IPv6 routing stays under Windows control.

### Set up failover only

Use a 64-bit Windows 11 computer with Windows PowerShell 5.1, the OS .NET Framework 4.x compiler, Task Scheduler, curl.exe and netsh.exe. The source is intended for a trusted personal PC. Review the scripts before running them with administrative privileges. No Python, Node.js or additional network driver is required.

1. Connect the PC to Wi-Fi. On the phone enable mobile data and Bluetooth tethering. Pair the devices. In **Settings → Bluetooth & devices → Devices**, expand the phone, join its personal area network and choose **Access Point**. [Microsoft Bluetooth network instructions](https://support.microsoft.com/en-us/windows/hardware/bluetooth/connect-to-a-bluetooth-network-in-windows) cover Windows setup. For USB, plug in a data cable and enable USB tethering instead.
2. In **Windows PowerShell** from the repository root, check the adapter aliases and default routes. Use the exact aliases on your PC. Start with Wi-Fi preferred and one phone transport connected.

~~~powershell
Get-NetAdapter | Format-Table Name, InterfaceDescription, Status
Get-NetRoute -DestinationPrefix '0.0.0.0/0' |
    Format-Table InterfaceAlias, RouteMetric, InterfaceMetric
~~~

3. Build and run the tests as your normal user. Choose **one** build command. The default expects an adapter called Wi-Fi and one recognizable Bluetooth PAN.

~~~powershell
.\Build.ps1
# Or specify aliases, for example on a French installation
.\Build.ps1 -Wifi 'Wi-Fi' -Bluetooth 'Connexion réseau Bluetooth'
# Or build for a USB tether
.\Build.ps1 -Wifi 'Wi-Fi' -Usb 'Ethernet 2'

.\tests\Run.ps1
~~~

Both phone aliases can be supplied in one build if both adapters are enumerated. Only connect one at a time. The build replaces three interface placeholders with locally discovered GUIDs and compiles Dashboard.exe. Keep the generated `build` directory private. Rebuild after replacing an adapter or reinstalling a driver that changes its GUID. If local policy blocks unsigned scripts, review the code and follow your administrator's policy.

4. From an **administrator Windows PowerShell** in the same directory, install the reviewed local build. The installer copies files into Program Files, creates or updates the boot task and service, and checks the local endpoint. Install while Wi-Fi is primary. The switch refuses upgrades while its temporary metric is on Wi-Fi.

~~~powershell
.\build\Install-PhoneNetwork.ps1
Get-Service OoredooDashboard
Get-ScheduledTask -TaskName 'Wi-Fi and Ooredoo Automatic Switch'
Invoke-RestMethod http://127.0.0.1:48177/api/status |
    Select-Object version, route, monitorManaged, monitorMode
~~~

5. Open [the dashboard](http://127.0.0.1:48177/) or run `build\Open Network Dashboard.cmd`. Allow about two refreshes for the jitter calculation. The default theme is dark. The sun/moon button saves your choice in a local cookie.

Optional phone labels can be supplied in `%ProgramFiles%\Ooredoo Automatic Switch\Dashboard\phone.json` as UTF-8 JSON, for example `{"device":"Android phone","carrier":"Mobile network"}`. The dashboard labels them as saved information. The worker reads the Wi-Fi profile name from Windows. Dashboard clock times use Africa/Tunis.

## Bluetooth switching policy

* With both routes available, check Wi-Fi over HTTPS about every 10 seconds. If the primary check fails, try an independent provider. Confirm phone reachability on demand and periodically while idle.
* When both Internet probes fail, compare Wi-Fi receive counters across the check. At least 12 KiB and at least 4 KiB/s over a valid interval count as progress. A busy link keeps Wi-Fi primary, clears the outage streak and schedules a later check. The health log records `DownloadHold` separately from successful connectivity.
* Two consecutive idle failed checks with a responding phone trigger Bluetooth preference. The next confirmation is scheduled after two seconds, plus time for the actual probes. The worker saves the previous Wi-Fi route metric and temporarily sets it to 12001.
* With Bluetooth preferred, check about every six seconds. Three consecutive healthy Wi-Fi checks restore the saved metric. A vanished or failed phone can accelerate restoration. If Wi-Fi disconnects completely, Windows can use the remaining default route immediately.
* The worker abstains when an unrelated IPv4 default route is present. A local transfer can keep the receive counter moving even during a real outage. Conversely a stalled or very slow download may fall below the threshold. This is a traffic heuristic, not application inspection.
* USB retains the separate throughput policy in `Get-Decision`. It can select a materially faster USB connection after repeated slow Wi-Fi samples. USB health and speed probes can use more data than Bluetooth standby checks.

## Reading the numbers

| Reading | Interpretation |
| --- | --- |
| Ping | Most recent IPv4 ICMP round trip to 1.1.1.1, bound to the link's own source address via [IcmpSendEcho2Ex](https://learn.microsoft.com/en-us/windows/win32/api/icmpapi/nf-icmpapi-icmpsendecho2ex). A missing reply shows a dash. |
| Jitter | Mean absolute change in milliseconds between consecutive successful replies in the current window. A missed reply breaks a pair. |
| Packet loss | Missed echoes divided by attempts, over up to 20 samples. A two-second timeout or ICMP rejection can reflect filtering or congestion. It is not a direct measurement of loss for every app. Local measurement errors are reported separately. |
| Live traffic | Counter deltas divided by actual elapsed time. Small rates use kbps or bps. Hover for bytes and timing. The Bluetooth PAN uses IPv4 and available IPv6 subinterface counters because some PAN drivers report zero received bytes. |
| Test speed | A manual, source-bound Cloudflare transfer per direction, including setup time. Wi-Fi payload is 5 MB down and 500 kB up. Phone payload is 250 kB down and 100 kB up. Allow five seconds between tests. Small tests are sensitive to latency. |
| Phone data observed | Upload plus download deltas between readings since the service started. Resets, adapter changes and periods without counters can leave gaps. Use carrier records for billing. |

The page polls about every five seconds while visible. Quality sampling is demand-driven, limited to one in-flight echo per link and at most one new sample every four seconds. A link identity change or a sampling gap over 20 seconds clears the window. Ping, jitter and echo loss never trigger routing decisions. Local clients that poll the API also cause measurements.

## Operations and privacy

The worker uses Cloudflare and Google HTTPS endpoints to check connectivity. The dashboard sends ICMP to 1.1.1.1 while sampled. Manual speed tests send synthetic bytes to speed.cloudflare.com. These providers can see your public address. There is no cloud account, remote dashboard server or inbound firewall exception. Any local user can read the loopback dashboard and network names. Check screenshots and logs before sharing. The service can show optional local proxy or tunnel status, but the repository does not install those products.

For updates, rebuild, retest and rerun the full installer. The dashboard updater saves the previous files and attempts restoration if verification fails. Worker and dashboard updates are separate. Check both if setup is interrupted. The service has automatic restart actions. A major Windows update may still require a driver check, re-pairing or a rebuild.

### Troubleshooting

* **Phone missing** — Confirm the PAN is joined, mobile data is enabled and Windows lists a usable IPv4 default route. Pairing by itself does not join the network.
* **No pings** — Keep the page visible for several refreshes. Try `ping.exe -4 -S <adapter-IPv4> 1.1.1.1` from the matching address. ICMP can be filtered even when HTTPS works.
* **Monitoring one route** — Check for an extra VPN or Ethernet default route and compare your current adapter names with the build options. Inspect `status.json` and `health.jsonl` in the installation directory.
* **Page unavailable** — Check `Get-Service OoredooDashboard` and `Get-NetTCPConnection -LocalPort 48177 -State Listen`. Use the loopback URL. Review Windows event logs if startup fails. Keep system protections enabled.

### Stop or remove

First return to working Wi-Fi and verify the Wi-Fi route no longer has the temporary metric 12001. If needed, disconnect phone tethering and wait for the worker to restore Wi-Fi. Run the following only for this installation from administrator Windows PowerShell.

~~~powershell
Stop-ScheduledTask -TaskName 'Wi-Fi and Ooredoo Automatic Switch'
Unregister-ScheduledTask -TaskName 'Wi-Fi and Ooredoo Automatic Switch'
Stop-Service OoredooDashboard
sc.exe delete OoredooDashboard
~~~

The files and logs remain in Program Files for inspection. If a previous crash left metric 12001, compare the matching Wi-Fi route with the saved `wifi-metric.json` before restoring the previous metric. Do not change unrelated routes.
