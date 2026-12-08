import AppKit
import SwiftUI

struct ContentView: View {
    @Environment(AppState.self) private var state

    var body: some View {
        @Bindable var state = state

        ZStack {
            MintBackdrop()

            HStack(spacing: 0) {
                if state.isSidebarVisible {
                    Group {
                        if state.selectedSection == .settings {
                            SettingsSidebarView()
                        } else {
                            UnifiedSidebarView()
                        }
                    }
                    .frame(width: Theme.sidebarWidth)
                    .sidebarPanel()
                    .transition(.move(edge: .leading).combined(with: .opacity))
                }

                ZStack(alignment: .top) {
                    Group {
                        switch state.selectedSection {
                        case .chat:
                            ChatView()
                        case .memories:
                            MemoriesView()
                        case .inbox:
                            InboxView()
                        case .mcpLog:
                            MCPLogView()
                        case .settings:
                            SettingsView()
                        }
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)

                    if let banner = state.statusBanner {
                        ToastBannerView(message: banner)
                            .padding(.top, Theme.headerHeight + 10)
                            .transition(.move(edge: .top).combined(with: .opacity))
                            .zIndex(100)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .animation(.spring(response: 0.28, dampingFraction: 0.85), value: state.statusBanner)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .ignoresSafeArea(.all, edges: .top)
        .tint(Theme.accent)
        .animation(.spring(response: 0.28, dampingFraction: 0.88), value: state.isSidebarVisible)
        .sheet(isPresented: $state.showProposalSheet) {
            ProposalConfirmationSheet()
                .environment(state)
        }
        .sheet(isPresented: $state.showOnboardingSheet) {
            OnboardingSheetView()
                .environment(state)
        }
        .sheet(isPresented: $state.showImportSheet) {
            MemoryImportSheetView()
                .environment(state)
        }
        .sheet(isPresented: $state.showAccountSheet) {
            AccountSheetView()
                .environment(state)
        }
    }
}

/// 侧边栏隐藏时，出现在各页面工具栏左侧的“显示侧边栏 / 新建对话 / 返回”按钮组。
struct SidebarRevealButtons: View {
    @Environment(AppState.self) private var state
    var showNewChat: Bool = false
    var showExitSettings: Bool = false

    var body: some View {
        if !state.isSidebarVisible {
            HStack(spacing: 2) {
                Button {
                    withAnimation(.spring(response: 0.26, dampingFraction: 0.88)) {
                        state.isSidebarVisible = true
                    }
                } label: {
                    Image(systemName: "sidebar.left")
                        .font(.system(size: 13.5))
                }
                .buttonStyle(GhostIconButtonStyle(size: 28))
                .help("显示侧边栏 (⌘\\)")

                if showExitSettings {
                    Button {
                        withAnimation(.easeOut(duration: 0.18)) {
                            state.exitSettings()
                        }
                    } label: {
                        Image(systemName: "chevron.left")
                            .font(.system(size: 12, weight: .semibold))
                    }
                    .buttonStyle(GhostIconButtonStyle(size: 28))
                    .help("返回")
                }

                if showNewChat {
                    Button {
                        state.startNewChat()
                    } label: {
                        Image(systemName: "square.and.pencil")
                            .font(.system(size: 13))
                    }
                    .buttonStyle(GhostIconButtonStyle(size: 28))
                    .help("新建对话 (⌘N)")
                }
            }
            .padding(.leading, Theme.trafficLightClearance - 14)
        }
    }
}

// MARK: - Linear-Style Settings Sidebar

private struct SettingsSidebarView: View {
    @Environment(AppState.self) private var state
    @Environment(UpdateChecker.self) private var updater
    @State private var isBackHovering = false

    var body: some View {
        VStack(spacing: 0) {
            // Traffic-light row
            ZStack(alignment: .top) {
                WindowDragHandle()
                HStack(spacing: 8) {
                    Spacer()
                    Button {
                        withAnimation(.spring(response: 0.26, dampingFraction: 0.88)) {
                            state.isSidebarVisible = false
                        }
                    } label: {
                        Image(systemName: "sidebar.left")
                            .font(.system(size: 13.5, weight: .regular))
                    }
                    .buttonStyle(GhostIconButtonStyle(size: 28))
                    .help("隐藏侧边栏 (⌘\\)")
                }
                .padding(.leading, Theme.trafficLightClearance)
                .padding(.trailing, 10)
                .frame(height: 30)
            }
            .frame(height: 44)

            // Back to workspace button
            Button {
                withAnimation(.easeOut(duration: 0.16)) {
                    state.exitSettings()
                }
            } label: {
                HStack(spacing: 7) {
                    Image(systemName: "chevron.left")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(Theme.textSecondary)
                    Text("返回应用")
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(isBackHovering ? Theme.textPrimary : Theme.textSecondary)
                    Spacer()
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 7)
                .background(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(isBackHovering ? Theme.hoverFill : .clear)
                )
                .contentShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            }
            .buttonStyle(.plain)
            .onHover { isBackHovering = $0 }
            .padding(.horizontal, 8)
            .padding(.bottom, 12)

            // Section label
            HStack {
                Text("设置")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(Theme.textTertiary)
                Spacer()
            }
            .padding(.horizontal, 18)
            .padding(.bottom, 6)

            // Settings vertical navigation
            VStack(spacing: 2) {
                ForEach(SettingsTab.allCases) { tab in
                    SettingsSidebarRow(
                        tab: tab,
                        isSelected: state.activeSettingsTab == tab,
                        showUpdateDot: tab == .about && updater.hasUpdate
                    ) {
                        withAnimation(.easeOut(duration: 0.14)) {
                            state.activeSettingsTab = tab
                        }
                    }
                }
            }
            .padding(.horizontal, 8)

            Spacer()

            // Minimal footer
            Rectangle()
                .fill(Theme.sidebarEdge)
                .frame(height: 0.5)

            HStack(spacing: 6) {
                StatusDot(status: state.isOnline ? .ready : .warning, size: 6)
                Text(state.isOnline ? "已同步" : "离线")
                    .font(.system(size: 11.5))
                    .foregroundStyle(Theme.textTertiary)
                Spacer()
                Text("v\(updater.currentVersion)")
                    .font(.system(size: 11).monospacedDigit())
                    .foregroundStyle(Theme.textTertiary)
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 12)
        }
    }
}

private struct SettingsSidebarRow: View {
    let tab: SettingsTab
    let isSelected: Bool
    let showUpdateDot: Bool
    let action: () -> Void
    @State private var isHovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 9) {
                Image(systemName: tab.icon)
                    .font(.system(size: 13, weight: isSelected ? .medium : .regular))
                    .foregroundStyle(isSelected ? Theme.textPrimary : Theme.textSecondary)
                    .frame(width: 18)

                Text(tab.title)
                    .font(.system(size: 13, weight: isSelected ? .semibold : .regular))
                    .foregroundStyle(isSelected ? Theme.textPrimary : Theme.textSecondary)

                Spacer()

                if showUpdateDot {
                    StatusDot(status: .warning, size: 6)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(
                        isSelected
                        ? Theme.selectionFill
                        : (isHovering ? Theme.hoverFill.opacity(0.65) : .clear)
                    )
            )
            .contentShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        }
        .buttonStyle(.plain)
        .onHover { isHovering = $0 }
    }
}

// MARK: - Docked Main Sidebar

private struct UnifiedSidebarView: View {
    @Environment(AppState.self) private var state
    @State private var isNewChatHovering = false

    var body: some View {
        VStack(spacing: 0) {
            // Traffic-light row (button centered at y = 15pt to align with window traffic lights)
            ZStack(alignment: .top) {
                WindowDragHandle()
                HStack(spacing: 8) {
                    Spacer()
                    Button {
                        withAnimation(.spring(response: 0.26, dampingFraction: 0.88)) {
                            state.isSidebarVisible = false
                        }
                    } label: {
                        Image(systemName: "sidebar.left")
                            .font(.system(size: 13.5, weight: .regular))
                    }
                    .buttonStyle(GhostIconButtonStyle(size: 28))
                    .help("隐藏侧边栏 (⌘\\)")
                }
                .padding(.leading, Theme.trafficLightClearance)
                .padding(.trailing, 10)
                .frame(height: 30)
            }
            .frame(height: 44)

            // New chat field-style button
            Button {
                state.selectedSection = .chat
                state.startNewChat()
            } label: {
                HStack(spacing: 7) {
                    Image(systemName: "square.and.pencil")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(isNewChatHovering ? Theme.textPrimary : Theme.textSecondary)
                    Text("新建对话")
                        .font(.system(size: 12.5, weight: .medium))
                        .foregroundStyle(Theme.textPrimary)
                    Spacer()
                    Text("⌘N")
                        .font(.system(size: 10.5, weight: .medium).monospaced())
                        .foregroundStyle(Theme.textTertiary)
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 7)
                .background(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .fill(isNewChatHovering ? Theme.cardSolid : Theme.cardSolid.opacity(0.85))
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .strokeBorder(Theme.borderSubtle, lineWidth: 0.5)
                )
                .contentShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
            }
            .buttonStyle(.plain)
            .onHover { isNewChatHovering = $0 }
            .padding(.horizontal, 10)
            .padding(.bottom, 10)

            // Navigation
            VStack(spacing: 2) {
                ForEach(AdvisorSection.navigationCases) { section in
                    SidebarNavRow(
                        section: section,
                        isSelected: state.selectedSection == section,
                        badgeCount: section == .memories ? state.health?.stats.total : nil
                    ) {
                        state.selectSection(section)
                    }
                }
            }
            .padding(.horizontal, 8)
            .padding(.bottom, 6)

            // Recent conversations
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text("最近对话")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(Theme.textTertiary)
                    if !state.sessions.isEmpty {
                        Text("\(state.sessions.count)")
                            .font(.system(size: 10.5, weight: .medium).monospacedDigit())
                            .foregroundStyle(Theme.textTertiary)
                    }
                    Spacer()
                    Button {
                        state.selectedSection = .chat
                        state.startNewChat()
                    } label: {
                        Image(systemName: "plus")
                            .font(.system(size: 11, weight: .semibold))
                    }
                    .buttonStyle(GhostIconButtonStyle(size: 22))
                    .help("新建对话 (⌘N)")
                }
                .padding(.leading, 16)
                .padding(.trailing, 10)
                .padding(.top, 10)

                if state.sessions.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("暂无历史对话")
                            .font(.system(size: 12))
                            .foregroundStyle(Theme.textTertiary)
                        Text("开始聊天后自动归档在此")
                            .font(.system(size: 11))
                            .foregroundStyle(Theme.textTertiary.opacity(0.75))
                    }
                    .padding(.horizontal, 16)
                    .padding(.top, 6)
                    Spacer()
                } else {
                    ScrollView(.vertical, showsIndicators: false) {
                        LazyVStack(spacing: 1) {
                            ForEach(state.sessions) { sess in
                                SessionSidebarRow(
                                    session: sess,
                                    isActive: state.selectedSection == .chat && state.currentSessionId == sess.id,
                                    onSelect: {
                                        state.selectedSection = .chat
                                        Task { await state.openSession(sess.id) }
                                    },
                                    onDelete: {
                                        Task { await state.deleteSession(sess.id) }
                                    }
                                )
                            }
                        }
                        .padding(.horizontal, 8)
                        .padding(.bottom, 10)
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            // Footer: account + settings
            Rectangle()
                .fill(Theme.sidebarEdge)
                .frame(height: 0.5)

            SidebarAccountFooter()
        }
    }
}

private struct SidebarNavRow: View {
    let section: AdvisorSection
    let isSelected: Bool
    let badgeCount: Int?
    let action: () -> Void
    @State private var isHovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 9) {
                Image(systemName: section.icon)
                    .font(.system(size: 13.5, weight: isSelected ? .medium : .regular))
                    .foregroundStyle(isSelected ? Theme.textPrimary : Theme.textSecondary)
                    .frame(width: 18)

                Text(section.title)
                    .font(.system(size: 13, weight: isSelected ? .semibold : .regular))
                    .foregroundStyle(isSelected ? Theme.textPrimary : Theme.textSecondary)

                Spacer()

                if let count = badgeCount, count > 0 {
                    Text("\(count)")
                        .font(.system(size: 11, weight: .medium).monospacedDigit())
                        .foregroundStyle(Theme.textTertiary)
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .fill(
                        isSelected
                        ? Theme.selectionFill
                        : (isHovering ? Theme.hoverFill.opacity(0.65) : .clear)
                    )
            )
            .contentShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
        }
        .buttonStyle(.plain)
        .onHover { isHovering = $0 }
    }
}

