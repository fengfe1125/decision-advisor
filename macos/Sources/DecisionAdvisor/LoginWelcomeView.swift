import AppKit
import SwiftUI

// MARK: - 根视图：未登录时是 440×600 的小窗口登录页，登录后展开为主界面

/// 窗口根视图。未登录时只显示登录页，窗口固定为 440×600（接近 Claude 桌面版登录窗口）；
/// 登录成功后切换到主界面，并把窗口展开到 1200×800。
struct RootWindowView: View {
    @Environment(AppState.self) private var state

    static let compactSize = CGSize(width: 440, height: 600)

    var body: some View {
        Group {
            if state.isSignedIn {
                ContentView()
                    .frame(minWidth: 780, minHeight: 560)
                    .transition(.opacity)
            } else {
                LoginWelcomeView()
                    .frame(width: Self.compactSize.width, height: Self.compactSize.height)
                    .transition(.opacity)
            }
        }
        .animation(.easeInOut(duration: 0.25), value: state.isSignedIn)
        .background(WindowConfigurator(isCompact: !state.isSignedIn))
    }
}

// MARK: - 登录页（方案 A · 留白）

private enum LoginMode { case login, register }

struct LoginWelcomeView: View {
    @Environment(AppState.self) private var state
    @State private var mode: LoginMode = .login
    @State private var username = ""
    @State private var password = ""
    @State private var displayName = ""
    @State private var inviteCode = ""
    @State private var hopTrigger = 0
    @FocusState private var focused: Field?

    private enum Field { case username, password, displayName, invite }

    static let paper = Color(nsColor: Theme.dynamicNSColor(
        light: (0.980, 0.976, 0.965),  // #FAF9F6 暖白纸
        dark: (0.086, 0.086, 0.094)    // #161618
    ))

    private var canSubmit: Bool {
        let hasUser = !username.trimmingCharacters(in: .whitespaces).isEmpty
        switch mode {
        case .login: return hasUser && !password.isEmpty && !state.isSigningIn
        case .register: return hasUser && password.count >= 6 && !state.isSigningIn
        }
    }

    private var mascotMood: XiaosiLiveMascot.Mood {
        switch focused {
        case .password: return .shy
        case .username, .displayName, .invite: return .peek
        case nil: return .idle
        }
    }

    var body: some View {
        ZStack {
            Self.paper.ignoresSafeArea()

            VStack(spacing: 0) {
                Spacer(minLength: 36)

                XiaosiLiveMascot(width: 112, mood: mascotMood, hopTrigger: hopTrigger)

                TypingGreeting()
                    .padding(.top, 16)
                    .padding(.bottom, 26)

                VStack(spacing: 12) {
                    LoginField(placeholder: "用户名", text: $username, isFocused: focused == .username)
                        .textContentType(.username)
                        .focused($focused, equals: .username)
                        .onSubmit { focused = .password }
                    LoginField(placeholder: mode == .register ? "密码（至少 6 位）" : "密码",
                               text: $password, isSecure: true, isFocused: focused == .password)
                        .textContentType(mode == .register ? .newPassword : .password)
                        .focused($focused, equals: .password)
                        .onSubmit { mode == .register ? (focused = .displayName) : submit() }
                    if mode == .register {
                        LoginField(placeholder: "昵称（可选）", text: $displayName, isFocused: focused == .displayName)
                            .focused($focused, equals: .displayName)
                            .onSubmit { focused = .invite }
                        LoginField(placeholder: "邀请码（DA-XXXX-XXXX）", text: $inviteCode, isFocused: focused == .invite)
                            .focused($focused, equals: .invite)
                            .onSubmit(submit)
                    }
                }

                Text(state.accountError ?? " ")
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.danger)
                    .multilineTextAlignment(.center)
                    .frame(minHeight: 16)
                    .padding(.vertical, 6)
                    .opacity(state.accountError == nil ? 0 : 1)

                Button(action: submit) {
                    HStack(spacing: 6) {
                        if state.isSigningIn {
                            ProgressView().controlSize(.small)
                        }
                        Text(mode == .login ? "继续" : "创建并登录")
                    }
                    .frame(maxWidth: .infinity)
                }
                .buttonStyle(InkPrimaryButtonStyle())
                .disabled(!canSubmit)
                .keyboardShortcut(.defaultAction)

                Button {
                    withAnimation(.easeInOut(duration: 0.2)) {
                        mode = mode == .login ? .register : .login
                    }
                } label: {
                    Text(mode == .login ? "还没有账号？创建一个" : "已有账号？去登录")
                        .font(.system(size: 13))
                        .underline(true, color: Theme.textTertiary.opacity(0.6))
                        .foregroundStyle(Theme.textSecondary)
                        .padding(8)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.top, 8)

                Spacer(minLength: 12)

                Text(mode == .login ? "对话与记忆会在你的设备间自动同步" : "邀请码向已有账号的人索取")
                    .font(.system(size: 12))
                    .foregroundStyle(Theme.textTertiary)
                    .padding(.bottom, 20)
            }
            .padding(.horizontal, 56)
        }
        .onAppear {
            if username.isEmpty { username = state.accountUsername }
        }
        .onChange(of: mode) { _, _ in state.accountError = nil }
    }

    private func submit() {
        guard canSubmit else { return }
        focused = nil
        hopTrigger += 1
        Task {
            switch mode {
            case .login:
                await state.signIn(username: username, password: password)
            case .register:
                await state.register(username: username, password: password,
                                     inviteCode: inviteCode, displayName: displayName)
            }
            if state.isSignedIn { password = "" }
        }
    }
}

