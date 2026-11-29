import SwiftUI
import UIKit
import UniformTypeIdentifiers

// MARK: - 设置根页

struct AdvisorSettings: View {
    @ObservedObject var model: AdvisorModel

    private var appVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.1.0"
    }

    var body: some View {
        List {
            connectionSummarySection

            Section {
                ForEach(SettingsTab.allCases) { tab in
                    NavigationLink(value: tab) {
                        SettingsRootRow(
                            tab: tab,
                            subtitle: subtitle(for: tab),
                            value: trailingValue(for: tab),
                            valueColor: trailingColor(for: tab)
                        )
                    }
                }
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("设置")
        .navigationDestination(for: SettingsTab.self) { tab in
            switch tab {
            case .profile:
                ProfileSettingsView(model: model)
            case .models:
                ModelsSettingsView(model: model)
            case .usage:
                APIUsageSettingsView(model: model)
            case .index:
                IndexSettingsView(model: model)
            case .account:
                AccountSyncSettingsView(model: model)
            case .snapshots:
                SnapshotsSettingsView(model: model)
            case .about:
                AboutSettingsView(model: model)
            }
        }
        .task {
            await model.refreshSettingsOverview()
        }
        .refreshable {
            await model.sync()
            await model.refreshSettingsOverview()
        }
    }

    private var connectionSummarySection: some View {
        Section {
            HStack(spacing: 12) {
                AdvisorMark(size: 36)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(model.online ? AdvisorTheme.accent : AdvisorTheme.warning)
                            .frame(width: 8, height: 8)
                        Text(model.online ? "已连接服务器" : "当前离线")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(AdvisorTheme.ink)
                        if model.syncing || model.isLoadingSettings {
                            ProgressView()
                                .controlSize(.mini)
                        }
                    }
                    Text(model.server)
                        .font(.caption.monospaced())
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Text(syncSummaryLine)
                        .font(.caption2)
                        .foregroundStyle(
                            model.failedItems.isEmpty ? AdvisorTheme.tertiaryInk : AdvisorTheme.coral
                        )
                }
                Spacer(minLength: 0)
            }
            .padding(.vertical, 4)
        }
    }

    private var syncSummaryLine: String {
        var parts: [String] = []
        if let last = model.lastSync {
            parts.append(String(localized: "上次同步 \(last.formatted(date: .abbreviated, time: .shortened))"))
        } else {
            parts.append(String(localized: "尚未同步"))
        }
        if model.pendingCount > 0 {
            parts.append(String(localized: "\(model.pendingCount) 条待传"))
        }
        if !model.failedItems.isEmpty {
            parts.append(String(localized: "\(model.failedItems.count) 条失败"))
        }
        return parts.joined(separator: " · ")
    }

    private func subtitle(for tab: SettingsTab) -> String {
        switch tab {
        case .profile:
            return String(localized: "核心自我档案、冷启动访谈与记忆迁移")
        case .models:
            return String(localized: "默认模型、订阅账号与 API 服务商")
        case .usage:
            return String(localized: "Token 消耗与按模型调用分布")
        case .index:
            return String(localized: "中文向量与知识图谱召回引擎")
        case .account:
            return String(localized: "账号、邀请码、离线同步与备份")
        case .snapshots:
            return String(localized: "外置 Git 记忆变更快照")
        case .about:
            return String(localized: "版本信息与 GitHub 发布页")
        }
    }

    private func trailingValue(for tab: SettingsTab) -> String? {
        switch tab {
        case .profile:
            return model.onboardingStatus.map { "\($0.completeness)%" }
        case .models:
            return model.activeProvider?.displayModelName
        case .usage:
            return model.serverSupportsAPIUsage ? nil : String(localized: "暂不可用")
        case .index:
            return model.health?.index.map { "\($0.embeddedDocs)/\($0.totalDocs)" }
        case .account:
            if !model.failedItems.isEmpty {
                return String(localized: "\(model.failedItems.count) 项失败")
            }
            if let username = model.accountMe?.account?.username, !username.isEmpty {
                return "@\(username)"
            }
            return model.online ? String(localized: "在线") : String(localized: "离线")
        case .snapshots:
            return model.gitHistory.isEmpty ? nil : String(localized: "\(model.gitHistory.count) 条")
        case .about:
            return "v\(appVersion)"
        }
    }

    private func trailingColor(for tab: SettingsTab) -> Color {
        if tab == .account && !model.failedItems.isEmpty {
            return AdvisorTheme.coral
        }
        if tab == .account && !model.online {
            return AdvisorTheme.warning
        }
        return AdvisorTheme.secondaryInk
    }
}

private struct SettingsRootRow: View {
    let tab: SettingsTab
    let subtitle: String
    let value: String?
    let valueColor: Color

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: tab.icon)
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(AdvisorTheme.accentInk)
                .frame(width: 28, height: 28)
                .background(AdvisorTheme.accentSoft, in: RoundedRectangle(cornerRadius: 7, style: .continuous))

            VStack(alignment: .leading, spacing: 2) {
                Text(tab.title)
                    .font(.body)
                    .foregroundStyle(AdvisorTheme.ink)
                Text(subtitle)
                    .font(.caption)
                    .foregroundStyle(AdvisorTheme.secondaryInk)
                    .lineLimit(1)
            }

            Spacer(minLength: 6)

            if let value, !value.isEmpty {
                Text(value)
                    .font(.subheadline)
                    .foregroundStyle(valueColor)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .frame(maxWidth: 120, alignment: .trailing)
            }
        }
        .padding(.vertical, 2)
    }
}

// MARK: - 1. 个人画像

private struct ProfileSettingsView: View {
    @ObservedObject var model: AdvisorModel
    @State private var showQuickProfile = false
    @State private var showMemoryImport = false
    @State private var pendingProposals: [Proposal] = []
    @State private var exportedArchiveURL: URL?

    private func presentPendingProposals() {
        guard !pendingProposals.isEmpty else { return }
        model.proposals = pendingProposals
        pendingProposals = []
    }

    var body: some View {
        Form {
            if !model.online {
                OfflineNoticeSection()
            }

            Section {
                if let status = model.onboardingStatus {
                    VStack(alignment: .leading, spacing: 10) {
                        HStack(alignment: .firstTextBaseline) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("核心自我档案完整度")
                                    .font(.headline)
                                    .foregroundStyle(AdvisorTheme.ink)
                                Text("已建立 \(status.readyCount)/\(status.totalSlots) 项核心档案 · 另有 \(status.nonCoreMemories) 篇历史记忆")
                                    .font(.caption)
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                            }
                            Spacer()
                            Text("\(status.completeness)%")
                                .font(.title3.weight(.semibold).monospacedDigit())
                                .foregroundStyle(AdvisorTheme.accentInk)
                        }

                        ProgressView(value: Double(status.completeness), total: 100)
                            .tint(AdvisorTheme.accent)
                    }
                    .padding(.vertical, 4)

                    ForEach(status.slots) { slot in
                        Button {
                            Task { _ = await model.startGuidedInterview(focusSlot: slot.id) }
                        } label: {
                            HStack(alignment: .top, spacing: 10) {
                                Image(systemName: slotIcon(slot.status))
                                    .font(.system(size: 16))
                                    .foregroundStyle(slotColor(slot.status))
                                    .padding(.top, 2)

                                VStack(alignment: .leading, spacing: 3) {
                                    HStack {
                                        Text(L(slot.title))
                                            .font(.subheadline.weight(.medium))
                                            .foregroundStyle(AdvisorTheme.ink)
                                        Spacer()
                                        Text(slotStatusLabel(slot.status))
                                            .font(.caption2.weight(.medium))
                                            .foregroundStyle(slotColor(slot.status))
                                    }
                                    Text(slot.status == "ready" && !slot.excerpt.isEmpty ? slot.excerpt : L(slot.description))
                                        .font(.caption)
                                        .foregroundStyle(AdvisorTheme.secondaryInk)
                                        .lineLimit(2)
                                        .multilineTextAlignment(.leading)
                                }
                            }
                            .padding(.vertical, 2)
                        }
                        .disabled(!model.online || model.isStartingInterview)
                    }
                } else if model.online {
                    HStack(spacing: 10) {
                        ProgressView()
                        Text("正在读取核心自我档案状态…")
                            .font(.subheadline)
                            .foregroundStyle(AdvisorTheme.secondaryInk)
                    }
                } else {
                    Text("联网后可查看 5 项核心自我档案完整度。")
                        .font(.subheadline)
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                }
            } header: {
                Text("核心自我 5 项档案")
            } footer: {
                Text("点击任意一项核心档案，即可让顾问围绕该主题开启 1 对 1 引导访谈。")
            }

            Section {
                Button {
                    showQuickProfile = true
                } label: {
                    Label("完善个人画像（3 分钟快速建档）", systemImage: "person.crop.circle.badge.plus")
                }
                .disabled(!model.online)

                Button {
                    showMemoryImport = true
                } label: {
                    Label("导入其他 Agent 记忆", systemImage: "square.and.arrow.down.on.square")
                }
                .disabled(!model.online)

                Button {
                    Task { _ = await model.startGuidedInterview(focusSlot: nil) }
                } label: {
                    HStack {
                        Label(model.isStartingInterview ? "开启中…" : "1 对 1 冷启动访谈", systemImage: "mic")
                        if model.isStartingInterview {
                            Spacer()
                            ProgressView()
                        }
                    }
                }
                .disabled(!model.online || model.isStartingInterview)
            } header: {
                Text("建档与迁移")
            } footer: {
                Text("管理你的 5 项核心自我档案、开启引导访谈或从其他 Agent 迁移记忆。")
            }

            Section("记忆库概览") {
                LabeledContent("同步状态") {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(model.online ? AdvisorTheme.accent : AdvisorTheme.warning)
                            .frame(width: 7, height: 7)
                        Text(model.online ? "已同步" : "离线")
                    }
                }
                LabeledContent("记忆篇数", value: model.health.map { "\($0.stats.total)" } ?? "—")
                LabeledContent("向量已索引", value: model.health?.index.map { "\($0.embeddedDocs)" } ?? "—")

                Button {
                    Task {
                        if let url = await model.exportVaultArchiveFile() {
                            exportedArchiveURL = url
                        }
                    }
                } label: {
                    HStack {
                        Label(model.isExportingVault ? "正在打包记忆库…" : "导出记忆库归档（ZIP）", systemImage: "square.and.arrow.up")
                        if model.isExportingVault {
                            Spacer()
                            ProgressView()
                        }
                    }
                }
                .disabled(!model.online || model.isExportingVault)
            }
        }
        .navigationTitle("个人画像")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            await model.refreshOnboardingStatus()
            await model.refreshHealthAndConfig(silent: true)
        }
        .refreshable {
            await model.refreshOnboardingStatus()
            await model.refreshHealthAndConfig(silent: true)
        }
        .sheet(isPresented: $showQuickProfile, onDismiss: presentPendingProposals) {
            QuickProfileSheet(model: model) { pendingProposals = $0 }
        }
        .sheet(isPresented: $showMemoryImport, onDismiss: presentPendingProposals) {
            MemoryImportSheet(model: model) { pendingProposals = $0 }
        }
        .sheet(isPresented: Binding(
            get: { exportedArchiveURL != nil },
            set: { if !$0 { exportedArchiveURL = nil } }
        )) {
            if let url = exportedArchiveURL {
                ActivityShareSheet(items: [url])
            }
        }
    }

    private func slotIcon(_ status: String) -> String {
        switch status {
        case "ready": return "checkmark.circle.fill"
        case "partial": return "circle.lefthalf.filled"
        default: return "circle.dashed"
        }
    }

    private func slotColor(_ status: String) -> Color {
        switch status {
        case "ready": return AdvisorTheme.accent
        case "partial": return AdvisorTheme.warning
        default: return AdvisorTheme.tertiaryInk
        }
    }

    private func slotStatusLabel(_ status: String) -> String {
        switch status {
        case "ready": return String(localized: "已建立")
        case "partial": return String(localized: "部分建立")
        default: return String(localized: "待补充")
        }
    }
}

