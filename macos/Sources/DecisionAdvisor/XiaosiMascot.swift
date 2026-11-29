import SwiftUI

// MARK: - 吉祥物「小思」（线条云朵）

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
