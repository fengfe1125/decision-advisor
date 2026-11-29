import SwiftUI

// MARK: - 新对话首页：问候 + 聊天日历

/// 新对话（尚无消息）时显示在主区域左上方的首页：问候语与可折叠的聊天日历。
struct ChatHomeView: View {
    @Environment(AppState.self) private var state
    /// 底部为悬浮输入框预留的高度
    var bottomInset: CGFloat
    @AppStorage("chatHome.showCalendar") private var showCalendar = true

    private var greeting: String {
        let name = state.accountDisplayName.trimmingCharacters(in: .whitespacesAndNewlines)
        return name.isEmpty ? String(localized: "接下来聊点什么？") : String(localized: "接下来聊点什么，\(name)？")
    }

    var body: some View {
        GeometryReader { geo in
            // 左侧与上方按可用区域比例留白（默认窗口下约 100pt / 36pt），窄窗口时回落到 28pt。
            let leading = min(120, max(28, geo.size.width * 0.13))
            let top = min(48, max(14, geo.size.height * 0.05))
            ScrollView {
                content
                    .frame(maxWidth: .infinity, alignment: .topLeading)
                    .padding(.leading, leading)
                    .padding(.trailing, 28)
                    .padding(.top, top)
                    .padding(.bottom, bottomInset)
            }
            .defaultScrollAnchor(.top)
            .scrollIndicators(.automatic)
        }
    }

    private var content: some View {
        VStack(alignment: .leading, spacing: 12) {
            XiaosiMascot(size: 72)
                .padding(.leading, -6)
                .padding(.bottom, -8)

            HStack(spacing: 8) {
                Text(greeting)
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(Theme.textPrimary)
                    .lineLimit(1)
                    .minimumScaleFactor(0.8)
                if !showCalendar {
                    Button {
                        withAnimation(.spring(response: 0.28, dampingFraction: 0.88)) { showCalendar = true }
                    } label: {
                        Label("聊天日历", systemImage: "calendar")
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                    .padding(.leading, 6)
                    .help("展开聊天日历")
                }
            }
            .padding(.horizontal, 2)

            if showCalendar {
                ChatCalendarCard {
                    withAnimation(.spring(response: 0.28, dampingFraction: 0.88)) { showCalendar = false }
                }
                .frame(width: 300)
                .transition(.opacity.combined(with: .move(edge: .top)))
            }
        }
    }
}

// MARK: - 聊天日历卡片

/// 今天 / 本月 / 累计聊天次数 + 可翻月的月历，有聊天的日子按次数深浅标记。
struct ChatCalendarCard: View {
    @Environment(AppState.self) private var state
    var onCollapse: (() -> Void)? = nil

    /// 当前显示月份的 1 号（本地日历）
    @State private var month: Date = ChatCalendarCard.firstOfMonth(Date())
    @State private var data: ChatCalendarDTO?
    @State private var isLoading = false
    @State private var errorText: String?
    @State private var refreshNonce = 0

    private static let unsupportedText = String(localized: "当前服务器尚未提供聊天日历，部署 v0.25 及以上的后端后即可查看。")

    private static var calendar: Calendar {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = .current
        cal.firstWeekday = 2 // 周一开头
        return cal
    }

    private static func firstOfMonth(_ date: Date) -> Date {
        calendar.date(from: calendar.dateComponents([.year, .month], from: date)) ?? date
    }

    private static func monthKey(_ date: Date) -> String {
        let c = calendar.dateComponents([.year, .month], from: date)
        return String(format: "%04d-%02d", c.year ?? 0, c.month ?? 0)
    }

    private var monthKey: String { Self.monthKey(month) }
    private var isCurrentMonth: Bool { monthKey == Self.monthKey(Date()) }
    private var canGoBack: Bool {
        guard let earliest = data?.earliestMonth else { return false }
        return monthKey > earliest
    }

    private var monthTitle: String {
        month.formatted(.dateTime.year().month(.wide).locale(AppLanguage.locale))
    }

