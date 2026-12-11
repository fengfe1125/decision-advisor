import AppKit
import SwiftUI

// MARK: - Adaptive Color Palette ("极简单色 · Neutral Monochrome")
// 纯净黑白灰原生 macOS 极简风：所有表面、描边、按钮、图标与选中态保持中性单色，
// 色彩仅克制用于极小语义状态圆点（在线/警告/错误）与危险操作提示。

enum Theme {
    private static func dynamic(
        light: (CGFloat, CGFloat, CGFloat),
        dark: (CGFloat, CGFloat, CGFloat),
        lightAlpha: CGFloat = 1.0,
        darkAlpha: CGFloat = 1.0
    ) -> Color {
        Color(nsColor: dynamicNSColor(light: light, dark: dark, lightAlpha: lightAlpha, darkAlpha: darkAlpha))
    }

    static func dynamicNSColor(
        light: (CGFloat, CGFloat, CGFloat),
        dark: (CGFloat, CGFloat, CGFloat),
        lightAlpha: CGFloat = 1.0,
        darkAlpha: CGFloat = 1.0
    ) -> NSColor {
        NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            let c = isDark ? dark : light
            return NSColor(srgbRed: c.0, green: c.1, blue: c.2, alpha: isDark ? darkAlpha : lightAlpha)
        }
    }

    // Surfaces (pure neutral grayscale)
    static let sidebarBg = dynamic(
        light: (0.965, 0.965, 0.969), dark: (0.086, 0.086, 0.094),   // #F6F6F7 / #161618
        lightAlpha: 0.96, darkAlpha: 0.92
    )
    /// 侧边栏底色：纯净中性浅灰 / 深炭灰，与主画布形成克制分区。
    static let sidebarDeep = dynamic(
        light: (0.965, 0.965, 0.969), dark: (0.086, 0.086, 0.094),   // #F6F6F7 / #161618
        lightAlpha: 1.0, darkAlpha: 1.0
    )
    /// 侧边栏外缘细分割线
    static let sidebarEdge = dynamic(
        light: (0.902, 0.902, 0.910), dark: (0.153, 0.153, 0.165),   // #E6E6E8 / #27272A
        lightAlpha: 1.0, darkAlpha: 1.0
    )
    static let canvasBg = dynamic(
        light: (1.000, 1.000, 1.000),  // #FFFFFF 纯白
        dark:  (0.067, 0.067, 0.075)   // #111113 深炭黑
    )
    static let cardBg = dynamic(
        light: (0.980, 0.980, 0.984), dark: (0.102, 0.102, 0.114),   // #FAFAFB / #1A1A1D
        lightAlpha: 1.0, darkAlpha: 1.0
    )
    static let cardSolid = dynamic(
        light: (1.000, 1.000, 1.000),  // #FFFFFF
        dark:  (0.118, 0.118, 0.133)   // #1E1E22
    )
    static let surfaceSubtle = dynamic(
        light: (0.949, 0.949, 0.957), dark: (0.133, 0.133, 0.149),   // #F2F2F4 / #222226
        lightAlpha: 1.0, darkAlpha: 1.0
    )
    static let hoverFill = dynamic(
        light: (0.925, 0.925, 0.937), dark: (0.165, 0.165, 0.184),   // #ECECEF / #2A2A2F
        lightAlpha: 1.0, darkAlpha: 1.0
    )
    static let codeBg = dynamic(
        light: (0.965, 0.965, 0.973),  // #F6F6F8
        dark:  (0.094, 0.094, 0.106)   // #18181B
    )

    // Hairlines & Borders (neutral)
    static let borderSubtle = dynamic(
        light: (0.898, 0.898, 0.910), dark: (0.169, 0.169, 0.188),   // #E5E5E8 / #2B2B30
        lightAlpha: 1.0, darkAlpha: 1.0
    )
    static let borderStrong = dynamic(
        light: (0.812, 0.812, 0.831),  // #CFCFD4
        dark:  (0.239, 0.239, 0.267)   // #3D3D44
    )
    /// 轻薄内描边高光
    static let glassEdge = dynamic(
        light: (1.0, 1.0, 1.0), dark: (1.0, 1.0, 1.0),
        lightAlpha: 0.6, darkAlpha: 0.05
    )

    // Typography
    static let textPrimaryNS = dynamicNSColor(
        light: (0.078, 0.078, 0.086),  // #141416
        dark:  (0.949, 0.949, 0.957)   // #F2F2F4
    )
    static let textPrimary = Color(nsColor: textPrimaryNS)
    static let textSecondary = dynamic(
        light: (0.353, 0.353, 0.376),  // #5A5A60
        dark:  (0.631, 0.631, 0.667)   // #A1A1AA
    )
    static let textTertiary = dynamic(
        light: (0.580, 0.580, 0.612),  // #94949C
        dark:  (0.431, 0.431, 0.467)   // #6E6E77
    )

    // Monochrome Accent — 炭黑 / 近白（无彩色泛滥）
    static let accent = dynamic(
        light: (0.094, 0.094, 0.106),  // #18181B
        dark:  (0.957, 0.957, 0.961)   // #F4F4F5
    )
    static let accentHover = dynamic(
        light: (0.180, 0.180, 0.200),  // #2E2E33
        dark:  (0.855, 0.855, 0.875)   // #DADADF
    )
    static let accentLight = dynamic(
        light: (0.114, 0.114, 0.129),
        dark:  (0.957, 0.957, 0.961)
    )
    /// 选中项文字与光标色
    static let accentInkNS = dynamicNSColor(
        light: (0.078, 0.078, 0.086),  // #141416
        dark:  (0.957, 0.957, 0.961)   // #F4F4F5
    )
    static let accentInk = Color(nsColor: accentInkNS)
    static let accentSoft = dynamic(
        light: (0.094, 0.094, 0.106), dark: (0.957, 0.957, 0.961),
        lightAlpha: 0.06, darkAlpha: 0.10
    )
    static let accentBorder = dynamic(
        light: (0.094, 0.094, 0.106), dark: (0.957, 0.957, 0.961),
        lightAlpha: 0.22, darkAlpha: 0.24
    )
    /// 选中态的中性灰填充（侧边栏菜单、筛选胶囊等）
    static let selectionFill = dynamic(
        light: (0.925, 0.925, 0.937),  // #ECECEF
        dark:  (0.153, 0.153, 0.173)   // #27272C
    )
    /// 用户消息气泡：单色浅灰底 + 炭黑字
    static let userBubble = dynamic(
        light: (0.949, 0.949, 0.957),  // #F2F2F4
        dark:  (0.149, 0.149, 0.169)   // #26262B
    )
    static let userBubbleText = dynamic(
        light: (0.078, 0.078, 0.086),  // #141416
        dark:  (0.949, 0.949, 0.957)   // #F2F2F4
    )
    static let accentPastel = dynamic(
        light: (0.094, 0.094, 0.106),
        dark:  (0.925, 0.925, 0.935)
    )
    /// 主按钮文字/图标颜色（亮色模式白，深色模式近黑）
    static let onAccent = dynamic(
        light: (1.0, 1.0, 1.0),
        dark:  (0.067, 0.067, 0.075)
    )
    /// 主按钮填充（保持单色实心，无彩色渐变）
    static var accentGradient: LinearGradient {
        LinearGradient(colors: [accent, accent], startPoint: .top, endPoint: .bottom)
    }

    // Semantic (仅用于状态圆点与危险/警告提示)
    static let success = dynamic(
        light: (0.133, 0.627, 0.420),  // #22A06B
        dark:  (0.204, 0.780, 0.510)   // #34C782
    )
    static let successSoft = dynamic(
        light: (0.133, 0.627, 0.420), dark: (0.204, 0.780, 0.510),
        lightAlpha: 0.10, darkAlpha: 0.14
    )
    static let warning = dynamic(
        light: (0.788, 0.510, 0.086),  // #C98216
        dark:  (0.898, 0.643, 0.231)   // #E5A43B
    )
    static let warningSoft = dynamic(
        light: (0.788, 0.510, 0.086), dark: (0.898, 0.643, 0.231),
        lightAlpha: 0.10, darkAlpha: 0.14
    )
    static let danger = dynamic(
        light: (0.812, 0.235, 0.271),  // #CF3C45
        dark:  (0.918, 0.380, 0.400)   // #EA6166
    )
    static let dangerSoft = dynamic(
        light: (0.812, 0.235, 0.271), dark: (0.918, 0.380, 0.400),
        lightAlpha: 0.09, darkAlpha: 0.14
    )

    // 回答结构标签配色（事实 / 推断 / 反方 …）
    static let tagBlue = dynamic(light: (0.25, 0.25, 0.28), dark: (0.75, 0.75, 0.80))
    static let tagViolet = dynamic(light: (0.32, 0.32, 0.36), dark: (0.70, 0.70, 0.75))
    static let tagGold = dynamic(light: (0.40, 0.40, 0.44), dark: (0.66, 0.66, 0.70))

    static let headerHeight: CGFloat = 52
    static let sidebarWidth: CGFloat = 244
    static let panelInset: CGFloat = 8
    static let panelRadius: CGFloat = 14
    static let trafficLightClearance: CGFloat = 84
}