// MARK: - 3 分钟快速建档 Sheet

private struct QuickProfileSheet: View {
    @ObservedObject var model: AdvisorModel
    var onProposals: (([Proposal]) -> Void)? = nil
    @Environment(\.dismiss) private var dismiss

    @State private var step = 0
    @State private var preferredName = ""
    @State private var lifeStage = ""
    @State private var currentFocus = ""
    @State private var selectedValues: [String] = []
    @State private var valuesNote = ""
    @State private var boundariesText = ""
    @State private var patternsText = ""
    @State private var goalsText = ""
    @State private var advisorStyle = "balanced"
    @State private var advisorStyleNote = ""

    private let valuePresets = [
        String(localized: "自主权"), String(localized: "健康"), String(localized: "长期成长"), String(localized: "真实"),
        String(localized: "财务安全"), String(localized: "自由"), String(localized: "深度关系"), String(localized: "创造力"),
        String(localized: "家庭"), String(localized: "平静"), String(localized: "掌控感"), String(localized: "影响力"),
    ]

    private var styleOptions: [AdvisorStyleOptionDTO] {
        model.onboardingStatus?.advisorStyles ?? [
            AdvisorStyleOptionDTO(id: "direct_critic", label: String(localized: "直率泼冷水"), description: String(localized: "少客套，直接指出盲区、自欺与隐性代价，给我清醒的反方视角。")),
            AdvisorStyleOptionDTO(id: "balanced", label: String(localized: "理性均衡"), description: String(localized: "先接住真实感受，再冷静拆解事实、利弊与反方观点，保持克制清醒。")),
            AdvisorStyleOptionDTO(id: "warm_gentle", label: String(localized: "温和陪伴"), description: String(localized: "语气更温和细腻、循序渐进，在尊重情绪节奏的前提下温和提醒风险。")),
        ]
    }

    private var hasAnyInput: Bool {
        !preferredName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !lifeStage.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !currentFocus.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !selectedValues.isEmpty
            || !valuesNote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !boundariesText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !patternsText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !goalsText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            || !advisorStyleNote.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func buildPayload(commit: Bool) -> QuickProfilePayload {
        QuickProfilePayload(
            preferredName: preferredName,
            lifeStage: lifeStage,
            currentFocus: currentFocus,
            coreValues: selectedValues,
            valuesNote: valuesNote,
            boundaries: boundariesText,
            patterns: patternsText,
            goals: goalsText,
            advisorStyle: advisorStyle,
            advisorStyleNote: advisorStyleNote,
            commit: commit
        )
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("步骤", selection: $step) {
                        Text("1. 基本").tag(0)
                        Text("2. 价值观").tag(1)
                        Text("3. 模式").tag(2)
                        Text("4. 风格").tag(3)
                    }
                    .pickerStyle(.segmented)
                }

                switch step {
                case 0:
                    Section("希望顾问怎么称呼你？") {
                        TextField("例如：阿明 / Sakura", text: $preferredName)
                    }
                    Section("当前职业、角色或人生阶段") {
                        TextField("例如：产品经理第 5 年，思考是否转独立开发", text: $lifeStage)
                    }
                    Section("最近最占精力的重心（选填）") {
                        TextEditor(text: $currentFocus)
                            .frame(minHeight: 90)
                    }
                case 1:
                    Section("做重要选择时最看重的价值观（可多选）") {
                        LazyVGrid(columns: [GridItem(.adaptive(minimum: 84), spacing: 8)], spacing: 8) {
                            ForEach(valuePresets, id: \.self) { val in
                                let isSelected = selectedValues.contains(val)
                                Button {
                                    if isSelected {
                                        selectedValues.removeAll { $0 == val }
                                    } else {
                                        selectedValues.append(val)
                                    }
                                } label: {
                                    Text(val)
                                        .font(.caption.weight(isSelected ? .semibold : .regular))
                                        .foregroundStyle(isSelected ? AdvisorTheme.accentInk : AdvisorTheme.secondaryInk)
                                        .frame(maxWidth: .infinity)
                                        .padding(.vertical, 7)
                                        .background(
                                            isSelected ? AdvisorTheme.accentSoft : AdvisorTheme.chipFill,
                                            in: Capsule()
                                        )
                                        .overlay(
                                            Capsule().strokeBorder(
                                                isSelected ? AdvisorTheme.accent : AdvisorTheme.subtleBorder,
                                                lineWidth: isSelected ? 1 : 0.6
                                            )
                                        )
                                }
                                .buttonStyle(.plain)
                            }
                        }
                        .padding(.vertical, 4)
                    }
                    Section("价值观补充说明（选填）") {
                        TextEditor(text: $valuesNote)
                            .frame(minHeight: 70)
                    }
                    Section("明确拒绝的红线与底线") {
                        TextEditor(text: $boundariesText)
                            .frame(minHeight: 80)
                    }
                case 2:
                    Section("情绪与决策惯性（高压/犹豫时常见反应）") {
                        TextEditor(text: $patternsText)
                            .frame(minHeight: 95)
                    }
                    Section("未来 6～12 个月的目标或课题") {
                        TextEditor(text: $goalsText)
                            .frame(minHeight: 95)
                    }
                default:
                    Section("希望顾问平时怎么和你说话？") {
                        ForEach(styleOptions) { opt in
                            Button {
                                advisorStyle = opt.id
                            } label: {
                                HStack(alignment: .top, spacing: 10) {
                                    Image(systemName: advisorStyle == opt.id ? "largecircle.fill.circle" : "circle")
                                        .foregroundStyle(advisorStyle == opt.id ? AdvisorTheme.accent : AdvisorTheme.tertiaryInk)
                                        .padding(.top, 2)
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(L(opt.label))
                                            .font(.subheadline.weight(.semibold))
                                            .foregroundStyle(AdvisorTheme.ink)
                                        Text(L(opt.description))
                                            .font(.caption)
                                            .foregroundStyle(AdvisorTheme.secondaryInk)
                                    }
                                }
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    Section("其他沟通约定（选填）") {
                        TextField("例如：先说核心判断，不要灌鸡汤", text: $advisorStyleNote)
                    }
                    Section {
                        Button("预览 Diff 后确认") {
                            Task {
                                if await model.submitQuickProfile(
                                    buildPayload(commit: false),
                                    commit: false,
                                    onProposals: onProposals
                                ) {
                                    dismiss()
                                }
                            }
                        }
                        .disabled(!hasAnyInput || model.isSubmittingQuickProfile || !model.online)

                        Button {
                            Task {
                                if await model.submitQuickProfile(buildPayload(commit: true), commit: true) {
                                    dismiss()
                                }
                            }
                        } label: {
                            HStack {
                                Text(model.isSubmittingQuickProfile ? "建档中…" : "确认建档并写入")
                                    .fontWeight(.semibold)
                                if model.isSubmittingQuickProfile {
                                    Spacer()
                                    ProgressView()
                                }
                            }
                        }
                        .disabled(!hasAnyInput || model.isSubmittingQuickProfile || !model.online)
                    } footer: {
                        Text("填完自动生成纯 Markdown 核心档案，已有内容会安全融合，不会直接覆盖。")
                    }
                }
            }
            .navigationTitle("快速建立核心自我")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("关闭") { dismiss() }
                        .disabled(model.isSubmittingQuickProfile)
                }
                ToolbarItem(placement: .confirmationAction) {
                    if step < 3 {
                        Button("下一步") { step += 1 }
                    }
                }
            }
            .settingsSheetAlerts(model)
        }
    }
}

// MARK: - 跨 Agent 记忆导入 Sheet

private enum ImportChannel: String, CaseIterable, Identifiable {
    case paste = "粘贴 AI 记忆"
    case officialExport = "官方导出"
    case genericJson = "通用 JSON"
    var id: String { rawValue }

    /// 界面显示名（rawValue 是稳定标识，不随语言变化）。
    var title: String {
        switch self {
        case .paste: return String(localized: "粘贴 AI 记忆")
        case .officialExport: return String(localized: "官方导出")
        case .genericJson: return String(localized: "通用 JSON")
        }
    }
}

private struct StagedImportFile: Identifiable {
    let id = UUID()
    let name: String
    let data: Data

    var sizeText: String {
        ByteCountFormatter.string(fromByteCount: Int64(data.count), countStyle: .file)
    }
}

private struct MemoryImportSheet: View {
    @ObservedObject var model: AdvisorModel
    var onProposals: (([Proposal]) -> Void)? = nil
    @Environment(\.dismiss) private var dismiss

    @State private var channel: ImportChannel = .paste
    @State private var selectedPromptIdx = 0
    @State private var copiedPrompt = false
    @State private var pastedText = ""
    @State private var genericJsonText = ""
    @State private var stagedFiles: [StagedImportFile] = []
    @State private var showFileImporter = false
    @State private var parseError: String?

    @State private var previewResult: ImportPreviewResponseDTO?
    @State private var editableItems: [ImportChunkDTO] = []

    private var promptTemplates: [ImportPromptTemplateDTO] {
        if !model.importPromptTemplates.isEmpty {
            return model.importPromptTemplates
        }
        return [
            ImportPromptTemplateDTO(
                id: "universal_full",
                title: String(localized: "完整画像迁移提示词（全平台通用）"),
                subtitle: String(localized: "适用于 ChatGPT、Claude、Gemini、DeepSeek、豆包等任意对话 AI"),
                prompt: String(localized: "请把我过去与你对话里、以及你「记忆/自定义指令」中记住的关于我的一切重要信息，整理成一份简洁客观的 Markdown 个人档案，按以下 6 项输出（无记录写暂无，严禁编造）：1. 我是谁与当下阶段 2. 核心价值观与红线底线 3. 性格、情绪与决策模式 4. 重要人物与关系 5. 关键经历与过往决策 6. 当下课题与目标。请勿包含密码或绝密凭据。")
            ),
        ]
    }

    private var activePrompt: ImportPromptTemplateDTO {
        promptTemplates[min(selectedPromptIdx, max(0, promptTemplates.count - 1))]
    }

    private var selectedItems: [ImportChunkDTO] {
        editableItems.filter(\.selected)
    }

    private var selectedChars: Int {
        selectedItems.reduce(0) { $0 + $1.charCount }
    }

