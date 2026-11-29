import AppKit
import SwiftUI

private enum ProviderSheetTarget: Identifiable {
    case create
    case edit(ProviderPresetDTO)

    var id: String {
        switch self {
        case .create: return "__create__"
        case .edit(let provider): return provider.id
        }
    }
}

struct SettingsView: View {
    @Environment(AppState.self) private var state
    @Environment(UpdateChecker.self) private var updater

    @State private var providers: [ProviderPresetDTO] = []
    @State private var activeProviderId: String = ""
    @State private var publicBaseUrl: String = ""
    @State private var embedding = EmbeddingConfigDTO(
        mode: "local_bge_zh",
        localModel: "BAAI/bge-small-zh-v1.5",
        apiBaseUrl: "https://api.openai.com/v1",
        apiKey: "",
        apiModel: "text-embedding-3-small"
    )
    @State private var loadedOnce = false
    @State private var appLanguage = AppLanguage.preferred
    @State private var languageNeedsRelaunch = false

    // Models sheets & inline fallback
    @State private var showChatGPTSheet = false
    @State private var chatgptSheetExpandTroubleshooting = false
    @State private var providerSheetTarget: ProviderSheetTarget? = nil
    @State private var showInlineManualCallback = false
    @State private var inlineManualCallbackURL = ""

    // Account password change
    @State private var showPasswordForm = false
    @State private var oldPasswordDraft = ""
    @State private var newPasswordDraft = ""
    @State private var isChangingPassword = false

    private func syncFromConfig() {
        guard let cfg = state.config else { return }
        providers = cfg.providers
        activeProviderId = cfg.activeProviderId
        publicBaseUrl = cfg.publicBaseUrl
        embedding = cfg.embedding
        loadedOnce = true
    }

    private func persistConfig(
        providers nextProviders: [ProviderPresetDTO]? = nil,
        activeProviderId nextActiveId: String? = nil,
        embedding nextEmbedding: EmbeddingConfigDTO? = nil,
        silent: Bool = false
    ) async {
        let p = nextProviders ?? providers
        let a = nextActiveId ?? activeProviderId
        let e = nextEmbedding ?? embedding
        let ok = await state.saveSettings(
            providers: p,
            activeProviderId: a,
            embedding: e,
            publicBaseUrl: publicBaseUrl,
            silentSuccess: silent
        )
        if ok {
            syncFromConfig()
        }
    }

    private func copyToPasteboard(_ text: String, label: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        state.showBanner(String(localized: "已复制\(label)"))
    }

    private var isEmbeddingDirty: Bool {
        guard let saved = state.config?.embedding else { return false }
        return embedding.mode != saved.mode
            || embedding.localModel != saved.localModel
            || embedding.apiBaseUrl != saved.apiBaseUrl
            || embedding.apiModel != saved.apiModel
            || !embedding.apiKey.isEmpty
    }

    var body: some View {
        VStack(spacing: 0) {
            // Minimal window drag strip (top completely clean, no pill bar, no global Save button)
            ZStack {
                WindowDragHandle()
                HStack(spacing: 10) {
                    SidebarRevealButtons(showExitSettings: true)
                    Spacer()
                }
                .padding(.horizontal, 14)
            }
            .frame(height: 44)

            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 24) {
                        Color.clear
                            .frame(height: 0)
                            .id("settings-top")

                        switch state.activeSettingsTab {
                        case .profile:
                            profileSection
                        case .models:
                            modelsSection
                        case .usage:
                            APIUsageSettingsSection()
                        case .index:
                            indexSection
                        case .account:
                            accountSection
                        case .snapshots:
                            snapshotsSection
                        case .about:
                            aboutSection
                        }
                    }
                    .frame(maxWidth: 640, alignment: .leading)
                    .frame(maxWidth: .infinity)
                    .padding(.horizontal, 36)
                    .padding(.top, 4)
                    .padding(.bottom, 40)
                }
                .onAppear {
                    proxy.scrollTo("settings-top", anchor: .top)
                }
                .onChange(of: state.activeSettingsTab) { _, _ in
                    proxy.scrollTo("settings-top", anchor: .top)
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .onAppear {
            if !loadedOnce { syncFromConfig() }
        }
        .onChange(of: state.config?.activeProviderId) { _, _ in
            syncFromConfig()
        }
        .onChange(of: state.config?.chatgptOauth?.updatedAt) { _, _ in
            syncFromConfig()
        }
        .task {
            await state.refreshHealthAndConfig()
            await state.refreshOnboardingStatus(autoPresent: false)
            await state.refreshGitHistory()
            syncFromConfig()
        }
        .sheet(isPresented: $showChatGPTSheet) {
            ChatGPTSubscriptionSheet(
                provider: chatgptProviderBinding,
                isDefault: chatgptProvider.map { activeProviderId == $0.id } ?? false,
                initiallyExpandTroubleshooting: chatgptSheetExpandTroubleshooting,
                onSetDefault: {
                    guard let pid = chatgptProvider?.id else { return }
                    activeProviderId = pid
                    Task { await persistConfig(activeProviderId: pid, silent: false) }
                },
                onPersist: { updatedProvider in
                    if let idx = providers.firstIndex(where: { $0.id == updatedProvider.id }) {
                        providers[idx] = updatedProvider
                        Task { await persistConfig(providers: providers, silent: true) }
                    }
                },
                onTest: {
                    guard let pid = chatgptProvider?.id else { return }
                    Task {
                        await persistConfig(silent: true)
                        await state.testProvider(pid)
                    }
                },
                onCopy: copyToPasteboard,
                onRefreshConfig: syncFromConfig
            )
            .environment(state)
        }
        .sheet(item: $providerSheetTarget) { target in
            let initialProvider: ProviderPresetDTO = {
                switch target {
                case .create:
                    return ProviderPresetDTO(
                        id: "custom-\(Int(Date().timeIntervalSince1970))",
                        name: String(localized: "新中转站"),
                        kind: "openai_compatible",
                        baseUrl: "https://api.openai.com/v1",
                        apiKey: "",
                        model: "gpt-6.2-sol"
                    )
                case .edit(let existing):
                    return existing
                }
            }()
            let isCreating: Bool = {
                if case .create = target { return true }
                return false
            }()

            ProviderEditorSheet(
                initial: initialProvider,
                isCreating: isCreating,
                canDelete: !isCreating && providers.count > 1,
                onSave: { draft in
                    var updated = providers
                    if let idx = updated.firstIndex(where: { $0.id == draft.id }) {
                        updated[idx] = draft
                    } else {
                        updated.append(draft)
                    }
                    providers = updated
                    Task {
                        await persistConfig(providers: updated, silent: false)
                    }
                },
                onTest: { draft in
                    var updated = providers
                    if let idx = updated.firstIndex(where: { $0.id == draft.id }) {
                        updated[idx] = draft
                    } else {
                        updated.append(draft)
                    }
                    providers = updated
                    Task {
                        await persistConfig(providers: updated, silent: true)
                        await state.testProvider(draft.id)
                    }
                },
                onDelete: { pid in
                    var updated = providers
                    updated.removeAll { $0.id == pid }
                    var nextActive = activeProviderId
                    if nextActive == pid, let first = updated.first {
                        nextActive = first.id
                    }
                    providers = updated
                    activeProviderId = nextActive
                    Task {
                        await persistConfig(providers: updated, activeProviderId: nextActive, silent: false)
                    }
                }
            )
            .environment(state)
        }
    }

    private var chatgptProvider: ProviderPresetDTO? {
        providers.first(where: { $0.kind == "chatgpt_oauth" })
    }

