import SwiftUI
import UIKit

@MainActor
enum AdvisorTheme {
    // 必须 nonisolated + @Sendable：SwiftUI 会在后台渲染线程解析动态颜色，
    // 若闭包继承 @MainActor 隔离，Swift 6 运行时检查会直接触发 EXC_BREAKPOINT 闪退。
    private nonisolated static func dynamic(
        light: (CGFloat, CGFloat, CGFloat),
        dark: (CGFloat, CGFloat, CGFloat),
        lightAlpha: CGFloat = 1.0,
        darkAlpha: CGFloat = 1.0
    ) -> Color {
        Color(uiColor: UIColor { @Sendable traits in
            let isDark = traits.userInterfaceStyle == .dark
            let c = isDark ? dark : light
            return UIColor(red: c.0, green: c.1, blue: c.2, alpha: isDark ? darkAlpha : lightAlpha)
        })
    }

    // Surfaces — 与 macOS 端「白玻璃 · 温润薄荷绿」及品牌罗盘图标保持一致
    static let paper = Color(uiColor: .systemBackground)
    static let raisedPaper = Color(uiColor: .secondarySystemBackground)
    static let cardSurface = dynamic(
        light: (0.985, 0.990, 0.987),
        dark: (0.125, 0.145, 0.137)
    )
    static let composerFill = dynamic(
        light: (1.0, 1.0, 1.0),
        dark: (0.145, 0.168, 0.158),
        lightAlpha: 0.88,
        darkAlpha: 0.86
    )
    static let chipFill = dynamic(
        light: (0.945, 0.960, 0.953),
        dark: (0.195, 0.228, 0.214)
    )
    static let codeBg = dynamic(
        light: (0.955, 0.965, 0.959),
        dark: (0.105, 0.125, 0.118)
    )
    static let drawerSurface = dynamic(
        light: (0.968, 0.976, 0.972),
        dark: (0.075, 0.088, 0.083)
    )
    static let drawerSelectionFill = dynamic(
        light: (0.145, 0.455, 0.335),
        dark: (0.355, 0.785, 0.615),
        lightAlpha: 0.10,
        darkAlpha: 0.16
    )

    // Ink & Rules
    static let ink = Color.primary
    static let secondaryInk = Color.secondary
    static let tertiaryInk = Color(uiColor: .tertiaryLabel)
    static let rule = Color(uiColor: .separator)
    static let subtleBorder = dynamic(
        light: (0.10, 0.20, 0.15),
        dark: (0.85, 0.95, 0.90),
        lightAlpha: 0.10,
        darkAlpha: 0.14
    )

    // Brand Spruce Green
    static let accent = dynamic(
        light: (0.145, 0.455, 0.335),   // #257455 沉稳松针绿（按钮与强调）
        dark: (0.355, 0.785, 0.615)     // #5AC89D 清透薄荷松绿
    )
    static let accentInk = dynamic(
        light: (0.125, 0.415, 0.300),   // #206A4C 高对比强调字
        dark: (0.450, 0.840, 0.680)
    )
    static let accentSoft = dynamic(
        light: (0.145, 0.455, 0.335),
        dark: (0.355, 0.785, 0.615),
        lightAlpha: 0.11,
        darkAlpha: 0.18
    )
    static let accentBorder = dynamic(
        light: (0.145, 0.455, 0.335),
        dark: (0.355, 0.785, 0.615),
        lightAlpha: 0.34,
        darkAlpha: 0.42
    )
    static let onAccent = dynamic(
        light: (1.0, 1.0, 1.0),
        dark: (0.045, 0.115, 0.088)
    )

    // User Message Bubble — 柔和薄荷纸感，长文阅读更轻松
    static let outgoingBubble = dynamic(
        light: (0.902, 0.965, 0.933),   // #E6F6EE
        dark: (0.145, 0.295, 0.240)     // #254B3D
    )
    static let outgoingInk = dynamic(
        light: (0.105, 0.245, 0.185),   // #1B3E2F
        dark: (0.930, 0.972, 0.950)
    )