// MARK: - 输入框与按钮

private struct LoginField: View {
    let placeholder: LocalizedStringKey
    @Binding var text: String
    var isSecure = false
    var isFocused = false

    var body: some View {
        Group {
            if isSecure {
                SecureField(placeholder, text: $text)
            } else {
                TextField(placeholder, text: $text)
            }
        }
        .textFieldStyle(.plain)
        .font(.system(size: 14))
        .foregroundStyle(Theme.textPrimary)
        .padding(.horizontal, 14)
        .frame(height: 44)
        .background(Theme.cardSolid, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 12, style: .continuous)
                .strokeBorder(isFocused ? Theme.textPrimary.opacity(0.55) : Theme.borderSubtle,
                              lineWidth: isFocused ? 1 : 0.75)
        )
        .animation(.easeOut(duration: 0.15), value: isFocused)
    }
}

/// 墨色主按钮：可用时深墨底白字，不可用时是浅灰底，不抢视线。
private struct InkPrimaryButtonStyle: ButtonStyle {
    @Environment(\.isEnabled) private var isEnabled

    private static let ink = Color(nsColor: Theme.dynamicNSColor(
        light: (0.114, 0.122, 0.141), dark: (0.925, 0.925, 0.933)))   // #1D1F24 / #ECECEE
    private static let onInk = Color(nsColor: Theme.dynamicNSColor(
        light: (1, 1, 1), dark: (0.086, 0.086, 0.094)))
    private static let idle = Color(nsColor: Theme.dynamicNSColor(
        light: (0.894, 0.886, 0.867), dark: (0.165, 0.165, 0.176)))   // #E4E2DD / #2A2A2D
    private static let idleInk = Color(nsColor: Theme.dynamicNSColor(
        light: (0.639, 0.631, 0.612), dark: (0.431, 0.431, 0.467)))

    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.system(size: 14, weight: .semibold))
            .foregroundStyle(isEnabled ? Self.onInk : Self.idleInk)
            .frame(height: 44)
            .background(isEnabled ? Self.ink : Self.idle,
                        in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            .opacity(configuration.isPressed ? 0.85 : 1)
            .scaleEffect(configuration.isPressed ? 0.985 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
            .contentShape(Rectangle())
    }
}

// MARK: - 打字问候

/// 先按时间打出问候，再轮播几个常见的决定，逐字打出、停顿、逐字删除。
/// 开启「减弱动态效果」时只静态显示问候。
private struct TypingGreeting: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var shown = ""

    private static let font = Font.custom("Songti SC", size: 21).weight(.semibold)
    private static let cursor = Color(red: 0.357, green: 0.553, blue: 0.937) // #5B8DEF

    private var phrases: [String] {
        [
            "\(Self.greeting())，今天想想清楚什么？",
            String(localized: "这份 offer 要不要接？"),
            String(localized: "读研，还是先工作？"),
            String(localized: "要不要搬去另一座城市？"),
            String(localized: "该不该跟老板提加薪？"),
        ]
    }

    var body: some View {
        HStack(spacing: 2) {
            Text(shown)
                .font(Self.font)
                .foregroundStyle(Theme.textPrimary)
            if !reduceMotion {
                TimelineView(.periodic(from: .now, by: 0.5)) { ctx in
                    let on = Int(ctx.date.timeIntervalSinceReferenceDate * 2) % 2 == 0
                    RoundedRectangle(cornerRadius: 1)
                        .fill(Self.cursor)
                        .frame(width: 2, height: 20)
                        .opacity(on ? 1 : 0)
                }
                .frame(width: 2, height: 20)
            }
        }
        .lineLimit(1)
        .frame(height: 32)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(phrases[0])
        .task(id: reduceMotion) { await run() }
    }

    private func run() async {
        let list = phrases
        if reduceMotion {
            shown = list[0]
            return
        }
        var index = 0
        while !Task.isCancelled {
            let chars = Array(list[index])
            for i in 0...chars.count {
                shown = String(chars[0..<i])
                try? await Task.sleep(for: .milliseconds(85))
            }
            try? await Task.sleep(for: .milliseconds(1500))
            for i in stride(from: chars.count, through: 0, by: -1) {
                shown = String(chars[0..<i])
                try? await Task.sleep(for: .milliseconds(40))
            }
            try? await Task.sleep(for: .milliseconds(320))
            if Task.isCancelled { return }
            index = (index + 1) % list.count
        }
    }

    private static func greeting() -> String {
        let hour = Calendar.current.component(.hour, from: .now)
        switch hour {
        case 0..<5: return String(localized: "夜深了")
        case 5..<11: return String(localized: "早上好")
        case 11..<14: return String(localized: "中午好")
        case 14..<18: return String(localized: "下午好")
        default: return String(localized: "晚上好")
        }
    }
}