    private var canPreview: Bool {
        switch channel {
        case .paste:
            return !pastedText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        case .officialExport:
            return !stagedFiles.isEmpty
        case .genericJson:
            return !stagedFiles.isEmpty || !genericJsonText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
    }

    private var allowedContentTypes: [UTType] {
        switch channel {
        case .officialExport:
            return [.json, .zip]
        default:
            var types: [UTType] = [.json, .zip, .plainText]
            if let md = UTType(filenameExtension: "md") { types.append(md) }
            return types
        }
    }

    var body: some View {
        NavigationStack {
            Group {
                if let preview = previewResult {
                    previewPhase(preview)
                } else {
                    inputPhase
                }
            }
            .navigationTitle("导入其他 Agent 记忆")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    if previewResult != nil {
                        Button("重选素材") {
                            previewResult = nil
                            editableItems = []
                        }
                        .disabled(model.isExtractingImport)
                    } else {
                        Button("关闭") { dismiss() }
                            .disabled(model.isPreviewingImport)
                    }
                }
            }
            .task {
                await model.ensureImportPromptsLoaded()
            }
            .fileImporter(
                isPresented: $showFileImporter,
                allowedContentTypes: allowedContentTypes,
                allowsMultipleSelection: true
            ) { result in
                handleFileSelection(result)
            }
            .settingsSheetAlerts(model)
        }
    }

    private var inputPhase: some View {
        Form {
            Section {
                Picker("导入方式", selection: $channel) {
                    ForEach(ImportChannel.allCases) { item in
                        Text(item.title).tag(item)
                    }
                }
                .pickerStyle(.segmented)
            }

            switch channel {
            case .paste:
                Section {
                    if promptTemplates.count > 1 {
                        Picker("提示词模板", selection: $selectedPromptIdx) {
                            ForEach(Array(promptTemplates.enumerated()), id: \.offset) { idx, tpl in
                                Text(idx == 0 ? String(localized: "完整版") : (idx == 1 ? String(localized: "精简版") : tpl.title)).tag(idx)
                            }
                        }
                        .pickerStyle(.segmented)
                    }
                    Text(activePrompt.prompt)
                        .font(.caption)
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                        .lineLimit(5)
                    Button {
                        UIPasteboard.general.string = activePrompt.prompt
                        copiedPrompt = true
                        Task {
                            try? await Task.sleep(for: .seconds(2))
                            copiedPrompt = false
                        }
                    } label: {
                        Label(copiedPrompt ? "已复制提示词" : "复制提示词发给旧 AI", systemImage: copiedPrompt ? "checkmark" : "doc.on.doc")
                    }
                } header: {
                    Text("步骤 1：复制提取提示词")
                } footer: {
                    Text(activePrompt.subtitle)
                }

                Section {
                    TextEditor(text: $pastedText)
                        .frame(minHeight: 160)
                    Button("从剪贴板粘贴") {
                        if let text = UIPasteboard.general.string {
                            pastedText = text
                        }
                    }
                } header: {
                    Text("步骤 2：粘贴旧 AI 回复或个人档案")
                }

            case .officialExport:
                Section("选择官方导出文件") {
                    Text("ChatGPT：设置 → 数据控制 → 导出数据（.zip 或 conversations.json）\nClaude：设置 → 隐私 → 导出数据（.zip 或 memories.json）")
                        .font(.caption)
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                    Button {
                        showFileImporter = true
                    } label: {
                        Label("从「文件」选择 .zip / .json…", systemImage: "folder")
                    }
                }
                stagedFilesSection

            case .genericJson:
                Section("选择记忆文件或粘贴 JSON") {
                    Text("兼容 Mem0、Portable AI Memory (PAM)、Letta / MemGPT、通用 JSON 数组及 .md / .txt 文件。")
                        .font(.caption)
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                    Button {
                        showFileImporter = true
                    } label: {
                        Label("从「文件」选择记忆文件…", systemImage: "folder")
                    }
                }
                stagedFilesSection
                Section("或直接粘贴 JSON 内容（选填）") {
                    TextEditor(text: $genericJsonText)
                        .font(.footnote.monospaced())
                        .frame(minHeight: 110)
                }
            }

            if let parseError {
                Section {
                    Label(parseError, systemImage: "exclamationmark.triangle.fill")
                        .font(.footnote)
                        .foregroundStyle(AdvisorTheme.coral)
                }
            }

            Section {
                Button {
                    Task { await runPreview() }
                } label: {
                    HStack {
                        Label(model.isPreviewingImport ? "解析中…" : "解析并预览内容", systemImage: "magnifyingglass")
                            .fontWeight(.semibold)
                        if model.isPreviewingImport {
                            Spacer()
                            ProgressView()
                        }
                    }
                }
                .disabled(!canPreview || model.isPreviewingImport || !model.online)
            } footer: {
                Text("第一步先做解析与个人相关性筛选（不消耗大模型额度），确认后再由大模型提炼为记忆提案。")
            }
        }
    }

    @ViewBuilder
    private var stagedFilesSection: some View {
        if !stagedFiles.isEmpty {
            Section("已选文件（\(stagedFiles.count)）") {
                ForEach(stagedFiles) { file in
                    HStack {
                        Label(file.name, systemImage: "doc")
                            .lineLimit(1)
                        Spacer()
                        Text(file.sizeText)
                            .font(.caption.monospacedDigit())
                            .foregroundStyle(AdvisorTheme.secondaryInk)
                    }
                    .swipeActions {
                        Button("移除", role: .destructive) {
                            stagedFiles.removeAll { $0.id == file.id }
                        }
                    }
                }
                Button("清空已选文件", role: .destructive) {
                    stagedFiles.removeAll()
                }
            }
        }
    }

    private func previewPhase(_ preview: ImportPreviewResponseDTO) -> some View {
        List {
            Section {
                VStack(alignment: .leading, spacing: 6) {
                    Text(preview.detectedLabel)
                        .font(.caption.weight(.semibold))
                        .foregroundStyle(AdvisorTheme.accentInk)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(AdvisorTheme.accentSoft, in: Capsule())
                    Text(preview.summary)
                        .font(.subheadline)
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                    ForEach(preview.warnings, id: \.self) { warn in
                        Label(warn, systemImage: "info.circle")
                            .font(.caption)
                            .foregroundStyle(AdvisorTheme.warning)
                    }
                }
                .padding(.vertical, 2)

                HStack(spacing: 10) {
                    Button("仅选推荐") {
                        for idx in editableItems.indices {
                            editableItems[idx].selected = editableItems[idx].recommended
                        }
                    }
                    Button("全选") {
                        for idx in editableItems.indices { editableItems[idx].selected = true }
                    }
                    Button("全不选") {
                        for idx in editableItems.indices { editableItems[idx].selected = false }
                    }
                }
                .font(.caption)
                .buttonStyle(.bordered)
            }

            Section("候选片段（已选 \(selectedItems.count)/\(editableItems.count) · 约 \(selectedChars) 字）") {
                ForEach($editableItems) { $chunk in
                    Button {
                        chunk.selected.toggle()
                    } label: {
                        HStack(alignment: .top, spacing: 10) {
                            Image(systemName: chunk.selected ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(chunk.selected ? AdvisorTheme.accent : AdvisorTheme.tertiaryInk)
                                .padding(.top, 2)
                            VStack(alignment: .leading, spacing: 4) {
                                HStack(spacing: 6) {
                                    Text(chunk.title)
                                        .font(.subheadline.weight(.medium))
                                        .foregroundStyle(AdvisorTheme.ink)
                                        .lineLimit(1)
                                    if chunk.recommended {
                                        Text("推荐")
                                            .font(.caption2.weight(.semibold))
                                            .foregroundStyle(AdvisorTheme.accentInk)
                                            .padding(.horizontal, 6)
                                            .padding(.vertical, 1)
                                            .background(AdvisorTheme.accentSoft, in: Capsule())
                                    }
                                    Spacer()
                                    Text("\(chunk.charCount) 字")
                                        .font(.caption2.monospacedDigit())
                                        .foregroundStyle(AdvisorTheme.tertiaryInk)
                                }
                                Text(chunk.preview)
                                    .font(.caption)
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                                    .lineLimit(2)
                            }
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }

            Section {
                Button {
                    Task {
                        if await model.extractAgentImport(
                            items: selectedItems,
                            sourceLabel: preview.detectedLabel,
                            onProposals: onProposals
                        ) {
                            dismiss()
                        }
                    }
                } label: {
                    HStack {
                        Label(
                            model.isExtractingImport ? "大模型提炼去重中…" : "提炼为记忆提案（\(selectedItems.count)）",
                            systemImage: "sparkles"
                        )
                        .fontWeight(.semibold)
                        if model.isExtractingImport {
                            Spacer()
                            ProgressView()
                        }
                    }
                }
                .disabled(selectedItems.isEmpty || model.isExtractingImport || !model.online)
            }
        }
        .listStyle(.insetGrouped)
    }

    private func handleFileSelection(_ result: Result<[URL], Error>) {
        parseError = nil
        switch result {
        case .failure(let err):
            parseError = String(localized: "选择文件失败：\(err.localizedDescription)")
        case .success(let urls):
            for url in urls {
                let accessed = url.startAccessingSecurityScopedResource()
                defer { if accessed { url.stopAccessingSecurityScopedResource() } }
                do {
                    let data = try Data(contentsOf: url)
                    if data.count > 25 * 1024 * 1024 {
                        parseError = String(localized: "\(url.lastPathComponent) 超过 25MB，请先解压后选择核心 JSON 文件。")
                        continue
                    }
                    if !stagedFiles.contains(where: { $0.name == url.lastPathComponent && $0.data.count == data.count }) {
                        stagedFiles.append(StagedImportFile(name: url.lastPathComponent, data: data))
                    }
                } catch {
                    parseError = String(localized: "无法读取 \(url.lastPathComponent)：\(error.localizedDescription)")
                }
            }
        }
    }

    private func runPreview() async {
        parseError = nil
        let rawText: String
        let filesToSend: [(name: String, data: Data)]
        let hint: String

        switch channel {
        case .paste:
            rawText = pastedText
            filesToSend = []
            hint = "prompt_paste"
        case .officialExport:
            rawText = ""
            filesToSend = stagedFiles.map { ($0.name, $0.data) }
            hint = "official_export"
        case .genericJson:
            rawText = genericJsonText
            filesToSend = stagedFiles.map { ($0.name, $0.data) }
            hint = "generic_json"
        }

        do {
            let res = try await model.previewAgentImport(rawText: rawText, files: filesToSend, sourceHint: hint)
            if res.items.isEmpty {
                parseError = res.warnings.first ?? res.summary
                return
            }
            previewResult = res
            editableItems = res.items
        } catch {
            parseError = String(localized: "解析失败：\(error.localizedDescription)")
        }
    }
}

// MARK: - 2. 大模型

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

private struct ModelsSettingsView: View {
    @ObservedObject var model: AdvisorModel
    @Environment(\.openURL) private var openURL

    @State private var providers: [ProviderPresetDTO] = []
    @State private var activeProviderId = ""
    @State private var publicBaseUrl = ""
    @State private var embedding = EmbeddingConfigDTO(
        mode: "local_bge_zh",
        localModel: "BAAI/bge-small-zh-v1.5",
        apiBaseUrl: "https://api.openai.com/v1",
        apiKey: "",
        apiModel: "text-embedding-3-small"
    )

    @State private var showChatGPTSheet = false
    @State private var providerSheetTarget: ProviderSheetTarget?
    @State private var showManualCallback = false
    @State private var manualCallbackURL = ""

    private var chatgptProvider: ProviderPresetDTO? {
        providers.first(where: { $0.kind == "chatgpt_oauth" })
    }

    private var chatgptProviderFallback: ProviderPresetDTO {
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

    private func syncFromConfig() {
        guard let cfg = model.config else { return }
        providers = cfg.providers
        activeProviderId = cfg.activeProviderId
        publicBaseUrl = cfg.publicBaseUrl
        embedding = cfg.embedding
    }

    private func persistConfig(
        providers nextProviders: [ProviderPresetDTO]? = nil,
        activeProviderId nextActiveId: String? = nil,
        silent: Bool = false
    ) async {
        let ok = await model.saveConfig(
            providers: nextProviders ?? providers,
            activeProviderId: nextActiveId ?? activeProviderId,
            embedding: embedding,
            publicBaseUrl: publicBaseUrl,
            silentSuccess: silent
        )
        if ok { syncFromConfig() }
    }

    var body: some View {
        let oauth = model.config?.chatgptOauth
        let isGPTConnected = oauth?.connected == true
        let isGPTDefault = chatgptProvider.map { activeProviderId == $0.id } ?? false

        Form {
            if !model.online {
                OfflineNoticeSection()
            }

            Section {
                HStack(spacing: 12) {
                    Button {
                        guard isGPTConnected, let pid = chatgptProvider?.id else { return }
                        activeProviderId = pid
                        Task { await persistConfig(activeProviderId: pid, silent: false) }
                    } label: {
                        Image(systemName: isGPTConnected && isGPTDefault ? "largecircle.fill.circle" : "circle")
                            .font(.system(size: 18))
                            .foregroundStyle(
                                isGPTConnected && isGPTDefault ? AdvisorTheme.accent : AdvisorTheme.tertiaryInk
                            )
                    }
                    .buttonStyle(.plain)
                    .disabled(!isGPTConnected || chatgptProvider == nil || !model.online)
                    .accessibilityLabel("设 ChatGPT 订阅为默认模型")

                    Button {
                        showChatGPTSheet = true
                    } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 3) {
                                Text("ChatGPT 订阅")
                                    .font(.body.weight(.medium))
                                    .foregroundStyle(AdvisorTheme.ink)
                                if isGPTConnected {
                                    let identity = [oauth?.accountEmail, oauth?.accountName]
                                        .compactMap { $0 }
                                        .first(where: { !$0.isEmpty }) ?? String(localized: "已连接")
                                    Text(identity)
                                        .font(.caption)
                                        .foregroundStyle(AdvisorTheme.secondaryInk)
                                        .lineLimit(1)
                                } else {
                                    Text("使用 Plus / Pro 订阅额度")
                                        .font(.caption)
                                        .foregroundStyle(AdvisorTheme.secondaryInk)
                                }
                            }
                            Spacer()
                            if isGPTConnected {
                                if let m = chatgptProvider?.model, !m.isEmpty {
                                    Text(m)
                                        .font(.caption.monospaced())
                                        .foregroundStyle(AdvisorTheme.secondaryInk)
                                        .lineLimit(1)
                                }
                                Circle()
                                    .fill(oauth?.hasPlanUsageScope == true ? AdvisorTheme.accent : AdvisorTheme.warning)
                                    .frame(width: 8, height: 8)
                            } else {
                                Text("未授权")
                                    .font(.caption)
                                    .foregroundStyle(AdvisorTheme.tertiaryInk)
                            }
                            Image(systemName: "chevron.right")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(AdvisorTheme.tertiaryInk)
                        }
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }

                if !isGPTConnected {
                    Button {
                        Task {
                            if let url = await model.startChatGPTAuth(forceRegister: false) {
                                showManualCallback = true
                                openURL(url)
                            }
                        }
                    } label: {
                        HStack {
                            Label(
                                model.isStartingChatGPTAuth ? "正在生成授权链接…" : "在 Safari 中授权登录",
                                systemImage: "safari"
                            )
                            if model.isStartingChatGPTAuth {
                                Spacer()
                                ProgressView()
                            }
                        }
                    }
                    .disabled(!model.online || model.isStartingChatGPTAuth)

                    Button {
                        showManualCallback.toggle()
                    } label: {
                        Label(
                            showManualCallback ? "收起回调链接输入" : "手动粘贴回调链接…",
                            systemImage: "link"
                        )
                    }
                    .disabled(!model.online)
                }

                if showManualCallback && !isGPTConnected {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("在 Safari 完成登录并同意权限后，地址栏会跳转到 http://127.0.0.1:.../auth/callback?...（页面提示无法连接属正常现象），复制地址栏完整链接粘贴到下方即可完成授权。")
                            .font(.caption)
                            .foregroundStyle(AdvisorTheme.secondaryInk)

                        TextField("粘贴回调地址 http://127.0.0.1:.../auth/callback?code=...", text: $manualCallbackURL)
                            .font(.footnote.monospaced())
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .keyboardType(.URL)

                        HStack(spacing: 10) {
                            Button("从剪贴板粘贴") {
                                if let text = UIPasteboard.general.string {
                                    manualCallbackURL = text
                                }
                            }
                            .buttonStyle(.bordered)
                            .font(.caption)

                            if !model.chatgptAuthURL.isEmpty {
                                Button("复制授权链接") {
                                    UIPasteboard.general.string = model.chatgptAuthURL
                                    model.notice = String(localized: "已复制 ChatGPT 授权链接。")
                                }
                                .buttonStyle(.bordered)
                                .font(.caption)
                            }

                            Spacer()

                            Button {
                                let raw = manualCallbackURL
                                Task {
                                    if await model.completeChatGPTManualCallback(raw) {
                                        manualCallbackURL = ""
                                        showManualCallback = false
                                        syncFromConfig()
                                    }
                                }
                            } label: {
                                if model.isCompletingChatGPTCallback {
                                    ProgressView().controlSize(.small)
                                } else {
                                    Text("完成授权")
                                }
                            }
                            .buttonStyle(.borderedProminent)
                            .font(.caption)
                            .disabled(
                                model.isCompletingChatGPTCallback
                                    || manualCallbackURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                    || !model.online
                            )
                        }
                    }
                    .padding(.vertical, 4)
                }
            } header: {
                Text("订阅账号")
            }

            Section {
                if apiProviders.isEmpty {
                    Text(model.config == nil && model.online ? "正在加载模型配置…" : "暂无 API 服务商，点击右上角「+」添加。")
                        .font(.subheadline)
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                } else {
                    ForEach(apiProviders) { provider in
                        HStack(spacing: 12) {
                            Button {
                                activeProviderId = provider.id
                                Task { await persistConfig(activeProviderId: provider.id, silent: false) }
                            } label: {
                                Image(systemName: activeProviderId == provider.id ? "largecircle.fill.circle" : "circle")
                                    .font(.system(size: 18))
                                    .foregroundStyle(
                                        activeProviderId == provider.id ? AdvisorTheme.accent : AdvisorTheme.tertiaryInk
                                    )
                            }
                            .buttonStyle(.plain)
                            .disabled(!model.online || model.isSavingConfig)
                            .accessibilityLabel("设 \(provider.name) 为默认模型")

                            Button {
                                providerSheetTarget = .edit(provider)
                            } label: {
                                HStack {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(provider.name.isEmpty ? String(localized: "未命名服务商") : provider.name)
                                            .font(.body.weight(.medium))
                                            .foregroundStyle(AdvisorTheme.ink)
                                        if !provider.model.isEmpty {
                                            Text(provider.model)
                                                .font(.caption.monospaced())
                                                .foregroundStyle(AdvisorTheme.secondaryInk)
                                                .lineLimit(1)
                                        }
                                    }
                                    Spacer()
                                    if provider.hasApiKey == true {
                                        Circle()
                                            .fill(AdvisorTheme.accent)
                                            .frame(width: 8, height: 8)
                                    } else {
                                        Text("未配置")
                                            .font(.caption)
                                            .foregroundStyle(AdvisorTheme.tertiaryInk)
                                    }
                                    Image(systemName: "chevron.right")
                                        .font(.caption.weight(.semibold))
                                        .foregroundStyle(AdvisorTheme.tertiaryInk)
                                }
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            } header: {
                Text("API 服务商")
            } footer: {
                Text("点击左侧圆点切换默认模型，点击服务商行配置详情与测试连通。")
            }
        }
        .navigationTitle("大模型")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("添加", systemImage: "plus") {
                    providerSheetTarget = .create
                }
                .disabled(!model.online)
            }
        }
        .onAppear { syncFromConfig() }
        .onChange(of: model.config?.activeProviderId) { _, _ in syncFromConfig() }
        .onChange(of: model.config?.chatgptOauth?.updatedAt) { _, _ in syncFromConfig() }
        .task {
            await model.refreshHealthAndConfig(silent: true)
            syncFromConfig()
        }
        .refreshable {
            await model.refreshHealthAndConfig(silent: false)
            syncFromConfig()
        }
        .sheet(isPresented: $showChatGPTSheet) {
            ChatGPTSubscriptionSheet(
                model: model,
                provider: chatgptProviderFallback,
                isDefault: isGPTDefault,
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
                        await model.testProvider(pid)
                    }
                },
                onRefreshConfig: syncFromConfig
            )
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
                model: model,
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
                    Task { await persistConfig(providers: updated, silent: false) }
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
                        await model.testProvider(draft.id)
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
                    Task { await persistConfig(providers: updated, activeProviderId: nextActive, silent: false) }
                }
            )
        }
    }
}