    private var chatgptProviderBinding: ProviderPresetDTO {
        chatgptProvider ?? ProviderPresetDTO(
            id: "chatgpt-oauth",
            name: String(localized: "ChatGPT 订阅授权"),
            kind: "chatgpt_oauth",
            baseUrl: "https://api.openai.com/v1",
            apiKey: "",
            model: "gpt-5.4"
        )
    }

    private var apiProviders: [ProviderPresetDTO] {
        providers.filter { $0.kind != "chatgpt_oauth" }
    }

    // MARK: - Tab: 大模型 (Models)

    private var modelsSection: some View {
        let oauth = state.config?.chatgptOauth
        let connected = oauth?.connected == true
        let gpt = chatgptProvider
        let isGPTDefault = gpt.map { activeProviderId == $0.id } ?? false

        return VStack(alignment: .leading, spacing: 24) {
            SettingsPageHeader(
                title: String(localized: "大模型"),
                subtitle: String(localized: "选择默认对话模型，或配置订阅账号与 API 服务商")
            )

            // Section 1: Subscription Account (Single ultra-minimal row, zero duplication)
            VStack(alignment: .leading, spacing: 8) {
                SettingsSectionLabel(String(localized: "订阅账号"))

                SettingsGroup {
                    ChatGPTSubscriptionRow(
                        oauth: oauth,
                        provider: gpt,
                        isConnected: connected,
                        isDefault: isGPTDefault,
                        isStartingAuth: state.isStartingChatGPTAuth,
                        onSetDefault: {
                            guard let pid = gpt?.id else { return }
                            activeProviderId = pid
                            Task { await persistConfig(activeProviderId: pid, silent: false) }
                        },
                        onOpenConfig: {
                            chatgptSheetExpandTroubleshooting = false
                            showChatGPTSheet = true
                        },
                        onLogin: {
                            Task { await state.startChatGPTLogin(forceRegister: false, openBrowser: true) }
                        },
                        onCopyAuthLink: {
                            Task {
                                if state.chatgptAuthURL.isEmpty {
                                    await state.startChatGPTLogin(forceRegister: false, openBrowser: false)
                                }
                                if !state.chatgptAuthURL.isEmpty {
                                    copyToPasteboard(state.chatgptAuthURL, label: String(localized: "ChatGPT 授权链接"))
                                }
                            }
                        },
                        onOpenManualCallback: {
                            withAnimation(.easeOut(duration: 0.16)) {
                                showInlineManualCallback = true
                            }
                        }
                    )

                    if state.isAwaitingChatGPTCallback || showInlineManualCallback {
                        SettingsRowDivider(leadingInset: 16)
                        chatgptCallbackStrip
                    }
                }
            }

            // Section 2: API Providers (Deduplicated — strictly non-chatgpt_oauth)
            VStack(alignment: .leading, spacing: 8) {
                SettingsSectionLabel(String(localized: "API 服务商")) {
                    Button {
                        providerSheetTarget = .create
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: "plus")
                                .font(.system(size: 11, weight: .semibold))
                            Text("添加")
                                .font(.system(size: 12, weight: .medium))
                        }
                        .foregroundStyle(Theme.textSecondary)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .contentShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .help("新增自定义中转站或模型预设")
                }

                SettingsGroup {
                    if apiProviders.isEmpty {
                        HStack {
                            Text("暂无 API 服务商，点击右上角「+ 添加」进行配置")
                                .font(.system(size: 12.5))
                                .foregroundStyle(Theme.textTertiary)
                            Spacer()
                        }
                        .padding(.horizontal, 16)
                        .padding(.vertical, 16)
                    } else {
                        ForEach(Array(apiProviders.enumerated()), id: \.element.id) { idx, provider in
                            ProviderMinimalRow(
                                provider: provider,
                                isDefault: activeProviderId == provider.id,
                                onSetDefault: {
                                    activeProviderId = provider.id
                                    Task { await persistConfig(activeProviderId: provider.id, silent: false) }
                                },
                                onOpenEdit: {
                                    providerSheetTarget = .edit(provider)
                                }
                            )

                            if idx < apiProviders.count - 1 {
                                SettingsRowDivider(leadingInset: 48)
                            }
                        }
                    }
                }
            }

            Text("点击左侧单选圆点切换默认模型，点击任意行配置详情与测试连通。")
                .font(.system(size: 11.5))
                .foregroundStyle(Theme.textTertiary)
                .padding(.horizontal, 2)
        }
    }

    private var chatgptCallbackStrip: some View {
        VStack(alignment: .leading, spacing: 10) {
            if state.isAwaitingChatGPTCallback {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.mini)
                    Text("等待浏览器完成授权…")
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.textSecondary)

                    Spacer()

                    if !state.chatgptAuthURL.isEmpty {
                        Button("复制链接") {
                            copyToPasteboard(state.chatgptAuthURL, label: String(localized: "ChatGPT 授权链接"))
                        }
                        .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                    }

                    Button(showInlineManualCallback ? "收起粘贴" : "手动粘贴") {
                        withAnimation(.easeOut(duration: 0.16)) {
                            showInlineManualCallback.toggle()
                        }
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))

                    Button("取消") {
                        state.cancelChatGPTLoginWait()
                        showInlineManualCallback = false
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                }
            }

            if showInlineManualCallback {
                HStack(spacing: 8) {
                    UnifiedFieldBox {
                        TextField("粘贴回调地址 http://127.0.0.1:.../auth/callback?code=...", text: $inlineManualCallbackURL)
                    }
                    Button {
                        let url = inlineManualCallbackURL
                        Task {
                            await state.completeChatGPTManualCallback(url)
                            inlineManualCallbackURL = ""
                            showInlineManualCallback = false
                            syncFromConfig()
                        }
                    } label: {
                        if state.isCompletingChatGPTCallback {
                            ProgressView().controlSize(.mini)
                        } else {
                            Text("完成授权")
                        }
                    }
                    .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                    .disabled(
                        state.isCompletingChatGPTCallback
                        || inlineManualCallbackURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                    )

                    if !state.isAwaitingChatGPTCallback {
                        Button {
                            showInlineManualCallback = false
                        } label: {
                            Image(systemName: "xmark")
                                .font(.system(size: 11, weight: .semibold))
                        }
                        .buttonStyle(GhostIconButtonStyle(size: 26))
                    }
                }
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .background(Theme.surfaceSubtle.opacity(0.45))
    }

    // MARK: - Tab: 个人画像 (Profile)

    private var profileSection: some View {
        VStack(alignment: .leading, spacing: 24) {
            SettingsPageHeader(
                title: String(localized: "个人画像"),
                subtitle: String(localized: "管理你的 5 项核心自我档案、开启引导访谈或从其他 Agent 迁移记忆")
            )

            VStack(alignment: .leading, spacing: 12) {
                if let status = state.onboardingStatus {
                    CoreSelfProgressBanner(status: status) { slot in
                        Task { await state.startGuidedInterview(focusSlot: slot.id) }
                    }
                } else {
                    SettingsGroup {
                        Text("正在读取核心自我档案状态…")
                            .font(.system(size: 12.5))
                            .foregroundStyle(Theme.textTertiary)
                            .padding(16)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }

                HStack(spacing: 8) {
                    Button {
                        state.openOnboardingWizard(route: "hub")
                    } label: {
                        Label("完善个人画像", systemImage: "person.crop.circle.badge.plus")
                    }
                    .buttonStyle(SprucePrimaryButtonStyle(compact: true))

                    Button {
                        state.openMemoryImportSheet()
                    } label: {
                        Label("导入其他 Agent 记忆", systemImage: "square.and.arrow.down.on.square")
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))

                    Button {
                        Task { await state.startGuidedInterview(focusSlot: nil) }
                    } label: {
                        Label(state.isStartingInterview ? "开启中…" : "1 对 1 冷启动访谈", systemImage: "mic")
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                    .disabled(state.isStartingInterview)

                    Spacer()
                }
            }

            VStack(alignment: .leading, spacing: 8) {
                SettingsSectionLabel(String(localized: "记忆库概览"))

                SettingsGroup {
                    HStack(spacing: 0) {
                        SettingsMetricColumn(
                            label: String(localized: "同步状态"),
                            value: state.isOnline ? String(localized: "已同步") : String(localized: "离线"),
                            statusDot: state.isOnline ? .ready : .warning
                        )
                        verticalDivider
                        SettingsMetricColumn(
                            label: String(localized: "记忆篇数"),
                            value: state.health.map { "\($0.stats.total)" } ?? "—",
                            isNumeric: true
                        )
                        verticalDivider
                        SettingsMetricColumn(
                            label: String(localized: "向量已索引"),
                            value: state.health?.index.map { "\($0.embeddedDocs)" } ?? "—",
                            isNumeric: true
                        )
                    }
                    .padding(.vertical, 14)

                    SettingsRowDivider(leadingInset: 0)

                    HStack(spacing: 8) {
                        Button("账号与同步") {
                            state.activeSettingsTab = .account
                        }
                        .buttonStyle(SubtleOutlineButtonStyle(compact: true))

                        Button("语义索引") {
                            state.activeSettingsTab = .index
                        }
                        .buttonStyle(SubtleOutlineButtonStyle(compact: true))

                        Spacer()

                        Button {
                            Task { await state.backupRemoteVaultToLocalICloud() }
                        } label: {
                            Label(state.isBackingUpVault ? "备份中…" : "备份到本机 iCloud", systemImage: "icloud.and.arrow.down")
                        }
                        .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                        .disabled(state.isBackingUpVault || !state.isOnline)
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 12)
                }
            }
        }
    }

    // MARK: - Tab: 语义索引 (Index)

    private var indexSection: some View {
        let modeLabel: String = {
            switch embedding.mode {
            case "local_bge_zh": return String(localized: "本地离线中文 BGE 向量（免费隐私）")
            case "openai_compatible": return String(localized: "OpenAI 兼容 Embedding API")
            case "disabled": return String(localized: "关闭向量（仅词法 + 图谱）")
            default: return embedding.mode
            }
        }()

        return VStack(alignment: .leading, spacing: 24) {
            SettingsPageHeader(
                title: String(localized: "语义索引"),
                subtitle: String(localized: "管理离线中文向量与知识图谱召回引擎")
            )

            if let idx = state.health?.index {
                SettingsGroup {
                    HStack(spacing: 0) {
                        SettingsMetricColumn(label: String(localized: "记忆总数"), value: "\(idx.totalDocs)", isNumeric: true)
                        verticalDivider
                        SettingsMetricColumn(label: String(localized: "已向量化"), value: "\(idx.embeddedDocs)", isNumeric: true)
                        verticalDivider
                        SettingsMetricColumn(label: String(localized: "图谱关联边"), value: "\(idx.graphEdges)", isNumeric: true)
                        verticalDivider
                        SettingsMetricColumn(
                            label: String(localized: "当前模型"),
                            value: idx.embeddingModel.components(separatedBy: "/").last ?? idx.embeddingModel
                        )
                    }
                    .padding(.vertical, 14)
                }
            }

            VStack(alignment: .leading, spacing: 8) {
                SettingsSectionLabel(String(localized: "向量引擎配置"))

                SettingsGroup {
                    VStack(alignment: .leading, spacing: 14) {
                        SettingsInlineRow(label: String(localized: "向量引擎")) {
                            NeutralMenuPicker(title: modeLabel) {
                                Button {
                                    embedding.mode = "local_bge_zh"
                                } label: {
                                    pickerItemLabel(String(localized: "本地离线中文 BGE 向量（免费隐私）"), selected: embedding.mode == "local_bge_zh")
                                }
                                Button {
                                    embedding.mode = "openai_compatible"
                                } label: {
                                    pickerItemLabel(String(localized: "OpenAI 兼容 Embedding API"), selected: embedding.mode == "openai_compatible")
                                }
                                Button {
                                    embedding.mode = "disabled"
                                } label: {
                                    pickerItemLabel(String(localized: "关闭向量（仅词法 + 图谱）"), selected: embedding.mode == "disabled")
                                }
                            }
                        }

                        if embedding.mode == "local_bge_zh" {
                            SettingsInlineRow(label: String(localized: "本地中文模型")) {
                                UnifiedFieldBox {
                                    TextField("BAAI/bge-small-zh-v1.5", text: $embedding.localModel)
                                }
                            }
                        } else if embedding.mode == "openai_compatible" {
                            SettingsInlineRow(label: "Base URL") {
                                UnifiedFieldBox {
                                    TextField("https://api.openai.com/v1", text: $embedding.apiBaseUrl)
                                }
                            }
                            SettingsInlineRow(label: String(localized: "Embedding 模型")) {
                                UnifiedFieldBox {
                                    TextField("text-embedding-3-small", text: $embedding.apiModel)
                                }
                            }
                            SettingsInlineRow(label: "API Key") {
                                UnifiedFieldBox {
                                    SecureField(
                                        embedding.hasApiKey == true ? "已保存，留空不修改" : "粘贴 Embedding API Key",
                                        text: $embedding.apiKey
                                    )
                                }
                            }
                        }
                    }
                    .padding(16)

                    SettingsRowDivider(leadingInset: 0)

                    HStack(spacing: 8) {
                        Button {
                            Task { await state.rebuildVectorIndex() }
                        } label: {
                            if state.isRebuildingIndex {
                                HStack(spacing: 6) {
                                    ProgressView().controlSize(.mini)
                                    Text("重建中…")
                                }
                            } else {
                                Label("重建索引", systemImage: "arrow.triangle.2.circlepath")
                            }
                        }
                        .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                        .disabled(state.isRebuildingIndex)

                        Spacer()

                        if isEmbeddingDirty {
                            Button("还原") {
                                syncFromConfig()
                            }
                            .buttonStyle(SubtleOutlineButtonStyle(compact: true))

                            Button("保存更改") {
                                Task { await persistConfig(embedding: embedding, silent: false) }
                            }
                            .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                        }
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 12)
                }
            }
        }
    }

    // MARK: - Tab: 账号与同步 (Account)

    private var accountSection: some View {
        VStack(alignment: .leading, spacing: 24) {
            SettingsPageHeader(
                title: String(localized: "账号与同步"),
                subtitle: String(localized: "登录同一账号，在桌面端与手机端之间自动同步对话与记忆")
            )

            VStack(alignment: .leading, spacing: 8) {
                SettingsSectionLabel(String(localized: "当前账号"))

                SettingsGroup {
                    HStack(spacing: 12) {
                        AccountAvatar(initial: state.accountInitial, size: 38, isSignedIn: state.isSignedIn)

                        VStack(alignment: .leading, spacing: 2) {
                            Text(state.isSignedIn ? (state.accountDisplayName.isEmpty ? state.accountUsername : state.accountDisplayName) : String(localized: "尚未登录"))
                                .font(.system(size: 14, weight: .semibold))
                                .foregroundStyle(Theme.textPrimary)
                            HStack(spacing: 6) {
                                StatusDot(status: state.isSignedIn ? (state.isOnline ? .ready : .warning) : .inactive)
                                Text(state.isSignedIn ? "@\(state.accountUsername) · \(state.isOnline ? "已同步" : "离线")" : "登录后即可同步对话与记忆")
                                    .font(.system(size: 12))
                                    .foregroundStyle(Theme.textSecondary)
                            }
                        }

                        Spacer()

                        if state.isSignedIn {
                            Button("修改密码") {
                                withAnimation(.easeOut(duration: 0.16)) {
                                    showPasswordForm.toggle()
                                }
                            }
                            .buttonStyle(SubtleOutlineButtonStyle(compact: true))

                            Button("退出登录") {
                                Task { await state.signOut() }
                            }
                            .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                        } else {
                            Button("登录") {
                                state.showAccountSheet = true
                            }
                            .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                        }
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 14)

                    if state.isSignedIn && showPasswordForm {
                        SettingsRowDivider(leadingInset: 0)

                        VStack(alignment: .leading, spacing: 12) {
                            SettingsInlineRow(label: String(localized: "当前密码")) {
                                UnifiedFieldBox {
                                    SecureField("输入当前密码", text: $oldPasswordDraft)
                                }
                            }
                            SettingsInlineRow(label: String(localized: "新密码")) {
                                UnifiedFieldBox {
                                    SecureField("至少 6 位", text: $newPasswordDraft)
                                }
                            }
                            HStack {
                                Text("修改后其他设备需要重新登录")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(Theme.textTertiary)
                                Spacer()
                                Button("取消") {
                                    oldPasswordDraft = ""
                                    newPasswordDraft = ""
                                    withAnimation(.easeOut(duration: 0.16)) {
                                        showPasswordForm = false
                                    }
                                }
                                .buttonStyle(SubtleOutlineButtonStyle(compact: true))

                                Button(isChangingPassword ? "修改中…" : "确认修改") {
                                    Task {
                                        isChangingPassword = true
                                        if await state.changeAccountPassword(old: oldPasswordDraft, new: newPasswordDraft) {
                                            oldPasswordDraft = ""
                                            newPasswordDraft = ""
                                            showPasswordForm = false
                                        }
                                        isChangingPassword = false
                                    }
                                }
                                .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                                .disabled(isChangingPassword || oldPasswordDraft.isEmpty || newPasswordDraft.count < 6)
                            }
                        }
                        .padding(16)
                        .background(Theme.surfaceSubtle.opacity(0.4))
                    }
                }
            }

            if state.isSignedIn {
                VStack(alignment: .leading, spacing: 8) {
                    SettingsSectionLabel(String(localized: "邀请码"))
                    InviteCodesCard()
                }
            }

            VStack(alignment: .leading, spacing: 8) {
                SettingsSectionLabel(String(localized: "备份与外部接入"))

                SettingsGroup {
                    SettingsActionRow(
                        title: String(localized: "备份记忆库到本机 iCloud"),
                        subtitle: String(localized: "将云端 Markdown 记忆库另存到本地 iCloud 目录")
                    ) {
                        HStack(spacing: 8) {
                            Button {
                                NSWorkspace.shared.open(URL(fileURLWithPath: state.localICloudVaultPath))
                            } label: {
                                Text("打开目录")
                            }
                            .buttonStyle(SubtleOutlineButtonStyle(compact: true))

                            Button {
                                Task { await state.backupRemoteVaultToLocalICloud() }
                            } label: {
                                if state.isBackingUpVault {
                                    HStack(spacing: 5) {
                                        ProgressView().controlSize(.mini)
                                        Text("备份中")
                                    }
                                } else {
                                    Text("立即备份")
                                }
                            }
                            .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                            .disabled(state.isBackingUpVault || !state.isOnline)
                        }
                    }

                    SettingsRowDivider(leadingInset: 16)

                    SettingsActionRow(
                        title: String(localized: "网页管理后台"),
                        subtitle: String(localized: "在浏览器查看服务状态、管理设备与邀请码")
                    ) {
                        Button("打开后台") {
                            state.openStatusPage()
                        }
                        .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                    }

                    SettingsRowDivider(leadingInset: 16)

                    let mcpURL = "\(state.activeBaseURL)/mcp"
                    HStack(spacing: 12) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("ChatGPT 连接器地址 (MCP)")
                                .font(.system(size: 13, weight: .medium))
                                .foregroundStyle(Theme.textPrimary)
                            Text(mcpURL)
                                .font(.system(size: 11.5, design: .monospaced))
                                .foregroundStyle(Theme.textTertiary)
                                .textSelection(.enabled)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                        Spacer()
                        Button("复制") {
                            copyToPasteboard(mcpURL, label: String(localized: "连接器地址"))
                        }
                        .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 12)
                }
            }
        }
    }

    // MARK: - Tab: 版本快照 (Snapshots)

    private var snapshotsSection: some View {
        VStack(alignment: .leading, spacing: 24) {
            SettingsPageHeader(
                title: String(localized: "版本快照"),
                subtitle: String(localized: "每次记忆变更自动生成外置 Git 快照，随时可追溯")
            )

            SettingsGroup {
                if state.gitHistory.isEmpty {
                    CalmEmptyState(
                        icon: "clock.arrow.circlepath",
                        title: String(localized: "暂无快照记录"),
                        subtitle: String(localized: "保存或写入新记忆后会自动生成外置 Git 版本快照")
                    )
                    .frame(height: 200)
                } else {
                    let visibleItems = Array(state.gitHistory.prefix(15))
                    ForEach(Array(visibleItems.enumerated()), id: \.element.id) { idx, item in
                        HStack(spacing: 12) {
                            Text(item.hash)
                                .font(.system(size: 11, weight: .medium, design: .monospaced))
                                .foregroundStyle(Theme.textSecondary)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 3)
                                .background(Theme.surfaceSubtle, in: RoundedRectangle(cornerRadius: 5, style: .continuous))

                            Text(item.message)
                                .font(.system(size: 13))
                                .foregroundStyle(Theme.textPrimary)
                                .lineLimit(1)

                            Spacer()

                            Text(String(item.date.prefix(16)))
                                .font(.system(size: 11.5).monospacedDigit())
                                .foregroundStyle(Theme.textTertiary)
                        }
                        .padding(.horizontal, 16)
                        .padding(.vertical, 12)

                        if idx < visibleItems.count - 1 {
                            SettingsRowDivider(leadingInset: 16)
                        }
                    }
                }
            }
        }
    }

    // MARK: - Tab: 关于与更新 (About)

    private var aboutSection: some View {
        @Bindable var updater = updater

        return VStack(alignment: .leading, spacing: 24) {
            SettingsPageHeader(
                title: String(localized: "关于与更新"),
                subtitle: String(localized: "从 GitHub Releases 检查新版本并自动替换重启")
            )

            SettingsGroup {
                HStack(spacing: 0) {
                    SettingsMetricColumn(label: String(localized: "当前版本"), value: "v\(updater.currentVersion)", isNumeric: true)
                    verticalDivider
                    SettingsMetricColumn(label: String(localized: "最新发布"), value: updater.latest.map { "v\($0.version)" } ?? "—", isNumeric: true)
                    verticalDivider
                    SettingsMetricColumn(
                        label: String(localized: "服务状态"),
                        value: state.isOnline ? String(localized: "已同步") : String(localized: "离线"),
                        statusDot: state.isOnline ? .ready : .warning
                    )
                }
                .padding(.vertical, 14)

                SettingsRowDivider(leadingInset: 0)

                HStack(spacing: 10) {
                    StatusDot(status: updateStatusSemantic)
                    Text(updateStatusText)
                        .font(.system(size: 12.5))
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(2)

                    Spacer()

                    Button {
                        Task { await updater.check(userInitiated: true) }
                    } label: {
                        if updater.phase == .checking {
                            HStack(spacing: 5) {
                                ProgressView().controlSize(.mini)
                                Text("检查中")
                            }
                        } else {
                            Text("检查更新")
                        }
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                    .disabled(updater.isBusy)

                    if updater.hasUpdate {
                        Button {
                            Task { await updater.downloadAndInstall() }
                        } label: {
                            Text("下载并安装 v\(updater.latest?.version ?? "")")
                        }
                        .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                        .disabled(updater.isBusy)
                    }
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 13)

                SettingsRowDivider(leadingInset: 16)

                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("启动时自动检查更新")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundStyle(Theme.textPrimary)
                        Text("每 12 小时最多自动检查一次")
                            .font(.system(size: 11.5))
                            .foregroundStyle(Theme.textTertiary)
                    }
                    Spacer()
                    Toggle("", isOn: $updater.autoCheckEnabled)
                        .labelsHidden()
                        .toggleStyle(.switch)
                        .controlSize(.small)
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 12)

                SettingsRowDivider(leadingInset: 16)

                SettingsActionRow(title: String(localized: "GitHub 发布页"), subtitle: String(localized: "查看历史版本变更日志与手动安装包")) {
                    Button("打开") {
                        NSWorkspace.shared.open(updater.latest?.pageURL ?? UpdateChecker.releasesPage)
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                }
            }

            SettingsSectionLabel(String(localized: "界面语言"))

            SettingsGroup {
                SettingsActionRow(
                    title: String(localized: "语言 / Language"),
                    subtitle: languageNeedsRelaunch
                        ? String(localized: "重启 App 后生效")
                        : String(localized: "默认跟随系统语言，可单独为本 App 指定中文或英文")
                ) {
                    HStack(spacing: 8) {
                        NeutralMenuPicker(title: appLanguage.title) {
                            ForEach(AppLanguage.allCases) { option in
                                Button {
                                    guard option != appLanguage else { return }
                                    appLanguage = option
                                    AppLanguage.preferred = option
                                    languageNeedsRelaunch = true
                                } label: {
                                    pickerItemLabel(option.title, selected: option == appLanguage)
                                }
                            }
                        }
                        .frame(width: 150)

                        if languageNeedsRelaunch {
                            Button("立即重启") { AppLanguage.relaunch() }
                                .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                        }
                    }
                }
            }
        }
    }

    private var verticalDivider: some View {
        Rectangle()
            .fill(Theme.borderSubtle)
            .frame(width: 0.5, height: 32)
    }

    private var updateStatusSemantic: SemanticStatus {
        switch updater.phase {
        case .available: return .warning
        case .upToDate: return .ready
        case .failed: return .error
        case .downloading, .installing, .checking, .idle: return .inactive
        }
    }

    private var updateStatusText: String {
        let last = updater.lastChecked.map { String(localized: "上次检查：\($0.formatted(date: .abbreviated, time: .shortened))") } ?? String(localized: "尚未检查")
        switch updater.phase {
        case .idle: return last
        case .checking: return String(localized: "正在连接 GitHub 检查更新…")
        case .upToDate: return String(localized: "已是最新版本 · \(last)")
        case .available: return String(localized: "发现新版本 v\(updater.latest?.version ?? "") · \(last)")
        case .downloading: return String(localized: "正在下载新版本安装包…")
        case .installing: return String(localized: "正在安装，App 将自动重启…")
        case .failed(let msg): return String(localized: "检查失败：\(msg)")
        }
    }
}

