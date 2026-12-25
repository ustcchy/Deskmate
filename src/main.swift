import AppKit
import WebKit
import UniformTypeIdentifiers
import Foundation
import Darwin

#if DESK_TEST
private let testRoot = FileManager.default.temporaryDirectory.appendingPathComponent(
    Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent().lastPathComponent,
    isDirectory:true)
#endif

// The child can only receive JSON through its inherited pipes. No requests in process arguments.
private final class DeskPipe {
    private let task = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let queue = DispatchQueue(label: "local.tongzhuo.requests")
    private var buffer=Data()
    enum PipeError: Error { case unavailable, tooLarge }

    func start(_ resources: URL) throws {
        let py = resources.appendingPathComponent("desk.py")
        task.executableURL=URL(fileURLWithPath: "/usr/bin/python3")
        var args=["-I",py.path]
        #if DESK_TEST
        args+=["--home",testRoot.appendingPathComponent("db").path]
        #endif
        args.append("desktop")
        #if DESK_TEST
        args.append("--offline-stats")
        #endif
        task.arguments=args
        task.currentDirectoryURL=resources
        task.environment=["PATH":"/usr/bin:/bin","HOME":NSHomeDirectory(),"LANG":"en_US.UTF-8"]
        task.standardInput=input
        task.standardOutput=output
        #if DESK_TEST
        let log=testRoot.appendingPathComponent("backend-\(ProcessInfo.processInfo.processIdentifier).log")
        FileManager.default.createFile(atPath:log.path,contents:nil)
        task.standardError=try FileHandle(forWritingTo:log)
        #else
        task.standardError=FileHandle.nullDevice
        #endif
        try task.run()
    }

    func close() { try? input.fileHandleForWriting.close() }

    func request(_ body:[String:Any],reply:@escaping(Any?,String?)->Void) {
        queue.async { [self] in
            do {
                guard task.isRunning,JSONSerialization.isValidJSONObject(body) else { throw PipeError.unavailable }
                var data=try JSONSerialization.data(withJSONObject:body)
                if data.count>524287 { throw PipeError.tooLarge }
                data.append(10)
                try input.fileHandleForWriting.write(contentsOf:data)
                while buffer.firstIndex(of:10) == nil {
                    let part=output.fileHandleForReading.availableData
                    guard !part.isEmpty else { throw PipeError.unavailable }
                    buffer.append(part)
                }
                guard let end=buffer.firstIndex(of:10) else { throw PipeError.unavailable }
                let line=Data(buffer[..<end])
                buffer.removeSubrange(...end)
                let object=try JSONSerialization.jsonObject(with:line)
                DispatchQueue.main.async { reply(object,nil) }
            } catch {
                DispatchQueue.main.async { reply(nil,"同桌本机进程无法响应。") }
            }
        }
    }
}

@MainActor
final class DeskDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandlerWithReply {
    private let pipe=DeskPipe()
    private var window:NSWindow!
    private var web:WKWebView!
    private let resources=Bundle.main.resourceURL!.appendingPathComponent("app",isDirectory:true)
    private lazy var webRoot=resources.appendingPathComponent("web",isDirectory:true)
    private lazy var index=webRoot.appendingPathComponent("index.html").standardizedFileURL
    private var busySaving=false
    private var reportedReady=false

