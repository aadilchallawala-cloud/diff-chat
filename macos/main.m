#import <AppKit/AppKit.h>
#import <WebKit/WebKit.h>
#import <CommonCrypto/CommonHMAC.h>
#import <CommonCrypto/CommonDigest.h>
#import <ServiceManagement/ServiceManagement.h>
#import <UserNotifications/UserNotifications.h>
#import <Sparkle/Sparkle.h>
#import <signal.h>
#import <unistd.h>

static NSString *const AppName = @"diff";
typedef NS_ENUM(NSInteger, Availability) { Offline, Ready, Draining, Occupied };

@interface DirectRequests : NSObject <NSURLSessionTaskDelegate>
@end
@implementation DirectRequests
- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task
 willPerformHTTPRedirection:(NSHTTPURLResponse *)response newRequest:(NSURLRequest *)request
 completionHandler:(void (^)(NSURLRequest *))completionHandler {
    completionHandler(nil);
}
@end

@interface AppDelegate : NSObject <NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandlerWithReply, NSMenuItemValidation>
@property (nonatomic, strong) NSWindow *window;
@property (nonatomic, strong) WKWebView *web;
@property (nonatomic, strong) NSURL *origin;
@property (nonatomic, strong) NSURLSession *session;
@property (nonatomic, strong) NSStackView *statusView;
@property (nonatomic, strong) NSTextField *statusText;
@property (nonatomic, strong) NSProgressIndicator *progress;
@property (nonatomic, strong) NSButton *retry;
@property (nonatomic, strong) NSTask *server;
@property (nonatomic, strong) SPUStandardUpdaterController *updates;
@property (nonatomic) BOOL ready;
@property (nonatomic) BOOL quitting;
@property (nonatomic) NSUInteger connection;
@property (nonatomic, strong) NSMapTable<WKDownload *, NSArray<NSURL *> *> *exports;
@end

@implementation AppDelegate

