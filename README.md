# Wi-Fi Merge and Failover for Windows

If your laptop has Wi-Fi and a tethered phone, you can use both at once. You can also add more phones or plug in a USB Wi-Fi adapter to join another network.

Choose **Merge** if you want to use several connections at the same time. Merge Browser spreads separate HTTPS connections across them. Merge Download splits a compatible file into pieces, downloads them in parallel and puts the file back together on your PC. Neither tool needs a relay subscription.

If you'd prefer to save mobile data for when Wi-Fi stops working, see [legacy failover mode](#legacy-failover-mode). Bluetooth standby is the more conservative option. USB failover can also switch when Wi-Fi gets slow.

![Standalone Merge dashboard with two Wi-Fi adapters and two phones, simulated example](docs/merge.png)

The screenshot uses sample data. In the [live tests](docs/merge-validation.md), Wi-Fi and a USB phone both carried parts of the same 1.82 MB file. The file matched the publisher's checksum every time.

Wi-Fi alone took 0.79 seconds with curl. The two timed Merge downloads took 1.15 and 1.26 seconds, including Python startup and checksum verification. The runs measured different amounts of work. For small files, opening extra connections can cost more time than it saves.

## Set up Merge

You'll need Windows 11 x64, PowerShell, Git, tar.exe, Go 1.27, the .NET Framework 4.x compiler, Microsoft Edge and Python 3.11+ with pythonw and Tk. The installer downloads and tests a [pinned revision of net-merge](https://github.com/net-merge/net-merge/tree/884264a29b798b0e34f693e02918f3b59864210d) and its Go dependencies. You can skip the legacy worker.

1. Connect each Wi-Fi adapter to a network you have permission to use. For the best chance of a speed gain, pick networks with separate internet connections. Two radios on the same busy router still share its bandwidth.
2. Turn on tethering and check that each phone is using the internet connection you intend to share. Windows needs to show a separate adapter with an IPv4 address and gateway for each link. A Bluetooth PAN that appears as one adapter counts as one link.
3. Review the scripts. From the repository root, run these commands in PowerShell as your regular Windows user.

~~~powershell
Get-NetAdapter | Format-Table Name, InterfaceDescription, Status
.\Install-Merge.ps1
~~~

### Use net-merge across Windows