// MARK: - Glass Materials

/// AppKit 原生毛玻璃（behind-window blending），让面板透出桌面与窗口背景。
struct VisualEffectBackground: NSViewRepresentable {
    var material: NSVisualEffectView.Material = .sidebar
    var blendingMode: NSVisualEffectView.BlendingMode = .behindWindow

    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = material
        view.blendingMode = blendingMode
        view.state = .followsWindowActiveState
        return view
    }

    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {
        nsView.material = material
        nsView.blendingMode = blendingMode
    }
}

/// 整个窗口的底：纯净中性纯白 / 深炭黑，无彩色背景斑块。
struct MintBackdrop: View {
    var body: some View {
        Theme.canvasBg
            .ignoresSafeArea()
    }
}

/// 浮动轻量面板（输入框、检查器、提示横幅）：克制细描边 + 轻投影。
struct GlassPanelModifier: ViewModifier {
    var cornerRadius: CGFloat = Theme.panelRadius
    var tint: Color = Theme.cardSolid
    var shadow: Bool = true

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        content
            .background(shape.fill(tint))
            .overlay(shape.strokeBorder(Theme.borderSubtle, lineWidth: 0.75))
            .shadow(color: Color.black.opacity(shadow ? 0.055 : 0), radius: 10, y: 4)
    }
}