- (instancetype)init {
    if ((self = [super init])) {
        NSInteger port = [NSProcessInfo.processInfo.environment[@"TRANSCRIPT_PORT"] integerValue];
        if (port < 1 || port > 65535) port = 8765;
        _origin = [NSURL URLWithString:[NSString stringWithFormat:@"http://127.0.0.1:%ld/", (long)port]];
        NSURLSessionConfiguration *config = NSURLSessionConfiguration.ephemeralSessionConfiguration;
        config.connectionProxyDictionary = @{};
        config.URLCache = nil;
        config.timeoutIntervalForRequest = 2;
        config.timeoutIntervalForResource = 3;
        _session = [NSURLSession sessionWithConfiguration:config delegate:[DirectRequests new]
                                           delegateQueue:NSOperationQueue.mainQueue];
        _exports = [NSMapTable strongToStrongObjectsMapTable];
    }
    return self;
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    self.updates = [[SPUStandardUpdaterController alloc] initWithStartingUpdater:YES updaterDelegate:nil userDriverDelegate:nil];
    [self makeMenus];
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 1160, 760)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable
        backing:NSBackingStoreBuffered defer:NO];
    self.window.title = AppName;
    self.window.minSize = NSMakeSize(460, 380);
    self.window.releasedWhenClosed = NO;
    self.window.tabbingMode = NSWindowTabbingModeDisallowed;
    [self.window center];
    // Keep the existing window placement across the app rename.
    [self.window setFrameAutosaveName:@"Transcript Conversation"];
    WKWebViewConfiguration *config = [WKWebViewConfiguration new];
    config.websiteDataStore = WKWebsiteDataStore.defaultDataStore;
    WKContentWorld *world = WKContentWorld.pageWorld;
    [config.userContentController addScriptMessageHandlerWithReply:self contentWorld:world name:@"diffDesktop"];
    NSString *bridge = [NSString stringWithFormat:
        @"if (location.origin === '%@') {"
         "const send = (action, enabled) => window.webkit.messageHandlers.diffDesktop.postMessage({action,enabled});"
         "window.diffNative = Object.freeze({getOpenAtLogin:()=>send('loginState'),"
         "setOpenAtLogin:enabled=>send('setLogin',enabled),requestNotifications:()=>send('requestNotifications'),"
         "notifyFinished:()=>send('notifyFinished'),checkForUpdates:()=>send('checkForUpdates'),"
         "updateSettings:()=>send('updateSettings'),setUpdateChecks:enabled=>send('setUpdateChecks',enabled),"
         "setUpdateDownloads:enabled=>send('setUpdateDownloads',enabled)});}", [self.origin.absoluteString substringToIndex:self.origin.absoluteString.length-1]];
    [config.userContentController addUserScript:[[WKUserScript alloc] initWithSource:bridge
        injectionTime:WKUserScriptInjectionTimeAtDocumentStart forMainFrameOnly:YES inContentWorld:world]];
    self.web = [[WKWebView alloc] initWithFrame:NSZeroRect configuration:config];
    self.web.navigationDelegate = self;
    self.web.UIDelegate = self;

    self.progress = [NSProgressIndicator new];
    self.progress.style = NSProgressIndicatorStyleSpinning;
    self.progress.controlSize = NSControlSizeSmall;
    self.progress.displayedWhenStopped = NO;
    self.statusText = [NSTextField wrappingLabelWithString:@""];
    self.statusText.alignment = NSTextAlignmentCenter;
    self.statusText.textColor = NSColor.secondaryLabelColor;
    self.retry = [NSButton buttonWithTitle:@"Try Again" target:self action:@selector(connect:)];
    self.statusView = [NSStackView stackViewWithViews:@[self.progress, self.statusText, self.retry]];
    self.statusView.spacing = 12;
    self.statusView.orientation = NSUserInterfaceLayoutOrientationVertical;
    self.statusView.alignment = NSLayoutAttributeCenterX;
    NSView *content = self.window.contentView;
    for (NSView *view in @[self.web, self.statusView]) {
        view.translatesAutoresizingMaskIntoConstraints = NO;
        [content addSubview:view];
    }
    [NSLayoutConstraint activateConstraints:@[
        [self.web.leadingAnchor constraintEqualToAnchor:content.leadingAnchor],
        [self.web.trailingAnchor constraintEqualToAnchor:content.trailingAnchor],
        [self.web.topAnchor constraintEqualToAnchor:content.topAnchor],
        [self.web.bottomAnchor constraintEqualToAnchor:content.bottomAnchor],
        [self.statusView.centerXAnchor constraintEqualToAnchor:content.centerXAnchor],
        [self.statusView.centerYAnchor constraintEqualToAnchor:content.centerYAnchor],
        [self.statusView.widthAnchor constraintLessThanOrEqualToConstant:390],
        [self.statusView.widthAnchor constraintLessThanOrEqualToAnchor:content.widthAnchor constant:-40]
    ]];
    [self showWindow];
    [self connect:nil];
}

- (void)showWindow {
    if (self.window.miniaturized) [self.window deminiaturize:nil];
    [self.window makeKeyAndOrderFront:nil];
    [NSApp activate];
}

- (BOOL)applicationShouldHandleReopen:(NSApplication *)app hasVisibleWindows:(BOOL)visible {
    [self showWindow];
    return YES;
}

- (void)applicationWillTerminate:(NSNotification *)notification {
    self.quitting = YES;
    self.connection++;
    [self.session invalidateAndCancel];
    // Only the bundled server we launched receives this graceful-drain signal.
    if (self.server.running) kill(self.server.processIdentifier, SIGUSR1);
}

