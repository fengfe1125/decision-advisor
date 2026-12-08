import SwiftUI

// MARK: - DTOs (/api/mcp/*, v0.49)

struct MCPLogEntry: Codable, Identifiable, Sendable, Equatable {
    let id: Int
    let createdAt: String
    let source: String
    let clientId: String
    let clientLabel: String
    let method: String
    let tool: String
    let toolLabel: String
    let kind: String
    let ok: Bool
    let error: String
    let durationMs: Double
    let resultChars: Int
    let path: String
    let action: String
    let snapshot: String
    let summary: String?
    let hasDiff: Bool
    let reverted: Bool
    let revertable: Bool
    let revertOf: Int?
    let revertedAt: String
    let revertedBy: String
    // 仅详情接口返回
    let diff: String?
    let argsPretty: String?
    let canRevert: Bool?
    let revertBlockReason: String?
    let pathExists: Bool?
    let createdFile: Bool?

    enum CodingKeys: String, CodingKey {
        case id, source, method, tool, kind, ok, error, path, action, snapshot, summary, reverted, revertable, diff
        case createdAt = "created_at"
        case clientId = "client_id"
        case clientLabel = "client_label"
        case toolLabel = "tool_label"
        case durationMs = "duration_ms"
        case resultChars = "result_chars"
        case hasDiff = "has_diff"
        case revertOf = "revert_of"
        case revertedAt = "reverted_at"
        case revertedBy = "reverted_by"
        case argsPretty = "args_pretty"
        case canRevert = "can_revert"
        case revertBlockReason = "revert_block_reason"
        case pathExists = "path_exists"
        case createdFile = "created_file"
    }
}

struct MCPLogsResponse: Codable, Sendable {
    let items: [MCPLogEntry]
    let nextBeforeId: Int?

    enum CodingKeys: String, CodingKey {
        case items
        case nextBeforeId = "next_before_id"
    }
}

struct MCPStatsResponse: Codable, Sendable {
    struct Totals: Codable, Sendable {
        let calls: Int
        let reads: Int
        let writes: Int
        let errors: Int
        let reverted: Int
        let connects: Int
        let p95Ms: Double

        enum CodingKeys: String, CodingKey {
            case calls, reads, writes, errors, reverted, connects
            case p95Ms = "p95_ms"
        }
    }

    struct Client: Codable, Sendable, Identifiable {
        let label: String
        let count: Int
        let writes: Int
        var id: String { label }
    }

    let totals: Totals
    let clients: [Client]
    let lastCallAt: String?

    enum CodingKeys: String, CodingKey {
        case totals, clients
        case lastCallAt = "last_call_at"
    }
}

struct MCPRevertResponse: Codable, Sendable {
    let ok: Bool
    let path: String
    let deleted: Bool
}

enum MCPLogFilter: String, CaseIterable, Identifiable, Hashable {
    case all, write, read, error
    var id: String { rawValue }

    var title: String {
        switch self {
        case .all: return String(localized: "全部")
        case .write: return String(localized: "写入")
        case .read: return String(localized: "读取")
        case .error: return String(localized: "失败")
        }
    }

    var kind: String { self == .write || self == .read ? rawValue : "" }
    var status: String { self == .error ? "error" : "" }
}

enum MCPLogFormat {
    static func date(_ iso: String) -> Date? { try? Date(iso, strategy: .iso8601) }

    static func time(_ iso: String) -> String {
        guard let d = date(iso) else { return String(iso.prefix(16)) }
        return d.formatted(.dateTime.month(.twoDigits).day(.twoDigits).hour().minute().second())
    }

    static func relative(_ iso: String?) -> String {
        guard let iso, let d = date(iso) else { return String(localized: "还没有 Agent 调用过") }
        return d.formatted(.relative(presentation: .named))
    }
}

// MARK: - MCP 记录页

struct MCPLogView: View {
    @Environment(AppState.self) private var state

    @State private var filter: MCPLogFilter = .all
    @State private var pathQuery = ""
    @State private var items: [MCPLogEntry] = []
    @State private var nextBeforeId: Int?
    @State private var stats: MCPStatsResponse?
    @State private var selectedId: Int?
    @State private var detail: MCPLogEntry?
    @State private var isLoading = false
    @State private var isReverting = false
    @State private var errorText: String?
    @State private var confirmRevert = false