// MARK: - 会动的小思

/// 登录页上会动的吉祥物「小思」：漂浮、呼吸、眨眼，星星闪烁，思考气泡起伏。
/// 输入用户名时歪头看，输入密码时害羞（腮红加深、眼睛眯起），提交时蹦一下。
/// 坐标取自 `design/mascot/mascot-xiaosi-light.svg`，画布裁成 viewBox 70 100 380 350。
struct XiaosiLiveMascot: View {
    enum Mood: Equatable { case idle, peek, shy }

    var width: CGFloat = 112
    var mood: Mood = .idle
    var hopTrigger: Int = 0

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var hop: CGFloat = 0

    private static let accent = Color(red: 0.357, green: 0.553, blue: 0.937) // #5B8DEF
    private static let fill = Color(nsColor: Theme.dynamicNSColor(
        light: (1, 1, 1), dark: (1, 1, 1), lightAlpha: 1, darkAlpha: 0.04))

    var body: some View {
        TimelineView(.animation(paused: reduceMotion)) { ctx in
            let t = reduceMotion ? 0 : ctx.date.timeIntervalSinceReferenceDate
            Canvas { context, size in
                draw(in: context, size: size, t: t)
            }
        }
        .frame(width: width, height: width * 350 / 380)
        .rotationEffect(.degrees(mood == .peek ? -6 : 0), anchor: .bottom)
        .offset(x: mood == .peek ? -4 : 0, y: hop)
        .animation(.spring(response: 0.35, dampingFraction: 0.7), value: mood)
        .onChange(of: hopTrigger) { _, _ in
            guard !reduceMotion else { return }
            withAnimation(.spring(response: 0.18, dampingFraction: 0.5)) { hop = -width * 0.18 }
            Task { @MainActor in
                try? await Task.sleep(for: .milliseconds(200))
                withAnimation(.spring(response: 0.35, dampingFraction: 0.45)) { hop = 0 }
            }
        }
        .accessibilityLabel("小思")
    }

