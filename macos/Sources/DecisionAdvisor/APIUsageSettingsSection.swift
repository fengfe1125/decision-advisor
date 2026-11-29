import SwiftUI

// MARK: - 设置 → API 用量

/// 顾问回复消耗的 Token 与按模型的调用分布（数据来自当前服务器的 `/api/stats`）。
struct APIUsageSettingsSection: View {
    @Environment(AppState.self) private var state

    @AppStorage("settings.apiUsage.range") private var range: APIUsageRange = .days30
    @State private var data: APIUsageDTO?
    @State private var isLoading = false
    @State private var errorText: String?
    @State private var refreshNonce = 0

    private static let unsupportedText = String(localized: "当前服务器尚未提供 API 用量统计，部署 v0.25 及以上的后端后即可查看。")

    private var currentData: APIUsageDTO? {
        data?.range == range.rawValue ? data : nil
    }

    private var reloadKey: String {
        "\(range.rawValue)|\(state.activeBaseURL)|\(state.isOnline)|\(refreshNonce)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            SettingsPageHeader(
                title: String(localized: "API 用量"),
                subtitle: String(localized: "顾问每次回复消耗的 Token 与各模型调用情况，数据来自当前连接的服务器")
            )

            if !state.serverSupportsAPIUsage {
                SettingsGroup {
                    CalmEmptyState(icon: "server.rack", title: String(localized: "暂不可用"), subtitle: Self.unsupportedText)
                        .frame(height: 180)
                }
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    SettingsSectionLabel(String(localized: "总览")) {
                        HStack(spacing: 8) {
                            if isLoading {
                                ProgressView().controlSize(.mini)
                            }
                            UnifiedSegmentedControl(
                                options: APIUsageRange.allCases,
                                selection: $range,
                                label: \.label,
                                compact: true
                            )
                            .fixedSize()
                            Button {
                                refreshNonce += 1
                            } label: {
                                Image(systemName: "arrow.clockwise").font(.system(size: 11, weight: .medium))
                            }
                            .buttonStyle(GhostIconButtonStyle(size: 24))
                            .disabled(isLoading)
                            .help("刷新")
                        }
                    }
                    overviewGroup
                }

                VStack(alignment: .leading, spacing: 8) {
                    SettingsSectionLabel(String(localized: "Token 热力图"))
                    heatmapGroup
                }

                VStack(alignment: .leading, spacing: 8) {
                    SettingsSectionLabel(String(localized: "按模型"))
                    modelsGroup
                }