// The server publishes a mode-0600 launch record after it has bound the port.
- (NSString *)launchToken {
    NSURL *cache = [[NSFileManager defaultManager] URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject;
    NSURL *folder = [cache URLByAppendingPathComponent:@"diff-chat" isDirectory:YES];
    NSString *name = [NSString stringWithFormat:@"instance-%@.json", self.origin.port];
    NSData *data = [NSData dataWithContentsOfURL:[folder URLByAppendingPathComponent:name]];
    id record = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
    id token = [record isKindOfClass:NSDictionary.class] ? record[@"token"] : nil;
    if (![token isKindOfClass:NSString.class] || [token length] != 43 ||
        [token rangeOfString:@"^[A-Za-z0-9_-]{43}$" options:NSRegularExpressionSearch].location == NSNotFound) return nil;
    return token;
}

- (NSURLComponents *)launchComponents {
    NSString *token = [self launchToken];
    if (!token) return nil;
    NSURLComponents *parts = [NSURLComponents componentsWithURL:self.origin resolvingAgainstBaseURL:NO];
    parts.fragment = [@"token=" stringByAppendingString:token];
    return parts;
}

// Prove possession of the private launch record before sending it to a reused port.
- (void)probe:(void (^)(Availability))completion {
    NSString *token = self.launchToken;
    NSString *nonce = [[NSUUID.UUID.UUIDString lowercaseString] stringByReplacingOccurrencesOfString:@"-" withString:@""];
    NSURL *url = [self.origin URLByAppendingPathComponent:[@"instance-proof/" stringByAppendingString:nonce]];
    [[self.session dataTaskWithURL:url completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        if (error) { completion(Offline); return; }
        if (!token || data.length > 512 || ![response.URL isEqual:url] || [(NSHTTPURLResponse *)response statusCode] != 200) {
            completion(Occupied); return;
        }
        NSData *key = [token dataUsingEncoding:NSASCIIStringEncoding];
        NSData *input = [[@"diff-instance-v1/" stringByAppendingString:nonce] dataUsingEncoding:NSASCIIStringEncoding];
        unsigned char digest[CC_SHA256_DIGEST_LENGTH];
        CCHmac(kCCHmacAlgSHA256, key.bytes, key.length, input.bytes, input.length, digest);
        NSMutableString *expected = [NSMutableString stringWithCapacity:64];
        for (NSUInteger i=0; i<sizeof(digest); i++) [expected appendFormat:@"%02x", digest[i]];
        id proof = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        if (![proof isKindOfClass:NSDictionary.class] || ![expected isEqual:proof[@"proof"]]) {
            completion(Occupied); return;
        }
        [self authenticatedProbe:token completion:completion];
    }] resume];
}

- (void)authenticatedProbe:(NSString *)token completion:(void (^)(Availability))completion {
    NSURL *url = [self.origin URLByAppendingPathComponent:@"api/setup/ping"];
    NSMutableURLRequest *probe = [NSMutableURLRequest requestWithURL:url];
    if (token) [probe setValue:[@"Bearer " stringByAppendingString:token] forHTTPHeaderField:@"Authorization"];
    [[self.session dataTaskWithRequest:probe completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        if (error) { completion(Offline); return; }
        NSHTTPURLResponse *http = (NSHTTPURLResponse *)response;
        id info = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        if (![response.URL isEqual:url] || http.statusCode != 200 || ![info isKindOfClass:NSDictionary.class] ||
            (![info[@"application"] isEqual:AppName] && ![info[@"application"] isEqual:@"Transcript"]) ||
            !token || ![info[@"protocol"] isEqual:@2]) {
            completion(Occupied);
        } else {
            completion([info[@"closing"] isEqual:@YES] ? Draining : Ready);
        }
    }] resume];
}

- (void)status:(NSString *)text failed:(BOOL)failed {
    self.ready = NO;
    self.web.hidden = YES;
    self.statusView.hidden = NO;
    self.statusText.stringValue = text;
    self.retry.hidden = !failed;
    if (failed) [self.progress stopAnimation:nil];
    else [self.progress startAnimation:nil];
}

- (void)connect:(id)sender {
    [self status:@"Opening diff…" failed:NO];
    [self poll:++self.connection attempted:NO until:[NSDate dateWithTimeIntervalSinceNow:30]];
}

- (void)poll:(NSUInteger)generation attempted:(BOOL)attempted until:(NSDate *)deadline {
    [self probe:^(Availability state) {
        if (generation != self.connection || self.quitting) return;
        NSDate *end = deadline;
        BOOL started = attempted;
        switch (state) {
            case Ready: {
                NSURL *launchURL = self.launchComponents.URL;
                if (launchURL) [self.web loadRequest:[NSURLRequest requestWithURL:launchURL]];
                else [self status:@"The session closed. Open diff again." failed:YES];
                return;
            }
            case Occupied:
                [self status:[NSString stringWithFormat:@"Another service is using port %@. Close it and try again.", self.origin.port] failed:YES];
                return;
            case Draining:
                [self status:@"Finishing the previous conversation…" failed:NO];
                end = [NSDate dateWithTimeIntervalSinceNow:30];
                break;
            case Offline:
                if (!self.server.running) {
                    if (started) {
                        [self status:@"The local chat server closed during startup. Try again or reinstall diff." failed:YES];
                        return;
                    }
                    NSError *error = nil;
                    if (![self launchServer:&error]) {
                        [self status:error.localizedDescription failed:YES];
                        return;
                    }
                    started = YES;
                }
                if (end.timeIntervalSinceNow <= 0) {
                    [self status:@"The local chat server is taking longer than expected to open." failed:YES];
                    return;
                }
                break;
        }
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (state == Draining ? 800 : 180) * NSEC_PER_MSEC),
                       dispatch_get_main_queue(), ^{
            if (generation == self.connection) [self poll:generation attempted:started until:end];
        });
    }];
}

