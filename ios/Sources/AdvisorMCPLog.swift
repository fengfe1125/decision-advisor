import SwiftUI

// MARK: - DTOs (/api/mcp/*, v0.49) — 解码器使用 convertFromSnakeCase

struct MCPLogDTO: Decodable, Identifiable, Hashable, Sendable {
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
}

struct MCPLogsResponseDTO: Decodable, Sendable {
    let items: [MCPLogDTO]
    let nextBeforeId: Int?
}

struct MCPStatsDTO: Decodable, Sendable {
    struct Totals: Decodable, Sendable {
        let calls: Int
        let reads: Int
        let writes: Int
        let errors: Int
        let reverted: Int
    }

    let totals: Totals
    let lastCallAt: String?
}

struct MCPRevertDTO: Decodable, Sendable {
    let ok: Bool
    let path: String
    let deleted: Bool
}

extension AdvisorAPI {
    func fetchMCPLogs(kind: String, status: String, beforeId: Int? = nil) async throws -> MCPLogsResponseDTO {
        var query = [URLQueryItem(name: "limit", value: "40")]
        if !kind.isEmpty { query.append(URLQueryItem(name: "kind", value: kind)) }
        if !status.isEmpty { query.append(URLQueryItem(name: "status", value: status)) }
        if let beforeId { query.append(URLQueryItem(name: "before_id", value: String(beforeId))) }
        return try await request("api/mcp/logs", query: query)
    }

    func fetchMCPLog(id: Int) async throws -> MCPLogDTO {
        try await request("api/mcp/logs/\(id)")
    }

    func fetchMCPStats() async throws -> MCPStatsDTO {
        try await request("api/mcp/stats", query: [
            URLQueryItem(name: "days", value: "14"),
            URLQueryItem(name: "tz", value: TimeZone.current.identifier),
        ])
    }

    func revertMCPLog(id: Int) async throws -> MCPRevertDTO {
        try await request("api/mcp/logs/\(id)/revert", method: "POST", body: ["source": "ios"])
    }
}

private enum MCPFilter: String, CaseIterable, Identifiable {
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

private enum MCPTime {
    static func date(_ iso: String) -> Date? { try? Date(iso, strategy: .iso8601) }

    static func short(_ iso: String) -> String {
        guard let d = date(iso) else { return String(iso.prefix(16)) }
        return d.formatted(.dateTime.month(.twoDigits).day(.twoDigits).hour().minute())
    }

    static func relative(_ iso: String?) -> String {
        guard let iso, let d = date(iso) else { return String(localized: "还没有 Agent 调用过") }
        return d.formatted(.relative(presentation: .named))
    }
}

private func describeMCPError(_ error: Error) -> String {
    if let e = error as? AdvisorAPI.APIError, e.status == 404 {
        return String(localized: "服务端版本较旧，暂不支持 MCP 记录，请先升级后端")
    }
    return error.localizedDescription
}

// MARK: - 设置 → MCP 记录

struct MCPLogSettingsView: View {
    @ObservedObject var model: AdvisorModel

    @State private var filter: MCPFilter = .all
    @State private var items: [MCPLogDTO] = []
    @State private var nextBeforeId: Int?
    @State private var stats: MCPStatsDTO?
    @State private var loading = false
    @State private var errorText: String?

