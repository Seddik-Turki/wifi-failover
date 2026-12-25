using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Management;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Text;
using System.Threading;
using System.Diagnostics;
using System.Web.Script.Serialization;
using Map = System.Collections.Generic.Dictionary<string,object>;

// Sample only on dashboard requests. Never block the routing worker on an echo.
sealed class Quality {
    [DllImport("iphlpapi.dll",SetLastError=true)] static extern IntPtr IcmpCreateFile();
    [DllImport("iphlpapi.dll")] static extern bool IcmpCloseHandle(IntPtr handle);
    [DllImport("iphlpapi.dll",SetLastError=true)] static extern uint IcmpSendEcho2Ex(
        IntPtr handle,IntPtr evt,IntPtr callback,IntPtr context,uint source,uint destination,
        byte[] data,ushort size,IntPtr options,[Out] byte[] reply,uint replySize,uint timeout);
    static int? Echo(IPAddress address) {
        IntPtr handle=IcmpCreateFile();
        if(handle==IntPtr.Zero || handle==new IntPtr(-1))throw new IOException();
        try {
            var reply=new byte[256];
            uint count=IcmpSendEcho2Ex(handle,IntPtr.Zero,IntPtr.Zero,IntPtr.Zero,
                BitConverter.ToUInt32(address.GetAddressBytes(),0),0x01010101,new byte[32],32,
                IntPtr.Zero,reply,(uint)reply.Length,2000);
            int status=count==0?Marshal.GetLastWin32Error():BitConverter.ToInt32(reply,4);
            if(count>0 && status==0 && BitConverter.ToUInt32(reply,0)==0x01010101)
                return BitConverter.ToInt32(reply,8);
            if(status==11010 || (count>0 && status!=0))return null;
            throw new IOException("Local ICMP error "+status);
        } finally {IcmpCloseHandle(handle);}
    }
    internal static object Summary(int?[] samples,bool error) {
        int misses=0,pairs=0;double delta=0;
        for(int i=0;i<samples.Length;i++){
            if(!samples[i].HasValue)misses++;
            else if(i>0 && samples[i-1].HasValue){
                delta+=Math.Abs(samples[i].Value-samples[i-1].Value);pairs++;
            }
        }
        return new {ping=error?null:samples.LastOrDefault(),jitter=error||pairs==0?(double?)null:delta/pairs,
            loss=error||samples.Length==0?(double?)null:100.0*misses/samples.Length,
            samples=samples.Length,misses,error};
    }
    readonly Queue<int?> window=new Queue<int?>();
    readonly Stopwatch timer=Stopwatch.StartNew();
    string identity;
    long generation;
    bool busy,error;
    double last=-100;
    public object Read(NetworkInterface nic,string network) {
        IPAddress source=null;
        try {
            if(nic!=null && nic.OperationalStatus==OperationalStatus.Up)
                source=nic.GetIPProperties().UnicastAddresses.Where(u=>u.Address.AddressFamily==AddressFamily.InterNetwork &&
                    !u.Address.ToString().StartsWith("169.254.") && u.DuplicateAddressDetectionState==DuplicateAddressDetectionState.Preferred)
                    .Select(u=>u.Address).FirstOrDefault();
        }catch(NetworkInformationException){}
        lock(window){
            double now=timer.Elapsed.TotalSeconds;
            string id=source==null?null:nic.Id+"/"+source+"/"+network;
            if(id!=identity || now-last>20){
                window.Clear();identity=id;busy=error=false;last=-100;generation++;
            }
            if(id==null)return null;
            if(!busy && now-last>=4){
                busy=true;last=now;
                long token=generation;
                ThreadPool.QueueUserWorkItem(_=>{
                    int? value=null;bool failed=false;
                    try{value=Echo(source);}catch{failed=true;}
                    lock(window){
                        if(token!=generation)return;
                        busy=false;error=failed;
                        if(failed){window.Clear();return;}
                        window.Enqueue(value);
                        if(window.Count>20)window.Dequeue();
                    }
                });
            }
            return Summary(window.ToArray(),error);
        }
    }
}