// MARK: - Models Page Rows

private struct ChatGPTSubscriptionRow: View {
    let oauth: ChatGPTOAuthStatusDTO?
    let provider: ProviderPresetDTO?
    let isConnected: Bool
    let isDefault: Bool
    let isStartingAuth: Bool
    let onSetDefault: () -> Void
    let onOpenConfig: () -> Void
    let onLogin: () -> Void
    let onCopyAuthLink: () -> Void
    let onOpenManualCallback: () -> Void

    @State private var isHovering = false

    private var identityText: String {
        let candidates = [oauth?.accountEmail, oauth?.accountName].compactMap { $0 }
        return candidates.first(where: { !$0.isEmpty }) ?? String(localized: "已连接")
    }

    private var statusSemantic: SemanticStatus {
        guard isConnected else { return .inactive }
        return oauth?.hasPlanUsageScope == true ? .ready : .warning
    }

    var body: some View {
        HStack(spacing: 10) {
            MonochromeRadioButton(
                isSelected: isConnected && isDefault,
                isDisabled: !isConnected || provider == nil,
                helpText: isConnected ? String(localized: "设为默认模型") : String(localized: "请先完成授权登录"),
                action: onSetDefault
            )

            if isConnected {
                Button(action: onOpenConfig) {
                    HStack(spacing: 10) {
                        Text("ChatGPT 订阅")
                            .font(.system(size: 13.5, weight: .medium))
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)

                        Text(identityText)
                            .font(.system(size: 12))
                            .foregroundStyle(Theme.textTertiary)
                            .lineLimit(1)
                            .truncationMode(.middle)

                        Spacer(minLength: 8)

                        if let model = provider?.model, !model.isEmpty {
                            Text(model)
                                .font(.system(size: 12, design: .monospaced))
                                .foregroundStyle(Theme.textSecondary)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }

                        StatusDot(status: statusSemantic)
                            .help(oauth?.hasPlanUsageScope == true ? "已授予订阅额度" : "未勾选订阅额度，请重新授权")

                        Image(systemName: "chevron.right")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(Theme.textTertiary.opacity(0.75))
                    }
                    .frame(maxWidth: .infinity, minHeight: 32)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            } else {
                HStack(spacing: 10) {
                    Text("ChatGPT 订阅")
                        .font(.system(size: 13.5, weight: .medium))
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)

                    Text("使用 Plus / Pro 订阅额度")
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.textTertiary)
                        .lineLimit(1)

                    Spacer(minLength: 8)

                    Button(action: onLogin) {
                        if isStartingAuth {
                            HStack(spacing: 5) {
                                ProgressView().controlSize(.mini)
                                Text("准备中")
                            }
                        } else {
                            Text("授权登录")
                        }
                    }
                    .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                    .disabled(isStartingAuth)

                    Menu {
                        Button("复制授权链接", action: onCopyAuthLink)
                        Button("手动粘贴回调链接…", action: onOpenManualCallback)
                    } label: {
                        Image(systemName: "ellipsis")
                            .font(.system(size: 12.5, weight: .medium))
                            .foregroundStyle(Theme.textSecondary)
                            .frame(width: 26, height: 26)
                            .contentShape(Rectangle())
                    }
                    .menuStyle(.borderlessButton)
                    .menuIndicator(.hidden)
                    .fixedSize()
                }
                .frame(maxWidth: .infinity, minHeight: 32)
            }
        }
        .padding(.leading, 12)
        .padding(.trailing, 14)
        .padding(.vertical, 10)
        .background(isConnected && isHovering ? Theme.hoverFill.opacity(0.6) : .clear)
        .onHover { isHovering = $0 }
    }
}