                if let o = currentData?.overview {
                    Text(footnote(o))
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textTertiary)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 2)
                }
            }
        }
        .task(id: reloadKey) { await load() }
    }

    // MARK: Overview

    @ViewBuilder
    private var overviewGroup: some View {
        SettingsGroup {
            if let o = currentData?.overview {
                let t = o.tokens
                UsageRow(title: String(localized: "Token 总量"), value: APIUsageFormat.compact(t.total), detail: APIUsageFormat.integer(t.total))
                SettingsRowDivider()
                UsageRow(title: String(localized: "输入"), value: APIUsageFormat.compact(t.input), detail: APIUsageFormat.integer(t.input))
                SettingsRowDivider()
                UsageRow(title: String(localized: "输出"), value: APIUsageFormat.compact(t.output), detail: APIUsageFormat.integer(t.output))
                SettingsRowDivider()
                UsageRow(
                    title: String(localized: "缓存命中"),
                    value: t.cacheHitRate.map(APIUsageFormat.percent) ?? "—",
                    detail: t.cached > 0 ? String(localized: "命中 \(APIUsageFormat.compact(t.cached)) 输入 Token") : nil
                )
                SettingsRowDivider()
                UsageRow(
                    title: String(localized: "调用次数"),
                    value: APIUsageFormat.integer(o.assistantMessages),
                    detail: String(localized: "已记录 Token 的 \(APIUsageFormat.integer(t.trackedReplies)) 次")
                )
            } else if let errorText {
                errorState(errorText)
            } else {
                loadingState
            }
        }
    }

    // MARK: Heatmap

    /// 热力图固定覆盖近 26 周、与时间范围无关，所以切换范围时沿用上一份数据，不闪加载态。
    @ViewBuilder
    private var heatmapGroup: some View {
        SettingsGroup {
            if let heatmap = data?.heatmap {
                if let layout = TokenHeatmapLayout(start: heatmap.start, counts: heatmap.counts, tokens: heatmap.tokens) {
                    TokenHeatmapCard(layout: layout)
                } else {
                    CalmEmptyState(
                        icon: "square.grid.3x3",
                        title: String(localized: "暂不可用"),
                        subtitle: String(localized: "部署 v0.30 及以上的后端后即可查看每日 Token 热力图。")
                    )
                    .frame(height: 140)
                }
            } else if let errorText {
                errorState(errorText)
            } else {
                loadingState
            }
        }
    }

    // MARK: Models

    @ViewBuilder
    private var modelsGroup: some View {
        SettingsGroup {
            if let models = currentData?.models {
                if models.isEmpty {
                    CalmEmptyState(icon: "cpu", title: String(localized: "暂无调用"), subtitle: String(localized: "这个时间范围内还没有顾问回复"))
                        .frame(height: 140)
                } else {
                    let maxTokens = max(1, models.map(\.tokens).max() ?? 1)
                    ForEach(Array(models.enumerated()), id: \.element.id) { idx, m in
                        ModelUsageRow(model: m, tokenFraction: Double(m.tokens) / Double(maxTokens))
                        if idx < models.count - 1 {
                            SettingsRowDivider()
                        }
                    }
                }
            } else if let errorText {
                errorState(errorText)
            } else {
                loadingState
            }
        }
    }

    private var loadingState: some View {
        HStack {
            Spacer()
            ProgressView().controlSize(.small)
            Spacer()
        }
        .frame(height: 120)
    }

    private func errorState(_ text: String) -> some View {
        VStack(spacing: 10) {
            Text(text)
                .font(.system(size: 12.5))
                .foregroundStyle(Theme.textSecondary)
                .multilineTextAlignment(.center)
            Button("重试") { refreshNonce += 1 }
                .buttonStyle(SubtleOutlineButtonStyle(compact: true))
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 28)
    }

    private func footnote(_ o: APIUsageOverviewDTO) -> String {
        var text = String(localized: "统计顾问对话里每条回复上报的 Token；记忆提炼、导入等后台调用暂不计入。")
        if o.tokens.trackedReplies < o.assistantMessages {
            text += String(localized: "v0.25 之前的回复没有记录 Token，所以已记录次数少于调用次数。")
        }
        return text
    }

    private func load() async {
        guard state.serverSupportsAPIUsage, !state.activeAccessToken.isEmpty else { return }
        isLoading = true
        errorText = nil
        defer { isLoading = false }
        do {
            data = try await state.fetchAPIUsage(range: range.rawValue)
            errorText = nil
        } catch APIError.httpError(404, _) {
            errorText = Self.unsupportedText
        } catch is CancellationError {
            return
        } catch {
            if (error as? URLError)?.code == .cancelled { return }
            errorText = String(localized: "加载失败：\(error.localizedDescription)")
        }
    }
}

// MARK: - Options & formatting

enum APIUsageRange: String, CaseIterable, Identifiable, Hashable {
    case days7 = "7d"
    case days30 = "30d"
    case all
    var id: String { rawValue }
    var label: String {
        switch self {
        case .days7: return String(localized: "7 天")
        case .days30: return String(localized: "30 天")
        case .all: return String(localized: "全部")
        }
    }
}

/// 中文习惯的数字格式：万 / 亿
enum APIUsageFormat {
    static func integer(_ n: Int) -> String {
        n.formatted(.number.grouping(.automatic))
    }