// MARK: - ChatGPT 订阅详情 Sheet

private struct ChatGPTSubscriptionSheet: View {
    @ObservedObject var model: AdvisorModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL

    @State private var draftProvider: ProviderPresetDTO
    let isDefault: Bool
    let onSetDefault: () -> Void
    let onPersist: (ProviderPresetDTO) -> Void
    let onTest: () -> Void
    let onRefreshConfig: () -> Void

    @State private var showTroubleshooting = false
    @State private var manualCallbackURL = ""

    init(
        model: AdvisorModel,
        provider: ProviderPresetDTO,
        isDefault: Bool,
        onSetDefault: @escaping () -> Void,
        onPersist: @escaping (ProviderPresetDTO) -> Void,
        onTest: @escaping () -> Void,
        onRefreshConfig: @escaping () -> Void
    ) {
        self.model = model
        _draftProvider = State(initialValue: provider)
        self.isDefault = isDefault
        self.onSetDefault = onSetDefault
        self.onPersist = onPersist
        self.onTest = onTest
        self.onRefreshConfig = onRefreshConfig
    }

    private var oauth: ChatGPTOAuthStatusDTO? { model.config?.chatgptOauth }
    private var connected: Bool { oauth?.connected == true }
    private var discoveredModels: [ChatGPTModelOption] { oauth?.availableModels ?? [] }

    private var modelOptions: [(slug: String, label: String)] {
        if !discoveredModels.isEmpty {
            return discoveredModels.map { opt in
                let label = opt.displayName == opt.slug ? opt.displayName : "\(opt.displayName) (\(opt.slug))"
                return (opt.slug, label)
            }
        }
        return ["gpt-5.4", "gpt-5.2", "gpt-5", "gpt-4.1", "gpt-4o"].map { ($0, $0) }
    }