private struct SessionSidebarRow: View {
    let session: SessionSummary
    let isActive: Bool
    let onSelect: () -> Void
    let onDelete: () -> Void
    @State private var isHovering = false

    private var shortTime: String {
        String(session.updatedAt.dropFirst(5).prefix(11))
            .replacingOccurrences(of: "T", with: " ")
    }

    private var mode: ChatMode {
        ChatMode(rawValue: session.mode) ?? .chat
    }

    var body: some View {
        HStack(spacing: 8) {
            Button(action: onSelect) {
                HStack(spacing: 8) {
                    Image(systemName: mode.icon)
                        .font(.system(size: 11, weight: .regular))
                        .foregroundStyle(isActive ? Theme.textPrimary : Theme.textTertiary)
                        .frame(width: 16)

                    VStack(alignment: .leading, spacing: 1) {
                        Text(session.title.isEmpty ? String(localized: "未命名对话") : session.title)
                            .font(.system(size: 12.5, weight: isActive ? .semibold : .regular))
                            .foregroundStyle(isActive ? Theme.textPrimary : Theme.textSecondary)
                            .lineLimit(1)
                        Text("\(mode.label) · \(shortTime)")
                            .font(.system(size: 10.5).monospacedDigit())
                            .foregroundStyle(Theme.textTertiary)
                            .lineLimit(1)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if isHovering {
                Button(action: onDelete) {
                    Image(systemName: "trash")
                        .font(.system(size: 10.5))
                        .foregroundStyle(Theme.textTertiary)
                        .frame(width: 22, height: 22)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("删除对话")
                .transition(.opacity)
            }
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 5.5)
        .background(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .fill(
                    isActive
                    ? Theme.selectionFill
                    : (isHovering ? Theme.hoverFill.opacity(0.65) : .clear)
                )
        )
        .onHover { isHovering = $0 }
        .contextMenu {
            Button("删除对话", role: .destructive, action: onDelete)
        }
    }
}

// MARK: - Refined Floating Toast Banner

private struct ToastBannerView: View {
    let message: String

    // 横幅文案已本地化，按 emoji + 中英文关键词判断语气。
    private var isFailure: Bool {
        if message.contains("❌") || message.contains("失败") || message.contains("无法连接") { return true }
        let lower = message.lowercased()
        return ["failed", "couldn't", "could not", "unable", "error"].contains { lower.contains($0) }
    }

    private var isSuccess: Bool {
        if message.contains("✅") || message.contains("已") || message.contains("完成") { return true }
        let lower = message.lowercased()
        return ["saved", "copied", "deleted", "done", "complete", "success", "updated", "created", "revoked"].contains { lower.contains($0) }
    }

    private var iconName: String {
        if isFailure {
            return "exclamationmark.circle.fill"
        }
        if isSuccess {
            return "checkmark.circle.fill"
        }
        return "info.circle.fill"
    }

    private var iconColor: Color {
        if isFailure {
            return Theme.danger
        }
        if isSuccess {
            return Theme.success
        }
        return Theme.textSecondary
    }

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: iconName)
                .font(.system(size: 13))
                .foregroundStyle(iconColor)
            Text(message.replacingOccurrences(of: "✅ ", with: "").replacingOccurrences(of: "❌ ", with: ""))
                .font(.system(size: 12.5, weight: .medium))
                .foregroundStyle(Theme.textPrimary)
                .lineLimit(2)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
        .glassPanel(cornerRadius: 10, tint: Theme.cardSolid)
    }
}
