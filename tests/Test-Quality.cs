using System;
using System.Web.Script.Serialization;
using System.Collections.Generic;

class TestQuality {
    static void Check(int?[] input,int? ping,double? jitter,double? loss,bool error=false){
        var s=new JavaScriptSerializer();
        var row=s.Deserialize<Dictionary<string,object>>(s.Serialize(Quality.Summary(input,error)));
        if((int)row["samples"]!=input.Length || (int?)row["ping"]!=ping || (bool)row["error"]!=error)
            throw new Exception("Invalid sample count or latest reply");
        foreach(var key in new[]{"jitter","loss"}){
            double? want=key=="loss"?loss:jitter;
            if((row[key]==null)!=(!want.HasValue) || (want.HasValue && Math.Abs(Convert.ToDouble(row[key])-want.Value)>1e-6))
                throw new Exception("Unexpected "+key);
        }
    }
    static void Main(){
        if(Dashboard.WifiProfile(-1)!="")throw new Exception("Disconnected Wi-Fi retained a name");
        if(Dashboard.WifiProfile(Int32.MaxValue)!="")throw new Exception("Unrelated network selected");
        var settings = new Dictionary<string,object>();
        foreach(string name in new[]{"Redmi 13C","Galaxy A04s2684","iPhone","Pixel 8","AndroidAP1234","OPPO A15"})
            if(!Dashboard.PhoneProfile(name,settings))throw new Exception("Missed hotspot "+name);
        foreach(string name in new[]{"","Home_5G","MAXBOX5G_1234","Cafe","Galaxy Cafe","Office"})
            if(Dashboard.PhoneProfile(name,settings))throw new Exception("False mobile match "+name);
        settings["mobileProfiles"]=new[]{"Custom"};
        settings["wifiProfiles"]=new[]{"Redmi 13C"};
        if(!Dashboard.PhoneProfile("Custom",settings)||Dashboard.PhoneProfile("Redmi 13C",settings))
            throw new Exception("Profile overrides failed");
        Console.WriteLine("Passed hotspot classification and profile overrides.");
        Check(new int?[]{},null,null,null);
        Check(new int?[]{44},44,null,0);
        Check(new int?[]{40,60,50},50,15,0);
        Check(new int?[]{20,22,null,61},61,2,25);
        Check(new int?[]{null,null},null,null,100);
        Check(new int?[]{40,null,80},80,null,100.0/3);
        Check(new int?[]{0,0,0},0,0,0);
        Check(new int?[]{30,50,null},null,20,100.0/3);
        Check(new int?[]{},null,null,null,true);
        Console.WriteLine("Passed nine quality calculations.");
    }
}
