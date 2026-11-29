import AppKit
import SwiftUI

// MARK: - Avatar

struct AccountAvatar: View {
    let initial: String
    var size: CGFloat = 28
    var isSignedIn: Bool = true

    var body: some View {
        ZStack {
            Circle()
                .fill(isSignedIn ? Theme.accent : Theme.surfaceSubtle)
            if isSignedIn {
                Text(initial)
                    .font(.system(size: size * 0.42, weight: .semibold, design: .rounded))
                    .foregroundStyle(Theme.onAccent)
            } else {
                Image(systemName: "person.fill")
                    .font(.system(size: size * 0.42))
                    .foregroundStyle(Theme.textTertiary)
            }
        }
        .frame(width: size, height: size)
        .overlay(Circle().strokeBorder(Theme.borderSubtle.opacity(0.6), lineWidth: 0.5))
    }
}

// MARK: - Sidebar Footer (account + settings)

struct SidebarAccountFooter: View {
    @Environment(AppState.self) private var state
    @Environment(UpdateChecker.self) private var updater
    @State private var showMenu = false
    @State private var isHovering = false

    private var title: String {
        guard state.isSignedIn else { return String(localized: "登录账号") }
        return state.accountDisplayName.isEmpty ? state.accountUsername : state.accountDisplayName
    }

    private var subtitle: String {
        guard state.isSignedIn else { return String(localized: "同步对话与记忆") }
        return state.isOnline ? String(localized: "已同步") : String(localized: "离线")
    }

    var body: some View {
        HStack(spacing: 4) {
            Button {
                if state.isSignedIn {
                    showMenu.toggle()
                } else {
                    state.showAccountSheet = true
                }
            } label: {
                HStack(spacing: 9) {
                    ZStack(alignment: .bottomTrailing) {
                        AccountAvatar(initial: state.accountInitial, size: 28, isSignedIn: state.isSignedIn)
                        if state.isSignedIn {
                            Circle()
                                .fill(state.isOnline ? Theme.success : Theme.warning)
                                .frame(width: 8, height: 8)
                                .overlay(Circle().strokeBorder(Theme.sidebarDeep, lineWidth: 1.5))
                                .offset(x: 1, y: 1)
                        }
                    }
                    VStack(alignment: .leading, spacing: 0) {
                        Text(title)
                            .font(.system(size: 12.5, weight: .semibold))
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)
                        Text(subtitle)
                            .font(.system(size: 10.5))
                            .foregroundStyle(state.isSignedIn && !state.isOnline ? Theme.warning : Theme.textTertiary)
                            .lineLimit(1)
                    }
                    Spacer(minLength: 0)
                    if updater.hasUpdate {
                        Circle()
                            .fill(Theme.warning)
                            .frame(width: 6, height: 6)
                            .help("有新版本可用")
                    }
                    if state.isSignedIn {
                        Image(systemName: "chevron.up.chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(Theme.textTertiary)
                    }
                }
                .padding(.horizontal, 7)
                .padding(.vertical, 6)
                .background(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(isHovering || showMenu ? Theme.cardSolid.opacity(0.7) : Color.clear)
                )
                .contentShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            }
            .buttonStyle(.plain)
            .onHover { isHovering = $0 }
            .popover(isPresented: $showMenu, attachmentAnchor: .rect(.bounds), arrowEdge: .top) {
                AccountMenuPopover(isPresented: $showMenu)
                    .environment(state)
                    .environment(updater)
            }

            Button {
                state.selectSection(.settings)
            } label: {
                Image(systemName: "gearshape")
                    .font(.system(size: 13.5))
            }
            .buttonStyle(GhostIconButtonStyle(size: 30, isActive: state.selectedSection == .settings))
            .help("设置 (⌘,)")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 10)
    }
}

// MARK: - Account Menu