    var body: some View {
        VStack(spacing: 0) {
            header
            HStack(spacing: 0) {
                listColumn
                    .frame(width: 360)
                Rectangle().fill(Theme.borderSubtle).frame(width: 0.5)
                detailColumn
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .task { await reload() }
        .onChange(of: filter) { _, _ in Task { await reload() } }
    }

    // MARK: Header

    private var header: some View {
        ZStack {
            WindowDragHandle()
            HStack(spacing: 10) {
                SidebarRevealButtons()
                VStack(alignment: .leading, spacing: 1) {
                    Text("MCP 记录")
                        .font(.system(size: 13.5, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    Text("外部 Agent 通过 MCP 读取和修改记忆的全部记录")
                        .font(.system(size: 11))
                        .foregroundStyle(Theme.textTertiary)
                }
                .padding(.leading, state.isSidebarVisible ? 10 : 0)
                Spacer()
                if isLoading { ProgressView().controlSize(.small) }
                Button {
                    Task { await reload() }
                } label: {
                    Label("刷新", systemImage: "arrow.clockwise")
                }
                .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                .keyboardShortcut("r", modifiers: .command)
            }
            .padding(.leading, 14)
            .padding(.trailing, 16)
        }
        .frame(height: Theme.headerHeight)
    }

    // MARK: List

    private var listColumn: some View {
        VStack(spacing: 10) {
            if let stats { statsStrip(stats) }

            UnifiedSegmentedControl(options: MCPLogFilter.allCases, selection: $filter, label: { $0.title }, compact: true)

            HStack(spacing: 7) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.textTertiary)
                TextField("按记忆路径过滤", text: $pathQuery)
                    .textFieldStyle(.plain)
                    .font(.system(size: 12.5))
                    .onSubmit { Task { await reload() } }
                if !pathQuery.isEmpty {
                    Button {
                        pathQuery = ""
                        Task { await reload() }
                    } label: {
                        Image(systemName: "xmark.circle.fill").font(.system(size: 12)).foregroundStyle(Theme.textTertiary)
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .glassCard(cornerRadius: 10)

            if let errorText {
                Text(errorText)
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.danger)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }

            ScrollView {
                LazyVStack(spacing: 4) {
                    if items.isEmpty && !isLoading {
                        VStack(spacing: 6) {
                            Image(systemName: "point.3.connected.trianglepath.dotted")
                                .font(.system(size: 22))
                                .foregroundStyle(Theme.textTertiary)
                            Text(filter == .all && pathQuery.isEmpty ? "还没有 MCP 调用记录" : "没有符合条件的记录")
                                .font(.system(size: 12.5))
                                .foregroundStyle(Theme.textSecondary)
                            Text("在 ChatGPT、Claude Code 等 Agent 里接入 MCP 后，它们读取和修改记忆的每一步都会出现在这里。")
                                .font(.system(size: 11.5))
                                .foregroundStyle(Theme.textTertiary)
                                .multilineTextAlignment(.center)
                        }
                        .padding(.top, 40)
                        .padding(.horizontal, 16)
                    }
                    ForEach(items) { item in
                        MCPLogRow(item: item, isSelected: selectedId == item.id)
                            .onTapGesture { Task { await select(item.id) } }
                    }
                    if nextBeforeId != nil {
                        Button("加载更多") { Task { await loadMore() } }
                            .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                            .padding(.vertical, 8)
                    }
                }
                .padding(.bottom, 12)
            }
        }
        .padding(.horizontal, 12)
        .padding(.top, 4)
    }

    private func statsStrip(_ s: MCPStatsResponse) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 0) {
                statCell(String(localized: "近 14 天调用"), "\(s.totals.calls)")
                statCell(String(localized: "写入"), "\(s.totals.writes)")
                statCell(String(localized: "失败"), "\(s.totals.errors)", tint: s.totals.errors > 0 ? Theme.danger : nil)
                statCell(String(localized: "已撤销"), "\(s.totals.reverted)")
            }
            Text("最近一次调用：\(MCPLogFormat.relative(s.lastCallAt))")
                .font(.system(size: 11))
                .foregroundStyle(Theme.textTertiary)
        }
        .padding(10)
        .glassCard(cornerRadius: 11)
    }

    private func statCell(_ label: String, _ value: String, tint: Color? = nil) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(value)
                .font(.system(size: 17, weight: .semibold).monospacedDigit())
                .foregroundStyle(tint ?? Theme.textPrimary)
            Text(label)
                .font(.system(size: 10.5))
                .foregroundStyle(Theme.textTertiary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    // MARK: Detail

    @ViewBuilder
    private var detailColumn: some View {
        if let d = detail {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    HStack(spacing: 8) {
                        MCPKindBadge(kind: d.kind, ok: d.ok)
                        Text(d.toolLabel)
                            .font(.system(size: 17, weight: .semibold))
                            .foregroundStyle(Theme.textPrimary)
                        Spacer()
                        Text("#\(d.id)")
                            .font(.system(size: 11.5).monospaced())
                            .foregroundStyle(Theme.textTertiary)
                    }

                    VStack(alignment: .leading, spacing: 5) {
                        metaRow(String(localized: "时间"), MCPLogFormat.time(d.createdAt))
                        metaRow(String(localized: "客户端"), d.clientId.isEmpty ? d.clientLabel : "\(d.clientLabel) · \(d.clientId)")
                        metaRow(String(localized: "工具"), "\(d.method) · \(d.tool)")
                        if !d.path.isEmpty {
                            metaRow(String(localized: "记忆"), d.path + (d.action.isEmpty ? "" : " · \(d.action)"))
                        }
                        if !d.snapshot.isEmpty { metaRow(String(localized: "快照"), d.snapshot) }
                        metaRow(
                            String(localized: "结果"),
                            d.ok ? String(localized: "成功 · 返回 \(d.resultChars) 字 · \(Int(d.durationMs)) ms") : d.error,
                            tint: d.ok ? nil : Theme.danger
                        )
                    }

                    actionBar(d)

                    if let diff = d.diff, !diff.isEmpty {
                        sectionTitle(String(localized: "记忆改动（私密段落已隐藏）"))
                        MCPDiffView(diff: diff)
                    }

                    if let args = d.argsPretty {
                        sectionTitle(String(localized: "调用参数"))
                        Text(args)
                            .font(.system(size: 11.5).monospaced())
                            .foregroundStyle(Theme.textSecondary)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(10)
                            .background(Theme.codeBg, in: RoundedRectangle(cornerRadius: 9, style: .continuous))
                    }
                }
                .padding(20)
                .frame(maxWidth: 820, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            .confirmationDialog(
                d.createdFile == true ? "撤销会删除这篇由 Agent 新建的记忆" : "把这篇记忆恢复到这次修改之前？",
                isPresented: $confirmRevert
            ) {
                Button(d.createdFile == true ? "删除并撤销" : "撤销修改", role: .destructive) {
                    Task { await revert(d.id) }
                }
                Button("取消", role: .cancel) {}
            } message: {
                Text("撤销本身也会记入 MCP 记录，并生成新的 Git 快照。")
            }
        } else {
            VStack(spacing: 8) {
                Image(systemName: "list.bullet.rectangle")
                    .font(.system(size: 26))
                    .foregroundStyle(Theme.textTertiary)
                Text("选择左侧一条记录，查看参数和对记忆的改动")
                    .font(.system(size: 13))
                    .foregroundStyle(Theme.textSecondary)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    @ViewBuilder
    private func actionBar(_ d: MCPLogEntry) -> some View {
        let canRevert = d.canRevert == true
        let canOpen = !d.path.isEmpty && d.pathExists == true
        if canRevert || canOpen || d.reverted || (d.revertable && !(d.revertBlockReason ?? "").isEmpty) {
            HStack(spacing: 8) {
                if canRevert {
                    Button {
                        confirmRevert = true
                    } label: {
                        Label(d.createdFile == true ? "撤销（删除新建的记忆）" : "撤销此次修改", systemImage: "arrow.uturn.backward")
                    }
                    .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                    .disabled(isReverting)
                }
                if canOpen {
                    Button {
                        Task { await state.jumpToMemory(path: d.path) }
                    } label: {
                        Label("在记忆库中打开并编辑", systemImage: "square.and.pencil")
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                }
                if d.reverted {
                    Text("已由 \(d.revertedBy) 于 \(MCPLogFormat.time(d.revertedAt)) 撤销")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textTertiary)
                } else if !canRevert, let reason = d.revertBlockReason, !reason.isEmpty, d.revertable {
                    Text(reason)
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textTertiary)
                }
            }
        }
    }

    private func sectionTitle(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 11.5, weight: .semibold))
            .foregroundStyle(Theme.textTertiary)
    }

    private func metaRow(_ key: String, _ value: String, tint: Color? = nil) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(key)
                .font(.system(size: 12))
                .foregroundStyle(Theme.textTertiary)
                .frame(width: 52, alignment: .leading)
            Text(value)
                .font(.system(size: 12.5))
                .foregroundStyle(tint ?? Theme.textPrimary)
                .textSelection(.enabled)
        }
    }

