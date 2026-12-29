import AppKit
import WebKit
import UniformTypeIdentifiers
import Foundation
import Darwin

#if DESK_TEST
let testHome = Bundle.main.bundleURL.deletingLastPathComponent()
    .deletingLastPathComponent().deletingLastPathComponent()
private let testRoot = FileManager.default.temporaryDirectory.appendingPathComponent(
    testHome.lastPathComponent, isDirectory:true)
private let runtimeHome = testHome.path
#else
private let runtimeHome = NSHomeDirectory()
#endif
private let runtimeEnvironment = ["PATH":"/usr/bin:/bin","HOME":runtimeHome,"LANG":"en_US.UTF-8"]

// A 4.2 source-based update can still use the previous system interpreter.
private let backendPython:URL = {
    let python=Bundle.main.bundleURL.appendingPathComponent("Contents/Resources/python/bin/python3.12")
    return FileManager.default.isExecutableFile(atPath:python.path) ? python : URL(fileURLWithPath:"/usr/bin/python3")
}()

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
        task.executableURL=backendPython
        var args=["-IBS",py.path]
        #if DESK_TEST
        args+=["--home",testRoot.appendingPathComponent("db").path]
        #endif
        args.append("desktop")
        #if DESK_TEST
        args.append("--offline-stats")
        #endif
        task.arguments=args
        task.currentDirectoryURL=resources
        task.environment=runtimeEnvironment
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
                DispatchQueue.main.async { reply(nil,"Trio 本机进程无法响应。") }
            }
        }
    }
}