- (BOOL)launchServer:(NSError **)error {
    NSURL *binary = [NSBundle.mainBundle.resourceURL URLByAppendingPathComponent:@"server/diff-server"];
    if (![NSFileManager.defaultManager isExecutableFileAtPath:binary.path]) {
        *error = [NSError errorWithDomain:AppName code:1 userInfo:@{NSLocalizedDescriptionKey:
            @"The chat server is missing from this copy of diff. Reinstall the app."}];
        return NO;
    }
    NSTask *task = [NSTask new];
    task.executableURL = binary;
    task.currentDirectoryURL = binary.URLByDeletingLastPathComponent;
    NSMutableDictionary *env = [NSProcessInfo.processInfo.environment mutableCopy];
    [env addEntriesFromDictionary:@{@"TRANSCRIPT_PORT":self.origin.port.stringValue, @"TRANSCRIPT_DESKTOP_SERVER":@"1",
                                    @"TRANSCRIPT_DESKTOP_OWNER_PID":@(getpid()).stringValue,
                                    @"TRANSCRIPT_NO_BROWSER":@"1", @"PYTHONUNBUFFERED":@"1"}];
    task.environment = env;
    task.standardInput = NSFileHandle.fileHandleWithNullDevice;
    __weak AppDelegate *weakSelf = self;
    task.terminationHandler = ^(NSTask *child) {
        dispatch_async(dispatch_get_main_queue(), ^{
            AppDelegate *owner = weakSelf;
            if (owner.server != child) return;
            owner.server = nil;
            // Another launch may have acquired the listening port first.
            if (owner.ready && !owner.quitting) [owner probe:^(Availability state) {
                if (state != Ready && owner.ready) [owner status:@"The local chat server closed. Reconnect to your saved conversations." failed:YES];
            }];
        });
    };
    if (![task launchAndReturnError:error]) return NO;
    self.server = task;
    return YES;
}

- (BOOL)isLocal:(NSURL *)URL {
    return [URL.scheme isEqual:@"http"] && [URL.host isEqual:self.origin.host] &&
           [URL.port isEqual:self.origin.port] && !URL.user && !URL.password;
}

- (void)webView:(WKWebView *)webView decidePolicyForNavigationAction:(WKNavigationAction *)action
 decisionHandler:(void (^)(WKNavigationActionPolicy))decision {
    NSURL *url = action.request.URL;
    BOOL fromChat = action.sourceFrame.mainFrame && [self isLocal:action.sourceFrame.request.URL];
    if (action.shouldPerformDownload && [url.scheme isEqual:@"blob"] && fromChat &&
        [self isLocal:[NSURL URLWithString:[url.absoluteString substringFromIndex:5]]]) {
        decision(WKNavigationActionPolicyDownload);
    } else if (action.shouldPerformDownload && fromChat && [self isLocal:url] && [url.path isEqual:@"/api/data/export"]) {
        decision(WKNavigationActionPolicyDownload);
    } else if ([self isLocal:url] && action.targetFrame.mainFrame) {
        decision(WKNavigationActionPolicyAllow);
    } else {
        decision(WKNavigationActionPolicyCancel);
        if (fromChat && action.navigationType == WKNavigationTypeLinkActivated &&
            ([@[@"http", @"https"] containsObject:url.scheme.lowercaseString])) {
            [NSWorkspace.sharedWorkspace openURL:url];
        }
    }
}

- (void)webView:(WKWebView *)webView decidePolicyForNavigationResponse:(WKNavigationResponse *)response
 decisionHandler:(void (^)(WKNavigationResponsePolicy))decision {
    decision(response.forMainFrame && [self isLocal:response.response.URL] ? WKNavigationResponsePolicyAllow : WKNavigationResponsePolicyCancel);
}