**Validation status** — [Live Windows tests](docs/net-merge.md#live-windows-handoff) confirmed system-wide capture and automatic handoff to USB when Wi-Fi disconnected. Wi-Fi carried traffic again after reconnecting. Two requests failed during the first recovery. All 18 passed on the repeat run. We also [verified the startup settings and tested daily quotas across three app launches](#startup-and-daily-quota-tests). A physical USB unplug, installer rollback and a full Windows reboot still need testing.

Start with **Proxy apps** to test the links in Merge Browser. For normal browsers, command-line tools and other apps, choose the optional **System-wide** installation below. It uses the same dashboard and phone limits. It can use a phone even when Wi-Fi works.

1. Check Wi-Fi and each phone limit in [Merge Dashboard](http://127.0.0.1:48178/). Close other tunnels and standalone net-merge. Leave Windows Network Setup Service available. Wait for working Wi-Fi and finish active transfers. Switching modes can interrupt them.
2. Run `./Build-NetMerge.ps1 -Driver` as your regular user. The upstream download script verifies Wintun 0.14.1 against its archive checksum and WireGuard signature. Review the source and build before running it as SYSTEM.
3. From the repository root in administrator PowerShell under the **same account**, run `./Install-SystemMerge.ps1`. The installer checks Wi-Fi HTTPS, the driver and existing routes. It pauses the legacy task if enabled, leaves the dashboard service running and checks the two IPv4 capture routes and HTTPS. A failed activation triggers cleanup and an attempt to restore the previous worker.
4. Refresh the dashboard and look for **net-merge · System-wide**. Check again after signing in following a restart. See [verification and recovery](docs/net-merge.md) for commands and limitations.

To revert or before upgrading, run `./Install-SystemMerge.ps1 -Remove` as administrator. This stops capture, unregisters the router and restores the legacy task if the installer paused it. It leaves the binaries and Windows driver package on disk. For an upgrade, rerun the user installer with your preferred defaults, then repeat steps 2–4.

### Which desktop shortcut should I use?

| Shortcut | When to use it |
| --- | --- |
| Merge Browser | Browse with a separate Edge profile that uses the proxy. Your usual browser settings stay the same. |
| Merge Dashboard | Open [the local monitor](http://127.0.0.1:48178/) to see how much traffic each connection carries or change a phone's daily limit. |
| Merge Download | Download a file from a direct HTTPS link. If the publisher provides a SHA-256 checksum, enter it to verify the result. |

### Where to find the dashboard

If you installed both tools, open [Merge Dashboard](http://127.0.0.1:48178/). With the updated Windows service, it takes you to [Network overview](http://127.0.0.1:48177/). The five-minute chart covers the two primary adapters. The Merge section shows managed traffic across all connected adapters. Every phone has a daily limit control at the top. The primary phone card also shows its own control when the dashboard can identify the matching adapter.

The Windows service starts at boot and handles route history and speed tests. Merge starts at sign-in and handles downloads and quotas. Both use local ports. An older Windows service still shows the original page on 48177. Until you update that service, use 48178 for the combined view. With Merge alone you get the standalone view shown above.

To update an existing service, first rebuild it with the same adapter aliases you used for failover and run the tests below. Then run `.\build\Update-Dashboard.ps1` from the repository root in an administrator PowerShell window. The updater backs up the previous service and page files, then checks the API and the combined page. Keep both components up to date by rerunning the Merge installer with your preferred phone settings too. The quota database stays in your local application data folder.

### How the dashboard identifies a network

**Phone hotspot on a second Wi-Fi adapter.** Use the same Windows alias in both installers. For example, include `-Phone 'Wi-Fi 2'` when installing Merge, then run `.\build\Update-Dashboard.ps1 -HotspotAdapter 'Wi-Fi 2'` as administrator after rebuilding the dashboard. This saves the alias in `phone.json`. The phone card uses the connected hotspot's Windows profile, traffic and quality while that adapter is up. USB and Bluetooth remain available when it disconnects. On a wireless adapter, the alias enables automatic classification. Both programs check the current Windows network profile. Common handset names such as Redmi 13C, Galaxy A04s and iPhone use the adapter’s mobile budget. Ordinary networks use regular Wi-Fi accounting. An unavailable profile pauses that path in Merge until Windows identifies it.

A custom network name can hide a phone or resemble one. In the dashboard installation’s phone.json, the optional arrays "mobileProfiles" and "wifiProfiles" take exact Windows profile names. For example, add "mobileProfiles": ["My travel connection"] to the existing JSON object to count a renamed phone. The regular Wi-Fi list takes precedence. Limits and prior use stay attached to the adapter when it changes networks.

**Wi-Fi.** The overview reads the current Windows profile for the configured Wi-Fi adapter on each status refresh. This works even when the legacy switching task is paused. Changing networks clears the five-minute chart and the Wi-Fi quality samples. The card only shows saved probes for the current profile. If Windows cannot supply a name, the card says **Wi-Fi**.

**Phone.** While the dashboard polls Merge, the controller asks [IPinfo](https://ipinfo.io/org) which provider owns each eligible tether's public IP address. IPinfo sees the address. A VPN, roaming or Wi-Fi sharing can make the provider differ from the SIM operator.

Merge checks again after two minutes on success or 45 seconds on failure. During an outage, the label can show a previous result for up to 24 hours. The provider name and check time stay in the local database across restarts until replaced. These small requests use data outside the managed counter. Changing SIMs on the same Windows adapter leaves the daily limit and usage in place.

### Download a file

Choose a new filename on a drive that supports hard links, such as NTFS. The server must support byte ranges and provide a strong ETag so the downloader can tell if the file changes. Merge Download checks each range, the final size and any checksum you supplied before saving the result. It stops if the server redirects the request, ignores the range or changes the file. It doesn't use your browser cookies, so a link that requires a signed-in session may fail.

To use the command line, leave the proxy running and set the URL and publisher hash first. If you don't have a hash, omit the hash option.

~~~powershell
python merge/download.py "$url" "new-file.bin" --workers 6 --sha256 "$publisherHash"
~~~

Each worker fetches 512 KiB at a time. Faster connections pick up more pieces as they finish. A file smaller than one piece takes a single data request. If a connection fails, the worker can retry that piece twice. Wait for downloads to finish before updating Merge.

### Set a daily limit for each phone

Open **Daily limit** at the top of the dashboard or on the matching phone card. Choose 256 MB, 512 MB, 1 GB, 2 GB, 5 GB or 10 GB. You can also type a custom amount in whole MB, even when Unlimited is selected. One GB equals 1,000 MB.

Choose **Unlimited** to remove the cap or **Pause** (zero MB) to stop managed traffic on that phone. Select **Save limit** to apply the change. Reaching the limit can interrupt a transfer. The counter resets at local midnight.

**The limit is a daily total.** If you've used 5 GB and want another 2 GB, enter 7 GB (7,000 MB). The preview shows what will remain before you save. Entering 2 GB would leave 0 MB. A saved limit applies on future days too. If a temporary limit is active, the dialog shows tomorrow's limit. Saving replaces both.

Merge saves the setting in a local SQLite database using the Windows adapter ID. Check the card after changing USB ports, reinstalling a driver or switching phones. Windows can give the same phone a new ID, and two phones that reuse an adapter share its limit.

The installer defaults to 5 MB per day for each new phone adapter so you can test with a small allowance. To change that default, rerun the installer. Limits you've already saved on individual cards take precedence.

Merge recognizes standard Wi-Fi, Bluetooth, RNDIS and common Apple tether descriptions. Use -Phone for any tether it misses. Include a Wi-Fi adapter here to enable phone profile detection. Wired aliases remain forced mobile. Supply all custom aliases each time you install.

The first example sets a 500 MB daily default and treats both named adapters as phones. The second sets the default to unlimited.

~~~powershell
# Choose one example. Use the actual Windows names on your computer.
.\Install-Merge.ps1 -MobileMB 500 -Phone 'Wi-Fi 2','Ethernet 4'
.\Install-Merge.ps1 -MobileMB -1
~~~

**Your carrier may count more data than the dashboard shows.** Both modes share a counter for managed uploads and downloads. Buffered packets, retries, probes, direct DNS requests and traffic outside Merge can use additional data. Windows uses its normal routes before sign-in and when the controller is unavailable. Those routes can use mobile data outside your limits.

For crash recovery, Merge reserves up to 256 KiB per phone in advance. After a restart, your counter can include unused bytes from that reservation. The system router also prepays chunks of at least 64 KiB when available. A limit change normally takes effect within one policy poll (about a second).

### How Merge chooses a connection

The scanner checks for adapters every four seconds. For each new tunnel, Merge weighs recent throughput against how many tunnels each adapter already has. It binds the outbound TCP socket to the chosen source address and Windows interface index. If a connection fails, Merge tries another link and gives the failed one lower priority for a while.

An open TLS stream stays on its original link. A site that sends everything over one HTTP/2 connection may see little benefit. Splitting an arbitrary encrypted stream across links requires a cooperating server at the other end. Even with parallel downloads, one slow piece can delay the whole file. If a site objects to your public IP changing between requests, use your usual browser.

### Read the Merge dashboard

The chart shows the last 90 seconds of managed traffic in one-second samples. Each card also shows traffic across the whole adapter, including other apps. In proxy mode the adapter can show activity even when the proxy reads zero.

While the dashboard requests updates and briefly afterwards, Merge sends ICMP probes to 1.1.1.1. Ping shows the latest round trip. Jitter averages the change between consecutive successful replies. Loss shows the percentage of missed replies over the last 20 probes or fewer. A network that filters ICMP can show missed replies even when websites load.

### Compare Merge with Wi-Fi alone

The optional [performance study](merge/study.py) measures Wi-Fi, the phone and Merge every 30 minutes. Connect exactly one Wi-Fi adapter and one tether, start Merge, then run **one** command from the repository root. Use a fresh output folder for each study. Check the tether label first. The study accepts **USB** or **Bluetooth** and skips adapters listed as **Phone** through the `-Phone` option.

~~~powershell
# Bluetooth, 20 rounds over 10 hours
python .\merge\study.py "$env:LOCALAPPDATA\WiFiMerge\Study-Bluetooth"

# USB, 12 rounds over 6 hours
python .\merge\study.py "$env:LOCALAPPDATA\WiFiMerge\Study-USB" --usb
~~~

Keep the terminal open. Open **Performance Lab.html** in the output folder to see the results. To resume after an interruption, rerun the same command with the same folder. The script reads `study.sqlite` and marks missed windows. It runs only when you start it. Keep the report and database private if you want to avoid sharing timestamps and daily usage.

Each round downloads one 1 MB file and then four in parallel from Cloudflare on each path. Budget up to **10 MB of mobile payload per round** if Merge sends all its downloads through the phone, plus overhead and retries. The study skips tests when a capped phone has less than 150 MB left. Each direct phone download reserves 1 MB before transfer, even if interrupted.

Read the median change for single and parallel downloads separately. A positive value means Merge finished faster than Wi-Fi in the median paired comparison. Check completion counts too. Failed transfers drop out of speed comparisons. Rates include HTTPS setup and a Cloudflare trace, so they reflect short downloads. A question mark means the study could not match a merged connection to a unique direct public address.

### Use the proxy in other apps

Set the app's HTTPS proxy to http://127.0.0.1:48179. The HTTP CONNECT proxy accepts public IPv4 destinations on port 443. An IPv6-only site won't load through this proxy. In proxy-only mode, traffic sent outside the proxy follows normal Windows routing, including plain HTTP, UDP and DNS lookups.

Only the optional system installer changes Windows routing. Neither installer adds firewall or antivirus exclusions. The dashboard and proxy listen only on the laptop. Local programs can use both, so run Merge on a computer where you trust the other users. The dashboard checks the host, origin and JSON content type before accepting quota changes.

### Dashboard recovery and checks

The controller checks the dashboard and proxy listeners every two seconds. If Windows closes a listener, Merge tries to reopen it while keeping the other listener and quota counters running.

On December 22, 2026, the installed overview showed the active Windows Wi-Fi profile while the retired worker's status file still named the previous network. The 17 Python tests and both Edge browser checks passed. These covered listener recovery, provider changes, expired labels, saved quotas and the remaining-data preview. Multiple-phone browser checks used simulated links.

### Startup and daily quota tests

On December 17, 2026, we checked the installed Windows configuration and launched an isolated copy of Merge three times. **Windows stayed running throughout the test.**

| Component | What we verified |
| --- | --- |
| Dashboard service | Running with startup set to Automatic. |
| Merge controller | Windows listed its shortcut in Startup. The controller is configured to start at sign-in and supply the router with phone limits. Until then, Windows can use its normal routes outside those limits. |
| System router | Running as SYSTEM with the highest privileges. Both boot and sign-in triggers were enabled. The task can start on battery power and after a missed start. |
| Failure recovery | Task Scheduler was configured to retry once a minute, up to 100 times. |

We copied the quota database and used separate local ports so the live phone limit stayed at 1 GB. The dashboard and native proxy worker started on all three launches.

| Launch | Daily limit loaded | What happened |
| --- | --- | --- |
| 1 | 1 GB | Merge restored the day's saved usage. We changed the test limit to 512 MB. |
| 2 | 512 MB | The usage counter carried over. With Wi-Fi hidden from the test controller, an HTTPS request succeeded over USB. We restored Wi-Fi and saved a 1 GB limit. |
| 3 | 1 GB | The counter included the new USB traffic. We paused the test phone and an HTTPS request succeeded over Wi-Fi. |

The counter did not reset between launches. On the first launch it read 128 KiB above the live counter because the database included unused bytes [reserved for crash recovery](#set-a-daily-limit-for-each-phone).

### Startup and removal

The installer copies Merge to %LOCALAPPDATA%\WiFiMerge and adds a shortcut to your Startup folder. After a restart, Merge starts when you sign in. You can close the dashboard and keep using the proxy. If it doesn't start, check Windows Startup Apps.

To update, finish active downloads and run the installer again with your preferred defaults. To stop Merge and remove its shortcuts, close Merge Browser and run this command.

~~~powershell
.\Install-Merge.ps1 -Remove
~~~

The folder still contains the Edge profile, binaries and quota database. Delete it only when you no longer need that data.

If Merge won't start, check whether another program is using port 48178 or 48179. To see errors in the console, stop the installed engine and run .\Build-Merge.ps1 followed by python merge/engine.py.

## Legacy failover mode

Failover gives Windows a preferred connection and a fallback. With Bluetooth tethering, a download that keeps making progress can keep you on Wi-Fi even if the connectivity checks time out. If Wi-Fi fails, the worker switches to the phone and returns to Wi-Fi once it stabilizes. USB has a separate speed policy.

The dashboard shows which link Windows prefers, recent switches and quality readings for each link.

![Dark dashboard showing an active Wi-Fi connection, a Bluetooth standby connection and a recent download](docs/dark.png)

[Light theme](docs/light.png) · [Narrow layout](docs/mobile.png) · [Test notes](docs/validation.md)

These screenshots use a recorded dashboard response with substitute network and device names. Gaps in the chart show when the dashboard was idle.

### What failover installs

| Component | Behavior |
| --- | --- |
| Routing worker | A Windows PowerShell 5.1 task starts at boot as SYSTEM, including on battery. It adjusts the active Wi-Fi IPv4 default-route metric when a handoff is needed. |
| Dashboard | A .NET Framework Windows service runs as LocalService, starts automatically and listens only on [127.0.0.1:48177](http://127.0.0.1:48177/). Closing the page leaves routing active. |
| Phone | Windows must already have a Bluetooth PAN or USB tether with an IPv4 gateway. You may need to rejoin the PAN after reboot, sleep or loss of Bluetooth range. |
| Storage | Installed files, a small current status file and two rotating health logs live under `%ProgramFiles%\Ooredoo Automatic Switch`. The name is retained for upgrade compatibility. No particular carrier is required. |

Failover changes the preferred IPv4 route. Windows still handles IPv6. Existing TCP connections may stall or reconnect when your public address changes. The combined chart simply adds traffic from both adapters, so a high total doesn't mean a single connection can use both.

### Set up failover only

Use a trusted 64-bit Windows 11 PC with Windows PowerShell 5.1, the built-in .NET Framework 4.x compiler, Task Scheduler, curl.exe and netsh.exe. You can run failover without Python, Node.js or an extra network driver. Review the scripts before the administrator step.

1. Connect the PC to Wi-Fi and enable mobile data on the phone. For USB, plug in a data cable and turn on USB tethering. For Bluetooth, enable Bluetooth tethering and pair the devices. In **Settings → Bluetooth & devices → Devices**, expand the phone, join its personal area network and choose **Access Point**. See [Microsoft's Bluetooth network instructions](https://support.microsoft.com/en-us/windows/hardware/bluetooth/connect-to-a-bluetooth-network-in-windows) for help.
2. Open Windows PowerShell in the repository root. Check the adapter names and default routes. Start with Wi-Fi as the preferred route and only one phone connection active.

~~~powershell
Get-NetAdapter | Format-Table Name, InterfaceDescription, Status
Get-NetRoute -DestinationPrefix '0.0.0.0/0' |
    Format-Table InterfaceAlias, RouteMetric, InterfaceMetric
~~~

3. As your regular user, choose one build command and then run the tests. The default expects an adapter named Wi-Fi and one recognizable Bluetooth PAN. Use the exact adapter names from your PC.

~~~powershell
.\Build.ps1
# Or specify aliases, for example on a French installation
.\Build.ps1 -Wifi 'Wi-Fi' -Bluetooth 'Connexion réseau Bluetooth'
# Or build for a USB tether
.\Build.ps1 -Wifi 'Wi-Fi' -Usb 'Ethernet 2'

.\tests\Run.ps1
~~~

If Windows lists both phone adapters, you can supply both aliases in one build. Connect only one at a time. The build inserts three interface GUIDs and compiles Dashboard.exe. Keep the generated `build` directory private. Rebuild if you replace an adapter or a driver reinstall changes its GUID. If Windows blocks unsigned scripts, review the code and follow your administrator's policy.

4. Make sure Wi-Fi is still primary. The installer refuses an upgrade while the worker's temporary metric is active on Wi-Fi. Open Windows PowerShell as administrator in the same directory and install the build you reviewed. The installer copies files into Program Files, creates or updates the boot task and service, then checks the local endpoint.

~~~powershell
.\build\Install-PhoneNetwork.ps1
Get-Service OoredooDashboard
Get-ScheduledTask -TaskName 'Wi-Fi and Ooredoo Automatic Switch'
Invoke-RestMethod http://127.0.0.1:48177/api/status |
    Select-Object version, route, monitorManaged, monitorMode
~~~

5. Open [the dashboard](http://127.0.0.1:48177/) or run `build\Open Network Dashboard.cmd`. Jitter usually appears after two refreshes. The dashboard starts in dark mode. Use the sun or moon button to switch themes. A local cookie saves your choice.

You can save a device name in `%ProgramFiles%\Ooredoo Automatic Switch\Dashboard\phone.json` as UTF-8 JSON, for example `{"device":"Android phone"}`. The dashboard ignores saved carrier names. Dashboard clock times use Africa/Tunis.

### When Windows switches to Bluetooth

* With both routes available, the worker checks Wi-Fi over HTTPS about every 10 seconds. If the first provider fails, it tries an independent provider. It checks the phone on demand and periodically while idle.
* If both probes fail, the worker checks how much data Wi-Fi received during the test. At least 12 KiB at a rate of at least 4 KiB/s over a valid interval counts as progress. The worker keeps Wi-Fi primary, clears the outage streak and checks again later. It logs `DownloadHold` separately from a successful connectivity check.
* After the first idle failure, the worker schedules another check two seconds later. The probes themselves take additional time. Two consecutive idle failures with a responding phone move traffic to Bluetooth. The worker saves the Wi-Fi route metric and temporarily changes it to 12001.
* While Bluetooth is preferred, the worker checks about every six seconds. Three consecutive healthy Wi-Fi checks restore the saved metric. If the phone disconnects or fails, the worker can restore it sooner. If Wi-Fi disconnects completely, Windows can use the remaining default route immediately.
* The worker leaves routing alone when it sees an unrelated IPv4 default route. It measures received bytes across the adapter. A local transfer can keep the counter moving during an internet outage, and a slow or stalled download can fall below the threshold.

USB follows the throughput policy in `Get-Decision`. After several slow Wi-Fi samples, the worker can select USB if it's substantially faster. USB health and speed checks can use more data than Bluetooth standby checks.

### Reading the failover dashboard

| Reading | Interpretation |
| --- | --- |
| Ping | Most recent IPv4 ICMP round trip to 1.1.1.1, bound to the link's own source address via [IcmpSendEcho2Ex](https://learn.microsoft.com/en-us/windows/win32/api/icmpapi/nf-icmpapi-icmpsendecho2ex). A missing reply shows a dash. |
| Jitter | Mean absolute change in milliseconds between consecutive successful replies in the current window. A missed reply breaks a pair. |
| Packet loss | Missed echoes divided by attempts, over up to 20 samples. A two-second timeout or ICMP rejection can reflect filtering or congestion. It is not a direct measurement of loss for every app. Local measurement errors are reported separately. |
| Live traffic | Counter deltas divided by actual elapsed time. Small rates use kbps or bps. Hover for bytes and timing. The Bluetooth PAN uses IPv4 and available IPv6 subinterface counters because some PAN drivers report zero received bytes. |
| Test speed | A manual, source-bound Cloudflare transfer per direction, including setup time. Wi-Fi payload is 5 MB down and 500 kB up. Phone payload is 250 kB down and 100 kB up. Allow five seconds between tests. Small tests are sensitive to latency. |
| Phone data observed | Upload plus download deltas between readings since the service started. Resets, adapter changes and periods without counters can leave gaps. Use carrier records for billing. |

The visible page requests updates about every five seconds. Other local clients that poll the API also trigger measurements. Each link can have one echo in flight, with at least four seconds between samples. Changing links or pausing for more than 20 seconds clears the sample window. Ping, jitter and packet loss never trigger a route change.

### Failover updates and privacy

The worker checks connectivity over HTTPS with Cloudflare and Google. The dashboard sends ICMP probes to 1.1.1.1 while sampling. Manual speed tests send synthetic data to speed.cloudflare.com. These providers can see your public IP address.

Failover requires no cloud account, remote dashboard server or inbound firewall exception. Anyone using the PC can read the local dashboard and network names. Check screenshots and logs before sharing them. The service can show the status of optional local proxies or tunnels that you install separately.

To update, rebuild, run the tests and rerun the full installer. The dashboard updater saves the previous files and tries to restore them if verification fails. If setup stops halfway through, check both the worker and the dashboard because they update separately. The service restarts automatically after a failure. After a major Windows update, you may still need to check drivers, pair the phone again or rebuild.

### Troubleshooting

* **Phone missing** — Confirm the PAN is joined, mobile data is enabled and Windows lists a usable IPv4 default route. Pairing by itself does not join the network.
* **No pings** — Keep the page visible for several refreshes. Try `ping.exe -4 -S <adapter-IPv4> 1.1.1.1` from the matching address. ICMP can be filtered even when HTTPS works.
* **Monitoring one route** — Check for an extra VPN or Ethernet default route and compare your current adapter names with the build options. Inspect `status.json` and `health.jsonl` in the installation directory.
* **Page unavailable** — Check `Get-Service OoredooDashboard` and `Get-NetTCPConnection -LocalPort 48177 -State Listen`. Use the loopback URL. Review Windows event logs if startup fails. Keep system protections enabled.

### Remove failover

Return to working Wi-Fi and check that the temporary metric 12001 has cleared. If it's still there, disconnect phone tethering and give the worker time to restore Wi-Fi. Run these commands in administrator Windows PowerShell only for this installation.

~~~powershell
Stop-ScheduledTask -TaskName 'Wi-Fi and Ooredoo Automatic Switch'
Unregister-ScheduledTask -TaskName 'Wi-Fi and Ooredoo Automatic Switch'
Stop-Service OoredooDashboard
sc.exe delete OoredooDashboard
~~~

The files and logs remain in Program Files for inspection. If a previous crash left metric 12001, compare the matching Wi-Fi route with the saved `wifi-metric.json` before restoring the previous metric. Do not change unrelated routes.

### Two radios on one router

For Wi-Fi adapters, the Windows scanner checks the IPv4 gateway address and its interface-specific MAC address every four seconds. Two matching entries form one group. The dashboard shows the preferred adapter and its backup. If the gateway changes or the neighbor entry is unavailable, the adapters compete independently again. Different MAC addresses can still lead to a shared internet connection, especially on mesh networks. No external IP lookup is required for grouping.

When a group includes a detected phone, both radios draw on the same mobile allowance. If multiple mobile limits apply, the lowest remaining allowance wins. The controller remembers an inherited cap while the same association survives a disconnect of the other radio. That association is held in memory. The daily usage ledger persists on disk. Configure each radio that may connect to a phone independently, especially across restarts. Within a group the router prefers the higher negotiated Wi-Fi link speed. A challenger needs roughly a 20% advantage to replace the current choice. Link speed measures the local radio connection. Internet speed can be lower. The scheduler checks path health and retry exclusions before collapsing duplicates, so the backup remains available on failure. Other routers continue participating. Existing flows retain their paths. Use matching versions of the controller and both native routers when upgrading.

### Adaptive routing and download retries

New TCP connections use current load, measured throughput, recent TCP connect times and retryable dial failures. The scheduler tracks bursts to the same destination for one second. It limits how strongly throughput affects the choice so a second healthy link can take part. Failure penalties halve every 15 seconds. Existing connections keep their original path. The router cannot detect every server response timeout inside TLS.

Merge Download retries a failed byte range up to twice. A random worker identifier sent only to the local CONNECT proxy lets it prefer another eligible adapter on reconnect. A sole usable adapter can still retry. Each response must match the original strong ETag and requested range. The proxy never replays browser traffic, uploads or arbitrary HTTPS requests. Phone quotas still apply.