    func applicationDidFinishLaunching(_ notification:Notification) {
        signal(SIGPIPE,SIG_IGN)
        umask(0o077)
        do { try pipe.start(resources) } catch {
            let alert=NSAlert()
            alert.messageText="同桌无法启动"
            alert.informativeText="请检查本机 /usr/bin/python3 是否可用，以及同桌应用是否完整。"
            alert.runModal()
            NSApp.terminate(nil)
            return
        }
        configureMenu()
        let config=WKWebViewConfiguration()
        config.websiteDataStore=WKWebsiteDataStore.nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically=false
        config.defaultWebpagePreferences.allowsContentJavaScript=true
        config.userContentController.addScriptMessageHandler(self,contentWorld:.page,name:"desk")
        config.mediaTypesRequiringUserActionForPlayback = .all
        web=WKWebView(frame:.zero,configuration:config)
        web.navigationDelegate=self
        web.allowsBackForwardNavigationGestures=false
        web.allowsLinkPreview=false
        web.allowsMagnification=true
        let visible=NSScreen.main?.visibleFrame ?? NSRect(x:0,y:0,width:1440,height:900)
        var frame=NSRect(x:0,y:0,width:max(520,min(1380,visible.width-52)),height:max(550,min(875,visible.height-68)))
        #if DESK_TEST
        frame=NSRect(x:10,y:10,width:1360,height:840)
        #endif
        window=NSWindow(contentRect:frame,styleMask:[.titled,.closable,.miniaturizable,.resizable],backing:.buffered,defer:false)
        let version=Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String ?? ""
        window.title="同桌 \(version) · Codex 与 Gemini"
        window.contentMinSize=NSSize(width:375,height:515)
        window.isReleasedWhenClosed=false
        window.isRestorable=false
        window.contentView=web
        window.center()
        #if DESK_TEST
        window.alphaValue=0
        window.orderBack(nil)
        #else
        window.setFrameAutosaveName("TongzhuoFrame")
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps:true)
        #endif
        web.loadFileURL(index,allowingReadAccessTo:webRoot)
    }

    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool {
        window?.makeKeyAndOrderFront(nil)
        web?.evaluateJavaScript("window.dispatchEvent(new Event('focus'))")
        return true
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender:NSApplication)->Bool { true }
    func applicationWillTerminate(_ notification:Notification) { pipe.close() }
    func webViewWebContentProcessDidTerminate(_ webView:WKWebView) {
        webView.loadFileURL(index,allowingReadAccessTo:webRoot)
    }
    func webView(_ webView:WKWebView,decidePolicyFor navigationAction:WKNavigationAction,decisionHandler:@escaping (WKNavigationActionPolicy)->Void) {
        if navigationAction.navigationType == .linkActivated, navigationAction.sourceFrame.isMainFrame,
           let u=navigationAction.request.url, let scheme=u.scheme?.lowercased(),
           ["https","http"].contains(scheme), u.host != nil, u.user==nil, u.password==nil {
            decisionHandler(.cancel)
            NSWorkspace.shared.open(u)
            return
        }
        guard navigationAction.targetFrame?.isMainFrame==true,
              let u=navigationAction.request.url,u.isFileURL,
              u.standardizedFileURL.path==index.path else { decisionHandler(.cancel);return }
        decisionHandler(.allow)
    }

    func userContentController(_ userContentController:WKUserContentController,didReceive message:WKScriptMessage,replyHandler:@escaping(Any?,String?)->Void) {
        guard message.frameInfo.isMainFrame, message.webView === web,
              let page=message.frameInfo.request.url, page.isFileURL, page.standardizedFileURL.path==index.path,
              let data=message.body as? [String:Any],let op=data["action"] as? String else {
            replyHandler(nil,"无法识别的本机页面。")
            return
        }
        switch op {
        case "app-ready":
            replyHandler(["ok":true],nil)
            guard !reportedReady, let id=Bundle.main.bundleIdentifier else { return }
            reportedReady=true
            // Paths come from macOS, never the web page. The helper only accepts
            // local builds registered alongside the fully loaded current version.
            let active=NSRunningApplication.runningApplications(withBundleIdentifier:id)
                .compactMap { $0.bundleURL?.path }
            let task=Process()
            task.executableURL=URL(fileURLWithPath:"/usr/bin/python3")
            task.arguments=["-I",resources.appendingPathComponent("releases.py").path,"retire"]+active
            task.standardInput=FileHandle.nullDevice
            task.standardOutput=FileHandle.nullDevice
            task.standardError=FileHandle.nullDevice
            try? task.run()
        case "copy":
            guard let text=data["text"] as? String else {replyHandler(nil,"没有内容。");return}
            let clipboard=NSPasteboard.general
            clipboard.prepareForNewContents(with:[.currentHostOnly])
            let ok=clipboard.setString(text,forType:.string)
            if ok {replyHandler(["ok":true],nil)}
            else {replyHandler(["error":"无法复制，请手动选择文字。"],nil)}
        case "export":
            guard let text=data["text"] as? String, !busySaving else {replyHandler(nil,"无法导出。");return}
            busySaving=true
            let panel=NSSavePanel()
            let stamp=DateFormatter()
            stamp.dateFormat="yyyyMMdd-HHmm"
            panel.nameFieldStringValue="同桌-讨论-"+stamp.string(from:Date())+".txt"
            panel.allowedContentTypes=[.plainText]
            panel.title="导出已发布的消息"
            panel.message="导出文件是明文，请选择合适的本机位置。"
            panel.canCreateDirectories=true
            panel.directoryURL=FileManager.default.urls(for:.downloadsDirectory,in:.userDomainMask).first
            panel.beginSheetModal(for:window) { [weak self] result in
                self?.busySaving=false
                guard result == .OK,let url=panel.url, url.isFileURL else {replyHandler(["saved":false],nil);return}
                do {
                    try text.write(to:url,atomically:true,encoding:.utf8)
                    try FileManager.default.setAttributes([.posixPermissions:0o600],ofItemAtPath:url.path)
                    replyHandler(["saved":true],nil)
                } catch {replyHandler(["error":"导出未完成，请检查保存位置的权限。"],nil)}
            }
        case "quit":
            replyHandler(["ok":true],nil)
            DispatchQueue.main.async { NSApp.terminate(nil) }
        case "update":
            guard !busySaving else {replyHandler(["error":"请先完成导出。"],nil);return}
            pipe.request(data) { result,error in
                replyHandler(result,error)
                if (result as? [String:Any])?["updating"] as? Bool == true {
                    // The pipe process waits for this window to exit before opening the new build.
                    DispatchQueue.main.async { NSApp.terminate(nil) }
                }
            }
        case "sync","create","send","recipient","configure","policy","defaults","aside","cancel","retry","rename","pause","allow","pin","approve","block","delete","preferences","theme","archive","permissions","peer_mode","resume_peer":
            pipe.request(data,reply:replyHandler)
        default:
            replyHandler(["error":"同桌不支持这个操作。"],nil)
        }
    }


    private func configureMenu(){
        let bar=NSMenu()
        NSApp.mainMenu=bar
        func sub(_ title:String)->NSMenu{
            let item=bar.addItem(withTitle:title,action:nil,keyEquivalent:"")
            let menu=NSMenu(title:title)
            item.submenu=menu
            return menu
        }
        let app=sub("同桌")
        app.addItem(withTitle:"关于同桌",action:#selector(NSApplication.orderFrontStandardAboutPanel(_:)),keyEquivalent:"")
        app.addItem(withTitle:"设置…",action:#selector(appSettings),keyEquivalent:",").target=self
        app.addItem(.separator())
        app.addItem(withTitle:"隐藏同桌",action:#selector(NSApplication.hide(_:)),keyEquivalent:"h")
        app.addItem(withTitle:"退出同桌",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let file=sub("讨论")
        file.addItem(withTitle:"新建讨论",action:#selector(createRoom),keyEquivalent:"n").target=self
        file.addItem(withTitle:"查找消息",action:#selector(searchRoom),keyEquivalent:"f").target=self
        file.addItem(.separator())
        file.addItem(withTitle:"关闭窗口",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        let edit=sub("编辑")
        for (name,sel,key) in [("撤销","undo:","z"),("重做","redo:","Z"),("剪切","cut:","x"),("复制","copy:","c"),("粘贴","paste:","v"),("全选","selectAll:","a")] {
            edit.addItem(withTitle:name,action:Selector(sel),keyEquivalent:key)
        }
        let view=sub("显示")
        view.addItem(withTitle:"放大",action:#selector(zoomIn),keyEquivalent:"=").target=self
        view.addItem(withTitle:"缩小",action:#selector(zoomOut),keyEquivalent:"-").target=self
        view.addItem(withTitle:"实际大小",action:#selector(resetZoom),keyEquivalent:"0").target=self
        let windows=sub("窗口")
        windows.addItem(withTitle:"最小化",action:#selector(NSWindow.performMiniaturize(_:)),keyEquivalent:"m")
        windows.addItem(withTitle:"缩放",action:#selector(NSWindow.performZoom(_:)),keyEquivalent:"")
        NSApp.windowsMenu=windows
        let help=sub("帮助")
        help.addItem(withTitle:"在原对话里使用同桌",action:#selector(helpDesk),keyEquivalent:"").target=self
        help.addItem(withTitle:"隐私与存储",action:#selector(showPrivacy),keyEquivalent:"").target=self
    }
    @objc private func createRoom(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')) document.querySelector('.new')?.click()")}
    @objc private func searchRoom(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')){ if(document.querySelector('#search').hidden) document.querySelector('[data-action=search]').click();document.querySelector('#query').select();}")}
    @objc private func showPrivacy(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')) document.querySelector('[data-action=privacy]').click()")}
    @objc private func appSettings(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')) document.querySelector('[data-action=preferences]').click()")}
    @objc private func helpDesk(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')) document.querySelector('[data-action=guide]').click()")}
    @objc private func zoomIn(){web.pageZoom=min(1.6,web.pageZoom+0.1)}
    @objc private func zoomOut(){web.pageZoom=max(0.8,web.pageZoom-0.1)}
    @objc private func resetZoom(){web.pageZoom=1.0}
    #if DESK_TEST
    private func checkRestart(_ remaining:Int=30) {
        let status="""
        JSON.stringify(['#app-version','#locked-info','#room-title','#toast','#local-text'].map(id=>document.querySelector(id).textContent)
          .concat([document.querySelector('#shell').hidden,document.querySelectorAll('#update svg').length,location.href]))
        """
        web.evaluateJavaScript(status) { [self] result,error in
            let summary=result as? String ?? error?.localizedDescription ?? "failed"
            let version=Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String ?? ""
            let ok=summary.contains("本机窗口验证") && summary.contains("已是本机最新版本") && summary.contains(version)
            if ok || remaining == 0 {
                try? (ok ? version : summary).write(to:testRoot.appendingPathComponent("updated"),atomically:true,encoding:.utf8)
                NSApp.terminate(nil)
                return
            }
            if summary.contains("本机窗口验证") && !summary.contains("最新版本") {
                web.evaluateJavaScript("document.querySelector('#update').click()")
            }
            DispatchQueue.main.asyncAfter(deadline:.now()+0.25){[self] in checkRestart(remaining-1) }
        }
    }
    func webView(_ view:WKWebView,didFinish navigation:WKNavigation!){
        DispatchQueue.main.asyncAfter(deadline:.now()+0.75){[self] in
            if FileManager.default.fileExists(atPath:testRoot.appendingPathComponent("switching").path) {
                checkRestart()
                return
            }
            let js="""
            JSON.stringify({app:!document.querySelector('#shell').hidden,status:document.querySelector('#local-text').textContent,info:document.querySelector('#locked-info').textContent,count:document.querySelectorAll('article').length,buttons:document.querySelectorAll('button').length,bodyWidth:document.body.offsetWidth})
            """
            web.evaluateJavaScript(js){[self] result,error in
                print("Native status",result ?? "none",error?.localizedDescription ?? "")
                web.takeSnapshot(with:nil){[self] image,error in
                    if let image=image,let tiff=image.tiffRepresentation,let pixels=NSBitmapImageRep(data:tiff),let png=pixels.representation(using:.png,properties:[:]) {
                        try? png.write(to:testRoot.appendingPathComponent("native.png"))
                    }
                    runTest()
                }
            }
        }
    }
    private func runTest(){
        let script="""
        if (document.querySelector('#shell').hidden) throw Error('native offline')
        document.querySelector('.new').click();
        document.querySelector('#new-title').value='本机窗口验证';
        document.querySelector('#opening-recipient').value='gemini';
        setTimeout(()=>document.querySelector('[data-action=confirm]').click(),20);
        """
        web.evaluateJavaScript(script){value,error in
            if let e=error {print("Native error",e.localizedDescription)}
        }
        DispatchQueue.main.asyncAfter(deadline:.now()+0.7){[self] in
            web.evaluateJavaScript("document.querySelector('#room-title').textContent==='本机窗口验证' && document.querySelector('#default-recipient').value==='gemini' && document.querySelectorAll('#people .person').length===3 && document.querySelectorAll('#thoughts .reason-pane').length===2 && document.querySelectorAll('.panel-tabs button').length===4 && !!document.querySelector('#stats')"){[self] result,error in
                print("Native create",result ?? "none",error?.localizedDescription ?? "")
                try? "ready".write(to:testRoot.appendingPathComponent("switching"),atomically:true,encoding:.utf8)
                web.evaluateJavaScript("document.querySelector('#update').click()")
            }
        }
    }
    #endif
}

@main
struct Tongzhuo {
@MainActor static func main() {
let app=NSApplication.shared
let delegate=DeskDelegate()
app.delegate=delegate
#if DESK_TEST
app.setActivationPolicy(.accessory)
DispatchQueue.main.asyncAfter(deadline:.now()+14){ print("Native test timed out");NSApp.terminate(nil) }
#else
app.setActivationPolicy(.regular)
#endif
withExtendedLifetime(delegate) { app.run() }
}
}