private struct ProviderMinimalRow: View {
    let provider: ProviderPresetDTO
    let isDefault: Bool
    let onSetDefault: () -> Void
    let onOpenEdit: () -> Void

    @State private var isHovering = false

    var body: some View {
        HStack(spacing: 10) {
            MonochromeRadioButton(
                isSelected: isDefault,
                helpText: String(localized: "设为默认模型"),
                action: onSetDefault
            )

            Button(action: onOpenEdit) {
                HStack(spacing: 10) {
                    Text(provider.name.isEmpty ? String(localized: "未命名服务商") : provider.name)
                        .font(.system(size: 13.5, weight: .medium))
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)

                    Spacer(minLength: 8)

                    if !provider.model.isEmpty {
                        Text(provider.model)
                            .font(.system(size: 12, design: .monospaced))
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }

                    if provider.hasApiKey == true {
                        StatusDot(status: .ready)
                            .help("已配置 Key \(provider.apiKeyMasked ?? "")")
                    } else {
                        Text("未配置")
                            .font(.system(size: 11.5))
                            .foregroundStyle(Theme.textTertiary)
                    }

                    Image(systemName: "chevron.right")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(Theme.textTertiary.opacity(0.75))
                }
                .frame(maxWidth: .infinity, minHeight: 30)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
        }
        .padding(.leading, 12)
        .padding(.trailing, 14)
        .padding(.vertical, 10)
        .background(isHovering ? Theme.hoverFill.opacity(0.6) : .clear)
        .onHover { isHovering = $0 }
    }
}

