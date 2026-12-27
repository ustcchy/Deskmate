import Foundation

@main
struct DigestChecks {
    static func main() throws {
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
        print("PASS DeepSeek outgoing schema, fixed destination, header validation, visible answer and failure handling (no network)")
    }
}