- (void)webView:(WKWebView *)webView didFinishNavigation:(WKNavigation *)navigation {
    if (![self isLocal:webView.URL]) return;
    self.ready = YES;
    self.statusView.hidden = YES;
    [self.progress stopAnimation:nil];
    webView.hidden = NO;
    [self.window makeFirstResponder:webView];
}

- (void)webView:(WKWebView *)webView didFailProvisionalNavigation:(WKNavigation *)navigation withError:(NSError *)error {
    if (error.code != NSURLErrorCancelled)
        [self status:@"The chat window could not reach the local server." failed:YES];
}

- (void)webViewWebContentProcessDidTerminate:(WKWebView *)webView {
    [self connect:nil];
}

- (void)webView:(WKWebView *)webView navigationAction:(WKNavigationAction *)action didBecomeDownload:(WKDownload *)download {
    download.delegate = self;
}

- (void)download:(WKDownload *)download decideDestinationUsingResponse:(NSURLResponse *)response
 suggestedFilename:(NSString *)filename completionHandler:(void (^)(NSURL *))complete {
    NSSavePanel *panel = NSSavePanel.savePanel;
    panel.title = @"Export";
    panel.nameFieldStringValue = filename.lastPathComponent;
    panel.canCreateDirectories = YES;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse result) {
        NSURL *chosen = panel.URL;
        if (result != NSModalResponseOK || !chosen) { complete(nil); return; }
        // WebKit needs a new destination even when the user confirmed a replace.
        NSError *error = nil;
        NSURL *directory = [NSFileManager.defaultManager URLForDirectory:NSItemReplacementDirectory
            inDomain:NSUserDomainMask appropriateForURL:chosen create:YES error:&error];
        if (!directory) { complete(nil); [self exportError:error]; return; }
        NSURL *temp = [directory URLByAppendingPathComponent:@"diff.md"];
        [self.exports setObject:@[temp, chosen] forKey:download];
        complete(temp);
    }];
}

- (void)downloadDidFinish:(WKDownload *)download {
    NSArray<NSURL *> *files = [self.exports objectForKey:download];
    if (!files) return;
    NSURL *temp = files[0], *dest = files[1];
    NSFileManager *fm = NSFileManager.defaultManager;
    NSError *error = nil;
    if ([fm fileExistsAtPath:dest.path]) [fm replaceItemAtURL:dest withItemAtURL:temp backupItemName:nil options:0 resultingItemURL:nil error:&error];
    else [fm moveItemAtURL:temp toURL:dest error:&error];
    [fm removeItemAtURL:temp.URLByDeletingLastPathComponent error:nil];
    [self.exports removeObjectForKey:download];
    if (error) [self exportError:error];
}

- (void)download:(WKDownload *)download didFailWithError:(NSError *)error resumeData:(NSData *)resumeData {
    NSURL *temp = [self.exports objectForKey:download].firstObject;
    if (temp) [NSFileManager.defaultManager removeItemAtURL:temp.URLByDeletingLastPathComponent error:nil];
    [self.exports removeObjectForKey:download];
    if (error.code != NSURLErrorCancelled) [self exportError:error];
}

- (void)exportError:(NSError *)error {
    NSAlert *alert = [NSAlert new];
    alert.messageText = @"Couldn’t export this chat";
    alert.informativeText = error.localizedDescription;
    [alert beginSheetModalForWindow:self.window completionHandler:nil];
}