    var body: some View {
        NavigationStack {
            Form {
                Section("账号状态") {
                    HStack(spacing: 10) {
                        Circle()
                            .fill(
                                connected
                                    ? (oauth?.hasPlanUsageScope == true ? AdvisorTheme.accent : AdvisorTheme.warning)
                                    : AdvisorTheme.tertiaryInk
                            )
                            .frame(width: 9, height: 9)

                        VStack(alignment: .leading, spacing: 3) {
                            HStack(spacing: 6) {
                                let identity = [oauth?.accountEmail, oauth?.accountName]
                                    .compactMap { $0 }
                                    .first(where: { !$0.isEmpty }) ?? (connected ? String(localized: "已登录 ChatGPT") : String(localized: "尚未登录"))
                                Text(identity)
                                    .font(.subheadline.weight(.semibold))
                                if connected, let plan = oauth?.planType, !plan.isEmpty {
                                    Text(plan.uppercased())
                                        .font(.caption2.weight(.semibold))
                                        .padding(.horizontal, 6)
                                        .padding(.vertical, 2)
                                        .background(AdvisorTheme.chipFill, in: Capsule())
                                }
                            }
                            if connected {
                                let refreshText = oauth?.canRefresh == true ? String(localized: "自动续期已开启") : String(localized: "令牌有效期内")
                                let scopeText = oauth?.hasPlanUsageScope == true ? String(localized: "订阅额度已授权") : String(localized: "未勾选订阅额度")
                                Text("\(scopeText) · \(refreshText) · \(discoveredModels.count) 个可用模型")
                                    .font(.caption)
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                            } else {
                                Text("通过官方 Sign in with ChatGPT 授权，无需填写 API Key。")
                                    .font(.caption)
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                            }
                        }
                    }
                }

                if connected {
                    Section("模型与思考强度") {
                        Picker("当前模型", selection: $draftProvider.model) {
                            let current = draftProvider.model.trimmingCharacters(in: .whitespacesAndNewlines)
                            if !current.isEmpty && !modelOptions.contains(where: { $0.slug == current }) {
                                Text(current).tag(current)
                            }
                            ForEach(modelOptions, id: \.slug) { item in
                                Text(item.label).tag(item.slug)
                            }
                        }
                        .onChange(of: draftProvider.model) { _, _ in
                            onPersist(draftProvider)
                        }
                        .disabled(!model.online)

                        Picker(
                            "默认思考强度",
                            selection: Binding(
                                get: { draftProvider.defaultReasoningEffort },
                                set: {
                                    draftProvider.reasoningEffort = $0.rawValue
                                    onPersist(draftProvider)
                                }
                            )
                        ) {
                            ForEach(ReasoningEffort.allCases) { level in
                                Text(level == .auto ? "自动（由模型决定）" : "\(level.label) · \(level.subtitle)")
                                    .tag(level)
                            }
                        }
                        .disabled(!draftProvider.supportsReasoningEffort || !model.online)
                    }

                    Section("常用操作") {
                        if isDefault {
                            Label("当前为默认模型", systemImage: "checkmark.circle.fill")
                                .foregroundStyle(AdvisorTheme.accentInk)
                        } else {
                            Button("设为默认模型") {
                                onSetDefault()
                            }
                            .disabled(!model.online)
                        }

                        Button(action: onTest) {
                            HStack {
                                Text(model.testingProviderId == draftProvider.id ? "测试中…" : "测试连通")
                                if model.testingProviderId == draftProvider.id {
                                    Spacer()
                                    ProgressView()
                                }
                            }
                        }
                        .disabled(model.testingProviderId == draftProvider.id || !model.online)

                        Button {
                            Task {
                                await model.refreshChatGPTModels()
                                onRefreshConfig()
                            }
                        } label: {
                            HStack {
                                Text(model.isRefreshingChatGPTModels ? "刷新中…" : "刷新可用模型")
                                if model.isRefreshingChatGPTModels {
                                    Spacer()
                                    ProgressView()
                                }
                            }
                        }
                        .disabled(model.isRefreshingChatGPTModels || !model.online)

                        Button("重新授权") {
                            Task {
                                if let url = await model.startChatGPTAuth(forceRegister: false) {
                                    showTroubleshooting = true
                                    openURL(url)
                                }
                            }
                        }
                        .disabled(model.isStartingChatGPTAuth || !model.online)
                    }
                } else {
                    Section {
                        Button {
                            Task {
                                if let url = await model.startChatGPTAuth(forceRegister: false) {
                                    showTroubleshooting = true
                                    openURL(url)
                                }
                            }
                        } label: {
                            HStack {
                                Text(model.isStartingChatGPTAuth ? "正在生成授权链接…" : "使用 ChatGPT 授权登录")
                                    .fontWeight(.semibold)
                                if model.isStartingChatGPTAuth {
                                    Spacer()
                                    ProgressView()
                                }
                            }
                        }
                        .disabled(model.isStartingChatGPTAuth || !model.online)
                    }
                }

                Section {
                    DisclosureGroup("高级与故障排查", isExpanded: $showTroubleshooting) {
                        Button("复制授权链接") {
                            Task {
                                if model.chatgptAuthURL.isEmpty {
                                    _ = await model.startChatGPTAuth(forceRegister: false)
                                }
                                if !model.chatgptAuthURL.isEmpty {
                                    UIPasteboard.general.string = model.chatgptAuthURL
                                    model.notice = String(localized: "已复制 ChatGPT 授权链接。")
                                }
                            }
                        }
                        .disabled(model.isStartingChatGPTAuth || !model.online)

                        if connected {
                            Button("切换账号（重新注册）") {
                                Task {
                                    if let url = await model.startChatGPTAuth(forceRegister: true) {
                                        openURL(url)
                                    }
                                }
                            }
                            .disabled(model.isStartingChatGPTAuth || !model.online)
                        }

                        VStack(alignment: .leading, spacing: 8) {
                            Text("手动粘贴回调链接（浏览器完成授权后复制地址栏完整 URL）")
                                .font(.caption)
                                .foregroundStyle(AdvisorTheme.secondaryInk)
                            TextField("http://127.0.0.1:.../auth/callback?code=...", text: $manualCallbackURL)
                                .font(.footnote.monospaced())
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .keyboardType(.URL)
                            HStack {
                                Button("粘贴") {
                                    if let text = UIPasteboard.general.string {
                                        manualCallbackURL = text
                                    }
                                }
                                .buttonStyle(.bordered)
                                .font(.caption)
                                Spacer()
                                Button("完成授权") {
                                    let raw = manualCallbackURL
                                    Task {
                                        if await model.completeChatGPTManualCallback(raw) {
                                            manualCallbackURL = ""
                                            onRefreshConfig()
                                        }
                                    }
                                }
                                .buttonStyle(.borderedProminent)
                                .font(.caption)
                                .disabled(
                                    model.isCompletingChatGPTCallback
                                        || manualCallbackURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                                        || !model.online
                                )
                            }
                        }
                        .padding(.vertical, 4)

                        if connected {
                            Button("退出登录", role: .destructive) {
                                Task {
                                    if await model.logoutChatGPT(resetClient: false) {
                                        onRefreshConfig()
                                        dismiss()
                                    }
                                }
                            }
                            .disabled(!model.online)

                            Button("退出并重置客户端 ID", role: .destructive) {
                                Task {
                                    if await model.logoutChatGPT(resetClient: true) {
                                        onRefreshConfig()
                                        dismiss()
                                    }
                                }
                            }
                            .disabled(!model.online)
                        }
                    }
                }
            }
            .navigationTitle("ChatGPT 订阅")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { dismiss() }
                }
            }
            .settingsSheetAlerts(model)
        }
    }
}

// MARK: - API 服务商编辑 Sheet

private struct ProviderEditorSheet: View {
    @ObservedObject var model: AdvisorModel
    @Environment(\.dismiss) private var dismiss

    @State private var draft: ProviderPresetDTO
    @State private var confirmDelete = false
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
        model: AdvisorModel,
        initial: ProviderPresetDTO,
        isCreating: Bool,
        canDelete: Bool,
        onSave: @escaping (ProviderPresetDTO) -> Void,
        onTest: @escaping (ProviderPresetDTO) -> Void,
        onDelete: @escaping (String) -> Void
    ) {
        self.model = model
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
        NavigationStack {
            Form {
                Section("基本信息") {
                    TextField("名称（例如：DeepSeek 官方）", text: $draft.name)

                    Picker(
                        "协议",
                        selection: Binding(
                            get: { draft.kind },
                            set: { switchProtocol(to: $0) }
                        )
                    ) {
                        ForEach(Self.protocolOptions, id: \.kind) { opt in
                            Text(opt.label).tag(opt.kind)
                        }
                    }
                }

                Section {
                    SecureField(
                        draft.hasApiKey == true
                            ? "已安全保存（\(draft.apiKeyMasked ?? "••••")），留空不修改"
                            : "粘贴 API Key",
                        text: $draft.apiKey
                    )
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                } header: {
                    Text("API Key")
                } footer: {
                    if draft.hasApiKey == true {
                        Text("服务器已保存密钥，留空保存不会覆盖原 API Key。")
                    }
                }

                Section("模型与接口") {
                    HStack {
                        TextField(currentProtocol.models.first ?? String(localized: "输入模型名"), text: $draft.model)
                            .font(.body.monospaced())
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                        Menu("推荐") {
                            ForEach(currentProtocol.models, id: \.self) { slug in
                                Button(slug) { draft.model = slug }
                            }
                        }
                        .font(.subheadline)
                    }

                    TextField(currentProtocol.defaultBaseUrl, text: $draft.baseUrl)
                        .font(.footnote.monospaced())
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()

                    Picker(
                        "默认思考强度",
                        selection: Binding(
                            get: { draft.defaultReasoningEffort },
                            set: { draft.reasoningEffort = $0.rawValue }
                        )
                    ) {
                        ForEach(ReasoningEffort.allCases) { level in
                            Text(level == .auto ? "自动（由模型决定）" : "\(level.label) · \(level.subtitle)")
                                .tag(level)
                        }
                    }
                    .disabled(!draft.supportsReasoningEffort)
                }

                Section {
                    Button {
                        onTest(draft)
                    } label: {
                        HStack {
                            Text(model.testingProviderId == draft.id ? "测试中…" : "测试连通")
                            if model.testingProviderId == draft.id {
                                Spacer()
                                ProgressView()
                            }
                        }
                    }
                    .disabled(model.testingProviderId == draft.id || !canSubmit || !model.online)

                    if canDelete {
                        Button("删除此服务商", role: .destructive) {
                            confirmDelete = true
                        }
                        .disabled(!model.online)
                    }
                }
            }
            .navigationTitle(isCreating ? "添加服务商" : "配置服务商")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("保存") {
                        onSave(draft)
                        dismiss()
                    }
                    .disabled(!canSubmit || !model.online)
                }
            }
            .confirmationDialog("删除此服务商？", isPresented: $confirmDelete, titleVisibility: .visible) {
                Button("删除", role: .destructive) {
                    onDelete(draft.id)
                    dismiss()
                }
            }
            .settingsSheetAlerts(model)
        }
    }
}

// MARK: - 3. API 用量

private struct APIUsageSettingsView: View {
    @ObservedObject var model: AdvisorModel

    @AppStorage("settings.apiUsage.range") private var range: APIUsageRange = .days30
    @State private var data: APIUsageDTO?
    @State private var isLoading = false
    @State private var errorText: String?
    @State private var isUnsupported = false
    @State private var refreshNonce = 0

    private static let unsupportedText = String(localized: "当前服务器尚未提供 API 用量统计，部署 v0.25 及以上的后端后即可查看。")

    private var currentData: APIUsageDTO? {
        data?.range == range.rawValue ? data : nil
    }

    private var reloadKey: String {
        "\(range.rawValue)|\(model.server)|\(model.online)|\(refreshNonce)"
    }