// MARK: - Sheet 1: ChatGPT Subscription Configuration

private struct ChatGPTSubscriptionSheet: View {
    @Environment(AppState.self) private var state
    @Environment(\.dismiss) private var dismiss

    @State private var draftProvider: ProviderPresetDTO
    let isDefault: Bool
    let onSetDefault: () -> Void
    let onPersist: (ProviderPresetDTO) -> Void
    let onTest: () -> Void
    let onCopy: (String, String) -> Void
    let onRefreshConfig: () -> Void

    @State private var showTroubleshooting: Bool
    @State private var manualCallbackURL = ""

    init(
        provider: ProviderPresetDTO,
        isDefault: Bool,
        initiallyExpandTroubleshooting: Bool,
        onSetDefault: @escaping () -> Void,
        onPersist: @escaping (ProviderPresetDTO) -> Void,
        onTest: @escaping () -> Void,
        onCopy: @escaping (String, String) -> Void,
        onRefreshConfig: @escaping () -> Void
    ) {
        _draftProvider = State(initialValue: provider)
        self.isDefault = isDefault
        _showTroubleshooting = State(initialValue: initiallyExpandTroubleshooting)
        self.onSetDefault = onSetDefault
        self.onPersist = onPersist
        self.onTest = onTest
        self.onCopy = onCopy
        self.onRefreshConfig = onRefreshConfig
    }

