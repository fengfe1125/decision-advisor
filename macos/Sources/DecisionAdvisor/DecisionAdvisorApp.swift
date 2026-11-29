import AppKit
import SwiftUI

@main
struct DecisionAdvisorApp: App {
    @State private var appState = AppState()
    @State private var updater = UpdateChecker()

    var body: some Scene {
        WindowGroup("成长决策顾问") {
            ContentView()
                .environment(appState)
                .environment(updater)
                .frame(minWidth: 780, minHeight: 560)
                .background(WindowConfigurator())
                .task {
                    await appState.bootstrap()
                    await updater.checkOnLaunchIfNeeded()
                }
        }
        .defaultSize(width: 1200, height: 800)
        .windowStyle(.hiddenTitleBar)
        .commands {
            CommandGroup(after: .appInfo) {
                Button("检查更新…") {
                    Task { await updater.check(userInitiated: true) }
                }
                .disabled(updater.isBusy)
            }

            CommandGroup(replacing: .appSettings) {
                Button("设置…") {
                    if appState.selectedSection == .settings {
                        appState.exitSettings()
                    } else {
                        appState.selectSection(.settings)
                    }
                }
                .keyboardShortcut(",", modifiers: .command)
            }

            CommandGroup(replacing: .newItem) {
                Button("新建对话") {
                    appState.selectedSection = .chat
                    appState.startNewChat()
                }
                .keyboardShortcut("n", modifiers: .command)
            }

            CommandGroup(after: .sidebar) {
                Button("切换侧边栏") {
                    withAnimation(.spring(response: 0.28, dampingFraction: 0.88)) {
                        appState.isSidebarVisible.toggle()
                    }
                }
                .keyboardShortcut("\\", modifiers: .command)

                Button("返回原界面") {
                    appState.returnFromMemory()
                }
                .keyboardShortcut("[", modifiers: .command)
                .disabled(appState.selectedSection != .memories || appState.memoryReturnSection == nil)

                Divider()

                Button("顾问对话") { appState.selectSection(.chat) }
                    .keyboardShortcut("1", modifiers: .command)
                Button("记忆库") { appState.selectSection(.memories) }
                    .keyboardShortcut("2", modifiers: .command)
                Button("速记收件箱") { appState.selectSection(.inbox) }
                    .keyboardShortcut("3", modifiers: .command)
                Button("设置") { appState.selectSection(.settings) }
                    .keyboardShortcut("4", modifiers: .command)
            }

            CommandMenu("记忆库") {
                Button("认识我 · 初始化向导…") {
                    appState.openOnboardingWizard(route: "hub")
                }

                Button("导入其他 Agent 记忆…") {
                    appState.openMemoryImportSheet()
                }
                .keyboardShortcut("i", modifiers: [.command, .shift])

                Divider()

                Button("刷新状态与记忆") {
                    Task {
                        await appState.bootstrap()
                    }
                }
                .keyboardShortcut("r", modifiers: .command)

                Divider()

                Button("账号与同步…") {
                    appState.openAccountSettings()
                }

                Button("网页后台…") {
                    appState.openStatusPage()
                }

                Divider()

                Button("备份记忆库到本机 iCloud") {
                    Task { await appState.backupRemoteVaultToLocalICloud() }
                }
                .disabled(appState.isBackingUpVault || !appState.isOnline)

                Button("在访达中打开本机备份目录") {
                    NSWorkspace.shared.open(URL(fileURLWithPath: appState.localICloudVaultPath))
                }
            }
        }
    }
}