    private var reloadKey: String {
        "\(monthKey)|\(state.activeBaseURL)|\(state.sessions.count)|\(state.isOnline)|\(refreshNonce)"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            header
            if !state.serverSupportsChatCalendar {
                message(icon: "server.rack", text: Self.unsupportedText)
            } else if let data, data.month == monthKey {
                counts(data)
                CalendarGrid(month: month, calendar: Self.calendar, data: data)
            } else if let errorText {
                message(icon: "wifi.exclamationmark", text: errorText, retry: true)
            } else {
                HStack {
                    Spacer()
                    ProgressView().controlSize(.small)
                    Spacer()
                }
                .frame(height: 220)
            }
        }
        .padding(12)
        .glassPanel(cornerRadius: 12, tint: Theme.cardSolid, shadow: false)
        .task(id: reloadKey) { await load() }
    }

    private var header: some View {
        HStack(spacing: 2) {
            Button { shiftMonth(-1) } label: {
                Image(systemName: "chevron.left").font(.system(size: 10, weight: .semibold))
            }
            .buttonStyle(GhostIconButtonStyle(size: 22))
            .disabled(!canGoBack)
            .help("上个月")

            Text(monthTitle)
                .font(.system(size: 13, weight: .semibold).monospacedDigit())
                .foregroundStyle(Theme.textPrimary)
                .frame(minWidth: 78)

            Button { shiftMonth(1) } label: {
                Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold))
            }
            .buttonStyle(GhostIconButtonStyle(size: 22))
            .disabled(isCurrentMonth)
            .help("下个月")

            Spacer(minLength: 4)