@MainActor
final class DeskDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKScriptMessageHandlerWithReply {
    private let pipe=DeskPipe()
    private let organizer=DeepSeekOrganizer()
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
            alert.messageText="Trio 无法启动"
            alert.informativeText="请检查 Trio 应用是否完整，必要时请重新下载。"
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
        let version=Bundle.main.object(forInfoDictionaryKey:"DeskProductVersion") as? String ?? ""
        window.title="Trio \(version)"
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
    func applicationWillTerminate(_ notification:Notification) { organizer.cancel();pipe.close() }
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
            // Only an installed build can retire older versions. Do not inspect
            // the parent folder of a copy launched from another location.
            let active=NSRunningApplication.runningApplications(withBundleIdentifier:id)
                .compactMap { $0.bundleURL?.path }
            let task=Process()
            task.executableURL=backendPython
            task.environment=runtimeEnvironment
            task.currentDirectoryURL=resources
            task.arguments=["-IBS",resources.appendingPathComponent("releases.py").path,"retire"]+active
            task.standardInput=FileHandle.nullDevice
            task.standardOutput=FileHandle.nullDevice
            task.standardError=FileHandle.nullDevice
            try? task.run()
        case "choose-agy":
            let panel=NSOpenPanel()
            panel.title="选择已安装的 Antigravity CLI（agy）"
            panel.prompt="选择"
            panel.showsHiddenFiles=true
            panel.canChooseDirectories=false
            panel.beginSheetModal(for:window) { [self] result in
                guard result == .OK,let url=panel.url,url.isFileURL else {replyHandler(["cancelled":true],nil);return}
                pipe.request(["action":"select_agy","path":url.path],reply:replyHandler)
            }
        case "agent-console":
            NSWorkspace.shared.open(URL(string:"https://platform.deepseek.com/api_keys")!)
            replyHandler(["ok":true],nil)
        case "agent-key-status":
            guard let service=SeminarAPI(data) else {replyHandler(["status":"invalid"],nil);return}
            replyHandler(["status":service.keyStatus()],nil)
        case "agent-key":
            guard let service=SeminarAPI(data) else {replyHandler(["error":"请先填写有效的 API 地址。"],nil);return}
            service.edit(window){status in replyHandler(["status":status],nil)}
            #if DESK_TEST
            // Exercise the real secure sheet and native persistence in an isolated test home.
            if service.official,let sheet=window.attachedSheet,
               let field=sheet.initialFirstResponder as? NSSecureTextField {
                field.stringValue="mock-trio-native"
                window.endSheet(sheet,returnCode:.alertFirstButtonReturn)
            }
            #endif
        case "deepseek":
            guard !busySaving,!organizer.busy,let room=data["room"] as? String,let ids=data["ids"] as? [Int] else {
                replyHandler(["error":"请先完成当前整理或导出。"],nil);return
            }
            pipe.request(["action":"summary_source","room":room,"ids":ids]) { [self] value,error in
                guard let records=(value as? [String:Any])?["messages"] as? [[String:Any]] else {
                    replyHandler(value,error);return
                }
                organizer.start(window,records:records){ [self] text,note in
                    guard let text=text else {
                        if let note=note {replyHandler(["error":note],nil)}
                        else {replyHandler(["cancelled":true],nil)}
                        return
                    }
                    pipe.request(["action":"save_summary","room":room,"ids":ids,"body":text]) { value,error in
                        var result=value as? [String:Any] ?? [:]
                        if let note=note {result["warning"]=note}
                        replyHandler(result,error)
                    }
                }
            }
        case "cancel_summary":
            organizer.cancel();replyHandler(["ok":true],nil)
        case "forget_deepseek":
            guard !organizer.busy else {replyHandler(["error":"请先完成当前整理。"],nil);return}
            organizer.forget(window) { removed in replyHandler(["removed":removed],nil) }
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
            let markdown=data["format"] as? String == "markdown"
            panel.nameFieldStringValue=(markdown ? "Trio-纪要-" : "Trio-讨论-")+stamp.string(from:Date())+(markdown ? ".md" : ".txt")
            panel.allowedContentTypes=[markdown ? (UTType(filenameExtension:"md") ?? .plainText) : .plainText]
            panel.title=markdown ? "导出研讨纪要" : "导出已发布的消息"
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
            guard !busySaving,!organizer.busy else {replyHandler(["error":"请先完成整理或导出。"],nil);return}
            pipe.request(data) { result,error in
                replyHandler(result,error)
                if (result as? [String:Any])?["updating"] as? Bool == true {
                    // The pipe process waits for this window to exit before opening the new build.
                    DispatchQueue.main.async { NSApp.terminate(nil) }
                }
            }
        case "update_check","update_status","update_install",
             "sync","seminar","create","send","recipient","configure","policy","defaults","aside","cancel","retry",
             "rename","pause","allow","pin","approve","block","delete","preferences","theme","archive",
             "permissions","peer_mode","pure_mode","stops","codex_memory","gemini_memory",
             "study","bookmark","find_messages","resume_peer","codex_login","codex_history","codex_projects":
            pipe.request(data,reply:replyHandler)
        default:
            replyHandler(["error":"Trio 不支持这个操作。"],nil)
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
        let app=sub("Trio")
        app.addItem(withTitle:"关于 Trio",action:#selector(NSApplication.orderFrontStandardAboutPanel(_:)),keyEquivalent:"")
        app.addItem(withTitle:"全局设置…",action:#selector(appSettings),keyEquivalent:",").target=self
        app.addItem(.separator())
        app.addItem(withTitle:"隐藏 Trio",action:#selector(NSApplication.hide(_:)),keyEquivalent:"h")
        app.addItem(withTitle:"退出 Trio",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        let file=sub("研讨")
        file.addItem(withTitle:"新建研讨",action:#selector(createRoom),keyEquivalent:"n").target=self
        file.addItem(withTitle:"查找消息",action:#selector(searchRoom),keyEquivalent:"f").target=self
        let searchAll=file.addItem(withTitle:"搜索所有研讨",action:#selector(searchDiscussions),keyEquivalent:"f")
        searchAll.target=self
        searchAll.keyEquivalentModifierMask=[.command,.shift]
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
        help.addItem(withTitle:"使用 Trio 研讨",action:#selector(helpDesk),keyEquivalent:"").target=self
        help.addItem(withTitle:"隐私与存储",action:#selector(showPrivacy),keyEquivalent:"").target=self
    }
    @objc private func createRoom(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')) document.querySelector('.new')?.click()")}
    @objc private func searchDiscussions(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')) document.querySelector('#find-all')?.click()")}
    @objc private func searchRoom(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')){ if(!document.querySelector('#meeting').hidden){if(document.querySelector('#m-find').hidden)document.querySelector('[data-action=m-search]').click(); document.querySelector('#m-search').select()}else{if(document.querySelector('#search').hidden)document.querySelector('[data-action=search]').click();document.querySelector('#query').select()}}")}
    @objc private func showPrivacy(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')) document.querySelector('[data-action=privacy]').click()")}
    @objc private func appSettings(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')) document.querySelector('[data-action=preferences]').click()")}
    @objc private func helpDesk(){web.evaluateJavaScript("if(!document.querySelector('dialog[open]')) document.querySelector('[data-action=guide]').click()")}
    @objc private func zoomIn(){web.pageZoom=min(1.6,web.pageZoom+0.1)}
    @objc private func zoomOut(){web.pageZoom=max(0.8,web.pageZoom-0.1)}
    @objc private func resetZoom(){web.pageZoom=1.0}
    #if DESK_TEST
    // Exercise the same WebKit bridge as the installed app. The browser tests
    // connect directly to Python, so they cannot catch missing native actions.
    private func testRoomSettings() {
        let script="""
        const get=id=>document.getElementById(id);
        const sample=document.createElement('div');
        sample.className='msg-body';
        sample.innerHTML=window.DeskMarkdown.render('## 结果\\n\\n|组别|数值|\\n|---|---|\\n|A|$x^2$|\\n\\n\\\\[\\\\frac{1}{3}\\\\]');
        document.body.appendChild(sample);
        if(!sample.querySelector('h2') || !sample.querySelector('td math msup') ||
           !(sample.querySelector('.md-display mfrac')?.getBoundingClientRect().height>0))
            throw Error('missing native Markdown or MathML');
        sample.remove();
        const change=(id,value)=>{
            get(id).value=value;
            get(id).dispatchEvent(new Event('change',{bubbles:true}));
        };
        const save=async percent=>{
            document.querySelector('#room-editor .threshold input').value=percent;
            document.querySelector('#modal [data-action=confirm]').click();
            for(let i=0;get('modal').open && i<80;i++){
                if(!get('modal-error').hidden)throw Error(get('modal-error').textContent);
                await new Promise(resolve=>setTimeout(resolve,25));
            }
            if(get('modal').open || !get('local-dialogue-note').textContent.includes('每周 ≤ '+percent+'%'))
                throw Error('stop condition not saved');
        };
        change('local-limit','custom');
        get('room-rounds').value='';
        document.querySelector('#room-editor [data-add-stop]').click();
        await save('50');
        document.querySelector('[data-action=edit-stops]').click();
        // The edit action releases the UI's click guard in its next microtask.
        await Promise.resolve();
        if(get('room-rounds').value!=='' || document.querySelector('#room-editor .threshold input').value!=='50')
            throw Error('quota-only setting not restored');
        await save('45');
        change('local-pure','no');
        change('local-memory','yes');
        change('local-gemini-memory','yes');
        change('local-history','selected');
        const options=()=>document.querySelectorAll('#room-projects input[type=checkbox]');
        for(let i=0;!options().length && i<80;i++)await new Promise(resolve=>setTimeout(resolve,25));
        if(options().length!==2 || options()[1].value!=='b')throw Error('missing test project');
        options()[1].click();
        document.querySelector('#modal [data-action=confirm]').click();
        for(let i=0;get('modal').open && i<80;i++){
            if(!get('modal-error').hidden)throw Error(get('modal-error').textContent);
            await new Promise(resolve=>setTimeout(resolve,25));
        }
        if(get('modal').open || get('local-history').value!=='selected')throw Error('project scope not saved');
        const snapshot=await window.webkit.messageHandlers.desk.postMessage({action:'sync'});
        const room=snapshot.rooms.find(r=>r.title==='本机窗口验证');
        const demo=snapshot.rooms.find(r=>r.title==='虚构整理测试');
        if(!demo)throw Error('missing isolated digest fixture');
        const desk=window.webkit.messageHandlers.desk;
        const view=await desk.postMessage({action:'sync',room:demo.id,known:0});
        const ids=[view.messages[0].id];
        const wrong=await desk.postMessage({action:'deepseek',room:room.id,ids});
        if(!wrong.error)throw Error('cross-room digest accepted');
        const result=await desk.postMessage({action:'deepseek',room:demo.id,ids});
        if(!result.saved)throw Error('failed native digest round-trip');
        const probe=action=>window.webkit.messageHandlers.desk.postMessage({action,room:room.id});
        if(!(await probe('study')).error?.includes('研讨状态')||!(await probe('bookmark')).error?.includes('摘记'))
            throw Error('native workshop bridge missing');
        get('study-open').click();
        if(!get('study-topic')||!get('study-estimate').textContent.includes('11 次'))throw Error('native agenda form missing');
        get('modal').close();
        await new Promise(resolve=>setTimeout(resolve,40));
        const waitFor=async fn=>{
            for(let i=0;i<60;i++){if(fn())return;await new Promise(resolve=>setTimeout(resolve,24))}
            throw Error('seminar UI did not settle '+fn.toString());
        };
        document.querySelector('[data-action=m-enter]').click();
        await waitFor(()=>!get('meeting').hidden && get('m-intro').innerText.includes('研究'));
        get('m-new').click();
        await waitFor(()=>!!get('m-list').querySelector('[aria-current=true]'));
        const tabs=[...document.querySelectorAll('#m-inspector [role=tab]')];
        if(get('modal').open||get('m-input').disabled||tabs.map(b=>b.dataset.tab).join(',')!=='stats,minutes,thoughts,private,plan')
            throw Error('seminar preparation unavailable');
        const idle=()=>!get('default-recipient').disabled;
        await waitFor(idle);
        tabs[2].click();
        await waitFor(()=>idle() && !get('m-thoughts').hidden && get('m-thought-roles').children.length===4);
        tabs[0].click();
        await waitFor(()=>idle() && !get('m-stats').hidden);
        const next=await desk.postMessage({action:'sync'});
        if(!next.rooms.some(r=>r.seminar_state==='planning')||next.seminarPreferences.mode!=='seminar')
            throw Error('separate seminar state not saved');
        document.querySelector('#meeting [data-action=m-settings]').click();
        await waitFor(()=>idle()&&!!document.querySelector('[data-page-link=agents]'));
        document.querySelector('[data-page-link=agents]').click();
        await waitFor(()=>get('m-key-deepseek').dataset.state==='missing');
        get('m-agent-deepseek').querySelector('[data-action=m-api-key]').click();
        await waitFor(()=>idle()&&get('m-key-deepseek').dataset.state==='saved');
        const keyState=await desk.postMessage({action:'agent-key-status',provider:'deepseek'});
        if(keyState.status!=='saved'||Object.keys(keyState).length!==1)
            throw Error('expected only a saved flag from native credential storage');
        document.querySelector('#modal [data-action=cancel]').click();
        await waitFor(()=>idle()&&!get('modal').open);
        document.querySelector('#m-intro [data-action=m-members]').click();
        await waitFor(()=>!!get('m-read-chair'));
        if(get('m-read-chair').checked||get('m-read-scribe'))throw Error('unexpected default history');
        get('m-read-chair').click();
        get('m-history-chair').querySelector('summary').click();
        change('m-chair-client-history','selected');
        change('m-chair-desk-history','off');
        const choices=()=>get('m-chair-client-projects').querySelectorAll('input[type=checkbox]');
        await waitFor(()=>choices().length===2);
        choices()[0].click();
        document.querySelector('#modal [data-action=confirm]').click();
        await waitFor(()=>!get('modal').open);
        const meeting=await desk.postMessage({action:'sync',room:next.seminarPreferences.seminar,known:0});
        const history=meeting.seminar.config.people.chair.history;
        if(history.client?.[0]!=='a'||history.desk!=='off'||meeting.turns.length)
            throw Error('history scope did not persist independently');
        document.querySelector('[data-action=m-exit]').click();
        await waitFor(()=>!get('shell').hidden && get('room-title').textContent==='本机窗口验证');
        return room.peer_limit===0 && room.quota_stops['codex:10080']===45 &&
            room.pure_mode===0 && room.codex_memory===1 && room.gemini_memory===1 &&
            room.codex_history?.length===1 && room.codex_history[0]==='b';
        """
        web.callAsyncJavaScript(script,arguments:[:],in:nil,in:.page){[self] result in
            guard case .success(let value)=result, value as? Bool == true else {
                print("Native settings failed",result)
                NSApp.terminate(nil)
                return
            }
            print("Native settings saved")
            testUpdate()
        }
    }
    private func testUpdate(){
        try? "ready".write(to:testRoot.appendingPathComponent("switching"),atomically:true,encoding:.utf8)
        web.evaluateJavaScript("""
            document.querySelector('#update').click();
            const confirmation = setInterval(() => {
                if (document.querySelector('#release-notes')) {
                    clearInterval(confirmation);
                    document.querySelector('#modal [data-action=confirm]').click();
                }
            }, 100);
            """)
    }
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
                if FileManager.default.fileExists(atPath:APIKeyFile.shared.directory.path) {
                    precondition((try? APIKeyFile.shared.read("deepseek"))=="mock-trio-native")
                }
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
        if (document.querySelector('#modal .model-head [data-help]')) throw Error('unexpected model tooltip');
        const helpButton=document.querySelector('#modal [data-help="peer"]');
        helpButton.dispatchEvent(new PointerEvent('pointerover',{bubbles:true,pointerType:'mouse'}));
        const helpText=document.querySelector('#modal [role="tooltip"]');
        if (!helpText?.textContent.includes('助手接话') || !helpText.offsetWidth) throw Error('missing tooltip');
        helpButton.dispatchEvent(new PointerEvent('pointerout',{bubbles:true,pointerType:'mouse'}));
        if (document.querySelector('#setting-tooltip')) throw Error('stale tooltip');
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
                if Bundle.main.object(forInfoDictionaryKey:"CFBundleShortVersionString") as? String == "2.7" {
                    testUpdate()
                } else {
                    testRoomSettings()
                }
            }
        }
    }
    #endif
}

@main
struct Tongzhuo {
@MainActor static func main() {
if CommandLine.arguments.dropFirst().elementsEqual(["--agent-request"]) {SeminarAPI.run();return}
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