    var body: some View {
        List {
            if !model.online {
                OfflineNoticeSection()
            }

            if let stats {
                Section {
                    HStack(spacing: 0) {
                        stat(String(localized: "调用"), stats.totals.calls)
                        stat(String(localized: "写入"), stats.totals.writes)
                        stat(String(localized: "失败"), stats.totals.errors, tint: stats.totals.errors > 0 ? AdvisorTheme.coral : nil)
                        stat(String(localized: "已撤销"), stats.totals.reverted)
                    }
                    .padding(.vertical, 2)
                } header: {
                    Text("近 14 天")
                } footer: {
                    Text("最近一次调用：\(MCPTime.relative(stats.lastCallAt))")
                }
            }

            Section {
                Picker("筛选", selection: $filter) {
                    ForEach(MCPFilter.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                .listRowBackground(Color.clear)
                .listRowInsets(EdgeInsets())
            }

            if let errorText {
                Section {
                    Label(errorText, systemImage: "exclamationmark.triangle")
                        .font(.footnote)
                        .foregroundStyle(AdvisorTheme.coral)
                }
            }

            if items.isEmpty && !loading && errorText == nil {
                Section {
                    ContentUnavailableView(
                        filter == .all ? "还没有 MCP 调用记录" : "没有符合条件的记录",
                        systemImage: "point.3.connected.trianglepath.dotted",
                        description: Text("在 ChatGPT、Claude Code 等 Agent 里接入 MCP 后，它们读取和修改记忆的每一步都会出现在这里。")
                    )
                }
            } else {
                Section {
                    ForEach(items) { item in
                        NavigationLink {
                            MCPLogDetailView(model: model, id: item.id) {
                                Task { await reload() }
                            }
                        } label: {
                            MCPLogRowView(item: item)
                        }
                    }
                    if nextBeforeId != nil {
                        Button("加载更多") { Task { await loadMore() } }
                            .frame(maxWidth: .infinity)
                    }
                } footer: {
                    Text("写入类记录可以撤销，或直接打开那篇记忆编辑。")
                }
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("MCP 记录")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                if loading {
                    ProgressView()
                } else {
                    Button("刷新", systemImage: "arrow.clockwise") { Task { await reload() } }
                        .disabled(!model.online)
                }
            }
        }
        .task { await reload() }
        .refreshable { await reload() }
        .onChange(of: filter) { _, _ in Task { await reload() } }
    }

    private func stat(_ label: String, _ value: Int, tint: Color? = nil) -> some View {
        VStack(spacing: 2) {
            Text("\(value)")
                .font(.title3.weight(.semibold).monospacedDigit())
                .foregroundStyle(tint ?? AdvisorTheme.ink)
            Text(label)
                .font(.caption2)
                .foregroundStyle(AdvisorTheme.secondaryInk)
        }
        .frame(maxWidth: .infinity)
    }

    private func reload() async {
        guard model.online else { return }
        loading = true
        defer { loading = false }
        do {
            let api = try model.mcpAPI()
            async let logs = api.fetchMCPLogs(kind: filter.kind, status: filter.status)
            async let st = api.fetchMCPStats()
            let (l, s) = try await (logs, st)
            items = l.items
            nextBeforeId = l.nextBeforeId
            stats = s
            errorText = nil
        } catch {
            errorText = describeMCPError(error)
        }
    }

    private func loadMore() async {
        guard let before = nextBeforeId else { return }
        do {
            let l = try await model.mcpAPI().fetchMCPLogs(kind: filter.kind, status: filter.status, beforeId: before)
            items.append(contentsOf: l.items)
            nextBeforeId = l.nextBeforeId
        } catch {
            errorText = describeMCPError(error)
        }
    }
}

private struct MCPKindIcon: View {
    let kind: String
    let ok: Bool

    var body: some View {
        let (icon, tint): (String, Color) = {
            if !ok { return ("exclamationmark.triangle", AdvisorTheme.coral) }
            switch kind {
            case "write": return ("pencil", AdvisorTheme.warning)
            case "connect": return ("link", AdvisorTheme.secondaryInk)
            default: return ("eye", AdvisorTheme.accentInk)
            }
        }()
        Image(systemName: icon)
            .font(.system(size: 13, weight: .semibold))
            .foregroundStyle(tint)
            .frame(width: 28, height: 28)
            .background(tint.opacity(0.14), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
            .accessibilityLabel(!ok ? "失败" : kind == "write" ? "写入" : kind == "connect" ? "连接" : "读取")
    }
}

private struct MCPLogRowView: View {
    let item: MCPLogDTO

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            MCPKindIcon(kind: item.kind, ok: item.ok)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(item.toolLabel)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(AdvisorTheme.ink)
                    if item.reverted {
                        Text("已撤销").font(.caption2.weight(.medium)).foregroundStyle(AdvisorTheme.tertiaryInk)
                    }
                    Spacer(minLength: 4)
                    Text(MCPTime.short(item.createdAt))
                        .font(.caption2.monospacedDigit())
                        .foregroundStyle(AdvisorTheme.tertiaryInk)
                }
                if let summary = item.summary, !summary.isEmpty {
                    Text(summary)
                        .font(.caption)
                        .foregroundStyle(AdvisorTheme.secondaryInk)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
                Text(item.clientLabel)
                    .font(.caption2)
                    .foregroundStyle(AdvisorTheme.tertiaryInk)
                    .lineLimit(1)
            }
        }
        .padding(.vertical, 2)
    }
}

// MARK: - 详情：参数、改动、撤销与编辑

private struct MCPLogDetailView: View {
    @ObservedObject var model: AdvisorModel
    let id: Int
    let onChange: () -> Void

    @State private var detail: MCPLogDTO?
    @State private var errorText: String?
    @State private var reverting = false
    @State private var confirmRevert = false

