# pbrAudioDAW — socket protocol quick reference (C# / Unity)

```
var client = new TcpClient("127.0.0.1", 8765);
var ns     = client.GetStream();
var reader = new StreamReader(ns, Encoding.UTF8);
var writer = new StreamWriter(ns, Encoding.UTF8) { AutoFlush = true };

void Send(string json) => writer.WriteLine(json);
        
Send("{\"id\":1,\"cmd\":\"hello\",\"args\":{\"version\":\":1,\"client\":\"unity\"}}");
string reply = reader.ReadLine();   // {"id":1,"ok":true,"result":{...}}
```

Events arrive as lines without an `id`:

```     
{"event":"path.changed","data":{"path":["objects","rigidbody"],"pwd":"/objects/rigidbody","source":"daw"}}
{"event":"playback.started","data":{"path":"objects/rigidbody/3/body","samples":480000}}
{"event":"selection.changed","data":{"path":["objects","rigidbody","3"],"source":"3d","metadata":{...}}}
```