    // MARK: Loading

    private func reload() async {
        isLoading = true
        errorText = nil
        defer { isLoading = false }
        let api = state.mcpAPI
        do {
            async let logs = api.fetchMCPLogs(kind: filter.kind, status: filter.status, path: pathQuery.trimmingCharacters(in: .whitespaces))
            async let st = api.fetchMCPStats()
            let (l, s) = try await (logs, st)
            items = l.items
            nextBeforeId = l.nextBeforeId
            stats = s
            if let id = selectedId, items.contains(where: { $0.id == id }) {
                detail = try? await api.fetchMCPLog(id: id)
            } else {
                selectedId = nil
                detail = nil
            }
        } catch {
            errorText = Self.describe(error)
        }
    }

    private func loadMore() async {
        guard let before = nextBeforeId else { return }
        do {
            let l = try await state.mcpAPI.fetchMCPLogs(kind: filter.kind, status: filter.status, path: pathQuery, beforeId: before)
            items.append(contentsOf: l.items)
            nextBeforeId = l.nextBeforeId
        } catch {
            errorText = Self.describe(error)
        }
    }

    private func select(_ id: Int) async {
        selectedId = id
        do {
            detail = try await state.mcpAPI.fetchMCPLog(id: id)
        } catch {
            errorText = Self.describe(error)
        }
    }