private struct AccountMenuPopover: View {
    @Environment(AppState.self) private var state
    @Environment(UpdateChecker.self) private var updater
    @Binding var isPresented: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                AccountAvatar(initial: state.accountInitial, size: 36)
                VStack(alignment: .leading, spacing: 1) {
                    Text(state.accountDisplayName.isEmpty ? state.accountUsername : state.accountDisplayName)
                        .font(.system(size: 13.5, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    Text("@\(state.accountUsername)")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textTertiary)
                }
                Spacer()
            }
            .padding(.horizontal, 12)
            .padding(.top, 12)
            .padding(.bottom, 10)

            divider

            MenuRow(icon: "person.crop.circle", title: String(localized: "账号与同步")) {
                close(); state.openAccountSettings()
            }
            MenuRow(icon: "gearshape", title: String(localized: "设置"), shortcut: "⌘,") {
                close(); state.selectSection(.settings)
            }
            MenuRow(icon: "waveform.path.ecg", title: String(localized: "网页后台"), trailingIcon: "arrow.up.right") {
                close(); state.openStatusPage()
            }

            divider

            MenuRow(
                icon: updater.hasUpdate ? "arrow.down.circle" : "info.circle",
                title: updater.hasUpdate ? String(localized: "有新版本 v\(updater.latest?.version ?? "")") : String(localized: "关于与更新"),
                trailingText: "v\(updater.currentVersion)",
                tint: updater.hasUpdate ? Theme.warning : nil
            ) {
                close(); state.openAboutAndUpdates()
            }
            MenuRow(icon: "arrow.clockwise", title: String(localized: "刷新数据"), shortcut: "⌘R") {
                close(); Task { await state.bootstrap() }
            }
            MenuRow(icon: "folder", title: String(localized: "打开本机备份目录")) {
                close(); NSWorkspace.shared.open(URL(fileURLWithPath: state.localICloudVaultPath))
            }

            divider

            MenuRow(icon: "rectangle.portrait.and.arrow.right", title: String(localized: "退出登录"), tint: Theme.danger) {
                close(); Task { await state.signOut() }
            }
            .padding(.bottom, 6)
        }
        .frame(width: 248)
    }

    private var divider: some View {
        Rectangle()
            .fill(Theme.borderSubtle.opacity(0.8))
            .frame(height: 0.5)
            .padding(.vertical, 4)
    }

    private func close() { isPresented = false }
}

private struct MenuRow: View {
    let icon: String
    let title: String
    var shortcut: String? = nil
    var trailingText: String? = nil
    var trailingIcon: String? = nil
    var tint: Color? = nil
    let action: () -> Void
    @State private var isHovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 9) {
                Image(systemName: icon)
                    .font(.system(size: 12.5))
                    .foregroundStyle(tint ?? Theme.textSecondary)
                    .frame(width: 18)
                Text(title)
                    .font(.system(size: 13))
                    .foregroundStyle(tint ?? Theme.textPrimary)
                Spacer()
                if let shortcut {
                    Text(shortcut)
                        .font(.system(size: 11).monospaced())
                        .foregroundStyle(Theme.textTertiary)
                }
                if let trailingText {
                    Text(trailingText)
                        .font(.system(size: 11).monospacedDigit())
                        .foregroundStyle(Theme.textTertiary)
                }
                if let trailingIcon {
                    Image(systemName: trailingIcon)
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(Theme.textTertiary)
                }
            }
            .padding(.horizontal, 9)
            .padding(.vertical, 6)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(isHovering ? Theme.hoverFill : Color.clear)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { isHovering = $0 }
        .padding(.horizontal, 4)
    }
}

// MARK: - Login / Register Sheet

private enum AccountSheetMode: String, CaseIterable, Identifiable {
    case login = "登录"
    case register = "创建账号"
    var id: String { rawValue }

    /// 界面显示名（rawValue 是稳定标识，不随语言变化）。
    var title: String {
        switch self {
        case .login: return String(localized: "登录")
        case .register: return String(localized: "创建账号")
        }
    }
}

struct AccountSheetView: View {
    @Environment(AppState.self) private var state
    @Environment(\.dismiss) private var dismiss
    @State private var mode: AccountSheetMode = .login
    @State private var username = ""
    @State private var password = ""
    @State private var displayName = ""
    @State private var inviteCode = ""
    @FocusState private var focused: Field?