    private var oauth: ChatGPTOAuthStatusDTO? { state.config?.chatgptOauth }
    private var connected: Bool { oauth?.connected == true }
    private var discoveredModels: [ChatGPTModelOption] { oauth?.availableModels ?? [] }

    private var currentModelLabel: String {
        let slug = draftProvider.model.trimmingCharacters(in: .whitespacesAndNewlines)
        if let match = discoveredModels.first(where: { $0.slug == slug }) {
            return match.displayName == match.slug ? match.displayName : "\(match.displayName)  (\(match.slug))"
        }
        return slug.isEmpty ? String(localized: "选择模型") : slug
    }

    private var reasoningLabel: String {
        let effort = draftProvider.defaultReasoningEffort
        return effort == .auto ? String(localized: "自动（由模型决定）") : "\(effort.label) · \(effort.subtitle)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Sheet Header
            HStack {
                Text("ChatGPT 订阅")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(Theme.textPrimary)
                Spacer()
                Button {
                    dismiss()
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 12, weight: .semibold))
                }
                .buttonStyle(GhostIconButtonStyle(size: 26))
                .keyboardShortcut(.cancelAction)
            }
            .padding(.horizontal, 22)
            .padding(.top, 18)
            .padding(.bottom, 14)

            Rectangle().fill(Theme.borderSubtle).frame(height: 0.5)

            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    // Account Summary
                    SettingsGroup {
                        HStack(spacing: 10) {
                            StatusDot(
                                status: connected
                                    ? (oauth?.hasPlanUsageScope == true ? .ready : .warning)
                                    : .inactive,
                                size: 7
                            )
                            VStack(alignment: .leading, spacing: 2) {
                                HStack(spacing: 7) {
                                    let identity = [oauth?.accountEmail, oauth?.accountName]
                                        .compactMap { $0 }
                                        .first(where: { !$0.isEmpty }) ?? (connected ? String(localized: "已登录 ChatGPT") : String(localized: "尚未登录"))
                                    Text(identity)
                                        .font(.system(size: 13.5, weight: .semibold))
                                        .foregroundStyle(Theme.textPrimary)

                                    if connected, let plan = oauth?.planType, !plan.isEmpty {
                                        Text(plan.uppercased())
                                            .font(.system(size: 10, weight: .semibold))
                                            .foregroundStyle(Theme.textSecondary)
                                            .padding(.horizontal, 6)
                                            .padding(.vertical, 2)
                                            .background(Theme.surfaceSubtle, in: RoundedRectangle(cornerRadius: 4, style: .continuous))
                                    }
                                }

                                if connected {
                                    let refreshText = oauth?.canRefresh == true ? String(localized: "自动续期已开启") : String(localized: "令牌有效期内")
                                    let scopeText = oauth?.hasPlanUsageScope == true ? String(localized: "订阅额度已授权") : String(localized: "未勾选订阅额度")
                                    Text("\(scopeText) · \(refreshText) · \(discoveredModels.count) 个可用模型")
                                        .font(.system(size: 11.5))
                                        .foregroundStyle(Theme.textSecondary)
                                } else {
                                    Text("通过官方 Sign in with ChatGPT 授权，无需填写 API Key")
                                        .font(.system(size: 11.5))
                                        .foregroundStyle(Theme.textSecondary)
                                }
                            }
                            Spacer()
                        }
                        .padding(.horizontal, 14)
                        .padding(.vertical, 12)
                    }

                    if connected {
                        // Model Picker
                        VStack(alignment: .leading, spacing: 6) {
                            Text("当前模型")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(Theme.textSecondary)

                            NeutralMenuPicker(title: currentModelLabel, isMonospaced: false) {
                                let fallbackSlugs = ["gpt-5.4", "gpt-5.2", "gpt-5", "gpt-4.1", "gpt-4o"]
                                if !discoveredModels.isEmpty {
                                    ForEach(discoveredModels) { opt in
                                        let isCurrent = draftProvider.model.trimmingCharacters(in: .whitespacesAndNewlines) == opt.slug
                                        Button {
                                            draftProvider.model = opt.slug
                                            onPersist(draftProvider)
                                        } label: {
                                            let label = opt.displayName == opt.slug
                                                ? opt.displayName
                                                : "\(opt.displayName) (\(opt.slug))"
                                            pickerItemLabel(label, selected: isCurrent)
                                        }
                                    }
                                } else {
                                    ForEach(fallbackSlugs, id: \.self) { slug in
                                        let isCurrent = draftProvider.model.trimmingCharacters(in: .whitespacesAndNewlines) == slug
                                        Button {
                                            draftProvider.model = slug
                                            onPersist(draftProvider)
                                        } label: {
                                            pickerItemLabel(slug, selected: isCurrent)
                                        }
                                    }
                                }
                            }
                        }

                        // Default Reasoning Effort Picker
                        VStack(alignment: .leading, spacing: 6) {
                            Text("默认思考强度")
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(Theme.textSecondary)

                            NeutralMenuPicker(
                                title: draftProvider.supportsReasoningEffort ? reasoningLabel : String(localized: "当前模型不支持思考强度调节"),
                                isDisabled: !draftProvider.supportsReasoningEffort
                            ) {
                                ForEach(ReasoningEffort.allCases) { level in
                                    Button {
                                        draftProvider.reasoningEffort = level.rawValue
                                        onPersist(draftProvider)
                                    } label: {
                                        let label = level == .auto ? String(localized: "自动（由模型决定）") : "\(level.label) · \(level.subtitle)"
                                        pickerItemLabel(label, selected: draftProvider.defaultReasoningEffort == level)
                                    }
                                }
                            }
                        }

                        // Maintenance Actions
                        HStack(spacing: 8) {
                            Button(action: onTest) {
                                if state.testingProviderId == draftProvider.id {
                                    HStack(spacing: 5) {
                                        ProgressView().controlSize(.mini)
                                        Text("测试中")
                                    }
                                } else {
                                    Text("测试连通")
                                }
                            }
                            .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                            .disabled(state.testingProviderId == draftProvider.id)

                            Button {
                                Task {
                                    await state.refreshChatGPTModels()
                                    onRefreshConfig()
                                }
                            } label: {
                                if state.isRefreshingChatGPTModels {
                                    HStack(spacing: 5) {
                                        ProgressView().controlSize(.mini)
                                        Text("刷新中")
                                    }
                                } else {
                                    Text("刷新模型")
                                }
                            }
                            .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                            .disabled(state.isRefreshingChatGPTModels)

                            Button {
                                Task { await state.startChatGPTLogin(forceRegister: false, openBrowser: true) }
                            } label: {
                                Text("重新授权")
                            }
                            .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                            .disabled(state.isStartingChatGPTAuth)

                            Spacer()
                        }
                    } else {
                        Button {
                            Task { await state.startChatGPTLogin(forceRegister: false, openBrowser: true) }
                        } label: {
                            Text(state.isStartingChatGPTAuth ? "正在生成授权链接…" : "使用 ChatGPT 授权登录")
                                .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(SprucePrimaryButtonStyle())
                        .disabled(state.isStartingChatGPTAuth)
                    }

                    // Advanced & Troubleshooting Disclosure
                    DisclosureGroup(isExpanded: $showTroubleshooting) {
                        VStack(alignment: .leading, spacing: 12) {
                            HStack(spacing: 8) {
                                Button("复制授权链接") {
                                    Task {
                                        if state.chatgptAuthURL.isEmpty {
                                            await state.startChatGPTLogin(forceRegister: false, openBrowser: false)
                                        }
                                        if !state.chatgptAuthURL.isEmpty {
                                            onCopy(state.chatgptAuthURL, String(localized: "ChatGPT 授权链接"))
                                        }
                                    }
                                }
                                .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                                .disabled(state.isStartingChatGPTAuth)

                                if connected {
                                    Button("切换账号（重新注册）") {
                                        Task { await state.startChatGPTLogin(forceRegister: true, openBrowser: true) }
                                    }
                                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                                }
                            }

                            VStack(alignment: .leading, spacing: 6) {
                                Text("手动粘贴回调链接（浏览器未自动跳回时使用）")
                                    .font(.system(size: 11.5))
                                    .foregroundStyle(Theme.textTertiary)
                                HStack(spacing: 8) {
                                    UnifiedFieldBox {
                                        TextField("http://127.0.0.1:.../auth/callback?code=...", text: $manualCallbackURL)
                                    }
                                    Button("完成") {
                                        let raw = manualCallbackURL
                                        Task {
                                            await state.completeChatGPTManualCallback(raw)
                                            manualCallbackURL = ""
                                            onRefreshConfig()
                                        }
                                    }
                                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                                    .disabled(
                                        state.isCompletingChatGPTCallback
                                        || manualCallbackURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                    )
                                }
                            }

                            if connected {
                                Rectangle().fill(Theme.borderSubtle).frame(height: 0.5)
                                HStack(spacing: 14) {
                                    Button("退出登录") {
                                        Task {
                                            await state.logoutChatGPT(resetClient: false)
                                            onRefreshConfig()
                                            dismiss()
                                        }
                                    }
                                    .buttonStyle(.plain)
                                    .font(.system(size: 12, weight: .medium))
                                    .foregroundStyle(Theme.danger)

                                    Button("退出并重置客户端 ID") {
                                        Task {
                                            await state.logoutChatGPT(resetClient: true)
                                            onRefreshConfig()
                                            dismiss()
                                        }
                                    }
                                    .buttonStyle(.plain)
                                    .font(.system(size: 12, weight: .medium))
                                    .foregroundStyle(Theme.danger.opacity(0.85))
                                }
                            }
                        }
                        .padding(.top, 10)
                    } label: {
                        Text("高级与故障排查")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(Theme.textSecondary)
                    }
                    .disclosureGroupStyle(.fullLabel)
                }
                .padding(.horizontal, 22)
                .padding(.vertical, 18)
            }

            Rectangle().fill(Theme.borderSubtle).frame(height: 0.5)

            // Sheet Footer
            HStack {
                if connected {
                    if isDefault {
                        HStack(spacing: 5) {
                            StatusDot(status: .ready, size: 6)
                            Text("当前为默认模型")
                                .font(.system(size: 12))
                                .foregroundStyle(Theme.textSecondary)
                        }
                    } else {
                        Button("设为默认模型") {
                            onSetDefault()
                        }
                        .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                    }
                }

                Spacer()

                Button("完成") {
                    dismiss()
                }
                .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                .keyboardShortcut(.defaultAction)
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 14)
        }
        .frame(width: 456)
        .frame(minHeight: 360, maxHeight: 540)
        .background(Theme.canvasBg)
    }
}