/// 平面细线卡片：纯中性灰白底 + 0.75pt 细描边，无外发光阴影与粗彩框。
struct GlassCardModifier: ViewModifier {
    var cornerRadius: CGFloat = 12
    var isSelected: Bool = false
    var isHovering: Bool = false

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        content
            .background(
                shape.fill(
                    isSelected
                    ? Theme.cardSolid
                    : (isHovering ? Theme.surfaceSubtle.opacity(0.8) : Theme.cardBg)
                )
            )
            .overlay(
                shape.strokeBorder(
                    isSelected ? Theme.textPrimary.opacity(0.42) : Theme.borderSubtle,
                    lineWidth: isSelected ? 1.0 : 0.75
                )
            )
    }
}

/// 工具栏轻量容器（无浮夸阴影）。
struct GlassCapsuleModifier: ViewModifier {
    func body(content: Content) -> some View {
        content
            .background(Capsule().fill(Theme.surfaceSubtle))
            .overlay(Capsule().strokeBorder(Theme.borderSubtle, lineWidth: 0.5))
    }
}

/// 侧边栏面板：紧贴窗口上/下/左边缘，右侧以 0.5pt 极细中性线与主画布分隔。
struct SidebarPanelModifier: ViewModifier {
    func body(content: Content) -> some View {
        content
            .background(Theme.sidebarDeep)
            .overlay(alignment: .trailing) {
                Rectangle()
                    .fill(Theme.sidebarEdge)
                    .frame(width: 0.5)
            }
    }
}

extension View {
    func sidebarPanel() -> some View {
        modifier(SidebarPanelModifier())
    }

    func glassPanel(cornerRadius: CGFloat = Theme.panelRadius, tint: Color = Theme.sidebarBg, shadow: Bool = true) -> some View {
        modifier(GlassPanelModifier(cornerRadius: cornerRadius, tint: tint, shadow: shadow))
    }

    func glassCard(cornerRadius: CGFloat = 14, isSelected: Bool = false, isHovering: Bool = false) -> some View {
        modifier(GlassCardModifier(cornerRadius: cornerRadius, isSelected: isSelected, isHovering: isHovering))
    }

    func glassCapsule() -> some View {
        modifier(GlassCapsuleModifier())
    }
}

/// 检查器 / 设置里的分组标题
struct GlassSectionHeader: View {
    let title: String
    var trailing: String? = nil

    var body: some View {
        HStack {
            Text(title)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(Theme.textTertiary)
            Spacer()
            if let trailing {
                Text(trailing)
                    .font(.system(size: 11, weight: .medium).monospacedDigit())
                    .foregroundStyle(Theme.textTertiary)
            }
        }
        .padding(.horizontal, 3)
    }
}

/// 系统设置风格的彩色图标方块
struct ColorIconTile: View {
    let systemName: String
    var color: Color = Theme.accent
    var size: CGFloat = 26

    var body: some View {
        Image(systemName: systemName)
            .font(.system(size: size * 0.5, weight: .medium))
            .foregroundStyle(.white)
            .frame(width: size, height: size)
            .background(
                RoundedRectangle(cornerRadius: size * 0.27, style: .continuous)
                    .fill(LinearGradient(colors: [color.opacity(0.85), color], startPoint: .top, endPoint: .bottom))
            )
    }
}

// MARK: - Brand Emblem (云朵「小思」线条图标, matches AppIcon.icns)

private enum BrandEmblemAsset {
    static let image: NSImage? = {
        if let url = Bundle.main.url(forResource: "AppIconEmblem", withExtension: "png"),
           let img = NSImage(contentsOf: url) {
            return img
        }
        return nil
    }()
}

struct CompassEmblem: View {
    var size: CGFloat = 28

    var body: some View {
        let cornerRadius = size * 0.24
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)