            if !isCurrentMonth {
                Button("回到本月") { month = Self.firstOfMonth(Date()) }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
            }
            if isLoading {
                ProgressView().controlSize(.mini).frame(width: 22)
            }
            if let onCollapse {
                Button(action: onCollapse) {
                    Image(systemName: "chevron.up").font(.system(size: 10, weight: .semibold))
                }
                .buttonStyle(GhostIconButtonStyle(size: 22))
                .help("收起聊天日历")
            }
        }
    }

    private func counts(_ d: ChatCalendarDTO) -> some View {
        HStack(spacing: 6) {
            CountCell(title: String(localized: "今天"), value: d.todayChats)
            CountCell(title: isCurrentMonth ? String(localized: "本月") : String(localized: "当月"), value: d.monthChats)
            CountCell(title: String(localized: "累计"), value: d.totalChats)
        }
        .help("一次聊天 = 当天发过言的一个对话；当月有 \(d.activeDays) 天聊过")
    }

    private func message(icon: String, text: String, retry: Bool = false) -> some View {
        VStack(spacing: 8) {
            Image(systemName: icon)
                .font(.system(size: 15))
                .foregroundStyle(Theme.textTertiary)
            Text(text)
                .font(.system(size: 11.5))
                .foregroundStyle(Theme.textSecondary)
                .multilineTextAlignment(.center)
            if retry {
                Button("重试") { refreshNonce += 1 }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 16)
    }

    private func shiftMonth(_ delta: Int) {
        if let next = Self.calendar.date(byAdding: .month, value: delta, to: month) {
            month = Self.firstOfMonth(next)
        }
    }

    private func load() async {
        guard state.serverSupportsChatCalendar, !state.activeAccessToken.isEmpty else { return }
        isLoading = true
        defer { isLoading = false }
        do {
            data = try await state.fetchChatCalendar(month: monthKey)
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

// MARK: - Building blocks

private struct CountCell: View {
    let title: String
    let value: Int

    var body: some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(title)
                .font(.system(size: 10.5, weight: .medium))
                .foregroundStyle(Theme.textTertiary)
            HStack(alignment: .firstTextBaseline, spacing: 2) {
                Text(value.formatted(.number.grouping(.automatic)))
                    .font(.system(size: 16, weight: .semibold, design: .rounded).monospacedDigit())
                    .foregroundStyle(Theme.textPrimary)
                Text("次")
                    .font(.system(size: 10.5))
                    .foregroundStyle(Theme.textTertiary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(Theme.surfaceSubtle.opacity(0.6), in: RoundedRectangle(cornerRadius: 7, style: .continuous))
    }
}

/// 周一开头的月历网格。有聊天的日子用单色圆底，次数越多颜色越深；今天加描边。
private struct CalendarGrid: View {
    let month: Date
    let calendar: Calendar
    let data: ChatCalendarDTO

    private static let weekdays = [
        String(localized: "calendar.weekday.mon", defaultValue: "一"),
        String(localized: "calendar.weekday.tue", defaultValue: "二"),
        String(localized: "calendar.weekday.wed", defaultValue: "三"),
        String(localized: "calendar.weekday.thu", defaultValue: "四"),
        String(localized: "calendar.weekday.fri", defaultValue: "五"),
        String(localized: "calendar.weekday.sat", defaultValue: "六"),
        String(localized: "calendar.weekday.sun", defaultValue: "日"),
    ]
    private static let levelOpacity: [Double] = [0, 0.16, 0.34, 0.58, 0.85]

    private var maxChats: Int { max(1, data.days.map(\.chats).max() ?? 1) }

    /// 月初前的空格数（周一 = 0）
    private var leadingBlanks: Int {
        (calendar.component(.weekday, from: month) + 5) % 7
    }

    private func level(_ chats: Int) -> Int {
        guard chats > 0 else { return 0 }
        return min(4, max(1, Int(ceil(4 * Double(chats) / Double(maxChats)))))
    }

    var body: some View {
        let columns = Array(repeating: GridItem(.flexible(), spacing: 2), count: 7)
        VStack(spacing: 4) {
            LazyVGrid(columns: columns, spacing: 2) {
                ForEach(Self.weekdays, id: \.self) { w in
                    Text(w)
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(Theme.textTertiary)
                        .frame(height: 16)
                }
            }
            LazyVGrid(columns: columns, spacing: 2) {
                ForEach(0..<leadingBlanks, id: \.self) { i in
                    Color.clear.frame(height: 32).id("blank-\(i)")
                }
                ForEach(Array(data.days.enumerated()), id: \.element.id) { idx, day in
                    DayCell(
                        number: idx + 1,
                        day: day,
                        level: level(day.chats),
                        isToday: day.date == data.today,
                        isFuture: day.date > data.today
                    )
                }
            }
        }
    }

    private struct DayCell: View {
        let number: Int
        let day: ChatCalendarDayDTO
        let level: Int
        let isToday: Bool
        let isFuture: Bool

        private var tooltip: String {
            let parts = day.date.split(separator: "-").compactMap { Int($0) }
            let label: String
            if parts.count == 3,
               let date = Calendar(identifier: .gregorian).date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2])) {
                label = date.formatted(.dateTime.month().day().locale(AppLanguage.locale))
            } else {
                label = day.date
            }
            if isFuture { return label }
            return day.chats > 0 ? String(localized: "\(label) · 聊了 \(day.chats) 次（\(day.messages) 条消息）") : String(localized: "\(label) · 没有聊天")
        }

        var body: some View {
            ZStack {
                Circle()
                    .fill(level == 0 ? Color.clear : Theme.accent.opacity(CalendarGrid.levelOpacity[level]))
                if isToday {
                    Circle().strokeBorder(Theme.textPrimary.opacity(0.7), lineWidth: 1)
                }
                Text("\(number)")
                    .font(.system(size: 11.5, weight: isToday ? .semibold : .regular).monospacedDigit())
                    .foregroundStyle(
                        level >= 3 ? Theme.onAccent
                        : (isFuture ? Theme.textTertiary.opacity(0.6) : Theme.textPrimary)
                    )
            }
            .frame(width: 30, height: 30)
            .frame(maxWidth: .infinity)
            .frame(height: 32)
            .contentShape(Rectangle())
            .help(tooltip)
        }
    }
}
