using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;

class Links {
    // Interface-scoped IPv4 neighbor cache, read once per scan. Never send
    // gateway addresses to the API or use an IP alone to combine paths.
    [DllImport("iphlpapi.dll")]
    static extern int GetIpNetTable(IntPtr table, ref int size, bool sort);
    static Dictionary<string,string> Neighbors() {
        var result=new Dictionary<string,string>();
        int size=0;
        GetIpNetTable(IntPtr.Zero,ref size,false);
        if(size<4 || size>4194304)return result;
        int capacity=size+1024;
        var mem=Marshal.AllocHGlobal(capacity);
        try {
            size=capacity;
            if(GetIpNetTable(mem,ref size,false)!=0)return result;
            int count=Marshal.ReadInt32(mem);
            // MIB_IPNETROW: interface, length, physical[8], IPv4, type.
            if(count<0 || count>(capacity-4)/24)return result;
            for(int i=0;i<count;i++) {
                int offset=4+i*24;
                int type=Marshal.ReadInt32(mem,offset+20);
                if((type!=3 && type!=4) || Marshal.ReadInt32(mem,offset+4)!=6)continue;
                byte[] mac=new byte[6];
                Marshal.Copy(IntPtr.Add(mem,offset+8),mac,0,6);
                if((mac[0]&1)!=0 || mac.All(x=>x==0))continue;
                string key=Marshal.ReadInt32(mem,offset)+"/"+Marshal.ReadInt32(mem,offset+16);
                result[key]=BitConverter.ToString(mac);
            }
        } finally {Marshal.FreeHGlobal(mem);}
        return result;
    }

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
            var settings = Dashboard.ProfileSettings();
            var neighbors = Neighbors();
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
                        string profile = nic.NetworkInterfaceType==NetworkInterfaceType.Wireless80211 ?
                            Dashboard.WifiProfile(p.GetIPv4Properties().Index) : "";
                        if (kind=="Phone" && nic.NetworkInterfaceType==NetworkInterfaceType.Wireless80211) {
                            // Do not accidentally open an unmetered path while associating.
                            if (String.IsNullOrWhiteSpace(profile)) continue;
                            if (!Dashboard.PhoneProfile(profile,settings)) kind="Wi-Fi";
                        }
                        if (!quality.ContainsKey(nic.Id)) quality[nic.Id] = new Quality();
                        var stats = nic.GetIPv4Statistics();
                        int index=p.GetIPv4Properties().Index;
                        string gateway=null, mac;
                        long linkMbps=0;
                        if(nic.NetworkInterfaceType==NetworkInterfaceType.Wireless80211) {
                            if(neighbors.TryGetValue(index+"/"+BitConverter.ToInt32(gw.Address.GetAddressBytes(),0),out mac))
                                gateway=gw.Address+"/"+mac;
                            linkMbps=Math.Max(0,nic.Speed/1000000);
                        }
                        rows.Add(new {id=nic.Id,name=nic.Name,kind,profile,index,gateway,gatewayIP=gw.Address.ToString(),linkMbps,ip=ip.Address.ToString(),
                            rx=stats.BytesReceived,tx=stats.BytesSent,
                            quality=probe ? quality[nic.Id].Read(nic,profile+"/"+gw.Address.ToString()) : null});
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