    /// 1,234 → "1,234"；48,800 → "4.9万"；488,300,000 → "4.88亿"
    static func compact(_ n: Int) -> String {
        let v = Double(n)
        guard AppLanguage.isChineseUI else {
            // 英文界面：48,800 → "48.8K"；488,300,000 → "488M"
            return v >= 10_000
                ? v.formatted(.number.notation(.compactName).precision(.fractionLength(0...1)).locale(AppLanguage.locale))
                : integer(n)
        }
        if v >= 100_000_000 {
            return (v / 100_000_000).formatted(.number.precision(.fractionLength(0...2))) + "亿"
        }
        if v >= 10_000 {
            return (v / 10_000).formatted(.number.precision(.fractionLength(0...1))) + "万"
        }
        return integer(n)
    }

    static func percent(_ fraction: Double) -> String {
        fraction.formatted(.percent.precision(.fractionLength(0...1)))
    }
}

// MARK: - Rows

private struct UsageRow: View {
    let title: String
    let value: String
    var detail: String? = nil

    var body: some View {
        HStack(spacing: 12) {
            Text(title)
                .font(.system(size: 13))
                .foregroundStyle(Theme.textPrimary)
            Spacer()
            // 数值不足一万时缩写与精确值相同，避免同一个数字显示两遍
            if let detail, detail != value {
                Text(detail)
                    .font(.system(size: 11.5).monospacedDigit())
                    .foregroundStyle(Theme.textTertiary)
            }
            Text(value)
                .font(.system(size: 13, weight: .semibold).monospacedDigit())
                .foregroundStyle(Theme.textPrimary)
                .frame(minWidth: 64, alignment: .trailing)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 11)
    }
}

private struct ModelUsageRow: View {
    let model: APIUsageModelDTO
    let tokenFraction: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(model.model)
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Text([model.providerName, String(localized: "\(model.sessions) 个对话")].filter { !$0.isEmpty }.joined(separator: " · "))
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textTertiary)
                }
                Spacer(minLength: 8)
                VStack(alignment: .trailing, spacing: 2) {
                    Text(model.tokens > 0 ? "\(APIUsageFormat.compact(model.tokens)) Token" : "Token 未记录")
                        .font(.system(size: 13, weight: .semibold).monospacedDigit())
                        .foregroundStyle(model.tokens > 0 ? Theme.textPrimary : Theme.textTertiary)
                    Text("\(APIUsageFormat.integer(model.replies)) 次调用 · 占 \(APIUsageFormat.percent(model.share))")
                        .font(.system(size: 11.5).monospacedDigit())
                        .foregroundStyle(Theme.textTertiary)
                }
            }
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(Theme.selectionFill)
                    Capsule()
                        .fill(Theme.accent.opacity(0.7))
                        .frame(width: max(tokenFraction > 0 ? 3 : 0, geo.size.width * min(1, tokenFraction)))
                }
            }
            .frame(height: 4)
            .help("按 Token 用量比较")
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 11)
    }
}

// MARK: - Token 热力图（GET /api/stats → heatmap，v0.30+ 带每日 Token）

/// 把服务器返回的逐日数组排成「列 = 周、行 = 周一…周日」的网格，并按 Token 量分 5 档着色。
struct TokenHeatmapLayout: Sendable {
    struct Day: Identifiable, Hashable, Sendable {
        let index: Int
        let year: Int
        let month: Int
        let day: Int
        let tokens: Int
        let messages: Int
        var id: Int { index }
        /// 0 = 周一 … 6 = 周日（服务器保证首日是周一）
        var weekday: Int { index % 7 }

        var title: String {
            guard !AppLanguage.isChineseUI,
                  let date = Calendar(identifier: .gregorian).date(from: DateComponents(year: year, month: month, day: day))
            else { return "\(month)月\(day)日 周\(TokenHeatmapLayout.weekdayNames[weekday])" }
            return date.formatted(.dateTime.weekday(.abbreviated).month(.abbreviated).day().locale(AppLanguage.locale))
        }
    }