sealed class Dashboard : ServiceBase {
    readonly Quality wifiQuality=new Quality(),phoneQuality=new Quality();
    const string wifi="__WIFI_GUID__", usb="__USB_GUID__", pan="__PAN_GUID__";
    readonly string root=AppDomain.CurrentDomain.BaseDirectory;
    readonly string dir=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Ooredoo Automatic Switch");
    readonly JavaScriptSerializer json=new JavaScriptSerializer();
    readonly Queue<object> history=new Queue<object>();
    readonly Dictionary<string,long[]> previous=new Dictionary<string,long[]>();
    readonly Stopwatch clock=Stopwatch.StartNew();
    double last=-100;
    long usage;
    string cached;
    TcpListener listener;
    volatile bool closing;
    int port=48177;
    int pending;
    string lastWifi="", lastPhone="", logWifi="", lastMobile="";
    internal static string WifiProfile(int index) {
        if(index<=0)return "";
        try {
            using(var search=new ManagementObjectSearcher(@"root\StandardCimv2",
                "SELECT Name FROM MSFT_NetConnectionProfile WHERE InterfaceIndex="+index)) {
                search.Options.Timeout=TimeSpan.FromSeconds(2);
                using(var profiles=search.Get()) {
                    foreach(ManagementObject profile in profiles)
                        using(profile) return profile["Name"] as string ?? "";
                }
            }
        } catch(ManagementException) {} catch(COMException) {} catch(UnauthorizedAccessException) {}
        return "";
    }
    // Wi-Fi has no universal phone flag. Prefer exact profile overrides,
    // then common default handset names. Metered alone also describes home LTE.
    internal static bool PhoneProfile(string name,Map config) {
        if(String.IsNullOrWhiteSpace(name))return false;
        foreach(string key in new[]{"wifiProfiles","mobileProfiles"}) {
            var names=Get(config,key) as System.Collections.IEnumerable;
            if(names==null || names is string)continue;
            foreach(var value in names)if(String.Equals(value as string,name,StringComparison.Ordinal))return key=="mobileProfiles";
        }
        return System.Text.RegularExpressions.Regex.IsMatch(name.Trim(),
            @"^(?:(?:redmi|poco|xiaomi|oppo|realme|vivo|oneplus|pixel|motorola|moto|honor|infinix|tecno|nothing phone)[ _-]+(?:[a-z]{0,5}[ _-]?)?\d|(?:samsung[ _-]+)?galaxy[ _-]+(?:[a-z]\d|z[ _-]?(?:fold|flip)|note|tab)|android(?:ap|[ _-]+hotspot)|iphone(?:\b|[ _-])|(?:.+['’]s )?(?:iphone\b|galaxy [a-z]\d|pixel \d))",
            System.Text.RegularExpressions.RegexOptions.IgnoreCase|System.Text.RegularExpressions.RegexOptions.CultureInvariant);
    }
    internal static Map ProfileSettings() {
        string path=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
            "Ooredoo Automatic Switch","Dashboard","phone.json");
        try {return new JavaScriptSerializer().Deserialize<Map>(File.ReadAllText(path)) ?? new Map();}
        catch {return new Map();}
    }
    [DllImport("iphlpapi.dll")] static extern int GetBestInterface(uint dest, out uint index);
    static object Get(Map row,string key) {object value;return row.TryGetValue(key,out value)?value:null;}
    static bool Up(NetworkInterface nic) {return nic!=null && nic.OperationalStatus==OperationalStatus.Up;}
    static NetworkInterface Find(NetworkInterface[] all,string id) {
        return all.FirstOrDefault(n=>n.Id.Trim('{','}').Equals(id,StringComparison.OrdinalIgnoreCase));
    }
    static NetworkInterface Hotspot(NetworkInterface[] all,Map phone) {
        string alias=Get(phone,"hotspotAdapter") as string;
        return all.FirstOrDefault(n=>Up(n) && n.NetworkInterfaceType==NetworkInterfaceType.Wireless80211 &&
            !n.Id.Trim('{','}').Equals(wifi,StringComparison.OrdinalIgnoreCase) &&
            n.Name.Equals(alias,StringComparison.OrdinalIgnoreCase));
    }
    Map Read(string path) {
        try {return json.Deserialize<Map>(File.ReadAllText(path)) ?? new Map();} catch {return new Map();}
    }
    // PAN driver on this laptop reports zero received octets at the adapter layer.
    static long[] IpCount(int index,string family) {
        var psi=new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"netsh.exe"),
            "interface "+family+" show subinterfaces interface="+index) {
            UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,
            WorkingDirectory=Environment.SystemDirectory
        };
        using(var proc=Process.Start(psi)){
            var output=proc.StandardOutput.ReadToEndAsync();
            if(!proc.WaitForExit(1700)){try{proc.Kill();}catch{}throw new System.TimeoutException();}
            if(proc.ExitCode!=0)throw new IOException();
            foreach(var row in output.Result.Split('\n')){
                string[] f=row.Split((char[])null,StringSplitOptions.RemoveEmptyEntries);
                long mtu,state,rx,tx;
                if(f.Length>=5 && long.TryParse(f[0],out mtu) && long.TryParse(f[1],out state) &&
                   long.TryParse(f[2],out rx) && long.TryParse(f[3],out tx))return new long[]{rx,tx};
            }
        }
        throw new IOException();
    }
    static long[] PanCounts(int index,bool v6) {
        if(!v6)return IpCount(index,"ipv4");
        var a=System.Threading.Tasks.Task.Run(()=>IpCount(index,"ipv4"));
        var b=System.Threading.Tasks.Task.Run(()=>IpCount(index,"ipv6"));
        System.Threading.Tasks.Task.WaitAll(a,b);
        return new long[]{checked(a.Result[0]+b.Result[0]),checked(a.Result[1]+b.Result[1])};
    }
    Map Link(NetworkInterface nic,string key,out int index) {
        bool ok=Up(nic),error=false;
        index=-1;
        double? down=null,up=null,seconds=null;
        long? received=null,sent=null;
        bool isPan=ok && nic.Id.Trim('{','}').Equals(pan,StringComparison.OrdinalIgnoreCase);
        if(ok) {
            try {
                var props=nic.GetIPProperties();
                index=props.GetIPv4Properties().Index;
                long rx,tx;
                if(isPan) {
                    var values=PanCounts(index,nic.Supports(NetworkInterfaceComponent.IPv6));
                    rx=values[0];tx=values[1];
                } else {
                    var counters=nic.GetIPv4Statistics();
                    rx=counters.BytesReceived;tx=counters.BytesSent;
                }
                long tick=clock.ElapsedTicks;
                long[] old;
                if(previous.TryGetValue(key,out old) && old[0]==index && rx>=old[1] && tx>=old[2]) {
                    double dt=(tick-old[3])/(double)Stopwatch.Frequency;
                    if(dt<20 && dt>0) {
                        seconds=dt;received=rx-old[1];sent=tx-old[2];
                        down=received*8e-6/dt; up=sent*8e-6/dt;
                    }
                    // A wired/PAN link keeps its identity even if the page was idle.
                    // Wireless samples must be classified after reading the profile.
                    if(key=="cell" && nic.NetworkInterfaceType!=NetworkInterfaceType.Wireless80211)
                        usage+=rx-old[1]+tx-old[2];
                }
                previous[key]=new long[]{index,rx,tx,tick};
            } catch {error=true;}
        }
        if(!ok||error)previous.Remove(key);
        return new Map{{"connected",ok},{"down",down},{"up",up},{"seconds",seconds},{"received",received},{"sent",sent},
            {"counterError",error},{"source",isPan?"IP subinterfaces":"Adapter"}};
    }
    static double? Sum(Map a,Map b,string k) {
        if(((bool)a["connected"] && a[k]==null)||((bool)b["connected"] && b[k]==null))return null;
        if(a[k]==null && b[k]==null) return null;
        return Convert.ToDouble(a[k])+Convert.ToDouble(b[k]);
    }
    Map checkW=new Map(),checkP=new Map(),speedW=new Map(),speedP=new Map();
    readonly List<object> events=new List<object>();
    DateTime logTime;
    void LoadLog(string transport) {
        string path=Path.Combine(dir,"health.jsonl");
        var t=File.GetLastWriteTimeUtc(path);
        if(t==logTime && transport==lastPhone && logWifi==lastWifi) return;
        logTime=t; lastPhone=transport; logWifi=lastWifi;
        checkW=new Map();checkP=new Map();speedW=new Map();speedP=new Map();
        events.Clear();
        bool? prev=null;
        foreach(string file in new[]{path+".previous",path}) {
            try {
                using(var fileStream=new FileStream(file,FileMode.Open,FileAccess.Read,FileShare.ReadWrite|FileShare.Delete))
                using(var reader=new StreamReader(fileStream)) {
                    string line;
                    while((line=reader.ReadLine())!=null) {
                        Map row;
                        try {row=json.Deserialize<Map>(line.TrimStart('\ufeff'));} catch {continue;}
                        if(row==null || !(Get(row,"PrefersOoredoo") is bool))continue;
                        bool phone=(bool)row["PrefersOoredoo"];
                        string mode=Get(row,"Transport") as string ?? "USB";
                        if(prev.HasValue && prev.Value!=phone) events.Insert(0,new {time=Get(row,"UTC"),route=phone?"cell":"wifi",transport=mode});
                        prev=phone;
                        if(lastWifi.Length>0 && Get(row,"WiFiName") as string==lastWifi) {
                            checkW=row;
                            if(Convert.ToDouble(Get(row,"WiFiMbps"))>0)speedW=row;
                        }
                        if(mode==transport && Object.Equals(Get(row,"OoredooChecked"),true)) {
                            checkP=row;
                            if(Convert.ToDouble(Get(row,"OoredooMbps"))>0)speedP=row;
                        }
                    }
                }
            } catch(IOException) {logTime=DateTime.MinValue;}
        }
    }
    static object Probe(Map check,Map speed,string key) {
        return new {checkedAt=Get(check,"UTC"),healthy=Get(check,key+"Healthy"),speedAt=Get(speed,"UTC"),probeMbps=Get(speed,key+"Mbps")};
    }
    static bool Listening(IPEndPoint[] ends,int port,string name) {
        if(!ends.Any(ep=>ep.Port==port))return false;
        var processes=Process.GetProcessesByName(name);
        foreach(var process in processes)process.Dispose();
        return processes.Length>0;
    }
    string Status() {
        lock(history) {
            double now=clock.Elapsed.TotalSeconds,dt=now-last;
            if(dt<2 && cached!=null)return cached;
            var monitor=Read(Path.Combine(dir,"status.json"));
            var all=NetworkInterface.GetAllNetworkInterfaces();
            var w=Find(all,wifi);var p=Find(all,usb);var b=Find(all,pan);
            uint best;GetBestInterface(0x01010101,out best);
            bool bluetooth=Up(b) && (!Up(p)||b.GetIPProperties().GetIPv4Properties().Index==best);
            var phone=Read(Path.Combine(root,"phone.json"));
            var hotspot=Hotspot(all,phone);
            var mobile=hotspot??(bluetooth?b:p);
            string mode=hotspot!=null?"Hotspot":bluetooth?"Bluetooth":Up(p)?"USB":"None";
            int wi,ci,ti;
            var c=Link(mobile,"cell",out ci);
            string network=hotspot==null?"":WifiProfile(ci);
            if(hotspot!=null && !PhoneProfile(network,phone))mode="Wi-Fi";
            string identity=mode+"/"+network;
            if(identity==lastMobile && mode=="Hotspot" && c["received"]!=null)
                usage+=(long)c["received"]+(long)c["sent"];
            if(identity!=lastMobile) {
                lastMobile=identity;
                history.Clear();
                c["down"]=c["up"]=c["seconds"]=c["received"]=c["sent"]=null;
            }
            var a=Link(w,"wifi",out wi);
            var tun=Link(all.FirstOrDefault(n=>n.Description=="Speedify Tunnel"),"tunnel",out ti);
            string profile=WifiProfile(wi);
            if(profile!=lastWifi) {
                lastWifi=profile;
                history.Clear();
                a["down"]=a["up"]=a["seconds"]=null;
            }
            a["name"]=profile;
            a["adapter"]=Up(w)?w.Name:"";
            c["adapter"]=Up(mobile)?mobile.Name:"";
            a["quality"]=wifiQuality.Read(w,lastWifi);
            c["quality"]=phoneQuality.Read(mobile,identity);
            c["transport"]=mode;
            c["device"]=hotspot!=null?(network.Length>0?network:hotspot.Name):
                Up(mobile)?Get(phone,"device")??"Phone":"Phone";
            c["carrier"]="";c["confirmed"]=network.Length>0;
            c["usbError"]=mode=="None" && UsbError();
            string route=best==wi?"wifi":best==ci?"cell":best==0?null:"other";
            var total=new {down=Sum(a,c,"down"),up=Sum(a,c,"up")};
            var stamp=DateTime.UtcNow.ToString("o");
            history.Enqueue(new {t=stamp,wifi=new {down=a["down"],up=a["up"]},cell=new {down=c["down"],up=c["up"]},total});
            while(history.Count>155)history.Dequeue();
            LoadLog(mode);
            var ends=IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners();
            cached=json.Serialize(new {dashboard="wifi-ooredoo",version=5,sampledAt=stamp,route,total,links=new {wifi=a,cell=c},cellBytes=usage,
                tunnel=(bool)tun["connected"]?tun:null,history=history.ToArray(),events=events.Take(7).ToArray(),
                proxies=new {adaptive=Listening(ends,48176,"python"),netMerge=Listening(ends,48175,"net-merge")},
                probes=new {wifi=Probe(checkW,speedW,"WiFi"),cell=Probe(checkP,speedP,"Ooredoo")},
                monitorAt=Get(monitor,"UTC"),monitorManaged=Get(monitor,"Managed"),monitorMode=Get(monitor,"Transport"),
                downloadHold=Get(monitor,"DownloadHold"),monitorEvidence=Get(monitor,"Evidence"),consecutive=Get(monitor,"Consecutive"),phoneOnly=Get(monitor,"PhoneOnly")});
            last=now;return cached;
        }
    }
    [DllImport("cfgmgr32.dll",CharSet=CharSet.Unicode)] static extern int CM_Locate_DevNodeW(out uint node,string path,int flags);
    static bool UsbError(){
        const string key=@"USB\VID_0000&PID_0002";
        try{using(var devices=Microsoft.Win32.Registry.LocalMachine.OpenSubKey(@"SYSTEM\CurrentControlSet\Enum\"+key)){
            if(devices!=null)foreach(var id in devices.GetSubKeyNames()){uint node;if(CM_Locate_DevNodeW(out node,key+"\\"+id,0)==0)return true;}
        }}catch{}
        return false;
    }
    readonly object testing=new object();
    double nextTest;
    static object Transfer(IPAddress source,int bytes,bool upload) {
        // Fixed destination and numeric local address only. Do not load any curl config.
        string target=upload?"--data-binary @- https://speed.cloudflare.com/__up":"https://speed.cloudflare.com/__down?bytes="+bytes;
        string field=upload?"size_upload":"size_download";
        string args="-q -4 --interface "+source+" --proto =https --silent --max-time 20 --connect-timeout 5 -o NUL -w \"%{local_ip} %{http_code} %{"+field+"} %{time_total}\" "+target;
        var psi=new ProcessStartInfo(Path.Combine(Environment.SystemDirectory,"curl.exe"),args){
            UseShellExecute=false,CreateNoWindow=true,RedirectStandardOutput=true,
            RedirectStandardInput=upload,WorkingDirectory=Environment.SystemDirectory
        };
        using(var proc=Process.Start(psi)){
            if(upload)using(var input=proc.StandardInput.BaseStream)input.Write(new byte[bytes],0,bytes);
            string[] result=proc.StandardOutput.ReadToEnd().Trim().Split(' ');
            proc.WaitForExit();
            if(proc.ExitCode!=0 || result.Length!=4 || result[0]!=source.ToString() ||
                result[1]!="200" || result[2]!=bytes.ToString())throw new IOException();
            double seconds=double.Parse(result[3],System.Globalization.CultureInfo.InvariantCulture);
            if(seconds<=0)throw new IOException();
            return new {bytes,seconds,mbps=bytes*8e-6/seconds};
        }
    }
    string TestLink(string key) {
        if(!Monitor.TryEnter(testing))return "{\"error\":\"A test is in progress\"}";
        try {
            if(clock.Elapsed.TotalSeconds<nextTest)return "{\"error\":\"Wait a few seconds before retesting\"}";
            var all=NetworkInterface.GetAllNetworkInterfaces();
            var nic=(key=="Hotspot"||key=="Wi-Fi")?Hotspot(all,Read(Path.Combine(root,"phone.json"))):
                Find(all,key=="wifi"?wifi:key=="Bluetooth"?pan:usb);
            if(!Up(nic))throw new IOException();
            var address=nic.GetIPProperties().UnicastAddresses.First(u=>u.Address.AddressFamily==AddressFamily.InterNetwork && !u.Address.ToString().StartsWith("169.254.")).Address;
            if(key=="Hotspot"||key=="Wi-Fi") {
                string profile=WifiProfile(nic.GetIPProperties().GetIPv4Properties().Index);
                if(profile.Length==0 || PhoneProfile(profile,Read(Path.Combine(root,"phone.json")))!=(key=="Hotspot"))
                    throw new IOException();
            }
            bool mobile=key!="wifi" && key!="Wi-Fi";
            object down=null,up=null;
            try{down=Transfer(address,mobile?250000:5000000,false);}catch(Exception ex){if(Environment.UserInteractive)Console.Error.WriteLine(ex.Message);}
            try{up=Transfer(address,mobile?100000:500000,true);}catch(Exception ex){if(Environment.UserInteractive)Console.Error.WriteLine(ex.Message);}
            nextTest=clock.Elapsed.TotalSeconds+5;
            return new JavaScriptSerializer().Serialize(new {key,down,up,at=DateTime.UtcNow.ToString("o")});
        }catch{return "{\"error\":\"Connection unavailable\"}";}
        finally{Monitor.Exit(testing);}
    }
    void Reply(TcpClient client){
        try{
            using(client){
                client.ReceiveTimeout=2000;client.SendTimeout=2000;
                using(var stream=client.GetStream()){
                    byte[] buf=new byte[8192];int size=0;string headers="";
                    var timeout=Stopwatch.StartNew();
                    while(size<buf.Length && timeout.ElapsedMilliseconds<2500){
                        int n=stream.Read(buf,size,buf.Length-size);if(n==0)return;size+=n;
                        headers=Encoding.ASCII.GetString(buf,0,size);
                        if(headers.Contains("\r\n\r\n"))break;
                    }
                    if(!headers.Contains("\r\n\r\n"))return;
                    string[] lines=headers.Substring(0,headers.IndexOf("\r\n\r\n",StringComparison.Ordinal)).Split(new[]{"\r\n"},StringSplitOptions.None);
                    if(!lines.Any(l=>l=="Host: 127.0.0.1:"+port||l=="Host: localhost:"+port))return;
                    var parts=lines[0].Split(' ');if(parts.Length!=3)return;
                    string path=parts[1],type,code="200 OK";byte[] body;
                    if(parts[0]=="POST" && (path=="/test/wifi"||path=="/test/Bluetooth"||path=="/test/USB"||path=="/test/Hotspot"||path=="/test/Wi-Fi") &&
                       lines.Any(l=>l.Equals("X-Network-Test: manual",StringComparison.OrdinalIgnoreCase)) &&
                       lines.Any(l=>l=="Origin: http://127.0.0.1:"+port||l=="Origin: http://localhost:"+port)){
                        body=Encoding.UTF8.GetBytes(TestLink(path.Substring(6)));type="application/json";
                    }
                    else if(parts[0]!="GET"){code="403 Forbidden";body=new byte[0];type="text/plain";}
                    else if(path=="/api/status"){body=Encoding.UTF8.GetBytes(Status());type="application/json";}
                    else if(path=="/"||path=="/style.css"||path=="/app.js"||path=="/favicon.svg"){
                        body=File.ReadAllBytes(Path.Combine(root,path=="/"?"index.html":path.Substring(1)));
                        type=path=="/"?"text/html":path=="/app.js"?"text/javascript":path=="/favicon.svg"?"image/svg+xml":"text/css";
                    }else{type="text/plain";code="404 Not Found";body=new byte[0];}
                    byte[] head=Encoding.ASCII.GetBytes("HTTP/1.1 "+code+"\r\nContent-Type: "+type+"; charset=utf-8\r\nContent-Length: "+body.Length+"\r\nConnection: close\r\nCache-Control: no-store\r\nContent-Security-Policy: default-src 'self'; connect-src 'self' http://127.0.0.1:48178; frame-ancestors 'none'\r\nX-Content-Type-Options: nosniff\r\n\r\n");
                    stream.Write(head,0,head.Length);stream.Write(body,0,body.Length);
                }
            }
        }catch(Exception e){if(Environment.UserInteractive)Console.Error.WriteLine(e.Message);}
        finally{Interlocked.Decrement(ref pending);}
    }
    void Listen(){
        while(!closing){
            try{
                var c=listener.AcceptTcpClient();
                if(Interlocked.Increment(ref pending)>12){Interlocked.Decrement(ref pending);c.Close();continue;}
                ThreadPool.QueueUserWorkItem(obj=>Reply((TcpClient)obj),c);
            }catch(SocketException){if(!closing)Thread.Sleep(500);}
            catch(ObjectDisposedException){return;}
        }
    }
    protected override void OnStart(string[] args){
        listener=new TcpListener(IPAddress.Loopback,port);
        listener.ExclusiveAddressUse=true;
        listener.Start(12);
        new Thread(Listen){IsBackground=true}.Start();
    }
    protected override void OnStop(){closing=true;listener.Stop();}
    static void Main(string[] args){
        var d=new Dashboard{ServiceName="OoredooDashboard"};
        if(args.Length==1 && args[0]=="--test"){d.port=48180;d.OnStart(args);Thread.Sleep(180000);return;}
        Run(d);
    }
}