    var body: some View {
        Group {
            if !model.serverSupportsAPIUsage || isUnsupported {
                ContentUnavailableView(
                    "暂不可用",
                    systemImage: "server.rack",
                    description: Text(Self.unsupportedText)
                )
            } else {
                List {
                    if !model.online {
                        OfflineNoticeSection()
                    }

                    Section {
                        Picker("时间范围", selection: $range) {
                            ForEach(APIUsageRange.allCases) { item in
                                Text(item.label).tag(item)
                            }
                        }
                        .pickerStyle(.segmented)
                    }

                    Section("总览") {
                        if let o = currentData?.overview {
                            let t = o.tokens
                            usageRow(title: String(localized: "Token 总量"), value: APIUsageFormat.compact(t.total), detail: APIUsageFormat.integer(t.total))
                            usageRow(title: String(localized: "输入"), value: APIUsageFormat.compact(t.input), detail: APIUsageFormat.integer(t.input))
                            usageRow(title: String(localized: "输出"), value: APIUsageFormat.compact(t.output), detail: APIUsageFormat.integer(t.output))
                            usageRow(
                                title: String(localized: "缓存命中"),
                                value: t.cacheHitRate.map(APIUsageFormat.percent) ?? "—",
                                detail: t.cached > 0 ? String(localized: "命中 \(APIUsageFormat.compact(t.cached)) 输入 Token") : nil
                            )
                            usageRow(
                                title: String(localized: "调用次数"),
                                value: APIUsageFormat.integer(o.assistantMessages),
                                detail: String(localized: "已记录 Token 的 \(APIUsageFormat.integer(t.trackedReplies)) 次")
                            )
                        } else if let errorText {
                            VStack(spacing: 8) {
                                Text(errorText)
                                    .font(.subheadline)
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                                    .multilineTextAlignment(.center)
                                Button("重试") { refreshNonce += 1 }
                                    .buttonStyle(.bordered)
                            }
                            .frame(maxWidth: .infinity)
                            .padding(.vertical, 12)
                        } else {
                            HStack {
                                Spacer()
                                ProgressView()
                                Spacer()
                            }
                            .padding(.vertical, 12)
                        }
                    }

                    Section {
                        if let heatmap = data?.heatmap {
                            if let layout = TokenHeatmapLayout(start: heatmap.start, counts: heatmap.counts, tokens: heatmap.tokens) {
                                TokenHeatmapCard(layout: layout)
                                    .listRowInsets(EdgeInsets(top: 14, leading: 16, bottom: 14, trailing: 16))
                            } else {
                                Text("部署 v0.30 及以上的后端后即可查看每日 Token 热力图。")
                                    .font(.subheadline)
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                            }
                        } else if errorText == nil {
                            HStack {
                                Spacer()
                                ProgressView()
                                Spacer()
                            }
                            .padding(.vertical, 12)
                        }
                    } header: {
                        Text("Token 热力图")
                    } footer: {
                        Text("近 26 周每天顾问回复消耗的 Token，与上方时间范围无关；点按格子查看当天详情。")
                    }

                    Section {
                        if let models = currentData?.models {
                            if models.isEmpty {
                                ContentUnavailableView(
                                    "暂无调用",
                                    systemImage: "cpu",
                                    description: Text("这个时间范围内还没有顾问回复")
                                )
                            } else {
                                let maxTokens = max(1, models.map(\.tokens).max() ?? 1)
                                ForEach(models) { item in
                                    modelUsageRow(item, fraction: Double(item.tokens) / Double(maxTokens))
                                }
                            }
                        } else if errorText == nil {
                            HStack {
                                Spacer()
                                ProgressView()
                                Spacer()
                            }
                            .padding(.vertical, 12)
                        }
                    } header: {
                        Text("按模型")
                    } footer: {
                        if let o = currentData?.overview {
                            Text(footnote(o))
                        }
                    }
                }
                .listStyle(.insetGrouped)
            }
        }
        .navigationTitle("API 用量")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("刷新", systemImage: "arrow.clockwise") {
                    refreshNonce += 1
                }
                .disabled(isLoading || !model.online)
            }
        }
        .task(id: reloadKey) { await load() }
        .refreshable { await load() }
    }

    private func usageRow(title: String, value: String, detail: String? = nil) -> some View {
        HStack(spacing: 8) {
            Text(title)
            Spacer()
            // 数值不足以缩写时 compact 与精确值相同，不再重复显示。
            if let detail, detail != value {
                Text(detail)
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(AdvisorTheme.tertiaryInk)
            }
            Text(value)
                .font(.body.weight(.semibold).monospacedDigit())
                .foregroundStyle(AdvisorTheme.ink)
                .frame(minWidth: 64, alignment: .trailing)
        }
    }

    private func modelUsageRow(_ item: APIUsageModelDTO, fraction: Double) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.model)
                        .font(.subheadline.weight(.medium))
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Text([item.providerName, String(localized: "\(item.sessions) 个对话")].filter { !$0.isEmpty }.joined(separator: " · "))
                        .font(.caption)
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                }
                Spacer(minLength: 6)
                VStack(alignment: .trailing, spacing: 2) {
                    Text(item.tokens > 0 ? "\(APIUsageFormat.compact(item.tokens)) Token" : "Token 未记录")
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(item.tokens > 0 ? AdvisorTheme.ink : AdvisorTheme.tertiaryInk)
                    Text("\(APIUsageFormat.integer(item.replies)) 次调用 · 占 \(APIUsageFormat.percent(item.share))")
                        .font(.caption.monospacedDigit())
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                }
            }

            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(AdvisorTheme.accentSoft)
                    Capsule()
                        .fill(AdvisorTheme.accent.opacity(0.8))
                        .frame(width: max(fraction > 0 ? 4 : 0, geo.size.width * min(1, fraction)))
                }
            }
            .frame(height: 5)
        }
        .padding(.vertical, 4)
    }

    private func footnote(_ o: APIUsageOverviewDTO) -> String {
        var text = String(localized: "统计顾问对话里每条回复上报的 Token；记忆提炼、导入等后台调用暂不计入。")
        if o.tokens.trackedReplies < o.assistantMessages {
            text += String(localized: "v0.25 之前的回复没有记录 Token，所以已记录次数少于调用次数。")
        }
        return text
    }

    private func load() async {
        guard model.serverSupportsAPIUsage else { return }
        guard model.online else {
            if currentData == nil { errorText = String(localized: "当前离线，无法获取 API 用量。") }
            return
        }
        isLoading = true
        errorText = nil
        defer { isLoading = false }
        do {
            data = try await model.fetchAPIUsage(range: range.rawValue)
            errorText = nil
            isUnsupported = false
        } catch let failure as AdvisorAPI.APIError where failure.status == 404 {
            isUnsupported = true
            errorText = Self.unsupportedText
        } catch is CancellationError {
            return
        } catch {
            if (error as? URLError)?.code == .cancelled { return }
            errorText = String(localized: "加载失败：\(error.localizedDescription)")
        }
    }
}

// MARK: Token 热力图

private struct TokenHeatmapCard: View {
    let layout: TokenHeatmapLayout
    @State private var selected: TokenHeatmapLayout.Day?

    private let gap: CGFloat = 2
    private let labelWidth: CGFloat = 14

    private var focusDay: TokenHeatmapLayout.Day? { selected ?? layout.days.last }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline, spacing: 0) {
                stat(String(localized: "近 \(layout.weeks) 周"), APIUsageFormat.compact(layout.totalTokens), unit: "Token")
                Spacer(minLength: 8)
                stat(String(localized: "有用量"), "\(layout.activeDays)", unit: String(localized: "天"))
                Spacer(minLength: 8)
                stat(String(localized: "单日最高"), APIUsageFormat.compact(layout.maxTokens), unit: "Token")
            }

            grid

            VStack(alignment: .leading, spacing: 8) {
                Text(focusDay.map(layout.detail(for:)) ?? " ")
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(selected == nil ? AdvisorTheme.tertiaryInk : AdvisorTheme.ink)
                    .lineLimit(1)
                    .minimumScaleFactor(0.85)
                HStack {
                    Spacer()
                    legend
                }
            }
        }
        .sensoryFeedback(.selection, trigger: selected)
    }

    private func stat(_ title: String, _ value: String, unit: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.caption)
                .foregroundStyle(AdvisorTheme.secondaryInk)
            HStack(alignment: .firstTextBaseline, spacing: 2) {
                Text(value)
                    .font(.headline.monospacedDigit())
                    .foregroundStyle(AdvisorTheme.ink)
                Text(unit)
                    .font(.caption2)
                    .foregroundStyle(AdvisorTheme.secondaryInk)
            }
        }
    }

    private var grid: some View {
        VStack(alignment: .leading, spacing: gap) {
            HStack(spacing: gap) {
                Color.clear.frame(width: labelWidth, height: 11)
                ForEach(0..<layout.weeks, id: \.self) { week in
                    Color.clear
                        .frame(maxWidth: .infinity, minHeight: 11, maxHeight: 11)
                        .overlay(alignment: .leading) {
                            if let label = layout.monthLabels[week] {
                                Text(label)
                                    .font(.system(size: 9))
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                                    .fixedSize()
                            }
                        }
                }
            }
            ForEach(0..<7, id: \.self) { weekday in
                HStack(spacing: gap) {
                    Color.clear
                        .frame(width: labelWidth, height: 1)
                        .overlay(alignment: .leading) {
                            if weekday.isMultiple(of: 2) {
                                Text(TokenHeatmapLayout.weekdayNames[weekday])
                                    .font(.system(size: 9))
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                                    .fixedSize()
                            }
                        }
                    ForEach(0..<layout.weeks, id: \.self) { week in
                        cell(layout.day(week: week, weekday: weekday))
                    }
                }
            }
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Token 热力图")
        .accessibilityValue(focusDay.map(layout.detail(for:)) ?? "")
    }

    @ViewBuilder
    private func cell(_ day: TokenHeatmapLayout.Day?) -> some View {
        let shape = RoundedRectangle(cornerRadius: 2, style: .continuous)
        if let day {
            shape
                .fill(Self.fill(level: layout.level(of: day)))
                .overlay(shape.strokeBorder(AdvisorTheme.ink.opacity(selected == day ? 0.7 : 0), lineWidth: 1))
                .aspectRatio(1, contentMode: .fit)
                .contentShape(Rectangle())
                .onTapGesture {
                    selected = selected == day ? nil : day
                }
        } else {
            // 本周还没到的日子留空
            Color.clear.aspectRatio(1, contentMode: .fit)
        }
    }

    private var legend: some View {
        HStack(spacing: 3) {
            Text("少")
                .font(.caption2)
                .foregroundStyle(AdvisorTheme.secondaryInk)
            ForEach(0..<5, id: \.self) { level in
                RoundedRectangle(cornerRadius: 2, style: .continuous)
                    .fill(Self.fill(level: level))
                    .frame(width: 10, height: 10)
            }
            Text("多")
                .font(.caption2)
                .foregroundStyle(AdvisorTheme.secondaryInk)
        }
    }

    private static func fill(level: Int) -> Color {
        switch level {
        case 0: return AdvisorTheme.chipFill
        case 1: return AdvisorTheme.accent.opacity(0.28)
        case 2: return AdvisorTheme.accent.opacity(0.5)
        case 3: return AdvisorTheme.accent.opacity(0.74)
        default: return AdvisorTheme.accent
        }
    }
}

// MARK: - 4. 语义索引

private struct IndexSettingsView: View {
    @ObservedObject var model: AdvisorModel

    @State private var embedding = EmbeddingConfigDTO(
        mode: "local_bge_zh",
        localModel: "BAAI/bge-small-zh-v1.5",
        apiBaseUrl: "https://api.openai.com/v1",
        apiKey: "",
        apiModel: "text-embedding-3-small"
    )

    private var isDirty: Bool {
        guard let saved = model.config?.embedding else { return false }
        return embedding.mode != saved.mode
            || embedding.localModel != saved.localModel
            || embedding.apiBaseUrl != saved.apiBaseUrl
            || embedding.apiModel != saved.apiModel
            || !embedding.apiKey.isEmpty
    }

    private func syncFromConfig() {
        if let saved = model.config?.embedding {
            embedding = saved
        }
    }