    static let weekdayNames = [
        String(localized: "calendar.weekday.mon", defaultValue: "一"),
        String(localized: "calendar.weekday.tue", defaultValue: "二"),
        String(localized: "calendar.weekday.wed", defaultValue: "三"),
        String(localized: "calendar.weekday.thu", defaultValue: "四"),
        String(localized: "calendar.weekday.fri", defaultValue: "五"),
        String(localized: "calendar.weekday.sat", defaultValue: "六"),
        String(localized: "calendar.weekday.sun", defaultValue: "日"),
    ]

    /// 列顶部的月份标签：中文「11月」，英文「Nov」。
    static func monthLabel(_ month: Int) -> String {
        guard !AppLanguage.isChineseUI else { return "\(month)月" }
        var calendar = Calendar(identifier: .gregorian)
        calendar.locale = AppLanguage.locale
        let symbols = calendar.shortMonthSymbols
        return (1...symbols.count).contains(month) ? symbols[month - 1] : "\(month)"
    }

    let days: [Day]
    let weeks: Int
    let totalTokens: Int
    let maxTokens: Int
    let activeDays: Int
    /// 每一列（周）顶部的月份标签；只在该周包含某月 1 号时显示。
    let monthLabels: [String?]

    /// 旧服务器（v0.30 之前）没有 `tokens` 数组时返回 nil。
    init?(start: String, counts: [Int], tokens: [Int]?) {
        guard let tokens, !tokens.isEmpty else { return nil }
        let parts = start.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3 else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = .current
        guard let first = calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2], hour: 12)) else {
            return nil
        }

        var items: [Day] = []
        items.reserveCapacity(tokens.count)
        for (i, value) in tokens.enumerated() {
            guard let date = calendar.date(byAdding: .day, value: i, to: first) else { continue }
            let c = calendar.dateComponents([.year, .month, .day], from: date)
            items.append(Day(
                index: i,
                year: c.year ?? 0,
                month: c.month ?? 0,
                day: c.day ?? 0,
                tokens: max(0, value),
                messages: i < counts.count ? counts[i] : 0
            ))
        }
        days = items
        weeks = (items.count + 6) / 7
        totalTokens = items.reduce(0) { $0 + $1.tokens }
        maxTokens = items.map(\.tokens).max() ?? 0
        activeDays = items.filter { $0.tokens > 0 }.count

        var labels = [String?](repeating: nil, count: weeks)
        for d in items where d.day == 1 {
            labels[d.index / 7] = Self.monthLabel(d.month)
        }
        // 第一列没有 1 号时也标上月份，除非紧挨着下一个标签会重叠。
        if let firstDay = items.first, !labels.prefix(3).contains(where: { $0 != nil }) {
            labels[0] = Self.monthLabel(firstDay.month)
        }
        monthLabels = labels
    }

    func day(week: Int, weekday: Int) -> Day? {
        let i = week * 7 + weekday
        return i < days.count ? days[i] : nil
    }

    /// 0 = 无用量；1…4 按 √(当日 / 最高) 分档，避免一两天的高峰把其余日子都压成最浅色。
    func level(of day: Day) -> Int {
        guard day.tokens > 0, maxTokens > 0 else { return 0 }
        let ratio = (Double(day.tokens) / Double(maxTokens)).squareRoot()
        return min(4, max(1, Int((ratio * 4).rounded(.up))))
    }

    func detail(for day: Day) -> String {
        guard day.tokens > 0 else {
            return day.messages > 0 ? String(localized: "\(day.title) · \(day.messages) 条消息，未记录 Token") : String(localized: "\(day.title) · 没有用量")
        }
        return String(localized: "\(day.title) · \(APIUsageFormat.compact(day.tokens)) Token · \(day.messages) 条消息")
    }
}

// MARK: - Token 热力图视图

private struct TokenHeatmapCard: View {
    let layout: TokenHeatmapLayout
    @State private var hovered: TokenHeatmapLayout.Day?

    private let gap: CGFloat = 3
    private let labelWidth: CGFloat = 18
    private let maxCell: CGFloat = 15