- (void)userContentController:(WKUserContentController *)controller didReceiveScriptMessage:(WKScriptMessage *)message
 replyHandler:(void (^)(id, NSString *))reply {
    if (!message.frameInfo.mainFrame || ![self isLocal:message.frameInfo.request.URL] ||
        ![message.body isKindOfClass:NSDictionary.class]) {
        reply(nil, @"Open diff to change this preference.");
        return;
    }
    NSString *action = message.body[@"action"];
    if ([action isEqual:@"checkForUpdates"]) {
        if (!self.updates.updater.canCheckForUpdates) {
            reply(nil, @"An update check is already in progress.");
            return;
        }
        [self.updates checkForUpdates:nil];
        reply(@YES, nil);
    } else if ([action isEqual:@"updateSettings"]) {
        reply(@{@"version":[NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"],
                @"checks":@(self.updates.updater.automaticallyChecksForUpdates),
                @"downloads":@(self.updates.updater.automaticallyDownloadsUpdates)}, nil);
    } else if ([action isEqual:@"setUpdateChecks"] || [action isEqual:@"setUpdateDownloads"]) {
        id enabled = message.body[@"enabled"];
        if (![enabled isKindOfClass:NSNumber.class] || CFGetTypeID((__bridge CFTypeRef)enabled) != CFBooleanGetTypeID()) {
            reply(nil, @"Choose on or off.");
            return;
        }
        if ([action isEqual:@"setUpdateChecks"]) self.updates.updater.automaticallyChecksForUpdates = [enabled boolValue];
        else self.updates.updater.automaticallyDownloadsUpdates = [enabled boolValue];
        reply(@YES, nil);
    } else if ([action isEqual:@"loginState"]) {
        reply(SMAppService.mainAppService.status == SMAppServiceStatusEnabled ? @YES : @NO, nil);
    } else if ([action isEqual:@"setLogin"]) {
        NSNumber *enable = message.body[@"enabled"];
        if (![enable isKindOfClass:NSNumber.class]) { reply(nil, @"Invalid preference."); return; }
        SMAppService *service = SMAppService.mainAppService;
        if (enable.boolValue == (service.status == SMAppServiceStatusEnabled) &&
            service.status != SMAppServiceStatusRequiresApproval) { reply(enable, nil); return; }
        NSError *error = nil;
        if (enable.boolValue) [service registerAndReturnError:&error];
        else [service unregisterAndReturnError:&error];
        if (error) reply(nil, error.localizedDescription);
        else if (enable.boolValue && service.status == SMAppServiceStatusRequiresApproval)
            reply(nil, @"Allow diff in System Settings → General → Login Items.");
        else reply(service.status == SMAppServiceStatusEnabled ? @YES : @NO, nil);
    } else if ([action isEqual:@"requestNotifications"]) {
        [UNUserNotificationCenter.currentNotificationCenter requestAuthorizationWithOptions:UNAuthorizationOptionAlert
            completionHandler:^(BOOL allowed, NSError *error) {
                dispatch_async(dispatch_get_main_queue(), ^{ reply(@(allowed), error.localizedDescription); });
            }];
    } else if ([action isEqual:@"notifyFinished"]) {
        if (NSApp.active && self.window.isKeyWindow) { reply(@NO, nil); return; }
        UNMutableNotificationContent *content = [UNMutableNotificationContent new];
        content.title = @"diff";
        content.body = @"Your conversation is ready.";
        UNNotificationRequest *request = [UNNotificationRequest requestWithIdentifier:NSUUID.UUID.UUIDString content:content trigger:nil];
        [UNUserNotificationCenter.currentNotificationCenter addNotificationRequest:request withCompletionHandler:^(NSError *error) {
            dispatch_async(dispatch_get_main_queue(), ^{ reply(error ? @NO : @YES, error.localizedDescription); });
        }];
    } else reply(nil, @"Unknown desktop preference.");
}

- (void)webView:(WKWebView *)webView runOpenPanelWithParameters:(WKOpenPanelParameters *)parameters
 initiatedByFrame:(WKFrameInfo *)frame completionHandler:(void (^)(NSArray<NSURL *> *))completion {
    if (!frame.mainFrame || ![self isLocal:frame.request.URL]) { completion(nil); return; }
    NSOpenPanel *panel = NSOpenPanel.openPanel;
    panel.canChooseDirectories = NO;
    panel.allowsMultipleSelection = parameters.allowsMultipleSelection;
    [panel beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse result) {
        completion(result == NSModalResponseOK ? panel.URLs : nil);
    }];
}

- (void)openSettings:(id)sender {
    [self showWindow];
    if (self.ready) [self.web evaluateJavaScript:@"document.getElementById('open-settings')?.click()" completionHandler:nil];
}

- (void)openConnections:(id)sender {
    [self showWindow];
    if (self.ready) [self.web evaluateJavaScript:@"void window.openDiffConnections?.()" completionHandler:nil];
}

- (void)applicationDidBecomeActive:(NSNotification *)notification {
    if (self.ready) [self.web evaluateJavaScript:@"window.dispatchEvent(new Event('diff:active'))" completionHandler:nil];
}