    var body: some View {
        Form {
            if !model.online {
                OfflineNoticeSection()
            }

            if let idx = model.health?.index {
                Section("索引状态") {
                    LabeledContent("记忆总数", value: "\(idx.totalDocs)")
                    LabeledContent("已向量化", value: "\(idx.embeddedDocs)")
                    LabeledContent("图谱关联边", value: "\(idx.graphEdges)")
                    LabeledContent("当前模型", value: idx.embeddingModel.components(separatedBy: "/").last ?? idx.embeddingModel)
                    if !idx.lastSync.isEmpty {
                        LabeledContent("上次索引", value: String(idx.lastSync.prefix(19)))
                    }
                }
            }

            Section {
                Picker("向量引擎", selection: $embedding.mode) {
                    Text("本地离线中文 BGE 向量（免费隐私）").tag("local_bge_zh")
                    Text("OpenAI 兼容 Embedding API").tag("openai_compatible")
                    Text("关闭向量（仅词法 + 图谱）").tag("disabled")
                }
                .disabled(!model.online)

                if embedding.mode == "local_bge_zh" {
                    TextField("BAAI/bge-small-zh-v1.5", text: $embedding.localModel)
                        .font(.footnote.monospaced())
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .disabled(!model.online)
                } else if embedding.mode == "openai_compatible" {
                    TextField("https://api.openai.com/v1", text: $embedding.apiBaseUrl)
                        .font(.footnote.monospaced())
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .disabled(!model.online)

                    TextField("text-embedding-3-small", text: $embedding.apiModel)
                        .font(.footnote.monospaced())
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .disabled(!model.online)

                    SecureField(
                        embedding.hasApiKey == true ? "已保存，留空不修改" : "粘贴 Embedding API Key",
                        text: $embedding.apiKey
                    )
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .disabled(!model.online)
                }

                if isDirty {
                    Button("保存更改") {
                        Task {
                            guard let cfg = model.config else { return }
                            let ok = await model.saveConfig(
                                providers: cfg.providers,
                                activeProviderId: cfg.activeProviderId,
                                embedding: embedding,
                                publicBaseUrl: cfg.publicBaseUrl,
                                silentSuccess: false
                            )
                            if ok { syncFromConfig() }
                        }
                    }
                    .fontWeight(.semibold)
                    .disabled(!model.online || model.isSavingConfig)

                    Button("还原修改", role: .cancel) {
                        syncFromConfig()
                    }
                }
            } header: {
                Text("向量引擎配置")
            } footer: {
                Text("管理离线中文向量与知识图谱召回引擎。修改向量模型后建议重建索引。")
            }

            Section("索引维护") {
                Button {
                    Task { await model.rebuildVectorIndex() }
                } label: {
                    HStack {
                        Label(
                            model.isRebuildingIndex ? "正在重建索引…" : "重建语义索引",
                            systemImage: "arrow.triangle.2.circlepath"
                        )
                        if model.isRebuildingIndex {
                            Spacer()
                            ProgressView()
                        }
                    }
                }
                .disabled(!model.online || model.isRebuildingIndex)
            }
        }
        .navigationTitle("语义索引")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { syncFromConfig() }
        .task {
            await model.refreshHealthAndConfig(silent: true)
            syncFromConfig()
        }
        .refreshable {
            await model.refreshHealthAndConfig(silent: false)
            syncFromConfig()
        }
    }
}

// MARK: - 5. 账号与同步

private enum InviteExpiryOption: Int, CaseIterable, Identifiable {
    case day1 = 1
    case day7 = 7
    case day30 = 30
    var id: Int { rawValue }
    var label: String { rawValue == 1 ? String(localized: "1 天") : String(localized: "\(rawValue) 天") }
}

private struct AccountSyncSettingsView: View {
    @ObservedObject var model: AdvisorModel
    @Environment(\.openURL) private var openURL

    @State private var confirmDisconnect = false
    @State private var showAccountAuthSheet = false
    @State private var showPasswordForm = false
    @State private var oldPassword = ""
    @State private var newPassword = ""
    @State private var isChangingPassword = false

    @State private var inviteNote = ""
    @State private var inviteExpiry: InviteExpiryOption = .day7
    @State private var showPastInvites = false
    @State private var exportedArchiveURL: URL?

    private var activeInvites: [InviteDTO] { model.invites.filter { $0.state == "active" } }
    private var pastInvites: [InviteDTO] { model.invites.filter { $0.state != "active" } }

    var body: some View {
        Form {
            // 保留 iOS 现有的全部同步状态与操作
            Section("同步状态") {
                LabeledContent("网络", value: model.online ? "在线" : "离线")
                LabeledContent("等待上传", value: "\(model.pendingCount) 条")
                if let last = model.lastSync {
                    LabeledContent("上次同步", value: last.formatted(date: .abbreviated, time: .shortened))
                }
                Button {
                    Task { await model.sync() }
                } label: {
                    HStack {
                        Text("立即同步")
                        if model.syncing {
                            Spacer()
                            ProgressView()
                        }
                    }
                }
                .disabled(model.syncing || !model.online)
            }

            if !model.failedItems.isEmpty {
                Section {
                    ForEach(model.failedItems) { item in
                        VStack(alignment: .leading, spacing: 6) {
                            Text(item.summary)
                            Text(item.failure ?? "")
                                .font(.caption)
                                .foregroundStyle(AdvisorTheme.coral)
                            HStack {
                                Button("放弃", role: .destructive) { model.discard(item) }
                                Button("重试") { Task { await model.retry(item) } }
                            }
                            .buttonStyle(.bordered)
                        }
                    }
                } header: {
                    Text("上传失败")
                } footer: {
                    Text("这些内容被服务器拒绝了，需要你决定重试还是放弃。")
                }
            }

            // 当前账号（同 macOS）
            Section {
                if let account = model.accountMe?.account {
                    HStack(spacing: 12) {
                        accountAvatar(for: account)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(account.displayName.isEmpty ? account.username : account.displayName)
                                .font(.headline)
                            Text("@\(account.username) · \(model.online ? "已同步" : "离线")")
                                .font(.caption)
                                .foregroundStyle(AdvisorTheme.secondaryInk)
                        }
                    }
                    .padding(.vertical, 2)

                    DisclosureGroup("修改密码", isExpanded: $showPasswordForm) {
                        SecureField("当前密码", text: $oldPassword)
                            .textContentType(.password)
                        SecureField("新密码（至少 6 位）", text: $newPassword)
                            .textContentType(.newPassword)
                        Button {
                            Task {
                                isChangingPassword = true
                                if await model.changeAccountPassword(old: oldPassword, new: newPassword) {
                                    oldPassword = ""
                                    newPassword = ""
                                    showPasswordForm = false
                                }
                                isChangingPassword = false
                            }
                        } label: {
                            HStack {
                                Text(isChangingPassword ? "修改中…" : "确认修改")
                                if isChangingPassword {
                                    Spacer()
                                    ProgressView()
                                }
                            }
                        }
                        .disabled(!model.online || isChangingPassword || oldPassword.isEmpty || newPassword.count < 6)
                    }
                    .disabled(!model.online)
                } else {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("旧版访问密码连接")
                            .font(.subheadline.weight(.medium))
                        Text("当前仍用服务器访问密码连接。建议登录或创建个人账号，与 Mac 保持一致。")
                            .font(.caption)
                            .foregroundStyle(AdvisorTheme.secondaryInk)
                    }
                    .padding(.vertical, 2)

                    Button("登录或创建个人账号") {
                        showAccountAuthSheet = true
                    }
                    .disabled(!model.online)
                }
            } header: {
                Text("当前账号")
            } footer: {
                if model.accountMe?.account != nil {
                    Text("修改密码后，其他已登录设备需要重新登录。")
                }
            }

            // 邀请码（同 macOS）
            Section {
                TextField("备注（可选），如：家里的 iPad", text: $inviteNote)
                    .disabled(!model.online)

                Picker("有效期", selection: $inviteExpiry) {
                    ForEach(InviteExpiryOption.allCases) { opt in
                        Text(opt.label).tag(opt)
                    }
                }
                .pickerStyle(.segmented)
                .disabled(!model.online)

                Button {
                    let note = inviteNote
                    Task {
                        await model.createInvite(expiresDays: inviteExpiry.rawValue, note: note)
                        inviteNote = ""
                    }
                } label: {
                    HStack {
                        Text(model.isCreatingInvite ? "生成中…" : "生成邀请码")
                        if model.isCreatingInvite {
                            Spacer()
                            ProgressView()
                        }
                    }
                }
                .disabled(!model.online || model.isCreatingInvite)

                if let code = model.freshInviteCode {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text(code)
                                .font(.headline.monospaced())
                                .textSelection(.enabled)
                            Spacer()
                            Button("复制") {
                                UIPasteboard.general.string = code
                                model.notice = String(localized: "已复制邀请码。")
                            }
                            .buttonStyle(.bordered)
                            .font(.caption)
                            Button("关闭") {
                                model.freshInviteCode = nil
                            }
                            .buttonStyle(.bordered)
                            .font(.caption)
                        }
                        Text("已复制到剪贴板，关闭后无法再次查看完整邀请码。")
                            .font(.caption)
                            .foregroundStyle(AdvisorTheme.secondaryInk)
                    }
                    .padding(.vertical, 4)
                }

                if model.isLoadingInvites && model.invites.isEmpty {
                    HStack(spacing: 8) {
                        ProgressView()
                        Text("加载邀请码…")
                            .font(.subheadline)
                            .foregroundStyle(AdvisorTheme.secondaryInk)
                    }
                } else if activeInvites.isEmpty {
                    Text("暂无可用的邀请码")
                        .font(.subheadline)
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                } else {
                    ForEach(activeInvites) { invite in
                        inviteRow(invite, canRevoke: true)
                    }
                }

                if !pastInvites.isEmpty {
                    DisclosureGroup("已使用 / 已失效（\(pastInvites.count)）", isExpanded: $showPastInvites) {
                        ForEach(pastInvites) { invite in
                            inviteRow(invite, canRevoke: false)
                        }
                    }
                }
            } header: {
                Text("邀请码")
            }

            // 备份与外部接入
            Section("备份与外部接入") {
                Button {
                    Task {
                        if let url = await model.exportVaultArchiveFile() {
                            exportedArchiveURL = url
                        }
                    }
                } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(model.isExportingVault ? "正在导出记忆库…" : "导出记忆库归档")
                                .foregroundStyle(AdvisorTheme.ink)
                            Text("下载云端 Markdown 记忆库 ZIP，可存入 iCloud 云盘或文件")
                                .font(.caption)
                                .foregroundStyle(AdvisorTheme.secondaryInk)
                        }
                        Spacer()
                        if model.isExportingVault {
                            ProgressView()
                        } else {
                            Image(systemName: "square.and.arrow.up")
                                .foregroundStyle(AdvisorTheme.accentInk)
                        }
                    }
                }
                .disabled(!model.online || model.isExportingVault)

                if let adminURL = model.adminPageURL {
                    Button {
                        openURL(adminURL)
                    } label: {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("网页管理后台")
                                    .foregroundStyle(AdvisorTheme.ink)
                                Text("在 Safari 查看服务状态、管理设备与邀请码")
                                    .font(.caption)
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                            }
                            Spacer()
                            Image(systemName: "arrow.up.right.square")
                                .foregroundStyle(AdvisorTheme.accentInk)
                        }
                    }
                }

                if !model.mcpEndpointURLString.isEmpty {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("ChatGPT 连接器地址 (MCP)")
                                .font(.subheadline)
                            Text(model.mcpEndpointURLString)
                                .font(.caption.monospaced())
                                .foregroundStyle(AdvisorTheme.secondaryInk)
                                .lineLimit(1)
                                .truncationMode(.middle)
                        }
                        Spacer()
                        Button("复制") {
                            UIPasteboard.general.string = model.mcpEndpointURLString
                            model.notice = String(localized: "已复制连接器地址。")
                        }
                        .buttonStyle(.bordered)
                        .font(.caption)
                    }
                }
            }

            Section {
                LabeledContent("服务器", value: model.server)
                Button("退出登录", role: .destructive) { confirmDisconnect = true }
                    .disabled(model.busy)
            } footer: {
                Text("聊天、速记和新建的记忆都保存在服务器上；退出登录会清除手机上的缓存和未上传的内容。")
            }
        }
        .navigationTitle("账号与同步")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            await model.refreshAccountMe()
            await model.refreshInvites()
        }
        .refreshable {
            await model.sync()
            await model.refreshAccountMe()
            await model.refreshInvites()
        }
        .confirmationDialog("退出登录？", isPresented: $confirmDisconnect, titleVisibility: .visible) {
            Button("退出登录", role: .destructive, action: model.disconnect)
        } message: {
            Text(model.pendingCount > 0
                ? "还有 \(model.pendingCount) 条内容没上传，退出后会一起删除。"
                : "VPS 上的数据不受影响。")
        }
        .sheet(isPresented: $showAccountAuthSheet) {
            AccountAuthSheet(model: model)
        }
        .sheet(isPresented: Binding(
            get: { exportedArchiveURL != nil },
            set: { if !$0 { exportedArchiveURL = nil } }
        )) {
            if let url = exportedArchiveURL {
                ActivityShareSheet(items: [url])
            }
        }
    }

    private func accountAvatar(for account: AccountDTO) -> some View {
        let name = account.displayName.isEmpty ? account.username : account.displayName
        let initial = name.trimmingCharacters(in: .whitespaces).first.map { String($0).uppercased() } ?? "?"
        return ZStack {
            Circle().fill(AdvisorTheme.accent)
            Text(initial)
                .font(.headline.weight(.semibold))
                .foregroundStyle(AdvisorTheme.onAccent)
        }
        .frame(width: 38, height: 38)
    }

    private func inviteRow(_ invite: InviteDTO, canRevoke: Bool) -> some View {
        HStack(spacing: 10) {
            Circle()
                .fill(invite.state == "active" ? AdvisorTheme.accent : AdvisorTheme.tertiaryInk)
                .frame(width: 7, height: 7)

            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text("DA-••••-\(invite.hint)")
                        .font(.subheadline.monospaced())
                        .foregroundStyle(invite.state == "active" ? AdvisorTheme.ink : AdvisorTheme.secondaryInk)
                    if !invite.note.isEmpty {
                        Text(invite.note)
                            .font(.caption)
                            .foregroundStyle(AdvisorTheme.secondaryInk)
                            .lineLimit(1)
                    }
                }
                Text(inviteStatusText(invite))
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(AdvisorTheme.tertiaryInk)
            }

            Spacer()

            if canRevoke {
                Button("撤销", role: .destructive) {
                    Task { await model.revokeInvite(invite.id) }
                }
                .buttonStyle(.bordered)
                .font(.caption)
                .disabled(!model.online)
            }
        }
    }

    private func inviteStatusText(_ invite: InviteDTO) -> String {
        switch invite.state {
        case "active": return String(localized: "\(shortISO(invite.expiresAt)) 到期")
        case "used": return String(localized: "已被 @\(invite.usedBy ?? "?") 使用 · \(shortISO(invite.usedAt))")
        case "revoked": return String(localized: "已撤销")
        case "expired": return String(localized: "已过期")
        default: return invite.state
        }
    }

    private func shortISO(_ iso: String?) -> String {
        guard let iso, iso.count >= 16 else { return "—" }
        return String(iso.dropFirst(5).prefix(11)).replacingOccurrences(of: "T", with: " ")
    }
}