    private var focusDay: TokenHeatmapLayout.Day? { hovered ?? layout.days.last }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .firstTextBaseline, spacing: 22) {
                stat(String(localized: "近 \(layout.weeks) 周"), APIUsageFormat.compact(layout.totalTokens), unit: "Token")
                stat(String(localized: "有用量"), "\(layout.activeDays)", unit: String(localized: "天"))
                stat(String(localized: "单日最高"), APIUsageFormat.compact(layout.maxTokens), unit: "Token")
                Spacer(minLength: 0)
            }

            grid
                .frame(maxWidth: labelWidth + CGFloat(layout.weeks) * (maxCell + gap), alignment: .leading)

            HStack(spacing: 8) {
                Text(focusDay.map(layout.detail(for:)) ?? " ")
                    .font(.system(size: 11.5).monospacedDigit())
                    .foregroundStyle(hovered == nil ? Theme.textTertiary : Theme.textSecondary)
                    .lineLimit(1)
                Spacer(minLength: 8)
                legend
            }
        }
        .padding(16)
    }

    private func stat(_ title: String, _ value: String, unit: String) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(title)
                .font(.system(size: 11.5))
                .foregroundStyle(Theme.textTertiary)
            HStack(alignment: .firstTextBaseline, spacing: 3) {
                Text(value)
                    .font(.system(size: 17, weight: .semibold).monospacedDigit())
                    .foregroundStyle(Theme.textPrimary)
                Text(unit)
                    .font(.system(size: 11.5))
                    .foregroundStyle(Theme.textTertiary)
            }
        }
    }

    private var grid: some View {
        VStack(alignment: .leading, spacing: gap) {
            HStack(spacing: gap) {
                Color.clear.frame(width: labelWidth, height: 12)
                ForEach(0..<layout.weeks, id: \.self) { week in
                    Color.clear
                        .frame(maxWidth: .infinity, minHeight: 12, maxHeight: 12)
                        .overlay(alignment: .leading) {
                            if let label = layout.monthLabels[week] {
                                Text(label)
                                    .font(.system(size: 10))
                                    .foregroundStyle(Theme.textTertiary)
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
                                    .font(.system(size: 10))
                                    .foregroundStyle(Theme.textTertiary)
                                    .fixedSize()
                            }
                        }
                    ForEach(0..<layout.weeks, id: \.self) { week in
                        cell(layout.day(week: week, weekday: weekday))
                    }
                }
            }
        }
        .onHover { inside in
            if !inside { hovered = nil }
        }
    }

    @ViewBuilder
    private func cell(_ day: TokenHeatmapLayout.Day?) -> some View {
        let shape = RoundedRectangle(cornerRadius: 3, style: .continuous)
        if let day {
            shape
                .fill(TokenHeatmapPalette.fill(level: layout.level(of: day)))
                .overlay(shape.strokeBorder(Theme.textPrimary.opacity(hovered == day ? 0.55 : 0), lineWidth: 1))
                .aspectRatio(1, contentMode: .fit)
                .contentShape(shape)
                .onHover { inside in
                    if inside { hovered = day }
                }
                .help(layout.detail(for: day))
        } else {
            // 本周还没到的日子留空
            Color.clear.aspectRatio(1, contentMode: .fit)
        }
    }

    private var legend: some View {
        HStack(spacing: 3) {
            Text("少")
                .font(.system(size: 10.5))
                .foregroundStyle(Theme.textTertiary)
            ForEach(0..<5, id: \.self) { level in
                RoundedRectangle(cornerRadius: 2.5, style: .continuous)
                    .fill(TokenHeatmapPalette.fill(level: level))
                    .frame(width: 10, height: 10)
            }
            Text("多")
                .font(.system(size: 10.5))
                .foregroundStyle(Theme.textTertiary)
        }
    }
}

private enum TokenHeatmapPalette {
    static func fill(level: Int) -> Color {
        switch level {
        case 0: return Theme.selectionFill
        case 1: return Theme.accent.opacity(0.28)
        case 2: return Theme.accent.opacity(0.5)
        case 3: return Theme.accent.opacity(0.74)
        default: return Theme.accent
        }
    }
}
