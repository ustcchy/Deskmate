import Foundation

@main
struct DigestChecks {
    static func checkLocalKeys() throws {
        let root=FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at:root,withIntermediateDirectories:false)
        defer {try? FileManager.default.removeItem(at:root)}
        let store=APIKeyFile(home:root)
        let official=SeminarAPI(["provider":"deepseek"])!
        let first=SeminarAPI(["provider":"custom","base":"https://example.com/v1/"])!
        let normalized=SeminarAPI(["provider":"custom","base":"https://example.com/v1/chat/completions"])!
        let second=SeminarAPI(["provider":"custom","base":"https://example.com/v2"])!
        let other=SeminarAPI(["provider":"custom","base":"https://api.deepseek.com"])!
        let file=store.directory.appendingPathComponent("config.json")
        precondition(official.keyStatus(in:store)=="missing")
        precondition(!FileManager.default.fileExists(atPath:file.path))
        try store.set("mock-one",for:official.credential)
        let perms=try FileManager.default.attributesOfItem(atPath:file.path)
        let dir=try FileManager.default.attributesOfItem(atPath:store.directory.path)
        precondition(perms[.posixPermissions] as? Int == 0o600)
        precondition(dir[.posixPermissions] as? Int == 0o700)
        let reload=APIKeyFile(home:root)
        precondition(official.keyStatus(in:reload)=="saved" && other.keyStatus(in:reload)=="missing")
        try reload.set("mock-two",for:first.credential)
        try reload.set("mock-three",for:official.credential)
        precondition((try! store.read(official.credential))=="mock-three")
        precondition((try! store.read(normalized.credential))=="mock-two")
        precondition(second.keyStatus(in:store)=="missing")
        for bad in ["","a b","a\nb",String(repeating:"a",count:2049)] {
            do {try store.set(bad,for:official.credential);preconditionFailure("accepted invalid key")}
            catch APIKeyFile.Failure.invalid {}
        }
        precondition((try! store.read(official.credential))=="mock-three")
        try store.set(nil,for:first.credential)
        precondition(first.keyStatus(in:reload)=="missing" && official.keyStatus(in:reload)=="saved")
        try FileManager.default.setAttributes([.posixPermissions:0o644],ofItemAtPath:file.path)
        precondition(official.keyStatus(in:store)=="failed")
        try FileManager.default.setAttributes([.posixPermissions:0o600],ofItemAtPath:file.path)
        let invalid=Data("{bad".utf8)
        try invalid.write(to:file)
        precondition(official.keyStatus(in:store)=="failed")
        do {try store.set("mock",for:official.credential);preconditionFailure("overwrote malformed config")} catch {}
        precondition((try! Data(contentsOf:file))==invalid)
        let target=root.appendingPathComponent("unrelated")
        try FileManager.default.moveItem(at:file,to:target)
        try FileManager.default.createSymbolicLink(at:file,withDestinationURL:target)
        do {try store.set("mock",for:official.credential);preconditionFailure("followed link")} catch {}
        precondition((try! Data(contentsOf:target))==invalid)
        print("PASS private config permissions, restart, independent endpoints, replacement, removal and malformed file handling")
    }

    static func main() throws {
        try checkLocalKeys()
        let records:[[String:Any]]=[["seq":3,"body":"公开内容","speaker":"Codex B"]]
        let key="only-a-local-test"
        guard let request=DigestAPI.request(records,key:key),
              let data=request.httpBody,
              let body=try JSONSerialization.jsonObject(with:data) as? [String:Any],
              let messages=body["messages"] as? [[String:String]] else {fatalError("missing payload")}
        precondition(request.url?.absoluteString=="https://api.deepseek.com/chat/completions")
        precondition(request.value(forHTTPHeaderField:"Authorization")=="Bearer "+key)
        precondition(!String(decoding:data,as:UTF8.self).contains(key))
        precondition(DigestAPI.request(records,key:"bad\nheader") == nil)
        precondition(body["model"] as? String=="deepseek-flash")
        precondition(body["tools"] == nil && messages.count==2 && messages[1]["content"]!.contains("公开内容"))
        let sample=Data(#"{"choices":[{"finish_reason":"stop","message":{"reasoning_content":"private","content":"本地结果"}}]}"#.utf8)
        let (text,err)=DigestAPI.parse(status:200,data:sample)
        precondition(text=="本地结果" && err == nil)
        for status in [301,307,401,402,403,429,502] {
            let (leak,note)=DigestAPI.parse(status:status,data:sample)
            precondition(leak==nil && note != nil && !note!.contains("private"))
        }
        precondition(DigestAPI.parse(status:200,data:Data("{}".utf8)).0 == nil)
        precondition(DigestAPI.parse(status:200,data:Data(#"{"choices":[{"finish_reason":"length","message":{"content":"incomplete"}}]}"#.utf8)).0 == nil)
        let local=SeminarAPI(["provider":"custom","base":"http://127.0.0.1:11434/v1/chat/completions"])!
        let official=SeminarAPI(["provider":"deepseek","base":"https://invalid.example"])!
        precondition(official.base=="https://api.deepseek.com")
        for unsafe in ["https://name:key@example.org/v1","http://example.org","https://example.org?key=q","https://example.org/../v1","https://example.org#k"] {
            precondition(SeminarAPI(["provider":"custom","base":unsafe])==nil)
        }
        precondition(local.request(model:"demo",prompt:nil,key:nil)!.url?.path=="/v1/models")
        let req=local.request(model:"demo",prompt:"模拟消息",key:key)!
        precondition(req.url?.path=="/v1/chat/completions" && req.httpMethod=="POST")
        precondition(req.value(forHTTPHeaderField:"Authorization")=="Bearer "+key)
        precondition(!String(decoding:req.httpBody!,as:UTF8.self).contains(key))
        let answer=SeminarAPI.parse(200,sample,model:"demo",check:false)
        precondition(answer["text"] as? String=="本地结果" && !String(describing:answer).contains("private"))
        precondition(SeminarAPI.parse(302,nil,model:"demo",check:true)["state"] as? String=="redirect")
        precondition(SeminarAPI.parse(401,nil,model:"demo",check:true)["state"] as? String=="login")
        let models=Data(#"{"data":[{"id":"demo"}]}"#.utf8)
        precondition(SeminarAPI.parse(200,models,model:"demo",check:true)["state"] as? String=="ready")
        precondition(SeminarAPI.parse(200,models,model:"other",check:true)["state"] as? String=="model")
        print("PASS DeepSeek outgoing schema, fixed destination, header validation, visible answer and failure handling (no network)")
    }
}