    private func revert(_ id: Int) async {
        isReverting = true
        defer { isReverting = false }
        do {
            let res = try await state.mcpAPI.revertMCPLog(id: id)
            state.showBanner(res.deleted ? String(localized: "已撤销，新建的记忆已删除") : String(localized: "已撤销，记忆已恢复"))
            await reload()
            await state.refreshMemories()
        } catch {
            errorText = Self.describe(error)
            detail = try? await state.mcpAPI.fetchMCPLog(id: id)
        }
    }

    private static func describe(_ error: Error) -> String {
        if case APIError.httpError(404, _) = error {
            return String(localized: "服务端版本较旧，暂不支持 MCP 记录，请先升级后端")
        }
        return error.localizedDescription
    }
}

// MARK: - Row & pieces

private struct MCPLogRow: View {
    let item: MCPLogEntry
    let isSelected: Bool
    @State private var isHovering = false

    var body: some View {
        HStack(alignment: .top, spacing: 9) {
            MCPKindBadge(kind: item.kind, ok: item.ok, compact: true)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(item.toolLabel)
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    if item.reverted {
                        Text("已撤销").font(.system(size: 10.5, weight: .medium)).foregroundStyle(Theme.textTertiary)
                    } else if !item.ok {
                        Text("失败").font(.system(size: 10.5, weight: .medium)).foregroundStyle(Theme.danger)
                    }
                    Spacer(minLength: 4)
                    Text(MCPLogFormat.time(item.createdAt))
                        .font(.system(size: 10.5).monospacedDigit())
                        .foregroundStyle(Theme.textTertiary)
                }
                if let summary = item.summary, !summary.isEmpty {
                    Text(summary)
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textSecondary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
                Text(item.clientLabel)
                    .font(.system(size: 10.5))
                    .foregroundStyle(Theme.textTertiary)
                    .lineLimit(1)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(isSelected ? Theme.selectionFill : (isHovering ? Theme.hoverFill.opacity(0.6) : .clear))
        )
        .contentShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
        .onHover { isHovering = $0 }
    }
}

private struct MCPKindBadge: View {
    let kind: String
    let ok: Bool
    var compact: Bool = false

    var body: some View {
        let (icon, tint): (String, Color) = {
            if !ok { return ("exclamationmark.triangle", Theme.danger) }
            switch kind {
            case "write": return ("pencil", Theme.warning)
            case "connect": return ("link", Theme.textTertiary)
            default: return ("eye", Theme.accent)
            }
        }()
        Image(systemName: icon)
            .font(.system(size: compact ? 10.5 : 12, weight: .semibold))
            .foregroundStyle(tint)
            .frame(width: compact ? 22 : 26, height: compact ? 22 : 26)
            .background(tint.opacity(0.13), in: RoundedRectangle(cornerRadius: 6, style: .continuous))
            .accessibilityLabel(kind == "write" ? "写入" : kind == "connect" ? "连接" : "读取")
    }
}

struct MCPDiffView: View {
    let diff: String

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(Array(diff.split(separator: "\n", omittingEmptySubsequences: false).enumerated()), id: \.offset) { _, line in
                let text = String(line)
                Text(text.isEmpty ? " " : text)
                    .font(.system(size: 11.5).monospaced())
                    .foregroundStyle(color(for: text))
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 1)
                    .background(background(for: text))
            }
        }
        .textSelection(.enabled)
        .padding(.vertical, 6)
        .background(Theme.codeBg, in: RoundedRectangle(cornerRadius: 9, style: .continuous))
        .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
    }

    private func isHeader(_ t: String) -> Bool { t.hasPrefix("+++") || t.hasPrefix("---") || t.hasPrefix("@@") }

    private func color(for t: String) -> Color {
        isHeader(t) ? Theme.textTertiary : Theme.textPrimary
    }

    private func background(for t: String) -> Color {
        if isHeader(t) { return .clear }
        if t.hasPrefix("+") { return Theme.success.opacity(0.14) }
        if t.hasPrefix("-") { return Theme.danger.opacity(0.13) }
        return .clear
    }
}