        Group {
            if let nsImage = BrandEmblemAsset.image {
                Image(nsImage: nsImage)
                    .resizable()
                    .interpolation(.high)
                    .aspectRatio(contentMode: .fill)
            } else {
                fallbackVector
            }
        }
        .frame(width: size, height: size)
        .clipShape(shape)
        .overlay(
            shape
                .strokeBorder(
                    LinearGradient(
                        colors: [
                            Color.white.opacity(0.65),
                            Color(red: 0.310, green: 0.510, blue: 0.941).opacity(0.18)
                        ],
                        startPoint: .top,
                        endPoint: .bottom
                    ),
                    lineWidth: max(0.75, size * 0.022)
                )
        )
        .shadow(color: Color(red: 0.10, green: 0.12, blue: 0.20).opacity(0.16), radius: size * 0.16, y: size * 0.06)
    }

    /// 资源缺失时（如 `swift run` 未打包）的矢量兜底：与 AppIcon 相同的云朵「小思」线条图标。
    private var fallbackVector: some View {
        ZStack {
            LinearGradient(
                colors: [
                    Color(red: 0.969, green: 0.980, blue: 1.0),
                    Color(red: 0.851, green: 0.902, blue: 1.0)
                ],
                startPoint: .top,
                endPoint: .bottom
            )

            Canvas { context, canvasSize in
                // 坐标取自 Assets/AppIcon.icon/Assets/glyph.svg：吉祥物 512 画布 → 1024 图标画布
                let s = canvasSize.width / 1024
                func p(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
                    CGPoint(x: (512 + 2.1 * (x - 259)) * s, y: (556 + 2.1 * (y - 255)) * s)
                }
                let ink = Color(red: 0.114, green: 0.122, blue: 0.141)
                let accent = Color(red: 0.310, green: 0.510, blue: 0.941)
                func stroke(_ path: Path, _ color: Color, _ width: CGFloat) {
                    context.stroke(path, with: .color(color),
                                   style: StrokeStyle(lineWidth: width * 2.1 * s, lineCap: .round, lineJoin: .round))
                }

                var cloud = Path()
                cloud.move(to: p(150, 356))
                cloud.addCurve(to: p(86, 284), control1: p(102, 356), control2: p(78, 320))
                cloud.addCurve(to: p(158, 240), control1: p(94, 250), control2: p(126, 232))
                cloud.addCurve(to: p(260, 158), control1: p(166, 188), control2: p(212, 154))
                cloud.addCurve(to: p(346, 232), control1: p(306, 162), control2: p(338, 194))
                cloud.addCurve(to: p(432, 292), control1: p(388, 220), control2: p(430, 250))
                cloud.addCurve(to: p(370, 356), control1: p(434, 330), control2: p(404, 356))
                cloud.closeSubpath()
                stroke(cloud, ink, 17)

                var face = Path()
                for x0 in [196.0, 288.0] {
                    face.move(to: p(x0, 290))
                    face.addCurve(to: p(x0 + 32, 290), control1: p(x0 + 8, 302), control2: p(x0 + 24, 302))
                }
                face.move(to: p(244, 316))
                face.addCurve(to: p(272, 316), control1: p(252, 326), control2: p(264, 326))
                stroke(face, ink, 17)

                var blush = Path()
                blush.move(to: p(174, 316)); blush.addLine(to: p(192, 316))
                blush.move(to: p(324, 316)); blush.addLine(to: p(342, 316))
                stroke(blush, accent, 13.6)

                var star = Path()
                star.move(to: p(392, 116))
                star.addCurve(to: p(426, 150), control1: p(396, 138), control2: p(404, 146))
                star.addCurve(to: p(392, 184), control1: p(404, 154), control2: p(396, 162))
                star.addCurve(to: p(358, 150), control1: p(388, 162), control2: p(380, 154))
                star.addCurve(to: p(392, 116), control1: p(380, 146), control2: p(388, 138))
                star.closeSubpath()
                stroke(star, accent, 14.45)
            }
        }
    }
}

// MARK: - Native Window Seamless Configurator & Drag Handle

struct WindowConfigurator: NSViewRepresentable {
    /// 未登录时为 true：窗口固定为登录页的小尺寸、不可缩放/全屏，可拖动背景移动。
    var isCompact = false

    static let expandedSize = CGSize(width: 1200, height: 800)
    static let expandedMinSize = CGSize(width: 780, height: 560)

    @MainActor final class Coordinator {
        var lastCompact: Bool?
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> NSView {
        let view = NSView()
        let coordinator = context.coordinator
        let compact = isCompact
        DispatchQueue.main.async {
            configure(view.window, compact: compact, coordinator: coordinator)
        }
        return view
    }

    func updateNSView(_ nsView: NSView, context: Context) {
        let coordinator = context.coordinator
        let compact = isCompact
        DispatchQueue.main.async {
            configure(nsView.window, compact: compact, coordinator: coordinator)
        }
    }

    private func configure(_ window: NSWindow?, compact: Bool, coordinator: Coordinator) {
        guard let window else { return }
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.titlebarSeparatorStyle = .none
        window.styleMask.insert(.fullSizeContentView)
        window.isMovableByWindowBackground = compact
        window.backgroundColor = Theme.dynamicNSColor(
            light: (1.0, 1.0, 1.0),
            dark:  (0.067, 0.067, 0.075)
        )

        let previous = coordinator.lastCompact
        guard previous != compact else { return }
        coordinator.lastCompact = compact
        applySizeMode(window, compact: compact, animate: previous != nil)
    }

    /// 在登录小窗口（440×600）与主窗口（1200×800）之间切换，并保持窗口在屏幕上居中。
    private func applySizeMode(_ window: NSWindow, compact: Bool, animate: Bool) {
        let visible = (window.screen ?? NSScreen.main)?.visibleFrame
            ?? NSRect(x: 0, y: 0, width: 1440, height: 900)

        if compact {
            if window.styleMask.contains(.fullScreen) { window.toggleFullScreen(nil) }
            window.styleMask.remove(.resizable)
            window.collectionBehavior.remove(.fullScreenPrimary)
            window.collectionBehavior.insert(.fullScreenNone)
            window.standardWindowButton(.zoomButton)?.isEnabled = false
            let size = RootWindowView.compactSize
            window.contentMinSize = size
            window.contentMaxSize = size
            let content = NSRect(origin: .zero, size: size)
            var frame = window.frameRect(forContentRect: content)
            frame.origin = NSPoint(x: visible.midX - frame.width / 2, y: visible.midY - frame.height / 2)
            window.setFrame(frame, display: true, animate: animate)
        } else {
            window.styleMask.insert(.resizable)
            window.collectionBehavior.remove(.fullScreenNone)
            window.collectionBehavior.insert(.fullScreenPrimary)
            window.standardWindowButton(.zoomButton)?.isEnabled = true
            window.contentMinSize = Self.expandedMinSize
            window.contentMaxSize = NSSize(width: CGFloat.greatestFiniteMagnitude,
                                           height: CGFloat.greatestFiniteMagnitude)
            // 启动时已登录且窗口尺寸正常：保留系统恢复的位置和大小
            guard animate || window.frame.width < Self.expandedMinSize.width
                    || window.frame.height < Self.expandedMinSize.height else { return }
            let width = min(Self.expandedSize.width, visible.width - 40)
            let height = min(Self.expandedSize.height, visible.height - 40)
            let frame = NSRect(x: visible.midX - width / 2, y: visible.midY - height / 2,
                               width: width, height: height)
            window.setFrame(frame, display: true, animate: animate)
        }
    }
}

struct WindowDragHandle: NSViewRepresentable {
    func makeNSView(context: Context) -> DragNSView {
        DragNSView()
    }