    private enum Field { case username, password, displayName, invite }

    private var canSubmit: Bool {
        let hasUser = !username.trimmingCharacters(in: .whitespaces).isEmpty
        switch mode {
        case .login: return hasUser && !password.isEmpty && !state.isSigningIn
        case .register: return hasUser && password.count >= 6 && !state.isSigningIn
        }
    }

    private func submit() {
        guard canSubmit else { return }
        Task {
            switch mode {
            case .login:
                await state.signIn(username: username, password: password)
            case .register:
                await state.register(username: username, password: password, inviteCode: inviteCode, displayName: displayName)
            }
            if state.isSignedIn { password = "" }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            VStack(spacing: 10) {
                CompassEmblem(size: 46)
                Text(mode == .login ? "登录你的账号" : "创建账号")
                    .font(.system(size: 18, weight: .semibold))
                    .foregroundStyle(Theme.textPrimary)
                Text("登录后，对话与记忆会在你的设备间自动同步")
                    .font(.system(size: 12.5))
                    .foregroundStyle(Theme.textSecondary)
            }
            .padding(.top, 26)
            .padding(.bottom, 18)

            UnifiedSegmentedControl(
                options: AccountSheetMode.allCases,
                selection: $mode,
                label: { $0.title },
                compact: true
            )
            .padding(.bottom, 16)

            VStack(alignment: .leading, spacing: 10) {
                field(String(localized: "账号")) {
                    TextField("用户名", text: $username)
                        .textContentType(.username)
                        .focused($focused, equals: .username)
                        .onSubmit { focused = .password }
                }
                field(String(localized: "密码")) {
                    SecureField(mode == .register ? "至少 6 位" : "密码", text: $password)
                        .textContentType(mode == .register ? .newPassword : .password)
                        .focused($focused, equals: .password)
                        .onSubmit { mode == .register ? (focused = .displayName) : submit() }
                }
                if mode == .register {
                    field(String(localized: "昵称（可选）")) {
                        TextField("在 App 中显示的名字", text: $displayName)
                            .focused($focused, equals: .displayName)
                            .onSubmit { focused = .invite }
                    }
                    field(String(localized: "邀请码")) {
                        TextField("DA-XXXX-XXXX，向已有账号的人索取", text: $inviteCode)
                            .focused($focused, equals: .invite)
                            .onSubmit(submit)
                    }
                }
            }

            Text(state.accountError ?? " ")
                .font(.system(size: 12))
                .foregroundStyle(Theme.danger)
                .frame(maxWidth: .infinity, alignment: .leading)
                .frame(minHeight: 18)
                .padding(.top, 8)
                .opacity(state.accountError == nil ? 0 : 1)

            Button(action: submit) {
                HStack(spacing: 6) {
                    if state.isSigningIn {
                        ProgressView().controlSize(.small)
                    }
                    Text(mode == .login ? "登录" : "创建并登录")
                }
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(SprucePrimaryButtonStyle())
            .disabled(!canSubmit)
            .keyboardShortcut(.defaultAction)
            .padding(.top, 6)
        }
        .padding(.horizontal, 30)
        .padding(.bottom, 24)
        .frame(width: 380)
        .overlay(alignment: .topTrailing) {
            Button {
                state.accountError = nil
                state.showAccountSheet = false
                dismiss()
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 12, weight: .semibold))
            }
            .buttonStyle(GhostIconButtonStyle(size: 28))
            .keyboardShortcut(.cancelAction)
            .help("关闭 (Esc)")
            .accessibilityLabel("关闭")
            .padding(.top, 12)
            .padding(.trailing, 12)
        }
        .onAppear {
            if username.isEmpty { username = state.accountUsername }
            focused = username.isEmpty ? .username : .password
        }
        .onChange(of: mode) { _, _ in state.accountError = nil }
    }

    private func field<Content: View>(_ label: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(label)
                .font(.system(size: 11.5, weight: .medium))
                .foregroundStyle(Theme.textSecondary)
            UnifiedFieldBox {
                content()
            }
        }
    }
}