    // Semantics
    static let warning = dynamic(
        light: (0.765, 0.485, 0.085),
        dark: (0.940, 0.700, 0.320)
    )
    static let warningSoft = dynamic(
        light: (0.880, 0.590, 0.140),
        dark: (0.940, 0.700, 0.320),
        lightAlpha: 0.13,
        darkAlpha: 0.18
    )
    static let coral = Color(uiColor: .systemRed)

    static let contentWidth: CGFloat = 760
    static let corner: CGFloat = 20

    static func display(_ style: Font.TextStyle) -> Font {
        .system(style, weight: .semibold)
    }

    static func body(_ style: Font.TextStyle = .body, weight: Font.Weight = .regular) -> Font {
        .system(style, weight: weight)
    }
}

/// 兼容旧引用名，避免其他视图断链。
typealias MurmurTheme = AdvisorTheme

/// 悬浮液态玻璃容器：iOS 26+ 使用原生 `.glassEffect`，旧系统平滑降级为半透明毛玻璃卡片。
struct FloatingComposerSurface: ViewModifier {
    var cornerRadius: CGFloat = 24
    var isFocused: Bool = false

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        if #available(iOS 26.0, *) {
            content
                .background(AdvisorTheme.composerFill.opacity(0.45), in: shape)
                .glassEffect(.regular, in: shape)
                .overlay(
                    shape.strokeBorder(
                        isFocused ? AdvisorTheme.accentBorder : AdvisorTheme.subtleBorder,
                        lineWidth: isFocused ? 1.1 : 0.6
                    )
                )
                .shadow(color: .black.opacity(isFocused ? 0.10 : 0.06), radius: isFocused ? 16 : 10, y: 4)
        } else {
            content
                .background(.ultraThinMaterial, in: shape)
                .background(AdvisorTheme.composerFill.opacity(0.65), in: shape)
                .overlay(
                    shape.strokeBorder(
                        isFocused ? AdvisorTheme.accentBorder : AdvisorTheme.subtleBorder,
                        lineWidth: isFocused ? 1.1 : 0.6
                    )
                )
                .shadow(color: .black.opacity(isFocused ? 0.12 : 0.08), radius: isFocused ? 16 : 10, y: 4)
        }
    }
}

struct FloatingGlassCircle: ViewModifier {
    func body(content: Content) -> some View {
        if #available(iOS 26.0, *) {
            content
                .glassEffect(.regular.interactive(), in: Circle())
        } else {
            content
                .background(.ultraThinMaterial, in: Circle())
                .overlay(Circle().strokeBorder(AdvisorTheme.subtleBorder, lineWidth: 0.6))
                .shadow(color: .black.opacity(0.12), radius: 8, y: 3)
        }
    }
}

extension View {
    func floatingComposerSurface(cornerRadius: CGFloat = 24, isFocused: Bool = false) -> some View {
        modifier(FloatingComposerSurface(cornerRadius: cornerRadius, isFocused: isFocused))
    }

    func floatingGlassCircle() -> some View {
        modifier(FloatingGlassCircle())
    }

    @ViewBuilder
    func softBottomScrollEdge() -> some View {
        if #available(iOS 26.0, *) {
            self.scrollEdgeEffectStyle(.soft, for: .bottom)
        } else {
            self
        }
    }
}

/// 成长顾问的品牌标（云朵「小思」线条图标），固定尺寸显示，避免按图片原始像素撑开布局。
struct AdvisorMark: View {
    let size: CGFloat

    var body: some View {
        Image("AdvisorMark")
            .resizable()
            .interpolation(.high)
            .scaledToFit()
            .frame(width: size, height: size)
            .clipShape(Circle())
            .overlay {
                Circle().strokeBorder(AdvisorTheme.subtleBorder, lineWidth: 0.75)
            }
            .accessibilityLabel("成长顾问")
    }
}