    func updateNSView(_ nsView: DragNSView, context: Context) {}

    final class DragNSView: NSView {
        override var mouseDownCanMoveWindow: Bool { true }
        override func mouseDown(with event: NSEvent) {
            window?.performDrag(with: event)
        }
    }
}

// MARK: - Unified Segmented Control (平实单色分段控件)

struct UnifiedSegmentedControl<Option: Identifiable & Hashable>: View {
    let options: [Option]
    @Binding var selection: Option
    let label: (Option) -> String
    var compact: Bool = false
    var icon: ((Option) -> String)? = nil

    @Namespace private var pillNamespace
    @State private var hovered: Option? = nil

    var body: some View {
        HStack(spacing: 2) {
            ForEach(options) { option in
                let isSelected = selection == option
                Button {
                    withAnimation(.spring(response: 0.22, dampingFraction: 0.88)) {
                        selection = option
                    }
                } label: {
                    HStack(spacing: 5) {
                        if let icon {
                            Image(systemName: icon(option))
                                .font(.system(size: compact ? 10.5 : 11.5, weight: .medium))
                                .foregroundStyle(isSelected ? Theme.textPrimary : Theme.textTertiary)
                        }
                        Text(label(option))
                            .font(.system(size: compact ? 12 : 12.5, weight: isSelected ? .semibold : .medium))
                            .foregroundStyle(isSelected ? Theme.textPrimary : (hovered == option ? Theme.textPrimary.opacity(0.85) : Theme.textSecondary))
                            .lineLimit(1)
                    }
                    .padding(.horizontal, compact ? 10 : 12)
                    .padding(.vertical, compact ? 4.5 : 5.5)
                    .frame(maxWidth: compact ? .infinity : nil)
                    .background {
                        if isSelected {
                            RoundedRectangle(cornerRadius: 7, style: .continuous)
                                .fill(Theme.cardSolid)
                                .overlay(
                                    RoundedRectangle(cornerRadius: 7, style: .continuous)
                                        .strokeBorder(Theme.borderSubtle.opacity(0.8), lineWidth: 0.5)
                                )
                                .shadow(color: .black.opacity(0.06), radius: 2, y: 1)
                                .matchedGeometryEffect(id: "active-pill", in: pillNamespace)
                        }
                    }
                    .contentShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                }
                .buttonStyle(.plain)
                .onHover { inside in
                    hovered = inside ? option : (hovered == option ? nil : hovered)
                }
            }
        }
        .padding(3)
        .background(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .fill(Theme.surfaceSubtle)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 9, style: .continuous)
                .strokeBorder(Theme.borderSubtle.opacity(0.75), lineWidth: 0.5)
        )
        .fixedSize(horizontal: !compact, vertical: false)
    }
}

// MARK: - Unified Button Styles (极简单色黑白灰)

struct SprucePrimaryButtonStyle: ButtonStyle {
    var compact: Bool = false

    func makeBody(configuration: Configuration) -> some View {
        BodyView(configuration: configuration, compact: compact)
    }

    private struct BodyView: View {
        let configuration: Configuration
        let compact: Bool
        @Environment(\.isEnabled) private var isEnabled
        @State private var isHovering = false

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
            configuration.label
                .font(.system(size: compact ? 12 : 12.5, weight: .semibold))
                .foregroundStyle(isEnabled ? Theme.onAccent : Theme.textTertiary)
                .padding(.horizontal, compact ? 12 : 15)
                .padding(.vertical, compact ? 6 : 7.5)
                .background(
                    shape.fill(
                        !isEnabled
                        ? Theme.surfaceSubtle
                        : (configuration.isPressed || isHovering ? Theme.accentHover : Theme.accent)
                    )
                )
                .scaleEffect(configuration.isPressed ? 0.985 : 1.0)
                .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
                .contentShape(shape)
                .onHover { isHovering = $0 }
        }
    }
}

struct SubtleOutlineButtonStyle: ButtonStyle {
    var compact: Bool = false
    var isActive: Bool = false

    func makeBody(configuration: Configuration) -> some View {
        BodyView(configuration: configuration, compact: compact, isActive: isActive)
    }

    private struct BodyView: View {
        let configuration: Configuration
        let compact: Bool
        let isActive: Bool
        @Environment(\.isEnabled) private var isEnabled
        @State private var isHovering = false

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
            configuration.label
                .font(.system(size: compact ? 12 : 12.5, weight: .medium))
                .foregroundStyle(!isEnabled ? Theme.textTertiary : Theme.textPrimary)
                .padding(.horizontal, compact ? 10 : 13)
                .padding(.vertical, compact ? 5.5 : 7)
                .background(
                    shape.fill(
                        isActive
                        ? Theme.selectionFill
                        : (configuration.isPressed || isHovering ? Theme.hoverFill : Theme.cardSolid)
                    )
                )
                .overlay(
                    shape.strokeBorder(
                        isActive ? Theme.borderStrong : Theme.borderSubtle,
                        lineWidth: 0.75
                    )
                )
                .opacity(isEnabled ? 1.0 : 0.6)
                .scaleEffect(configuration.isPressed ? 0.985 : 1.0)
                .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
                .contentShape(shape)
                .onHover { isHovering = $0 }
        }
    }
}

