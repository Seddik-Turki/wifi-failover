# Validation notes

Windows 11 x64 · worker 6 · dashboard API 5

## Offline checks

Run `Build.ps1` followed by `tests\Run.ps1` in Windows PowerShell 5.1. The test runner compiles a separate executable with the dashboard's actual quality calculation. It uses a simulated network for the failover sequence and rejects a fixture with live route mutation commands.

| Check | Evidence |
| --- | --- |
| 33 worker checks | Five receive-counter cases, twelve routing decisions, nine probe/cooldown checks and seven scheduling checks passed. |
| Mixed sequence | One provider failing left Wi-Fi primary. An outage followed by two busy downloads cleared failure evidence without mobile checks. Two subsequent idle failures switched to the phone. Three healthy checks restored the original metric. |
| Nine calculation cases | Empty window, first reply, variable latency, dropped samples, all timeouts, nonadjacent replies, zero latency, last reply missing and local probe error passed. |

## Connected checks

On a laptop with Wi-Fi and a tethered Bluetooth phone, two concurrent source-bound downloads transferred 126,000,000 payload bytes in a 41.23 second observation period. Wi-Fi remained primary throughout. Four background reachability checks passed and no switch was recorded. The test did not force an HTTPS timeout. The offline sequence above covers that branch independently.

During a separate rolling-window check, Wi-Fi missed one of 20 ICMP probes and the phone missed zero of 20. The dashboard reported 5% and 0%, respectively. A missed ping did not trigger a handoff. Those numbers describe one run on one network.

The dashboard and switch were upgraded on the test computer. The public build was separately compiled with locally resolved interface identifiers and passed the offline tests. No clean-machine install, forced reboot or Windows upgrade was performed during this validation.

## Repeat on your own network

1. Start with both links up. Confirm the default route in the dashboard. Keep the page visible until jitter has enough samples.
2. Compare the two cards with source-bound Windows ping samples using each IPv4 address. Independent probes occur at different times, so expect variation. Look for roughly similar ranges, units and sensible missed counts.
3. Download a known file over Wi-Fi and watch the route and switch history. Inspect the worker log for `DownloadHold` when both HTTPS checks fail despite continuing inbound traffic.
4. To exercise a real outage, use a test network you control. Interrupt its internet uplink while leaving the Wi-Fi association intact. Verify two confirmed failures, then restore the uplink and check for three healthy readings and restoration of the original metric. Mobile data charges can apply.
5. Close all dashboard tabs and stop API pollers. After more than 20 seconds, reopen the page and confirm the quality window starts over. Routing continues in the background.
