using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

class Links {
    static void Main(string[] aliases) {
        int pid;
        Process parent = null;
        if (Int32.TryParse(Environment.GetEnvironmentVariable("MERGE_PARENT_PID"),out pid)) {
            try { parent = Process.GetProcessById(pid); }
            catch (ArgumentException) { return; }
        }
        Console.OutputEncoding = new UTF8Encoding(false);
        var quality = new Dictionary<string,Quality>();
        var json = new JavaScriptSerializer();
        bool probe = false;
        while (parent == null || !parent.HasExited) {
            var rows = new List<object>();
            try {
                foreach (var nic in NetworkInterface.GetAllNetworkInterfaces()) {
                    if (nic.OperationalStatus != OperationalStatus.Up) continue;
                    string d = nic.Description.ToLowerInvariant();
                    string kind = aliases.Contains(nic.Name,StringComparer.OrdinalIgnoreCase) ? "Phone" :
                        nic.NetworkInterfaceType == NetworkInterfaceType.Wireless80211 ? "Wi-Fi" :
                        d.Contains("bluetooth") ? "Bluetooth" :
                        d.Contains("rndis") || d.Contains("remote ndis") || d.Contains("iphone") ||
                        d.Contains("apple mobile device")
                            ? "USB" : null;
                    if (kind == null) continue;
                    try {
                        var p = nic.GetIPProperties();
                        var gw = p.GatewayAddresses.FirstOrDefault(g=>g.Address.AddressFamily==AddressFamily.InterNetwork);
                        var ip = p.UnicastAddresses.FirstOrDefault(u=>u.Address.AddressFamily==AddressFamily.InterNetwork &&
                            !u.Address.ToString().StartsWith("169.254.") &&
                            u.DuplicateAddressDetectionState==DuplicateAddressDetectionState.Preferred);
                        if (gw==null || ip==null) continue;
                        if (!quality.ContainsKey(nic.Id)) quality[nic.Id] = new Quality();
                        var stats = nic.GetIPv4Statistics();
                        rows.Add(new {id=nic.Id,name=nic.Name,kind,index=p.GetIPv4Properties().Index,ip=ip.Address.ToString(),
                            rx=stats.BytesReceived,tx=stats.BytesSent,
                            quality=probe ? quality[nic.Id].Read(nic,gw.Address.ToString()) : null});
                    } catch (NetworkInformationException) {}
                }
            } catch (NetworkInformationException) {}
            Console.WriteLine(json.Serialize(rows));
            string instruction = Console.ReadLine();
            if (instruction == null) return;
            probe = instruction == "probe";
            Thread.Sleep(4000);
        }
    }
}
