# Merge verification

Tested on Windows 11 on 16 December 2026. The physical laptop had one built-in Wi-Fi adapter and one USB-tethered phone. No additional phone, second Wi-Fi radio or remote relay was available.

## Live transfers

The test file was the [pip 25.1 wheel on PyPI](https://pypi.org/project/pip/25.1/#files), 1,824,948 bytes. The downloader compared every result to the publisher's SHA-256, 13b4aa0aaad055020a11bec8a1c2a70a2b2d080e12d89b962266029fff0a16ba. The file was never installed. Adapter contributions below are proxy download counter deltas during individual runs. They include TLS and HTTP overhead. The final test was measured after restarting the installed engine, before launching the UI tests.

| Run | Wi-Fi bytes | USB bytes | Elapsed seconds | SHA-256 |
| --- | ---: | ---: | ---: | --- |
| First parallel transfer | 1,066,977 | 802,464 | 1.146 | Pass |
| Wi-Fi only, curl | 1,824,948 payload | 0 | 0.794 | Pass |
| Second parallel transfer | 268,282 | 1,599,532 | 1.261 | Pass |
| Installed per-adapter quotas | 1,066,030 | 802,004 | — | Pass |
| Final installed build | 541,806 | 1,326,514 | — | Pass |

These observations demonstrate contributions from both paths. They do **not** establish a speed increase. The single curl transfer was faster in this small sample. The two implementations have different timing boundaries. Python process startup, HEAD, multiple TLS handshakes, variable network load, disk writes and hashing affect the parallel timings. For a meaningful comparison, alternate repeated runs of the same large object with one versus several paths, record medians and verify hashes. Check the mobile allowance first.

## Reproduce the checks

Run from the repository root. Python 3.11+ is required. The first two commands do not send test traffic to the internet.

~~~powershell
.\Build-Merge.ps1
python tests/test_merge.py -v
~~~

The suite creates four concurrent loopback TCP clients. A controlled origin waits for all four distinct source addresses before echoing data. The fixture models two Wi-Fi and two phone adapters, skips the Windows interface-index socket option and does not emulate wireless interference. Other checks cover disconnect/rejoin, retry, filtering private destinations, independent phone quotas, restarting with a saved limit, origin validation, corruption, cancellation, version changes and assembly of a file by four concurrent workers.

For a live Windows check install Merge, visit the dashboard, compare its cards to Get-NetAdapter, then use Merge Download with a direct file URL and a trusted checksum. Watch the per-adapter proxy byte counts and confirm with Get-FileHash. Other apps using the same proxy can affect counters.

Optional UI smoke tests require Python Playwright and locally installed Edge. Run these with Merge already running. Edge may generate background traffic, including on phones. The online switch also fetches a small public image.

~~~powershell
python tests/merge_browser.py
python tests/merge_browser.py --online
~~~

The browser test reads the live dashboard and then supplies simulated data for four cards. It checks graph totals, quota form submission, theme and a 360-pixel layout. The screenshot uses only that simulated data. The separate API test exercises the real quota handler against an isolated database. The online browser check uses the shortcut's HTTPS proxy argument in a fresh Edge instance.

The installer was run repeatedly. The sign-in shortcut's executable and arguments matched the running process. No Windows reboot, OS update, forced rollback, simultaneous physical four-link test or carrier billing comparison was performed. The original failover build and policy/quality tests were also run separately.