struct GhostIconButtonStyle: ButtonStyle {
    var size: CGFloat = 30
    var isActive: Bool = false

    func makeBody(configuration: Configuration) -> some View {
        BodyView(configuration: configuration, size: size, isActive: isActive)
    }

    private struct BodyView: View {
        let configuration: Configuration
        let size: CGFloat
        let isActive: Bool
        @State private var isHovering = false

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: 7, style: .continuous)
            configuration.label
                .frame(width: size, height: size)
                .foregroundStyle(isActive || isHovering ? Theme.textPrimary : Theme.textSecondary)
                .background(
                    shape.fill(
                        isActive
                        ? Theme.selectionFill
                        : (configuration.isPressed || isHovering ? Theme.hoverFill : .clear)
                    )
                )
                .contentShape(shape)
                .onHover { isHovering = $0 }
        }
    }
}

// MARK: - Unified Styled Field & Neutral Picker Controls

struct UnifiedFieldBox<Content: View>: View {
    let content: Content

    init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    var body: some View {
        content
            .textFieldStyle(.plain)
            .font(.system(size: 13))
            .foregroundStyle(Theme.textPrimary)
            .padding(.horizontal, 10)
            .frame(minHeight: 32)
            .background(Theme.cardSolid, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 8, style: .continuous)
                    .strokeBorder(Theme.borderSubtle, lineWidth: 0.75)
            )
    }
}

/// 纯中性单色下拉选择器，与 UnifiedFieldBox 保持像素一致，彻底避免原生 Picker 彩色渲染。
struct NeutralMenuPicker<Content: View>: View {
    let title: String
    var placeholder: String = String(localized: "请选择")
    var isMonospaced: Bool = false
    var isDisabled: Bool = false
    @ViewBuilder let menuContent: () -> Content
    @State private var isHovering = false

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
        Menu {
            menuContent()
        } label: {
            HStack(spacing: 6) {
                Text(title.isEmpty ? placeholder : title)
                    .font(isMonospaced ? .system(size: 12.5, design: .monospaced) : .system(size: 13))
                    .foregroundStyle(title.isEmpty || isDisabled ? Theme.textTertiary : Theme.textPrimary)
                    .lineLimit(1)
                    .truncationMode(.middle)
                Spacer(minLength: 4)
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 9.5, weight: .semibold))
                    .foregroundStyle(Theme.textTertiary)
            }
            .padding(.horizontal, 10)
            .frame(maxWidth: .infinity, minHeight: 32, alignment: .leading)
            .background(Theme.cardSolid, in: shape)
            .overlay(
                shape.strokeBorder(
                    isHovering && !isDisabled ? Theme.borderStrong : Theme.borderSubtle,
                    lineWidth: 0.75
                )
            )
            .contentShape(shape)
        }
        // borderlessButton 会丢弃 label 的背景与描边，改用 button + plain 保留自绘外观
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .disabled(isDisabled)
        .opacity(isDisabled ? 0.55 : 1.0)
        .onHover { isHovering = $0 }
    }
}

/// 折叠组样式：箭头与标题文字整体可点击（原生 DisclosureGroup 只有小箭头响应点击）。
struct FullLabelDisclosureStyle: DisclosureGroupStyle {
    func makeBody(configuration: Configuration) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Button {
                withAnimation(.easeInOut(duration: 0.18)) {
                    configuration.isExpanded.toggle()
                }
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "chevron.right")
                        .font(.system(size: 9.5, weight: .semibold))
                        .foregroundStyle(Theme.textTertiary)
                        .rotationEffect(.degrees(configuration.isExpanded ? 90 : 0))
                        .frame(width: 10)
                    configuration.label
                }
                .padding(.vertical, 3)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)

            if configuration.isExpanded {
                configuration.content
            }
        }
    }
}

extension DisclosureGroupStyle where Self == FullLabelDisclosureStyle {
    static var fullLabel: FullLabelDisclosureStyle { FullLabelDisclosureStyle() }
}

// MARK: - Minimal Settings & Status Primitives

enum SemanticStatus {
    case ready
    case warning
    case error
    case inactive

    var color: Color {
        switch self {
        case .ready: return Theme.success
        case .warning: return Theme.warning
        case .error: return Theme.danger
        case .inactive: return Theme.textTertiary.opacity(0.45)
        }
    }
}

struct StatusDot: View {
    let status: SemanticStatus
    var size: CGFloat = 6

    var body: some View {
        Circle()
            .fill(status.color)
            .frame(width: size, height: size)
    }
}

struct MonochromeRadioButton: View {
    let isSelected: Bool
    var isDisabled: Bool = false
    let helpText: String
    let action: () -> Void
    @State private var isHovering = false

    var body: some View {
        Button(action: action) {
            ZStack {
                Circle()
                    .strokeBorder(
                        isSelected
                        ? Theme.accent
                        : (isHovering && !isDisabled ? Theme.textSecondary : Theme.borderStrong),
                        lineWidth: isSelected ? 1.6 : 1.2
                    )
                    .frame(width: 16, height: 16)
                if isSelected {
                    Circle()
                        .fill(Theme.accent)
                        .frame(width: 8, height: 8)
                }
            }
            .frame(width: 24, height: 24)
            .contentShape(Circle())
            .opacity(isDisabled ? 0.35 : 1.0)
        }
        .buttonStyle(.plain)
        .disabled(isDisabled)
        .onHover { isHovering = $0 }
        .help(helpText)
    }
}

