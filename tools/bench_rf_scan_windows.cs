using System;
using System.Threading;
using Windows.Devices.Bluetooth.Advertisement;

// Neutral-lab only: accept a single externally verified physical address.
// No pairing, connections, other addresses, payloads, or observations saved.
class ExactWatcher {
    static int packets, names, hid, primary, response, other, wrongName;
    static void Main(string[] args) {
        try { Run(args); }
        catch(Exception error) { Console.WriteLine(error.GetType().FullName+" HRESULT="+error.HResult.ToString("X"));Environment.Exit(1); }
    }
    static void Run(string[] args) {
        if(args.Length!=1 || !System.Text.RegularExpressions.Regex.IsMatch(args[0],"^[0-9A-Fa-f]{12}$"))throw new ArgumentException("exact target required");
        var target=UInt64.Parse(args[0],System.Globalization.NumberStyles.HexNumber);
        var watcher=new BluetoothLEAdvertisementWatcher();
        watcher.ScanningMode=BluetoothLEScanningMode.Active;
        watcher.Received+=(s,e)=>{
            if(e.BluetoothAddress!=target)return; // no property inspection for other devices
            var name=e.Advertisement.LocalName;
            if(name=="PhoneFlow Bench Pointer")Interlocked.Increment(ref names);
            else if(!String.IsNullOrEmpty(name))Interlocked.Increment(ref wrongName);
            if(e.Advertisement.ServiceUuids.Contains(new Guid("00001812-0000-1000-8000-00805f9b34fb")))Interlocked.Increment(ref hid);
            switch(e.AdvertisementType) {
                case BluetoothLEAdvertisementType.ScanResponse: Interlocked.Increment(ref response);break;
                case BluetoothLEAdvertisementType.ConnectableUndirected:
                case BluetoothLEAdvertisementType.ConnectableDirected:
                case BluetoothLEAdvertisementType.ScannableUndirected:
                case BluetoothLEAdvertisementType.NonConnectableUndirected:
                    Interlocked.Increment(ref primary);break;
                default:Interlocked.Increment(ref other);break;
            }
            Interlocked.Increment(ref packets);
        };
        try {
            watcher.Start();Thread.Sleep(400);Console.WriteLine("WINDOWS SCAN STATUS "+watcher.Status);
            if(watcher.Status!=BluetoothLEAdvertisementWatcherStatus.Started)throw new InvalidOperationException("Watcher not started");
            for(int i=0;i<240;i++){Thread.Sleep(1000);if(packets>0)Report("Current");if(watcher.Status!=BluetoothLEAdvertisementWatcherStatus.Started)throw new InvalidOperationException("Watcher stopped");}
        } finally { watcher.Stop();Report("Final"); }
    }
    static void Report(string label) {
        Console.WriteLine(label+" exact_packets="+packets+" named="+names+" HID="+hid+" primary="+primary+" scan_response="+response+" other="+other+" wrong_name="+wrongName);
    }
}