// MARK: - Sheet 2: API Provider Editor

private struct ProviderEditorSheet: View {
    @Environment(AppState.self) private var state
    @Environment(\.dismiss) private var dismiss

    @State private var draft: ProviderPresetDTO
    let isCreating: Bool
    let canDelete: Bool
    let onSave: (ProviderPresetDTO) -> Void
    let onTest: (ProviderPresetDTO) -> Void
    let onDelete: (String) -> Void

    private static let protocolOptions: [(kind: String, label: String, defaultBaseUrl: String, models: [String])] = [
        ("deepseek", String(localized: "DeepSeek 官方"), "https://api.deepseek.com/v1", ["deepseek-v4-pro", "deepseek-flash"]),
        ("openai_compatible", String(localized: "OpenAI 兼容中转站"), "https://api.openai.com/v1", ["gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra", "gpt-6-luna"]),
        ("claude", String(localized: "Claude 原生 API"), "https://api.anthropic.com", ["claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-2", "claude-haiku-5-5"]),
        ("gemini", String(localized: "Gemini 原生 API"), "https://generativelanguage.googleapis.com", ["gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen", "gemini-4-argon", "gemini-3.5-flash-lite"]),
    ]

    init(
        initial: ProviderPresetDTO,
        isCreating: Bool,
        canDelete: Bool,
        onSave: @escaping (ProviderPresetDTO) -> Void,
        onTest: @escaping (ProviderPresetDTO) -> Void,
        onDelete: @escaping (String) -> Void
    ) {
        _draft = State(initialValue: initial)
        self.isCreating = isCreating
        self.canDelete = canDelete
        self.onSave = onSave
        self.onTest = onTest
        self.onDelete = onDelete
    }

    private var currentProtocol: (kind: String, label: String, defaultBaseUrl: String, models: [String]) {
        Self.protocolOptions.first(where: { $0.kind == draft.kind }) ?? Self.protocolOptions[1]
    }