struct SettingsPageHeader: View {
    let title: String
    let subtitle: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.system(size: 21, weight: .semibold))
                .foregroundStyle(Theme.textPrimary)
            Text(subtitle)
                .font(.system(size: 13))
                .foregroundStyle(Theme.textSecondary)
        }
        .padding(.bottom, 4)
    }
}

struct SettingsSectionLabel<Trailing: View>: View {
    let title: String
    let trailing: Trailing

    init(_ title: String, @ViewBuilder trailing: () -> Trailing) {
        self.title = title
        self.trailing = trailing()
    }

    init(_ title: String) where Trailing == EmptyView {
        self.title = title
        self.trailing = EmptyView()
    }

    var body: some View {
        HStack(alignment: .center) {
            Text(title)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(Theme.textSecondary)
            Spacer()
            trailing
        }
        .padding(.horizontal, 2)
    }
}

struct SettingsGroup<Content: View>: View {
    let content: Content

    init(@ViewBuilder content: () -> Content) {
        self.content = content()
    }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 12, style: .continuous)
        VStack(alignment: .leading, spacing: 0) {
            content
        }
        .background(shape.fill(Theme.cardBg))
        .overlay(shape.strokeBorder(Theme.borderSubtle, lineWidth: 0.75))
        .clipShape(shape)
    }
}

struct SettingsRowDivider: View {
    var leadingInset: CGFloat = 16

    var body: some View {
        Rectangle()
            .fill(Theme.borderSubtle)
            .frame(height: 0.5)
            .padding(.leading, leadingInset)
    }
}

// MARK: - True Wrapping FlowLayout

struct FlowLayout: Layout {
    var spacing: CGFloat = 8
    var lineSpacing: CGFloat = 8

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxWidth = proposal.width ?? .infinity
        var currentX: CGFloat = 0
        var currentY: CGFloat = 0
        var lineHeight: CGFloat = 0
        var totalWidth: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if currentX > 0 && currentX + size.width > maxWidth {
                currentX = 0
                currentY += lineHeight + lineSpacing
                lineHeight = 0
            }
            currentX += size.width + spacing
            lineHeight = max(lineHeight, size.height)
            totalWidth = max(totalWidth, min(currentX - spacing, maxWidth))
        }

        return CGSize(width: totalWidth, height: currentY + lineHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var currentX = bounds.minX
        var currentY = bounds.minY
        var lineHeight: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(.unspecified)
            if currentX > bounds.minX && currentX + size.width > bounds.maxX {
                currentX = bounds.minX
                currentY += lineHeight + lineSpacing
                lineHeight = 0
            }
            subview.place(at: CGPoint(x: currentX, y: currentY), proposal: ProposedViewSize(size))
            currentX += size.width + spacing
            lineHeight = max(lineHeight, size.height)
        }
    }
}

// MARK: - Rich Native Markdown Renderer

struct RichMarkdownView: View {
    let text: String
    var fontSize: CGFloat = 14.5

    private enum Block {
        case heading(level: Int, text: String)
        case paragraph(String)
        case bullet(String)
        case numbered(prefix: String, text: String)
        case quote(String)
        case code(language: String, content: String)
        case divider
    }