    var body: some View {
        List {
            if let errorText {
                Section {
                    Label(errorText, systemImage: "exclamationmark.triangle")
                        .font(.footnote)
                        .foregroundStyle(AdvisorTheme.coral)
                }
            }
            if let d = detail {
                Section {
                    row(String(localized: "时间"), MCPTime.short(d.createdAt))
                    row(String(localized: "客户端"), d.clientLabel)
                    row(String(localized: "工具"), d.tool)
                    if !d.path.isEmpty { row(String(localized: "记忆"), d.path) }
                    if !d.snapshot.isEmpty { row(String(localized: "快照"), d.snapshot) }
                    if d.ok {
                        row(String(localized: "结果"), String(localized: "成功 · \(Int(d.durationMs)) ms"))
                    } else {
                        Text(d.error)
                            .font(.footnote)
                            .foregroundStyle(AdvisorTheme.coral)
                    }
                } header: {
                    Text(d.toolLabel)
                }

                if d.canRevert == true || (!d.path.isEmpty && d.pathExists == true) || d.reverted || !(d.revertBlockReason ?? "").isEmpty {
                    Section {
                        if d.canRevert == true {
                            Button(role: .destructive) {
                                confirmRevert = true
                            } label: {
                                Label(d.createdFile == true ? "撤销（删除新建的记忆）" : "撤销此次修改", systemImage: "arrow.uturn.backward")
                            }
                            .disabled(reverting || !model.online)
                        }
                        if !d.path.isEmpty, d.pathExists == true {
                            Button {
                                Task { await model.openMemory(d.path) }
                            } label: {
                                Label("打开并编辑这篇记忆", systemImage: "square.and.pencil")
                            }
                            .disabled(!model.online)
                        }
                    } footer: {
                        if d.reverted {
                            Text("已由 \(d.revertedBy) 于 \(MCPTime.short(d.revertedAt)) 撤销")
                        } else if d.canRevert != true, d.revertable, let reason = d.revertBlockReason, !reason.isEmpty {
                            Text(reason)
                        }
                    }
                }

                if let diff = d.diff, !diff.isEmpty {
                    Section("记忆改动（私密段落已隐藏）") {
                        ScrollView(.horizontal, showsIndicators: false) {
                            VStack(alignment: .leading, spacing: 0) {
                                ForEach(Array(diff.split(separator: "\n", omittingEmptySubsequences: false).enumerated()), id: \.offset) { _, line in
                                    diffLine(String(line))
                                }
                            }
                            .padding(.vertical, 4)
                        }
                        .listRowInsets(EdgeInsets(top: 4, leading: 8, bottom: 4, trailing: 8))
                    }
                }

                if let args = d.argsPretty {
                    Section("调用参数") {
                        Text(args)
                            .font(.caption.monospaced())
                            .foregroundStyle(AdvisorTheme.secondaryInk)
                            .textSelection(.enabled)
                    }
                }
            } else if errorText == nil {
                Section { ProgressView().frame(maxWidth: .infinity) }
            }
        }
        .listStyle(.insetGrouped)
        .navigationTitle("#\(id)")
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable { await load() }
        .confirmationDialog(
            detail?.createdFile == true ? "撤销会删除这篇由 Agent 新建的记忆" : "把这篇记忆恢复到这次修改之前？",
            isPresented: $confirmRevert,
            titleVisibility: .visible
        ) {
            Button(detail?.createdFile == true ? "删除并撤销" : "撤销修改", role: .destructive) {
                Task { await revert() }
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text("撤销本身也会记入 MCP 记录，并生成新的 Git 快照。")
        }
    }

    private func row(_ key: String, _ value: String) -> some View {
        LabeledContent(key) {
            Text(value)
                .font(.footnote)
                .foregroundStyle(AdvisorTheme.ink)
                .multilineTextAlignment(.trailing)
                .textSelection(.enabled)
        }
        .font(.footnote)
    }

    private func diffLine(_ text: String) -> some View {
        let header = text.hasPrefix("+++") || text.hasPrefix("---") || text.hasPrefix("@@")
        let bg: Color = header ? .clear : text.hasPrefix("+") ? Color.green.opacity(0.15) : text.hasPrefix("-") ? Color.red.opacity(0.13) : .clear
        return Text(text.isEmpty ? " " : text)
            .font(.caption2.monospaced())
            .foregroundStyle(header ? AdvisorTheme.tertiaryInk : AdvisorTheme.ink)
            .padding(.horizontal, 4)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(bg)
    }

    private func load() async {
        do {
            detail = try await model.mcpAPI().fetchMCPLog(id: id)
            errorText = nil
        } catch {
            errorText = describeMCPError(error)
        }
    }

    private func revert() async {
        reverting = true
        defer { reverting = false }
        do {
            let res = try await model.mcpAPI().revertMCPLog(id: id)
            model.notice = res.deleted ? String(localized: "已撤销，新建的记忆已删除") : String(localized: "已撤销，记忆已恢复")
            onChange()
        } catch {
            errorText = describeMCPError(error)
        }
        await load()
    }
}