    private var canSubmit: Bool {
        !draft.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !draft.model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var reasoningLabel: String {
        let effort = draft.defaultReasoningEffort
        return effort == .auto ? String(localized: "自动（由模型决定）") : "\(effort.label) · \(effort.subtitle)"
    }

    private func switchProtocol(to newKind: String) {
        let oldDefaultURL = currentProtocol.defaultBaseUrl
        let oldDefaultModels = currentProtocol.models
        draft.kind = newKind
        if let target = Self.protocolOptions.first(where: { $0.kind == newKind }) {
            let trimmedURL = draft.baseUrl.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmedURL.isEmpty || trimmedURL == oldDefaultURL {
                draft.baseUrl = target.defaultBaseUrl
            }
            let trimmedModel = draft.model.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmedModel.isEmpty || oldDefaultModels.contains(trimmedModel) {
                draft.model = target.models.first ?? draft.model
            }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            // Header
            HStack {
                Text(isCreating ? "添加服务商" : "配置服务商")
                    .font(.system(size: 16, weight: .semibold))
                    .foregroundStyle(Theme.textPrimary)
                Spacer()
                Button {
                    dismiss()
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 12, weight: .semibold))
                }
                .buttonStyle(GhostIconButtonStyle(size: 26))
                .keyboardShortcut(.cancelAction)
            }
            .padding(.horizontal, 22)
            .padding(.top, 18)
            .padding(.bottom, 14)

            Rectangle().fill(Theme.borderSubtle).frame(height: 0.5)

            // Form Body
            VStack(alignment: .leading, spacing: 14) {
                HStack(spacing: 12) {
                    formField(String(localized: "名称")) {
                        UnifiedFieldBox {
                            TextField("例如：DeepSeek 官方", text: $draft.name)
                        }
                    }

                    formField(String(localized: "协议")) {
                        NeutralMenuPicker(title: currentProtocol.label) {
                            ForEach(Self.protocolOptions, id: \.kind) { option in
                                Button {
                                    switchProtocol(to: option.kind)
                                } label: {
                                    pickerItemLabel(option.label, selected: draft.kind == option.kind)
                                }
                            }
                        }
                    }
                }

                formField("API Key") {
                    UnifiedFieldBox {
                        SecureField(
                            draft.hasApiKey == true
                                ? "已安全保存（\(draft.apiKeyMasked ?? "••••")），留空不修改"
                                : "粘贴 API Key",
                            text: $draft.apiKey
                        )
                    }
                }

                formField(String(localized: "模型")) {
                    HStack(spacing: 8) {
                        UnifiedFieldBox {
                            TextField(currentProtocol.models.first ?? String(localized: "输入模型名"), text: $draft.model)
                                .font(.system(size: 12.5, design: .monospaced))
                        }

                        Menu {
                            ForEach(currentProtocol.models, id: \.self) { modelSlug in
                                Button {
                                    draft.model = modelSlug
                                } label: {
                                    pickerItemLabel(
                                        modelSlug,
                                        selected: draft.model.trimmingCharacters(in: .whitespacesAndNewlines) == modelSlug
                                    )
                                }
                            }
                        } label: {
                            HStack(spacing: 4) {
                                Text("推荐")
                                    .font(.system(size: 12, weight: .medium))
                                Image(systemName: "chevron.down")
                                    .font(.system(size: 9.5, weight: .semibold))
                            }
                            .foregroundStyle(Theme.textSecondary)
                            .padding(.horizontal, 10)
                            .frame(height: 32)
                            .background(Theme.cardSolid, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: 8, style: .continuous)
                                    .strokeBorder(Theme.borderSubtle, lineWidth: 0.75)
                            )
                            .contentShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                        }
                        .menuStyle(.button)
                        .buttonStyle(.plain)
                        .menuIndicator(.hidden)
                        .fixedSize()
                    }
                }

                formField("Base URL") {
                    UnifiedFieldBox {
                        TextField(currentProtocol.defaultBaseUrl, text: $draft.baseUrl)
                            .font(.system(size: 12.5, design: .monospaced))
                    }
                }

                formField(String(localized: "默认思考强度")) {
                    NeutralMenuPicker(
                        title: draft.supportsReasoningEffort ? reasoningLabel : String(localized: "当前模型不支持思考强度调节"),
                        isDisabled: !draft.supportsReasoningEffort
                    ) {
                        ForEach(ReasoningEffort.allCases) { level in
                            Button {
                                draft.reasoningEffort = level.rawValue
                            } label: {
                                let label = level == .auto ? String(localized: "自动（由模型决定）") : "\(level.label) · \(level.subtitle)"
                                pickerItemLabel(label, selected: draft.defaultReasoningEffort == level)
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 18)

            Rectangle().fill(Theme.borderSubtle).frame(height: 0.5)

            // Footer
            HStack(spacing: 8) {
                if canDelete {
                    Button("删除") {
                        onDelete(draft.id)
                        dismiss()
                    }
                    .buttonStyle(.plain)
                    .font(.system(size: 12.5, weight: .medium))
                    .foregroundStyle(Theme.danger)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 5)
                }

                Button {
                    onTest(draft)
                } label: {
                    if state.testingProviderId == draft.id {
                        HStack(spacing: 5) {
                            ProgressView().controlSize(.mini)
                            Text("测试中")
                        }
                    } else {
                        Text("测试连通")
                    }
                }
                .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                .disabled(state.testingProviderId == draft.id || !canSubmit)

                Spacer()

                Button("取消") {
                    dismiss()
                }
                .buttonStyle(SubtleOutlineButtonStyle(compact: true))

                Button("保存") {
                    onSave(draft)
                    dismiss()
                }
                .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                .disabled(!canSubmit)
                .keyboardShortcut(.defaultAction)
            }
            .padding(.horizontal, 22)
            .padding(.vertical, 14)
        }
        .frame(width: 468)
        .background(Theme.canvasBg)
    }

    private func formField<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(Theme.textSecondary)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: - Shared Supporting Components

@ViewBuilder
private func pickerItemLabel(_ text: String, selected: Bool) -> some View {
    if selected {
        Label(text, systemImage: "checkmark")
    } else {
        Text(text)
    }
}

private struct SettingsInlineRow<Content: View>: View {
    let label: String
    let content: Content

    init(label: String, @ViewBuilder content: () -> Content) {
        self.label = label
        self.content = content()
    }

    var body: some View {
        HStack(spacing: 12) {
            Text(label)
                .font(.system(size: 12.5, weight: .medium))
                .foregroundStyle(Theme.textSecondary)
                .frame(width: 96, alignment: .leading)
            content
        }
    }
}

private struct SettingsActionRow<Trailing: View>: View {
    let title: String
    let subtitle: String
    let trailing: Trailing

    init(title: String, subtitle: String, @ViewBuilder trailing: () -> Trailing) {
        self.title = title
        self.subtitle = subtitle
        self.trailing = trailing()
    }

    var body: some View {
        HStack(spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(Theme.textPrimary)
                Text(subtitle)
                    .font(.system(size: 11.5))
                    .foregroundStyle(Theme.textTertiary)
                    .lineLimit(2)
            }
            Spacer(minLength: 8)
            trailing
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
    }
}

private struct SettingsMetricColumn: View {
    let label: String
    let value: String
    var isNumeric: Bool = false
    var statusDot: SemanticStatus? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label)
                .font(.system(size: 11))
                .foregroundStyle(Theme.textTertiary)
            HStack(spacing: 6) {
                if let statusDot {
                    StatusDot(status: statusDot, size: 6)
                }
                Text(value)
                    .font(.system(size: isNumeric ? 17 : 13, weight: .semibold).monospacedDigit())
                    .foregroundStyle(Theme.textPrimary)
                    .lineLimit(1)
                    .truncationMode(.tail)
            }
        }
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