    private var blocks: [Block] {
        parseBlocks(text)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ForEach(Array(blocks.enumerated()), id: \.offset) { _, block in
                switch block {
                case .heading(let level, let content):
                    inlineText(content)
                        .font(.system(
                            size: level == 1 ? fontSize + 5 : (level == 2 ? fontSize + 2.5 : fontSize + 1),
                            weight: .semibold
                        ))
                        .foregroundStyle(Theme.textPrimary)
                        .padding(.top, level == 1 ? 8 : 5)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)

                case .paragraph(let content):
                    inlineText(content)
                        .font(.system(size: fontSize))
                        .lineSpacing(5.5)
                        .foregroundStyle(Theme.textPrimary)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)

                case .bullet(let content):
                    HStack(alignment: .top, spacing: 9) {
                        Circle()
                            .fill(Theme.accent.opacity(0.75))
                            .frame(width: 5, height: 5)
                            .padding(.top, fontSize * 0.52)
                        inlineText(content)
                            .font(.system(size: fontSize))
                            .lineSpacing(5)
                            .foregroundStyle(Theme.textPrimary)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }

                case .numbered(let prefix, let content):
                    HStack(alignment: .top, spacing: 8) {
                        Text(prefix)
                            .font(.system(size: fontSize - 0.5, weight: .semibold).monospacedDigit())
                            .foregroundStyle(Theme.accent)
                            .frame(minWidth: 20, alignment: .trailing)
                        inlineText(content)
                            .font(.system(size: fontSize))
                            .lineSpacing(5)
                            .foregroundStyle(Theme.textPrimary)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }

                case .quote(let content):
                    HStack(spacing: 12) {
                        RoundedRectangle(cornerRadius: 2)
                            .fill(Theme.accent.opacity(0.55))
                            .frame(width: 3)
                        inlineText(content)
                            .font(.system(size: fontSize - 0.5))
                            .lineSpacing(4.5)
                            .foregroundStyle(Theme.textSecondary)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(.vertical, 4)
                    .padding(.horizontal, 12)
                    .background(Theme.surfaceSubtle.opacity(0.5), in: RoundedRectangle(cornerRadius: 8, style: .continuous))

                case .code(let lang, let content):
                    CodeBlockView(language: lang, code: content)

                case .divider:
                    Rectangle()
                        .fill(Theme.borderSubtle)
                        .frame(height: 1)
                        .padding(.vertical, 4)
                }
            }
        }
    }

    private func inlineText(_ raw: String) -> Text {
        if let attr = try? AttributedString(
            markdown: raw,
            options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        ) {
            return Text(attr)
        }
        return Text(raw)
    }

    private func parseBlocks(_ source: String) -> [Block] {
        let lines = source.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n")
        var result: [Block] = []
        var paraBuffer: [String] = []
        var inCode = false
        var codeLang = ""
        var codeLines: [String] = []

        func flushPara() {
            let joined = paraBuffer.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
            if !joined.isEmpty {
                result.append(.paragraph(joined))
            }
            paraBuffer.removeAll()
        }

        for line in lines {
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if trimmed.hasPrefix("```") {
                if inCode {
                    result.append(.code(language: codeLang, content: codeLines.joined(separator: "\n")))
                    inCode = false
                    codeLang = ""
                    codeLines.removeAll()
                } else {
                    flushPara()
                    inCode = true
                    codeLang = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                }
                continue
            }

            if inCode {
                codeLines.append(line)
                continue
            }

            if trimmed.isEmpty {
                flushPara()
                continue
            }

            if trimmed == "---" || trimmed == "***" || trimmed == "___" {
                flushPara()
                result.append(.divider)
                continue
            }

            if trimmed.hasPrefix("### ") {
                flushPara()
                result.append(.heading(level: 3, text: String(trimmed.dropFirst(4))))
                continue
            }
            if trimmed.hasPrefix("## ") {
                flushPara()
                result.append(.heading(level: 2, text: String(trimmed.dropFirst(3))))
                continue
            }
            if trimmed.hasPrefix("# ") {
                flushPara()
                result.append(.heading(level: 1, text: String(trimmed.dropFirst(2))))
                continue
            }

            if trimmed.hasPrefix("> ") || trimmed == ">" {
                flushPara()
                let quoteText = trimmed.hasPrefix("> ") ? String(trimmed.dropFirst(2)) : ""
                if case .quote(let prev) = result.last {
                    result[result.count - 1] = .quote(prev + "\n" + quoteText)
                } else {
                    result.append(.quote(quoteText))
                }
                continue
            }

            if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") || trimmed.hasPrefix("• ") {
                flushPara()
                result.append(.bullet(String(trimmed.dropFirst(2))))
                continue
            }

            if let dotIdx = trimmed.firstIndex(of: "."),
               dotIdx > trimmed.startIndex,
               trimmed.distance(from: trimmed.startIndex, to: dotIdx) <= 3 {
                let prefixNum = trimmed[..<dotIdx]
                let afterDot = trimmed.index(after: dotIdx)
                if prefixNum.allSatisfy(\.isNumber),
                   afterDot < trimmed.endIndex,
                   trimmed[afterDot] == " " {
                    flushPara()
                    let bodyStart = trimmed.index(after: afterDot)
                    result.append(.numbered(prefix: "\(prefixNum).", text: String(trimmed[bodyStart...])))
                    continue
                }
            }

            paraBuffer.append(line)
        }

        if inCode && !codeLines.isEmpty {
            result.append(.code(language: codeLang, content: codeLines.joined(separator: "\n")))
        }
        flushPara()
        return result
    }
}

private struct CodeBlockView: View {
    let language: String
    let code: String
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(language.isEmpty ? "code" : language)
                    .font(.system(size: 11, weight: .medium, design: .monospaced))
                    .foregroundStyle(Theme.textTertiary)
                Spacer()
                Button {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(code, forType: .string)
                    copied = true
                    Task {
                        try? await Task.sleep(for: .seconds(1.5))
                        copied = false
                    }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: copied ? "checkmark" : "doc.on.doc")
                        Text(copied ? "已复制" : "复制")
                    }
                    .font(.system(size: 11))
                    .foregroundStyle(copied ? Theme.success : Theme.textSecondary)
                }
                .buttonStyle(.plain)
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            .background(Theme.surfaceSubtle.opacity(0.55))

            ScrollView(.horizontal, showsIndicators: false) {
                Text(code)
                    .font(.system(size: 12.5, design: .monospaced))
                    .foregroundStyle(Theme.textPrimary)
                    .textSelection(.enabled)
                    .padding(12)
            }
        }
        .background(Theme.codeBg, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .strokeBorder(Theme.borderSubtle, lineWidth: 0.8)
        )
    }
}

// MARK: - Subtle Empty State Component

struct CalmEmptyState: View {
    let icon: String
    let title: String
    let subtitle: String

    var body: some View {
        VStack(spacing: 12) {
            ZStack {
                Circle()
                    .fill(Theme.accentSoft.opacity(0.8))
                    .frame(width: 52, height: 52)
                Image(systemName: icon)
                    .font(.system(size: 20, weight: .medium))
                    .foregroundStyle(Theme.accent)
            }
            VStack(spacing: 5) {
                Text(title)
                    .font(.system(size: 15, weight: .semibold))
                    .foregroundStyle(Theme.textPrimary)
                Text(subtitle)
                    .font(.system(size: 12.5))
                    .foregroundStyle(Theme.textSecondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 300)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(32)
    }
}
