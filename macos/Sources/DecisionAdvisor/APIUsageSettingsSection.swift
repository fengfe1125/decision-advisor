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

    private static let unsupportedText = "当前服务器尚未提供 API 用量统计，部署 v0.25 及以上的后端后即可查看。"

    private var currentData: APIUsageDTO? {
        data?.range == range.rawValue ? data : nil
    }

    private var reloadKey: String {
        "\(range.rawValue)|\(state.activeBaseURL)|\(state.isOnline)|\(refreshNonce)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            SettingsPageHeader(
                title: "API 用量",
                subtitle: "顾问每次回复消耗的 Token 与各模型调用情况，数据来自当前连接的服务器"
            )

            if !state.serverSupportsAPIUsage {
                SettingsGroup {
                    CalmEmptyState(icon: "server.rack", title: "暂不可用", subtitle: Self.unsupportedText)
                        .frame(height: 180)
                }
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    SettingsSectionLabel("总览") {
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
                    SettingsSectionLabel("按模型")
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
                UsageRow(title: "Token 总量", value: APIUsageFormat.compact(t.total), detail: APIUsageFormat.integer(t.total))
                SettingsRowDivider()
                UsageRow(title: "输入", value: APIUsageFormat.compact(t.input), detail: APIUsageFormat.integer(t.input))
                SettingsRowDivider()
                UsageRow(title: "输出", value: APIUsageFormat.compact(t.output), detail: APIUsageFormat.integer(t.output))
                SettingsRowDivider()
                UsageRow(
                    title: "缓存命中",
                    value: t.cacheHitRate.map(APIUsageFormat.percent) ?? "—",
                    detail: t.cached > 0 ? "命中 \(APIUsageFormat.compact(t.cached)) 输入 Token" : nil
                )
                SettingsRowDivider()
                UsageRow(
                    title: "调用次数",
                    value: APIUsageFormat.integer(o.assistantMessages),
                    detail: "已记录 Token 的 \(APIUsageFormat.integer(t.trackedReplies)) 次"
                )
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
                    CalmEmptyState(icon: "cpu", title: "暂无调用", subtitle: "这个时间范围内还没有顾问回复")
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
        var text = "统计顾问对话里每条回复上报的 Token；记忆提炼、导入等后台调用暂不计入。"
        if o.tokens.trackedReplies < o.assistantMessages {
            text += "v0.25 之前的回复没有记录 Token，所以已记录次数少于调用次数。"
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
            errorText = "加载失败：\(error.localizedDescription)"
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
        case .days7: return "7 天"
        case .days30: return "30 天"
        case .all: return "全部"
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
                    Text([model.providerName, "\(model.sessions) 个对话"].filter { !$0.isEmpty }.joined(separator: " · "))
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