// MARK: - 吉祥物「小思」（线条云朵，与 macOS 版 XiaosiMascot.swift 同源）

/// 吉祥物「小思」：闭眼微笑的线条云朵 + 四角星 + 思考气泡。
/// 坐标取自 `design/mascot/mascot-xiaosi-light.svg`（512 画布），线条色跟随系统主文字色，深色模式自动反色。
struct XiaosiMascot: View {
    var size: CGFloat = 96
    /// 轻微上下漂浮；系统开启「减弱动态效果」时自动停用
    var floating = true

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var lifted = false

    private static let accent = Color(red: 0.357, green: 0.553, blue: 0.937) // #5B8DEF

    var body: some View {
        Canvas { context, canvasSize in
            let s = canvasSize.width / 512
            func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: x * s, y: y * s) }
            // 小尺寸时略加粗，保证 32pt 左右仍清晰
            let base = max(12 * s, 1.4)
            func stroke(_ path: Path, _ color: Color, _ scale: CGFloat = 1) {
                context.stroke(path, with: .color(color),
                               style: StrokeStyle(lineWidth: base * scale, lineCap: .round, lineJoin: .round))
            }
            let ink = Color.primary

            var cloud = Path()
            cloud.move(to: p(150, 356))
            cloud.addCurve(to: p(86, 284), control1: p(102, 356), control2: p(78, 320))
            cloud.addCurve(to: p(158, 240), control1: p(94, 250), control2: p(126, 232))
            cloud.addCurve(to: p(260, 158), control1: p(166, 188), control2: p(212, 154))
            cloud.addCurve(to: p(346, 232), control1: p(306, 162), control2: p(338, 194))
            cloud.addCurve(to: p(432, 292), control1: p(388, 220), control2: p(430, 250))
            cloud.addCurve(to: p(370, 356), control1: p(434, 330), control2: p(404, 356))
            cloud.closeSubpath()
            stroke(cloud, ink)

            var face = Path()
            for x0: CGFloat in [196, 288] {
                face.move(to: p(x0, 290))
                face.addCurve(to: p(x0 + 32, 290), control1: p(x0 + 8, 302), control2: p(x0 + 24, 302))
            }
            face.move(to: p(244, 316))
            face.addCurve(to: p(272, 316), control1: p(252, 326), control2: p(264, 326))
            stroke(face, ink)

            var blush = Path()
            blush.move(to: p(174, 316)); blush.addLine(to: p(192, 316))
            blush.move(to: p(324, 316)); blush.addLine(to: p(342, 316))
            stroke(blush, Self.accent, 0.8)

            var star = Path()
            star.move(to: p(392, 116))
            star.addCurve(to: p(426, 150), control1: p(396, 138), control2: p(404, 146))
            star.addCurve(to: p(392, 184), control1: p(404, 154), control2: p(396, 162))
            star.addCurve(to: p(358, 150), control1: p(388, 162), control2: p(380, 154))
            star.addCurve(to: p(392, 116), control1: p(380, 146), control2: p(388, 138))
            star.closeSubpath()
            stroke(star, Self.accent, 0.85)

            var bubbles = Path()
            bubbles.addEllipse(in: CGRect(x: 117 * s, y: 387 * s, width: 30 * s, height: 30 * s))
            bubbles.addEllipse(in: CGRect(x: 95 * s, y: 433 * s, width: 14 * s, height: 14 * s))
            stroke(bubbles, ink, 0.8)
        }
        .frame(width: size, height: size)
        .offset(y: (floating && !reduceMotion) ? (lifted ? -size * 0.03 : size * 0.03) : 0)
        .onAppear {
            guard floating, !reduceMotion else { return }
            withAnimation(.easeInOut(duration: 2.4).repeatForever(autoreverses: true)) { lifted = true }
        }
        .accessibilityLabel("小思")
    }
}