- (void)newChat:(id)sender {
    [self showWindow];
    if (self.ready) [self.web evaluateJavaScript:@"document.getElementById('new-chat')?.click()" completionHandler:nil];
}

- (void)openBrowser:(id)sender {
    if (!self.ready) return;
    [self.web evaluateJavaScript:@"document.querySelector('#chat-list button[aria-current=page]')?.dataset.id"
        completionHandler:^(id value, NSError *error) {
        NSURLComponents *components = [self launchComponents];
        if (!components) return;
        if ([value isKindOfClass:NSString.class] && [value rangeOfString:@"^[a-f0-9]{32}$" options:NSRegularExpressionSearch].location != NSNotFound)
            components.queryItems = @[[NSURLQueryItem queryItemWithName:@"chat" value:value]];
        [NSWorkspace.sharedWorkspace openURL:components.URL];
    }];
}

- (BOOL)validateMenuItem:(NSMenuItem *)item {
    if (item.action == @selector(newChat:) || item.action == @selector(openBrowser:) || item.action == @selector(openConnections:)) return self.ready;
    return YES;
}

static NSMenu *menu(NSMenu *bar, NSString *title) {
    NSMenuItem *item = [NSMenuItem new];
    NSMenu *sub = [[NSMenu alloc] initWithTitle:title];
    [bar addItem:item];
    item.submenu = sub;
    return sub;
}

static NSMenuItem *item(NSMenu *menu, NSString *title, SEL action, NSString *key, id target) {
    NSMenuItem *entry = [menu addItemWithTitle:title action:action keyEquivalent:key];
    entry.target = target;
    return entry;
}

- (void)makeMenus {
    NSMenu *bar = [NSMenu new], *app = menu(bar, AppName);
    item(app, @"About diff", @selector(orderFrontStandardAboutPanel:), @"", nil);
    item(app, @"Check for Updates…", @selector(checkForUpdates:), @"", self.updates);
    item(app, @"Settings…", @selector(openSettings:), @",", self);
    item(app, @"Connect Models…", @selector(openConnections:), @"", self);
    [app addItem:NSMenuItem.separatorItem];
    item(app, @"Hide diff", @selector(hide:), @"h", nil);
    item(app, @"Hide Others", @selector(hideOtherApplications:), @"h", nil).keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagOption;
    item(app, @"Show All", @selector(unhideAllApplications:), @"", nil);
    [app addItem:NSMenuItem.separatorItem];
    item(app, @"Quit diff", @selector(terminate:), @"q", nil);
    NSMenu *file = menu(bar, @"File");
    item(file, @"New Chat", @selector(newChat:), @"n", self);
    item(file, @"Open in Browser", @selector(openBrowser:), @"b", self).keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
    [file addItem:NSMenuItem.separatorItem];
    item(file, @"Close Window", @selector(performClose:), @"w", nil);
    NSMenu *edit = menu(bar, @"Edit");
    item(edit, @"Undo", @selector(undo:), @"z", nil);
    item(edit, @"Redo", @selector(redo:), @"z", nil).keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
    [edit addItem:NSMenuItem.separatorItem];
    item(edit, @"Cut", @selector(cut:), @"x", nil);
    item(edit, @"Copy", @selector(copy:), @"c", nil);
    item(edit, @"Paste", @selector(paste:), @"v", nil);
    item(edit, @"Select All", @selector(selectAll:), @"a", nil);
    NSMenu *view = menu(bar, @"View");
    item(view, @"Reload Chat", @selector(connect:), @"r", self);
    NSMenu *window = menu(bar, @"Window");
    item(window, @"Minimize", @selector(performMiniaturize:), @"m", nil);
    item(window, @"Zoom", @selector(performZoom:), @"", nil);
    [window addItem:NSMenuItem.separatorItem];
    item(window, @"Bring All to Front", @selector(arrangeInFront:), @"", nil);
    NSApp.mainMenu = bar;
    NSApp.windowsMenu = window;
}
@end

int main(void) {
    @autoreleasepool {
        NSApplication *app = NSApplication.sharedApplication;
        __attribute__((objc_precise_lifetime)) AppDelegate *delegate = [AppDelegate new];
        app.activationPolicy = NSApplicationActivationPolicyRegular;
        app.delegate = delegate;
        [app run];
    }
    return 0;
}