private struct AccountAuthSheet: View {
    @ObservedObject var model: AdvisorModel
    @Environment(\.dismiss) private var dismiss

    @State private var isRegister = false
    @State private var username = ""
    @State private var password = ""
    @State private var displayName = ""
    @State private var inviteCode = ""
    @State private var submitting = false

    private var canSubmit: Bool {
        let hasUser = !username.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return isRegister ? (hasUser && password.count >= 6 && !submitting) : (hasUser && !password.isEmpty && !submitting)
    }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("方式", selection: $isRegister) {
                        Text("登录").tag(false)
                        Text("创建账号").tag(true)
                    }
                    .pickerStyle(.segmented)
                }

                Section {
                    TextField("用户名", text: $username)
                        .textContentType(.username)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    SecureField(isRegister ? "密码（至少 6 位）" : "密码", text: $password)
                        .textContentType(isRegister ? .newPassword : .password)
                    if isRegister {
                        TextField("昵称（可选）", text: $displayName)
                        TextField("邀请码（DA-XXXX-XXXX）", text: $inviteCode)
                            .textInputAutocapitalization(.characters)
                            .autocorrectionDisabled()
                    }
                }

                Section {
                    Button {
                        Task {
                            submitting = true
                            let ok: Bool
                            if isRegister {
                                ok = await model.registerAccount(
                                    username: username,
                                    password: password,
                                    inviteCode: inviteCode,
                                    displayName: displayName
                                )
                            } else {
                                ok = await model.signInAccount(username: username, password: password)
                            }
                            submitting = false
                            if ok { dismiss() }
                        }
                    } label: {
                        HStack {
                            Text(isRegister ? "创建并登录" : "登录")
                                .fontWeight(.semibold)
                            if submitting {
                                Spacer()
                                ProgressView()
                            }
                        }
                    }
                    .disabled(!canSubmit || !model.online)
                } footer: {
                    Text("登录后，当前设备会切换到个人账号令牌，并在桌面端与手机端间同步。")
                }
            }
            .navigationTitle(isRegister ? "创建账号" : "登录账号")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                        .disabled(submitting)
                }
            }
            .settingsSheetAlerts(model)
        }
    }
}

// MARK: - 6. 版本快照

private struct SnapshotsSettingsView: View {
    @ObservedObject var model: AdvisorModel

    var body: some View {
        List {
            if !model.online {
                OfflineNoticeSection()
            }

            if model.gitHistory.isEmpty {
                Section {
                    ContentUnavailableView(
                        "暂无快照记录",
                        systemImage: "clock.arrow.circlepath",
                        description: Text("保存或写入新记忆后会自动生成外置 Git 版本快照")
                    )
                }
            } else {
                Section {
                    ForEach(model.gitHistory.prefix(25)) { item in
                        VStack(alignment: .leading, spacing: 5) {
                            HStack(spacing: 8) {
                                Text(item.hash)
                                    .font(.caption2.weight(.medium).monospaced())
                                    .foregroundStyle(AdvisorTheme.secondaryInk)
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 2)
                                    .background(AdvisorTheme.chipFill, in: RoundedRectangle(cornerRadius: 5, style: .continuous))
                                Spacer()
                                Text(String(item.date.prefix(16)))
                                    .font(.caption2.monospacedDigit())
                                    .foregroundStyle(AdvisorTheme.tertiaryInk)
                            }
                            Text(item.message)
                                .font(.subheadline)
                                .foregroundStyle(AdvisorTheme.ink)
                                .lineLimit(2)
                        }
                        .padding(.vertical, 2)
                    }
                } footer: {
                    Text("每次记忆变更自动生成外置 Git 快照，随时可追溯。")
                }
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("版本快照")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("刷新", systemImage: "arrow.clockwise") {
                    Task { await model.refreshGitHistory() }
                }
                .disabled(!model.online)
            }
        }
        .task {
            await model.refreshGitHistory()
        }
        .refreshable {
            await model.refreshGitHistory()
        }
    }
}

// MARK: - 7. 关于与更新

private struct AboutSettingsView: View {
    @ObservedObject var model: AdvisorModel

    private static let releasesURL = URL(string: "https://github.com/fengfe1125/decision-advisor/releases")!
    @State private var appLanguage = AppLanguage.preferred
    @State private var languageNeedsRestart = false

    private var appVersion: String {
        let short = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.1.0"
        let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String
        if let build, !build.isEmpty {
            return "v\(short) (\(build))"
        }
        return "v\(short)"
    }

    var body: some View {
        Form {
            Section("版本信息") {
                LabeledContent("iOS App 版本", value: appVersion)
                LabeledContent("服务器版本", value: model.health?.version.map { "v\($0)" } ?? "—")
                if let mode = model.health?.deploymentMode, !mode.isEmpty {
                    LabeledContent("部署模式", value: mode)
                }
                LabeledContent("服务状态") {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(model.online ? AdvisorTheme.accent : AdvisorTheme.warning)
                            .frame(width: 7, height: 7)
                        Text(model.online ? "在线" : "离线")
                    }
                }
            }

            Section {
                Link(destination: Self.releasesURL) {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text("GitHub 发布页")
                                .foregroundStyle(AdvisorTheme.ink)
                            Text("查看历史版本变更日志与发布说明")
                                .font(.caption)
                                .foregroundStyle(AdvisorTheme.secondaryInk)
                        }
                        Spacer()
                        Image(systemName: "arrow.up.right.square")
                            .foregroundStyle(AdvisorTheme.accentInk)
                    }
                }
            } header: {
                Text("发布与更新")
            } footer: {
                Text("iOS 端不支持应用内自动下载替换安装，新版本请通过 TestFlight、Xcode 或 GitHub 发布页获取。")
            }

            Section {
                Picker("语言 / Language", selection: $appLanguage) {
                    ForEach(AppLanguage.allCases) { option in
                        Text(option.title).tag(option)
                    }
                }
                .onChange(of: appLanguage) { _, newValue in
                    AppLanguage.preferred = newValue
                    languageNeedsRestart = true
                }
                Button("在系统设置中更改") {
                    if let url = URL(string: UIApplication.openSettingsURLString) {
                        UIApplication.shared.open(url)
                    }
                }
            } header: {
                Text("界面语言")
            } footer: {
                Text(languageNeedsRestart
                     ? "已保存。请从多任务界面上滑关闭 App 后重新打开，新语言即可生效。"
                     : "默认跟随系统语言，可单独为本 App 指定中文或英文。")
            }
        }
        .navigationTitle("关于与更新")
        .navigationBarTitleDisplayMode(.inline)
        .task {
            await model.refreshHealthAndConfig(silent: true)
        }
        .refreshable {
            await model.refreshHealthAndConfig(silent: false)
        }
    }
}

// MARK: - 通用辅助组件

private struct OfflineNoticeSection: View {
    var body: some View {
        Section {
            Label("当前离线，需要联网的配置与管理操作已暂停。", systemImage: "wifi.slash")
                .font(.footnote)
                .foregroundStyle(AdvisorTheme.warning)
        }
    }
}

private struct ActivityShareSheet: UIViewControllerRepresentable {
    let items: [Any]

    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}

private extension View {
    func settingsSheetAlerts(_ model: AdvisorModel) -> some View {
        self
            .alert("请求未完成", isPresented: Binding(
                get: { model.error != nil },
                set: { if !$0 { model.error = nil } }
            )) {
                Button("好", role: .cancel) { model.error = nil }
            } message: {
                Text(model.error ?? "")
            }
            .alert("成长顾问", isPresented: Binding(
                get: { model.notice != nil },
                set: { if !$0 { model.notice = nil } }
            )) {
                Button("好", role: .cancel) { model.notice = nil }
            } message: {
                Text(model.notice ?? "")
            }
    }
}