    private func draw(in context: GraphicsContext, size: CGSize, t: Double) {
        let s = size.width / 380
        var root = context
        root.scaleBy(x: s, y: s)
        root.translateBy(x: -70, y: -100)

        let ink = Color.primary
        let lineWidth = max(12, 1.4 / s)
        func style(_ scale: CGFloat = 1) -> StrokeStyle {
            StrokeStyle(lineWidth: lineWidth * scale, lineCap: .round, lineJoin: .round)
        }
        func wave(_ period: Double, _ delay: Double = 0) -> Double {
            (1 - cos((t - delay) * 2 * .pi / period)) / 2   // 0…1…0
        }

        // 思考气泡：交替起伏
        for (i, b) in [(cx: 132.0, cy: 402.0, r: 15.0), (cx: 102.0, cy: 440.0, r: 7.0)].enumerated() {
            let k = wave(3.6, Double(i) * 0.5)
            var g = root
            g.opacity = 0.35 + 0.65 * k
            g.translateBy(x: -4 * k, y: -8 * k)
            g.stroke(Path(ellipseIn: CGRect(x: b.cx - b.r, y: b.cy - b.r, width: b.r * 2, height: b.r * 2)),
                     with: .color(ink), style: style(0.8))
        }

        // 身体：漂浮 + 呼吸
        var body = root
        body.translateBy(x: 0, y: -12 * wave(4.2))
        var cloudCtx = body
        let breathe = wave(4.2)
        cloudCtx.translateBy(x: 260, y: 257)
        cloudCtx.scaleBy(x: 1 + 0.025 * breathe, y: 1 - 0.015 * breathe)
        cloudCtx.translateBy(x: -260, y: -257)
        let cloud = Self.cloudPath
        cloudCtx.fill(cloud, with: .color(Self.fill))
        cloudCtx.stroke(cloud, with: .color(ink), style: style())

        // 眼睛：每 5.5 秒眨一下；害羞时眯起
        let phase = t.truncatingRemainder(dividingBy: 5.5) / 5.5
        var squeeze: CGFloat = (phase > 0.9 && phase < 0.98) ? 0.25 : 1
        if mood == .shy { squeeze = 0.4 }
        var eyes = Path()
        for x0: CGFloat in [196, 288] {
            eyes.move(to: CGPoint(x: x0, y: 290))
            eyes.addCurve(to: CGPoint(x: x0 + 32, y: 290),
                          control1: CGPoint(x: x0 + 8, y: 302), control2: CGPoint(x: x0 + 24, y: 302))
        }
        var eyeCtx = body
        eyeCtx.translateBy(x: 0, y: 296)
        eyeCtx.scaleBy(x: 1, y: squeeze)
        eyeCtx.translateBy(x: 0, y: -296 + (squeeze < 1 ? 4 : 0))
        eyeCtx.stroke(eyes, with: .color(ink), style: style())

        var mouth = Path()
        mouth.move(to: CGPoint(x: 244, y: 316))
        mouth.addCurve(to: CGPoint(x: 272, y: 316),
                       control1: CGPoint(x: 252, y: 326), control2: CGPoint(x: 264, y: 326))
        body.stroke(mouth, with: .color(ink), style: style())

        // 腮红：随呼吸明暗；害羞时加深
        var blush = Path()
        blush.move(to: CGPoint(x: 174, y: 316)); blush.addLine(to: CGPoint(x: 192, y: 316))
        blush.move(to: CGPoint(x: 324, y: 316)); blush.addLine(to: CGPoint(x: 342, y: 316))
        var blushCtx = body
        blushCtx.opacity = mood == .shy ? 1 : 0.75 + 0.25 * breathe
        blushCtx.stroke(blush, with: .color(Self.accent), style: style(mood == .shy ? 1.35 : 0.8))

        // 星星：闪烁旋转
        let tw = wave(mood == .shy ? 1.2 : 2.8)
        var star = root
        star.opacity = 0.7 + 0.3 * tw
        star.translateBy(x: 392, y: 150)
        star.rotate(by: .degrees(45 * tw))
        star.scaleBy(x: 0.8 + 0.38 * tw, y: 0.8 + 0.38 * tw)
        star.translateBy(x: -392, y: -150)
        let starPath = Self.starPath
        star.fill(starPath, with: .color(Self.accent.opacity(0.18)))
        star.stroke(starPath, with: .color(Self.accent), style: style(0.85))
    }

    private static let cloudPath: Path = {
        var p = Path()
        p.move(to: CGPoint(x: 150, y: 356))
        p.addCurve(to: CGPoint(x: 86, y: 284), control1: CGPoint(x: 102, y: 356), control2: CGPoint(x: 78, y: 320))
        p.addCurve(to: CGPoint(x: 158, y: 240), control1: CGPoint(x: 94, y: 250), control2: CGPoint(x: 126, y: 232))
        p.addCurve(to: CGPoint(x: 260, y: 158), control1: CGPoint(x: 166, y: 188), control2: CGPoint(x: 212, y: 154))
        p.addCurve(to: CGPoint(x: 346, y: 232), control1: CGPoint(x: 306, y: 162), control2: CGPoint(x: 338, y: 194))
        p.addCurve(to: CGPoint(x: 432, y: 292), control1: CGPoint(x: 388, y: 220), control2: CGPoint(x: 430, y: 250))
        p.addCurve(to: CGPoint(x: 370, y: 356), control1: CGPoint(x: 434, y: 330), control2: CGPoint(x: 404, y: 356))
        p.closeSubpath()
        return p
    }()

    private static let starPath: Path = {
        var p = Path()
        p.move(to: CGPoint(x: 392, y: 116))
        p.addCurve(to: CGPoint(x: 426, y: 150), control1: CGPoint(x: 396, y: 138), control2: CGPoint(x: 404, y: 146))
        p.addCurve(to: CGPoint(x: 392, y: 184), control1: CGPoint(x: 404, y: 154), control2: CGPoint(x: 396, y: 162))
        p.addCurve(to: CGPoint(x: 358, y: 150), control1: CGPoint(x: 388, y: 162), control2: CGPoint(x: 380, y: 154))
        p.addCurve(to: CGPoint(x: 392, y: 116), control1: CGPoint(x: 380, y: 146), control2: CGPoint(x: 388, y: 138))
        p.closeSubpath()
        return p
    }()
}
