import AppKit
import SwiftUI

// MARK: - Anchored Model & Reasoning Effort Popover

struct ModelAndReasoningPopover: View {
    @Environment(AppState.self) private var state
    @Binding var isPresented: Bool

    @State private var isModelListExpanded = false
    @State private var isModelTriggerHovering = false

    private var configuredProviders: [ProviderPresetDTO] {
        (state.config?.providers ?? []).filter(\.isConfigured)
    }

    private var activeProvider: ProviderPresetDTO? {
        guard let providers = state.config?.providers else { return nil }
        if let exact = providers.first(where: { $0.id == state.selectedProviderId }) {
            return exact
        }
        return configuredProviders.first ?? providers.first
    }

    private var chatgptConnected: Bool {
        state.config?.chatgptOauth?.connected == true
    }

    private var chatgptPlan: String {
        state.config?.chatgptOauth?.planType ?? ""
    }

    private var chatgptModels: [ChatGPTModelOption] {
        state.config?.chatgptOauth?.availableModels ?? []
    }

    private var selectableOptions: [SelectableModelOption] {
        var result: [SelectableModelOption] = []
        let activeId = activeProvider?.id

        for provider in configuredProviders {
            if provider.kind == "chatgpt_oauth", chatgptConnected, !chatgptModels.isEmpty {
                let currentSlug = provider.model.trimmingCharacters(in: .whitespacesAndNewlines)
                let sourceShort = chatgptPlan.isEmpty ? "ChatGPT" : "ChatGPT · \(chatgptPlan.uppercased())"
                var matchedCurrent = false

                for opt in chatgptModels {
                    let isCurrentSlug = currentSlug == opt.slug
                    if isCurrentSlug { matchedCurrent = true }
                    result.append(
                        SelectableModelOption(
                            id: "\(provider.id)::\(opt.slug)",
                            providerId: provider.id,
                            providerKind: provider.kind,
                            providerName: provider.name,
                            shortSourceLabel: sourceShort,
                            displayName: opt.displayName,
                            modelSlug: opt.slug,
                            supportsReasoning: provider.supportsReasoningEffort,
                            isSelected: activeId == provider.id && isCurrentSlug
                        )
                    )
                }

                if !currentSlug.isEmpty && !matchedCurrent {
                    result.insert(
                        SelectableModelOption(
                            id: "\(provider.id)::\(currentSlug)",
                            providerId: provider.id,
                            providerKind: provider.kind,
                            providerName: provider.name,
                            shortSourceLabel: sourceShort,
                            displayName: currentSlug,
                            modelSlug: currentSlug,
                            supportsReasoning: provider.supportsReasoningEffort,
                            isSelected: activeId == provider.id
                        ),
                        at: 0
                    )
                }
            } else {
                result.append(
                    SelectableModelOption(
                        id: provider.id,
                        providerId: provider.id,
                        providerKind: provider.kind,
                        providerName: provider.name,
                        shortSourceLabel: Self.shortSourceLabel(for: provider, chatgptPlan: chatgptPlan),
                        displayName: provider.displayModelName,
                        modelSlug: nil,
                        supportsReasoning: provider.supportsReasoningEffort,
                        isSelected: activeId == provider.id
                    )
                )
            }
        }

        return result
    }

    private var currentOption: SelectableModelOption? {
        selectableOptions.first(where: \.isSelected) ?? selectableOptions.first
    }

    private var hasMultipleProviders: Bool {
        configuredProviders.count > 1
    }

    private static func shortSourceLabel(for provider: ProviderPresetDTO, chatgptPlan: String) -> String {
        switch provider.kind {
        case "chatgpt_oauth":
            return chatgptPlan.isEmpty ? "ChatGPT" : "ChatGPT · \(chatgptPlan.uppercased())"
        case "deepseek":
            return "DeepSeek"
        case "claude":
            return "Claude"
        case "gemini":
            return "Gemini"
        default:
            let trimmed = provider.name.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? String(localized: "中转站") : trimmed
        }
    }

    private func selectOption(_ option: SelectableModelOption) {
        withAnimation(.spring(response: 0.24, dampingFraction: 0.88)) {
            isModelListExpanded = false
        }
        if let slug = option.modelSlug {
            let currentSlug = state.config?.providers
                .first(where: { $0.id == option.providerId })?
                .model
                .trimmingCharacters(in: .whitespacesAndNewlines)
            state.selectedProviderId = option.providerId
            if currentSlug != slug {
                Task { await state.switchChatGPTModel(slug) }
            }
        } else {
            state.selectedProviderId = option.providerId
        }
    }

    var body: some View {
        let isReady = activeProvider?.isConfigured == true
        let options = selectableOptions
        let canExpand = options.count > 1

        VStack(alignment: .leading, spacing: 10) {
            // Header
            HStack(alignment: .center, spacing: 8) {
                Text("模型与思考强度")
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(Theme.textPrimary)

                Spacer()

                HStack(spacing: 4.5) {
                    Circle()
                        .fill(isReady ? Theme.success : Theme.warning)
                        .frame(width: 6, height: 6)
                    Text(isReady ? "已就绪" : "未配置")
                        .font(.system(size: 10.5, weight: .medium))
                        .foregroundStyle(isReady ? Theme.accentInk : Theme.warning)
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 2.5)
                .background(
                    Capsule().fill(isReady ? Theme.selectionFill : Theme.warningSoft)
                )
            }

            // Compact Collapsible Model Picker
            if configuredProviders.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text("暂无已配置模型（请先填写 Key 或授权）")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textTertiary)
                        .padding(.horizontal, 4)

                    if !chatgptConnected {
                        Button {
                            isPresented = false
                            state.openModelsSettings()
                            Task {
                                await state.startChatGPTLogin(forceRegister: false, openBrowser: true)
                            }
                        } label: {
                            HStack(spacing: 6) {
                                Image(systemName: "person.badge.key.fill")
                                    .font(.system(size: 11.5))
                                Text("使用 ChatGPT 授权登录…")
                                    .font(.system(size: 12, weight: .medium))
                            }
                            .frame(maxWidth: .infinity)
                        }
                        .buttonStyle(SprucePrimaryButtonStyle(compact: true))
                    }
                }
                .padding(.vertical, 4)
            } else if let current = currentOption {
                VStack(spacing: 0) {
                    // Single compact current-model row
                    Button {
                        guard canExpand else { return }
                        withAnimation(.spring(response: 0.24, dampingFraction: 0.88)) {
                            isModelListExpanded.toggle()
                        }
                    } label: {
                        HStack(spacing: 7) {
                            Circle()
                                .fill(Theme.success)
                                .frame(width: 6, height: 6)

                            Text(current.displayName)
                                .font(.system(size: 12.5, weight: .semibold))
                                .foregroundStyle(Theme.accentInk)
                                .lineLimit(1)
                                .truncationMode(.middle)

                            Text(current.shortSourceLabel)
                                .font(.system(size: 10.5, weight: .medium))
                                .foregroundStyle(Theme.textTertiary)
                                .lineLimit(1)
                                .truncationMode(.tail)

                            if !current.supportsReasoning {
                                Text("无思考")
                                    .font(.system(size: 9.5, weight: .medium))
                                    .foregroundStyle(Theme.textSecondary)
                                    .padding(.horizontal, 5)
                                    .padding(.vertical, 1)
                                    .background(Capsule().fill(Theme.surfaceSubtle))
                                    .fixedSize()
                            }

                            Spacer(minLength: 4)

                            if canExpand {
                                Image(systemName: "chevron.down")
                                    .font(.system(size: 9.5, weight: .semibold))
                                    .foregroundStyle(
                                        isModelListExpanded || isModelTriggerHovering
                                        ? Theme.accentInk
                                        : Theme.textTertiary
                                    )
                                    .rotationEffect(.degrees(isModelListExpanded ? 180 : 0))
                                    .animation(.spring(response: 0.24, dampingFraction: 0.86), value: isModelListExpanded)
                                    .frame(width: 18, height: 18)
                                    .background(
                                        Circle().fill(
                                            isModelListExpanded || isModelTriggerHovering
                                            ? Theme.accent.opacity(0.14)
                                            : .clear
                                        )
                                    )
                            }
                        }
                        .padding(.horizontal, 10)
                        .padding(.vertical, 9)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .onHover { isModelTriggerHovering = $0 }
                    .help(canExpand ? (isModelListExpanded ? String(localized: "收起模型列表") : String(localized: "点击展开并切换模型（共 \(options.count) 个）")) : current.providerName)

                    // Inline expandable flat compact list (~5 rows max, scrollable)
                    if isModelListExpanded && canExpand {
                        Divider()
                            .opacity(0.55)
                            .padding(.horizontal, 8)

                        let rowHeight: CGFloat = 30
                        let listHeight = min(CGFloat(options.count) * rowHeight + 8, 156)

                        ScrollViewReader { proxy in
                            ScrollView(.vertical, showsIndicators: options.count > 5) {
                                VStack(spacing: 2) {
                                    ForEach(options) { opt in
                                        CompactModelOptionRow(
                                            option: opt,
                                            showSourceTag: hasMultipleProviders
                                        ) {
                                            selectOption(opt)
                                        }
                                        .id(opt.id)
                                    }
                                }
                                .padding(4)
                            }
                            .frame(height: listHeight)
                            .onAppear {
                                proxy.scrollTo(current.id, anchor: .center)
                            }
                        }
                        .transition(.opacity.combined(with: .move(edge: .top)))
                    }
                }
                .background(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(
                            isModelListExpanded
                            ? Theme.surfaceSubtle.opacity(0.72)
                            : (isModelTriggerHovering ? Theme.selectionFill : Theme.selectionFill.opacity(0.84))
                        )
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .strokeBorder(
                            isModelListExpanded || isModelTriggerHovering
                            ? Theme.accentBorder.opacity(0.85)
                            : Theme.accentBorder.opacity(0.38),
                            lineWidth: 0.85
                        )
                )
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
            }

            // Intensity-Responsive Stardust Reasoning Effort Slider Card
            StardustReasoningSliderCard(
                activeProvider: activeProvider,
                effort: state.reasoningEffort
            ) { newEffort in
                state.setReasoningEffort(newEffort)
            }

            Divider().opacity(0.6)

            // Footer
            HStack(spacing: 8) {
                Button {
                    isPresented = false
                    state.openModelsSettings()
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: "slider.horizontal.3")
                            .font(.system(size: 11, weight: .medium))
                        Text("配置模型与授权…")
                            .font(.system(size: 11.5, weight: .medium))
                    }
                    .foregroundStyle(Theme.textSecondary)
                    .padding(.horizontal, 4)
                    .padding(.vertical, 3)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                Spacer()

                Button {
                    isPresented = false
                } label: {
                    Text("完成")
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundStyle(Theme.accentInk)
                        .padding(.horizontal, 11)
                        .padding(.vertical, 4)
                        .background(Capsule().fill(Theme.selectionFill))
                        .overlay(Capsule().strokeBorder(Theme.accentBorder.opacity(0.6), lineWidth: 0.7))
                }
                .buttonStyle(.plain)
            }
        }
        .padding(13)
        .frame(width: 326)
        .onDisappear {
            isModelListExpanded = false
        }
    }
}

// MARK: - Flat Model Option Row

private struct SelectableModelOption: Identifiable, Hashable, Sendable {
    let id: String
    let providerId: String
    let providerKind: String
    let providerName: String
    let shortSourceLabel: String
    let displayName: String
    let modelSlug: String?
    let supportsReasoning: Bool
    let isSelected: Bool
}

private struct CompactModelOptionRow: View {
    let option: SelectableModelOption
    let showSourceTag: Bool
    let action: () -> Void
    @State private var isHovering = false

    private var trailingTag: String? {
        if !option.supportsReasoning { return String(localized: "无思考") }
        if showSourceTag { return option.shortSourceLabel }
        return nil
    }

    var body: some View {
        Button(action: action) {
            HStack(spacing: 7) {
                ZStack {
                    if option.isSelected {
                        Image(systemName: "checkmark")
                            .font(.system(size: 10, weight: .bold))
                            .foregroundStyle(Theme.accentInk)
                    } else {
                        Circle()
                            .fill(isHovering ? Theme.accent.opacity(0.55) : Theme.textTertiary.opacity(0.32))
                            .frame(width: 4.5, height: 4.5)
                    }
                }
                .frame(width: 12)

                Text(option.displayName)
                    .font(.system(size: 11.5, weight: option.isSelected ? .semibold : .medium))
                    .foregroundStyle(option.isSelected ? Theme.accentInk : Theme.textPrimary)
                    .lineLimit(1)
                    .truncationMode(.middle)

                Spacer(minLength: 6)

                if let tag = trailingTag {
                    Text(tag)
                        .font(.system(size: 9.5, weight: .medium))
                        .foregroundStyle(Theme.textTertiary)
                        .padding(.horizontal, 5.5)
                        .padding(.vertical, 1.5)
                        .background(Capsule().fill(Theme.cardBg.opacity(0.75)))
                        .fixedSize()
                }
            }
            .padding(.horizontal, 8)
            .frame(height: 28)
            .background(
                RoundedRectangle(cornerRadius: 7, style: .continuous)
                    .fill(
                        option.isSelected
                        ? Theme.selectionFill
                        : (isHovering ? Theme.hoverFill.opacity(0.85) : .clear)
                    )
            )
            .contentShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
        }
        .buttonStyle(.plain)
        .onHover { isHovering = $0 }
    }
}

// MARK: - Intensity-Responsive Stardust Reasoning Slider

private struct StardustSeed: Sendable {
    let x: CGFloat
    let y: CGFloat
    let radius: CGFloat
    let twinkleFreq: Double
    let phase: Double
    let dx: CGFloat
    let dy: CGFloat
    let flowWeight: CGFloat
    /// 0.0 ... 0.95 — 粒子随思考强度渐显的激活门槛
    let activationTier: Double
    /// 高 / 极高档位可绽放四芒星芒的主亮星
    let isHeroStar: Bool
}

private struct RGBTriple: Sendable {
    let r: Double
    let g: Double
    let b: Double

    static func lerp(_ a: RGBTriple, _ b: RGBTriple, t: Double) -> RGBTriple {
        let clamped = min(1, max(0, t))
        return RGBTriple(
            r: a.r + (b.r - a.r) * clamped,
            g: a.g + (b.g - a.g) * clamped,
            b: a.b + (b.b - a.b) * clamped
        )
    }

    var color: Color {
        Color(red: r, green: g, blue: b)
    }
}

private struct StardustFrameSnapshot: Sendable {
    let twinkleTime: Double
    let flowOffset: CGFloat
    let shimmerPhase: Double
    let breathWave: Double

    let smoothedIntensity: Double
    let smoothedAutoBlend: Double
    let smoothedOffBlend: Double

    let activeCountRatio: Double
    let driftAmp: CGFloat
    let particleOpacity: Double
    let twinkleContrast: Double
    let radiusScale: CGFloat
    let haloScale: CGFloat
    let shimmerStrength: Double
    let starFlareStrength: Double
    let trackOpacity: Double
    let colorEnergy: Double
    let glowRadius: CGFloat
    let glowOpacity: Double
    let thumbHaloOpacity: Double
}

@MainActor
private final class StardustPhaseClock {
    private var lastTimestamp: TimeInterval?
    private var twinkleTime: Double = 0
    private var flowOffset: Double = 0
    private var shimmerPhase: Double = 0
    private var breathPhase: Double = 0

    private var smoothedIntensity: Double = 0.5
    private var smoothedAutoBlend: Double = 0.0
    private var smoothedOffBlend: Double = 0.0
    private var isInitialized = false

    private static func clamp01(_ v: Double) -> Double {
        min(1.0, max(0.0, v))
    }

    private static func lerp(_ a: Double, _ b: Double, t: Double) -> Double {
        a + (b - a) * clamp01(t)
    }

    private static func smoothstep(edge0: Double, edge1: Double, x: Double) -> Double {
        guard edge1 > edge0 else { return x >= edge1 ? 1 : 0 }
        let t = clamp01((x - edge0) / (edge1 - edge0))
        return t * t * (3.0 - 2.0 * t)
    }

    func resetTimestamp(settledOff: Bool = false) {
        lastTimestamp = nil
        if settledOff {
            smoothedIntensity = 0.0
            smoothedAutoBlend = 0.0
            smoothedOffBlend = 1.0
        }
    }

    func snapshot(
        at timestamp: TimeInterval,
        targetIntensity: Double,
        isAuto: Bool,
        isOff: Bool,
        isDark: Bool,
        reduceMotion: Bool
    ) -> StardustFrameSnapshot {
        let autoTarget = isAuto ? 1.0 : 0.0
        let offTarget = isOff ? 1.0 : 0.0

        if !isInitialized {
            smoothedIntensity = targetIntensity
            smoothedAutoBlend = autoTarget
            smoothedOffBlend = offTarget
            isInitialized = true
        }

        let dt: Double
        if reduceMotion {
            dt = 0
            smoothedIntensity = targetIntensity
            smoothedAutoBlend = autoTarget
            smoothedOffBlend = offTarget
            lastTimestamp = timestamp
        } else if let prev = lastTimestamp {
            dt = min(0.05, max(0.0, timestamp - prev))
            lastTimestamp = timestamp
            let damp = 1.0 - exp(-dt * 12.0)
            smoothedIntensity += (targetIntensity - smoothedIntensity) * damp
            smoothedAutoBlend += (autoTarget - smoothedAutoBlend) * damp
            smoothedOffBlend += (offTarget - smoothedOffBlend) * damp
        } else {
            dt = 0
            lastTimestamp = timestamp
        }

        let x = Self.clamp01(smoothedIntensity)
        let autoBlend = Self.clamp01(smoothedAutoBlend)
        let offBlend = Self.clamp01(smoothedOffBlend)
        let active = Self.clamp01(1.0 - offBlend)

        // Manual motion rates
        let manualSpeed = 0.28 + 0.72 * x + 1.50 * x * x
        let manualFlow = 36.0 * pow(x, 1.85)
        let manualShimmerSpeed = 0.26 + 0.48 * x

        // Auto breathing standby rates
        let autoSpeed = 0.52
        let autoFlow = 2.0
        let autoShimmerSpeed = 0.16

        let speedMultiplier = Self.lerp(manualSpeed, autoSpeed, t: autoBlend)
        let flowSpeed = Self.lerp(manualFlow, autoFlow, t: autoBlend)
        let shimmerSpeed = Self.lerp(manualShimmerSpeed, autoShimmerSpeed, t: autoBlend)

        if !reduceMotion && dt > 0 {
            twinkleTime += dt * speedMultiplier
            flowOffset += dt * flowSpeed
            shimmerPhase = (shimmerPhase + dt * shimmerSpeed).truncatingRemainder(dividingBy: 1.0)
            breathPhase += dt * 1.75
        }

        let breathNorm = reduceMotion ? 0.5 : (sin(breathPhase) + 1.0) * 0.5

        // Manual visual energy profile
        let manualActiveCount = x <= 0.02 ? 0.0 : pow(x, 0.90)
        let manualDriftAmp = 0.55 + 0.85 * x
        let manualParticleOpacity = (0.40 + 0.60 * pow(x, 0.75)) * active
        let manualTwinkleContrast = 0.36 + 0.50 * x
        let manualRadiusScale = 0.80 + 0.34 * x
        let manualHaloScale = 1.70 + 1.25 * x
        let manualShimmerStrength = Self.smoothstep(edge0: 0.36, edge1: 1.0, x: x) * 0.60 * active
        let manualStarFlare = Self.smoothstep(edge0: 0.56, edge1: 1.0, x: x) * active
        let manualTrackOpacity = 1.0
        let manualColorEnergy = x
        let manualGlowRadius = (3.5 + 11.5 * pow(x, 1.30)) * active
        let manualGlowOpacity = ((isDark ? 0.14 : 0.16) + (isDark ? 0.36 : 0.38) * pow(x, 1.25)) * active
        let manualThumbHalo = Self.smoothstep(edge0: 0.48, edge1: 1.0, x: x) * (isDark ? 0.55 : 0.44) * active

        // Auto breathing standby visual profile
        let autoActiveCount = 0.30
        let autoDriftAmp = 0.62
        let autoParticleOpacity = (0.38 + 0.20 * breathNorm) * active
        let autoTwinkleContrast = 0.38
        let autoRadiusScale = 0.88
        let autoHaloScale = 1.90
        let autoShimmerStrength = (0.11 + 0.08 * breathNorm) * active
        let autoStarFlare = 0.0
        let autoTrackOpacity = 0.58 + 0.16 * breathNorm
        let autoColorEnergy = 0.34 + 0.10 * breathNorm
        let autoGlowRadius = (4.8 + 2.4 * breathNorm) * active
        let autoGlowOpacity = (isDark ? (0.13 + 0.10 * breathNorm) : (0.15 + 0.11 * breathNorm)) * active
        let autoThumbHalo = 0.0

        return StardustFrameSnapshot(
            twinkleTime: twinkleTime,
            flowOffset: CGFloat(flowOffset),
            shimmerPhase: shimmerPhase,
            breathWave: breathNorm,
            smoothedIntensity: x,
            smoothedAutoBlend: autoBlend,
            smoothedOffBlend: offBlend,
            activeCountRatio: Self.lerp(manualActiveCount, autoActiveCount, t: autoBlend),
            driftAmp: CGFloat(Self.lerp(manualDriftAmp, autoDriftAmp, t: autoBlend)),
            particleOpacity: Self.lerp(manualParticleOpacity, autoParticleOpacity, t: autoBlend),
            twinkleContrast: Self.lerp(manualTwinkleContrast, autoTwinkleContrast, t: autoBlend),
            radiusScale: CGFloat(Self.lerp(manualRadiusScale, autoRadiusScale, t: autoBlend)),
            haloScale: CGFloat(Self.lerp(manualHaloScale, autoHaloScale, t: autoBlend)),
            shimmerStrength: Self.lerp(manualShimmerStrength, autoShimmerStrength, t: autoBlend),
            starFlareStrength: Self.lerp(manualStarFlare, autoStarFlare, t: autoBlend),
            trackOpacity: Self.lerp(manualTrackOpacity, autoTrackOpacity, t: autoBlend),
            colorEnergy: Self.lerp(manualColorEnergy, autoColorEnergy, t: autoBlend),
            glowRadius: CGFloat(Self.lerp(manualGlowRadius, autoGlowRadius, t: autoBlend)),
            glowOpacity: Self.lerp(manualGlowOpacity, autoGlowOpacity, t: autoBlend),
            thumbHaloOpacity: Self.lerp(manualThumbHalo, autoThumbHalo, t: autoBlend)
        )
    }
}

struct StardustReasoningSliderCard: View {
    let activeProvider: ProviderPresetDTO?
    let effort: ReasoningEffort
    let onSelect: (ReasoningEffort) -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var dragFraction: CGFloat? = nil
    @State private var lastHapticStopIndex: Int? = nil
    @State private var isAutoHovering = false
    @State private var phaseClock = StardustPhaseClock()

    private static let sliderStops: [ReasoningEffort] = [.none, .low, .medium, .high, .xhigh]

    /// 30 颗分层星尘种子：按 activationTier 随思考强度渐次唤醒，6 颗主亮星可在高/极高档绽放四芒星芒
    private static let stardustSeeds: [StardustSeed] = [
        // Tier 0 (0.00...0.22): 低档与自动呼吸常驻的 7 颗基础微光
        StardustSeed(x: 0.08, y: 0.34, radius: 1.55, twinkleFreq: 1.7, phase: 0.2, dx: 1.8, dy: -1.3, flowWeight: 0.72, activationTier: 0.02, isHeroStar: true),
        StardustSeed(x: 0.21, y: 0.68, radius: 1.25, twinkleFreq: 1.5, phase: 1.5, dx: -1.3, dy: 1.4, flowWeight: 0.65, activationTier: 0.06, isHeroStar: false),
        StardustSeed(x: 0.35, y: 0.30, radius: 1.45, twinkleFreq: 1.8, phase: 2.9, dx: 1.6, dy: 1.2, flowWeight: 0.80, activationTier: 0.10, isHeroStar: false),
        StardustSeed(x: 0.49, y: 0.62, radius: 1.65, twinkleFreq: 1.6, phase: 4.1, dx: -1.5, dy: -1.5, flowWeight: 0.88, activationTier: 0.13, isHeroStar: true),
        StardustSeed(x: 0.64, y: 0.36, radius: 1.35, twinkleFreq: 1.9, phase: 0.9, dx: 1.7, dy: -1.1, flowWeight: 0.76, activationTier: 0.16, isHeroStar: false),
        StardustSeed(x: 0.78, y: 0.66, radius: 1.50, twinkleFreq: 1.5, phase: 2.2, dx: -1.4, dy: 1.5, flowWeight: 0.85, activationTier: 0.19, isHeroStar: true),
        StardustSeed(x: 0.91, y: 0.40, radius: 1.30, twinkleFreq: 1.7, phase: 3.6, dx: 1.2, dy: -1.4, flowWeight: 0.70, activationTier: 0.22, isHeroStar: false),

        // Tier 1 (0.26...0.47): 中档渐显的 7 颗星尘
        StardustSeed(x: 0.14, y: 0.56, radius: 1.30, twinkleFreq: 2.1, phase: 1.1, dx: 1.9, dy: 1.3, flowWeight: 0.92, activationTier: 0.26, isHeroStar: false),
        StardustSeed(x: 0.27, y: 0.42, radius: 1.60, twinkleFreq: 2.0, phase: 3.3, dx: -1.6, dy: -1.4, flowWeight: 1.00, activationTier: 0.30, isHeroStar: true),
        StardustSeed(x: 0.41, y: 0.74, radius: 1.15, twinkleFreq: 2.3, phase: 0.5, dx: 1.4, dy: -1.6, flowWeight: 0.82, activationTier: 0.34, isHeroStar: false),
        StardustSeed(x: 0.56, y: 0.26, radius: 1.40, twinkleFreq: 2.2, phase: 2.6, dx: -1.8, dy: 1.2, flowWeight: 0.95, activationTier: 0.38, isHeroStar: false),
        StardustSeed(x: 0.69, y: 0.58, radius: 1.25, twinkleFreq: 2.4, phase: 4.7, dx: 1.5, dy: 1.5, flowWeight: 0.88, activationTier: 0.41, isHeroStar: false),
        StardustSeed(x: 0.83, y: 0.30, radius: 1.55, twinkleFreq: 2.1, phase: 1.8, dx: -1.5, dy: -1.3, flowWeight: 1.05, activationTier: 0.44, isHeroStar: false),
        StardustSeed(x: 0.04, y: 0.70, radius: 1.15, twinkleFreq: 2.0, phase: 5.2, dx: 1.3, dy: -1.1, flowWeight: 0.78, activationTier: 0.47, isHeroStar: false),

        // Tier 2 (0.51...0.74): 高档唤醒的 8 颗灵动星尘
        StardustSeed(x: 0.11, y: 0.22, radius: 1.10, twinkleFreq: 2.6, phase: 2.0, dx: 2.1, dy: 1.4, flowWeight: 1.12, activationTier: 0.51, isHeroStar: false),
        StardustSeed(x: 0.24, y: 0.78, radius: 1.35, twinkleFreq: 2.5, phase: 4.4, dx: -1.9, dy: -1.6, flowWeight: 1.06, activationTier: 0.55, isHeroStar: false),
        StardustSeed(x: 0.38, y: 0.50, radius: 1.75, twinkleFreq: 2.3, phase: 0.8, dx: 1.7, dy: 1.7, flowWeight: 1.18, activationTier: 0.59, isHeroStar: true),
        StardustSeed(x: 0.52, y: 0.38, radius: 1.20, twinkleFreq: 2.8, phase: 3.1, dx: -1.6, dy: -1.2, flowWeight: 0.98, activationTier: 0.62, isHeroStar: false),
        StardustSeed(x: 0.61, y: 0.76, radius: 1.40, twinkleFreq: 2.4, phase: 5.5, dx: 2.0, dy: -1.5, flowWeight: 1.14, activationTier: 0.65, isHeroStar: false),
        StardustSeed(x: 0.73, y: 0.24, radius: 1.65, twinkleFreq: 2.5, phase: 1.4, dx: -1.7, dy: 1.6, flowWeight: 1.20, activationTier: 0.68, isHeroStar: true),
        StardustSeed(x: 0.86, y: 0.56, radius: 1.25, twinkleFreq: 2.7, phase: 3.9, dx: 1.8, dy: -1.3, flowWeight: 1.08, activationTier: 0.71, isHeroStar: false),
        StardustSeed(x: 0.95, y: 0.68, radius: 1.15, twinkleFreq: 2.5, phase: 0.3, dx: -1.4, dy: 1.2, flowWeight: 0.96, activationTier: 0.74, isHeroStar: false),

        // Tier 3 (0.78...0.95): 极高档全开星海的 8 颗细密微芒
        StardustSeed(x: 0.06, y: 0.48, radius: 1.20, twinkleFreq: 3.0, phase: 2.7, dx: 2.2, dy: -1.6, flowWeight: 1.28, activationTier: 0.78, isHeroStar: false),
        StardustSeed(x: 0.18, y: 0.32, radius: 1.05, twinkleFreq: 3.2, phase: 4.9, dx: -1.8, dy: 1.7, flowWeight: 1.22, activationTier: 0.81, isHeroStar: false),
        StardustSeed(x: 0.31, y: 0.64, radius: 1.35, twinkleFreq: 2.9, phase: 1.2, dx: 2.0, dy: 1.5, flowWeight: 1.32, activationTier: 0.84, isHeroStar: false),
        StardustSeed(x: 0.45, y: 0.22, radius: 1.15, twinkleFreq: 3.1, phase: 3.5, dx: -2.1, dy: -1.4, flowWeight: 1.25, activationTier: 0.86, isHeroStar: false),
        StardustSeed(x: 0.58, y: 0.52, radius: 1.45, twinkleFreq: 2.8, phase: 5.8, dx: 1.9, dy: -1.8, flowWeight: 1.35, activationTier: 0.89, isHeroStar: false),
        StardustSeed(x: 0.71, y: 0.74, radius: 1.10, twinkleFreq: 3.3, phase: 0.6, dx: -1.7, dy: 1.4, flowWeight: 1.20, activationTier: 0.91, isHeroStar: false),
        StardustSeed(x: 0.81, y: 0.44, radius: 1.30, twinkleFreq: 3.0, phase: 2.4, dx: 2.1, dy: 1.6, flowWeight: 1.30, activationTier: 0.93, isHeroStar: false),
        StardustSeed(x: 0.93, y: 0.26, radius: 1.20, twinkleFreq: 3.2, phase: 4.2, dx: -1.6, dy: -1.5, flowWeight: 1.26, activationTier: 0.95, isHeroStar: false),
    ]

    private var supported: Bool {
        activeProvider?.supportsReasoningEffort ?? true
    }

    private var presetDefault: ReasoningEffort {
        activeProvider?.defaultReasoningEffort ?? .auto
    }

    private var isDragging: Bool {
        dragFraction != nil
    }

    private func shortTickLabel(for level: ReasoningEffort) -> String {
        switch level {
        case .auto: return String(localized: "自动")
        case .none: return String(localized: "reasoning.effort.off", defaultValue: "关闭")
        case .low: return String(localized: "低")
        case .medium: return String(localized: "中")
        case .high: return String(localized: "高")
        case .xhigh: return String(localized: "极高")
        }
    }

    private var effectiveFraction: CGFloat {
        if let dragFraction { return dragFraction }
        guard supported else { return 0 }
        if effort == .auto {
            let presetIdx = Self.sliderStops.firstIndex(of: presetDefault) ?? 2
            return CGFloat(presetIdx) / 4.0
        }
        let idx = Self.sliderStops.firstIndex(of: effort) ?? 2
        return CGFloat(idx) / 4.0
    }

    private var activePreviewEffort: ReasoningEffort {
        if let dragFraction {
            let idx = min(4, max(0, Int((dragFraction * 4.0).rounded())))
            return Self.sliderStops[idx]
        }
        return effort
    }

    private var isVisuallyOff: Bool {
        if !supported { return true }
        if let dragFraction { return dragFraction < 0.04 }
        return effort == .none
    }

    private var isVisuallyAuto: Bool {
        supported && dragFraction == nil && effort == .auto
    }

    private var targetIntensity: Double {
        if !supported { return 0.0 }
        if let dragFraction {
            // 0.04 以下平滑归零，以上线性映射到 0...1，与 5 个刻度位置完全对齐
            if dragFraction <= 0.04 { return 0.0 }
            return Double(min(1.0, max(0.0, (dragFraction - 0.04) / 0.96)))
        }
        switch effort {
        case .none: return 0.0
        case .low: return 0.25
        case .medium: return 0.50
        case .high: return 0.75
        case .xhigh: return 1.00
        case .auto: return 0.36
        }
    }

    private var shouldPauseTimeline: Bool {
        !supported || reduceMotion || (!isDragging && effort == .none)
    }

    private var valueLabelText: String {
        guard supported else { return String(localized: "不支持") }
        let current = activePreviewEffort
        if current == .auto && presetDefault != .auto {
            return String(localized: "自动·\(presetDefault.pillLabel)")
        }
        return current.label
    }

    private var descriptionText: String {
        guard supported else {
            return String(localized: "当前模型（\(activeProvider?.displayModelName ?? "")）不支持调节思考强度")
        }
        let current = activePreviewEffort
        if current == .auto {
            if presetDefault != .auto {
                return String(localized: "遵循当前模型预设（\(presetDefault.label)），拖动滑块可手动接管")
            }
            return String(localized: "由模型默认策略自动决定，拖动滑块可随时手动指定")
        }
        return current.subtitle
    }

    // MARK: - Brand Mint / Emerald Palette (White Glass)

    private var isDark: Bool { colorScheme == .dark }

    private var cardBackground: LinearGradient {
        if isDark {
            return LinearGradient(
                colors: [
                    Color(red: 0.098, green: 0.200, blue: 0.161).opacity(0.75),
                    Color(red: 0.078, green: 0.149, blue: 0.125).opacity(0.88),
                ],
                startPoint: .top,
                endPoint: .bottom
            )
        }
        return LinearGradient(
            colors: [
                Color(red: 0.910, green: 0.973, blue: 0.941).opacity(0.80),
                Color(red: 0.965, green: 0.988, blue: 0.976).opacity(0.95),
            ],
            startPoint: .top,
            endPoint: .bottom
        )
    }

    private var cardBorderColor: Color {
        isDark
            ? Color(red: 0.420, green: 0.800, blue: 0.671).opacity(0.36)
            : Color(red: 0.306, green: 0.729, blue: 0.525).opacity(0.45)
    }

    private var accentValueColor: Color {
        isDark
            ? Color(red: 0.553, green: 0.902, blue: 0.769)
            : Color(red: 0.122, green: 0.478, blue: 0.318)
    }

    private var trackBackgroundColor: Color {
        isDark
            ? Color.white.opacity(0.085)
            : Color(red: 0.078, green: 0.243, blue: 0.173).opacity(0.085)
    }

    /// 按强度连续演进的薄荷松绿轨道渐变：雾松绿 → 温润松针绿 → 清透翡翠绿 → 明亮翡翠青白高光
    private func dynamicFillGradient(energy: Double) -> LinearGradient {
        let e = min(1.0, max(0.0, energy))
        if isDark {
            let s0 = RGBTriple.lerp(RGBTriple(r: 0.082, g: 0.188, b: 0.155), RGBTriple(r: 0.032, g: 0.212, b: 0.160), t: e)
            let s1 = RGBTriple.lerp(RGBTriple(r: 0.130, g: 0.320, b: 0.255), RGBTriple(r: 0.090, g: 0.485, b: 0.355), t: e)
            let s2 = RGBTriple.lerp(RGBTriple(r: 0.220, g: 0.490, b: 0.390), RGBTriple(r: 0.215, g: 0.775, b: 0.585), t: e)
            let s3 = RGBTriple.lerp(RGBTriple(r: 0.415, g: 0.685, b: 0.585), RGBTriple(r: 0.720, g: 0.980, b: 0.890), t: e)
            return LinearGradient(
                stops: [
                    .init(color: s0.color, location: 0.0),
                    .init(color: s1.color, location: 0.34),
                    .init(color: s2.color, location: 0.68),
                    .init(color: s3.color, location: 1.0),
                ],
                startPoint: .leading,
                endPoint: .trailing
            )
        } else {
            let s0 = RGBTriple.lerp(RGBTriple(r: 0.125, g: 0.275, b: 0.220), RGBTriple(r: 0.032, g: 0.240, b: 0.172), t: e)
            let s1 = RGBTriple.lerp(RGBTriple(r: 0.185, g: 0.395, b: 0.312), RGBTriple(r: 0.082, g: 0.495, b: 0.342), t: e)
            let s2 = RGBTriple.lerp(RGBTriple(r: 0.295, g: 0.535, b: 0.432), RGBTriple(r: 0.185, g: 0.745, b: 0.535), t: e)
            let s3 = RGBTriple.lerp(RGBTriple(r: 0.485, g: 0.695, b: 0.600), RGBTriple(r: 0.675, g: 0.965, b: 0.855), t: e)
            return LinearGradient(
                stops: [
                    .init(color: s0.color, location: 0.0),
                    .init(color: s1.color, location: 0.34),
                    .init(color: s2.color, location: 0.68),
                    .init(color: s3.color, location: 1.0),
                ],
                startPoint: .leading,
                endPoint: .trailing
            )
        }
    }

    private func dynamicGlowColor(energy: Double, opacity: Double) -> Color {
        let e = min(1.0, max(0.0, energy))
        let base = isDark
            ? RGBTriple.lerp(RGBTriple(r: 0.28, g: 0.64, b: 0.52), RGBTriple(r: 0.46, g: 0.94, b: 0.78), t: e)
            : RGBTriple.lerp(RGBTriple(r: 0.18, g: 0.52, b: 0.38), RGBTriple(r: 0.20, g: 0.78, b: 0.56), t: e)
        return base.color.opacity(opacity)
    }

    // MARK: - Canvas Drawing Helpers

    private static func drawStardustLayer(
        context: inout GraphicsContext,
        size: CGSize,
        fillWidth: CGFloat,
        frame: StardustFrameSnapshot,
        isDark: Bool
    ) {
        let totalW = max(1, size.width)
        let h = max(1, size.height)
        let visibleSpan = max(1, min(totalW, fillWidth))

        // 1. Shimmer light sweep (高 / 极高扫光 + 自动柔和微呼吸光泽)
        if frame.shimmerStrength > 0.015 && visibleSpan > 26 {
            let bandWidth = max(36, visibleSpan * 0.44)
            let travel = visibleSpan + bandWidth * 1.4
            let centerX = CGFloat(frame.shimmerPhase) * travel - bandWidth * 0.7
            let shimmerRect = CGRect(x: centerX - bandWidth * 0.5, y: -4, width: bandWidth, height: h + 8)
            let tintColor = isDark
                ? Color(red: 0.84, green: 1.0, blue: 0.95)
                : Color(red: 0.94, green: 1.0, blue: 0.98)

            let gradient = Gradient(stops: [
                .init(color: tintColor.opacity(0), location: 0.0),
                .init(color: tintColor.opacity(frame.shimmerStrength * 0.42), location: 0.36),
                .init(color: tintColor.opacity(frame.shimmerStrength * 0.82), location: 0.52),
                .init(color: tintColor.opacity(frame.shimmerStrength * 0.32), location: 0.68),
                .init(color: tintColor.opacity(0), location: 1.0),
            ])

            context.fill(
                Path(shimmerRect),
                with: .linearGradient(
                    gradient,
                    startPoint: CGPoint(x: shimmerRect.minX, y: h),
                    endPoint: CGPoint(x: shimmerRect.maxX, y: 0)
                )
            )
        }

        // 2. Tiered stardust particles + rightward energy flow + 4-point star flares
        guard frame.particleOpacity > 0.01 else { return }

        let activeThreshold = frame.activeCountRatio
        let t = frame.twinkleTime
        let edgeFadeWidth: CGFloat = 10

        for seed in Self.stardustSeeds {
            // Smooth tier fade-in so stars never pop in/out abruptly while dragging
            let tierDelta = (activeThreshold - seed.activationTier) / 0.14
            let tierVisibility = min(1.0, max(0.0, tierDelta))
            if tierVisibility <= 0.01 { continue }

            // Wrap particle smoothly rightward across full track width
            let rawX = seed.x * totalW + frame.flowOffset * seed.flowWeight
            let wrappedX = ((rawX.truncatingRemainder(dividingBy: totalW)) + totalW)
                .truncatingRemainder(dividingBy: totalW)

            let wave = sin(t * seed.twinkleFreq + seed.phase)
            let norm = (wave + 1.0) * 0.5
            let cx = wrappedX + CGFloat(wave) * seed.dx * frame.driftAmp
            let cy = seed.y * h + CGFloat(cos(t * seed.twinkleFreq * 0.84 + seed.phase)) * seed.dy * frame.driftAmp

            // Skip stars outside visible filled track (+ small margin for halos)
            if cx < -8 || cx > visibleSpan + 8 { continue }

            // Soft fade near left capsule cap and right thumb edge
            let leftEdgeFade = min(1.0, max(0.0, Double((cx + 2) / edgeFadeWidth)))
            let rightEdgeFade = min(1.0, max(0.0, Double((visibleSpan - cx + 2) / edgeFadeWidth)))
            let edgeFade = leftEdgeFade * rightEdgeFade
            if edgeFade <= 0.01 { continue }

            // Sharpen twinkle sparkle at higher intensities
            let shapedNorm = pow(norm, 1.0 + frame.smoothedIntensity * 0.65)
            let baseFloor = 1.0 - frame.twinkleContrast
            let alpha = (baseFloor + frame.twinkleContrast * shapedNorm)
                * frame.particleOpacity
                * tierVisibility
                * edgeFade

            let r = seed.radius * frame.radiusScale * (0.82 + 0.34 * CGFloat(shapedNorm))
            let starTint = seed.isHeroStar
                ? Color(red: 0.93, green: 1.0, blue: 0.97)
                : Color.white

            // Soft outer halo
            let haloR = r * frame.haloScale
            let haloRect = CGRect(x: cx - haloR, y: cy - haloR, width: haloR * 2, height: haloR * 2)
            context.fill(Path(ellipseIn: haloRect), with: .color(starTint.opacity(alpha * 0.32)))

            // Bright star core
            let coreRect = CGRect(x: cx - r, y: cy - r, width: r * 2, height: r * 2)
            context.fill(Path(ellipseIn: coreRect), with: .color(Color.white.opacity(min(1.0, alpha * 1.08))))

            // 4-point diamond star flare on hero stars at 高 / 极高
            if seed.isHeroStar && frame.starFlareStrength > 0.04 && shapedNorm > 0.52 {
                let peak = min(1.0, (shapedNorm - 0.52) / 0.48)
                let flareIntensity = peak * frame.starFlareStrength * tierVisibility * edgeFade
                if flareIntensity > 0.04 {
                    let armLen = r * (2.6 + 2.8 * CGFloat(flareIntensity))
                    let waist = max(0.55, r * 0.34)
                    var flare = Path()
                    flare.move(to: CGPoint(x: cx, y: cy - armLen))
                    flare.addQuadCurve(to: CGPoint(x: cx + armLen, y: cy), control: CGPoint(x: cx + waist, y: cy - waist))
                    flare.addQuadCurve(to: CGPoint(x: cx, y: cy + armLen), control: CGPoint(x: cx + waist, y: cy + waist))
                    flare.addQuadCurve(to: CGPoint(x: cx - armLen, y: cy), control: CGPoint(x: cx - waist, y: cy + waist))
                    flare.addQuadCurve(to: CGPoint(x: cx, y: cy - armLen), control: CGPoint(x: cx - waist, y: cy - waist))
                    flare.closeSubpath()

                    context.fill(
                        flare,
                        with: .color(Color(red: 0.90, green: 1.0, blue: 0.97).opacity(min(0.95, flareIntensity * 0.92)))
                    )
                }
            }
        }
    }

    var body: some View {
        let trackHeight: CGFloat = 30
        let thumbSize: CGFloat = 26

        VStack(alignment: .leading, spacing: 7) {
            // Card Header
            HStack(alignment: .center, spacing: 6) {
                Text("思考强度")
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(Theme.textPrimary)

                Button {
                    withAnimation(.spring(response: 0.24, dampingFraction: 0.82)) {
                        dragFraction = nil
                        onSelect(.auto)
                    }
                } label: {
                    let autoActive = supported && !isDragging && effort == .auto
                    Text("自动")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(autoActive || isAutoHovering ? accentValueColor : Theme.textTertiary)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(
                            Capsule().fill(
                                autoActive || isAutoHovering
                                ? accentValueColor.opacity(isDark ? 0.18 : 0.12)
                                : .clear
                            )
                        )
                        .overlay(
                            Capsule().strokeBorder(
                                autoActive ? accentValueColor.opacity(0.32) : .clear,
                                lineWidth: 0.8
                            )
                        )
                }
                .buttonStyle(.plain)
                .disabled(!supported)
                .onHover { isAutoHovering = $0 }
                .help("恢复由模型自动决定思考强度")

                Spacer()

                Text(valueLabelText)
                    .font(.system(size: 13, weight: .bold))
                    .foregroundStyle(isVisuallyOff ? Theme.textTertiary : accentValueColor)
                    .animation(.easeOut(duration: 0.12), value: valueLabelText)
            }

            // Draggable Intensity-Responsive Stardust Track
            GeometryReader { geo in
                let totalWidth = max(trackHeight, geo.size.width)
                let usableWidth = max(1, totalWidth - trackHeight)
                let frac = effectiveFraction
                let fillWidth = trackHeight + usableWidth * frac
                let thumbOffsetX = (trackHeight - thumbSize) * 0.5 + usableWidth * frac

                TimelineView(.animation(minimumInterval: 1.0 / 30.0, paused: shouldPauseTimeline)) { timeline in
                    let frame = phaseClock.snapshot(
                        at: timeline.date.timeIntervalSinceReferenceDate,
                        targetIntensity: targetIntensity,
                        isAuto: isVisuallyAuto,
                        isOff: isVisuallyOff,
                        isDark: isDark,
                        reduceMotion: reduceMotion
                    )
                    let glowColor = dynamicGlowColor(energy: frame.colorEnergy, opacity: frame.glowOpacity)

                    ZStack(alignment: .leading) {
                        // Recessed track background
                        Capsule()
                            .fill(trackBackgroundColor)
                            .overlay(
                                Capsule().strokeBorder(Color.black.opacity(isDark ? 0.22 : 0.05), lineWidth: 0.6)
                            )

                        // Active gradient fill + animated stardust + shimmer + star flares
                        ZStack(alignment: .leading) {
                            if isVisuallyOff {
                                Capsule()
                                    .fill(Theme.borderStrong)
                            } else {
                                Capsule()
                                    .fill(dynamicFillGradient(energy: frame.colorEnergy))
                                    .overlay(
                                        Capsule()
                                            .fill(Theme.borderStrong.opacity(frame.smoothedOffBlend))
                                    )
                            }

                            if !isVisuallyOff {
                                Canvas { context, size in
                                    Self.drawStardustLayer(
                                        context: &context,
                                        size: size,
                                        fillWidth: fillWidth,
                                        frame: frame,
                                        isDark: isDark
                                    )
                                }
                                .frame(width: totalWidth, height: trackHeight)
                                .allowsHitTesting(false)
                            }
                        }
                        .frame(width: fillWidth, height: trackHeight, alignment: .leading)
                        .clipShape(Capsule())
                        .opacity(isVisuallyOff ? 1.0 : frame.trackOpacity)
                        .shadow(
                            color: isVisuallyOff ? .clear : glowColor,
                            radius: isVisuallyOff ? 0 : frame.glowRadius,
                            y: 2
                        )

                        // White circular thumb with subtle high-intensity mint aura
                        Circle()
                            .fill(Color.white)
                            .frame(width: thumbSize, height: thumbSize)
                            .shadow(
                                color: frame.thumbHaloOpacity > 0.02
                                    ? dynamicGlowColor(energy: frame.colorEnergy, opacity: frame.thumbHaloOpacity)
                                    : .clear,
                                radius: 5.5,
                                y: 0
                            )
                            .shadow(
                                color: Color.black.opacity(isDragging ? 0.28 : 0.20),
                                radius: isDragging ? 5 : 3.5,
                                y: 1.5
                            )
                            .overlay(
                                Circle().strokeBorder(
                                    frame.thumbHaloOpacity > 0.04
                                        ? accentValueColor.opacity(frame.thumbHaloOpacity * 0.45)
                                        : Color.black.opacity(0.08),
                                    lineWidth: frame.thumbHaloOpacity > 0.04 ? 0.9 : 0.5
                                )
                            )
                            .scaleEffect(isDragging ? 1.07 : 1.0)
                            .offset(x: thumbOffsetX)
                            .animation(.easeOut(duration: 0.12), value: isDragging)
                    }
                    .frame(height: trackHeight)
                    .contentShape(Capsule())
                }
                .gesture(
                    DragGesture(minimumDistance: 0)
                        .onChanged { value in
                            guard supported else { return }
                            let raw = (value.location.x - trackHeight * 0.5) / usableWidth
                            let clamped = min(1, max(0, raw))
                            dragFraction = clamped
                            let stopIdx = min(4, max(0, Int((clamped * 4.0).rounded())))
                            if lastHapticStopIndex != stopIdx {
                                lastHapticStopIndex = stopIdx
                                NSHapticFeedbackManager.defaultPerformer.perform(.alignment, performanceTime: .now)
                            }
                        }
                        .onEnded { value in
                            guard supported else { return }
                            let raw = (value.location.x - trackHeight * 0.5) / usableWidth
                            let clamped = min(1, max(0, raw))
                            let stopIdx = min(4, max(0, Int((clamped * 4.0).rounded())))
                            let target = Self.sliderStops[stopIdx]
                            withAnimation(.spring(response: 0.24, dampingFraction: 0.82)) {
                                dragFraction = nil
                                onSelect(target)
                            }
                            lastHapticStopIndex = nil
                        }
                )
            }
            .frame(height: trackHeight)

            // 5-stop clickable tick labels
            HStack {
                ForEach(Array(Self.sliderStops.enumerated()), id: \.element.id) { idx, stop in
                    let isSelectedTick = supported && activePreviewEffort == stop
                    Button {
                        withAnimation(.spring(response: 0.24, dampingFraction: 0.82)) {
                            dragFraction = nil
                            onSelect(stop)
                        }
                    } label: {
                        Text(shortTickLabel(for: stop))
                            .font(.system(size: 10, weight: isSelectedTick ? .bold : .medium))
                            .foregroundStyle(isSelectedTick ? accentValueColor : Theme.textTertiary)
                            .padding(.horizontal, 2)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!supported)

                    if idx < Self.sliderStops.count - 1 {
                        Spacer(minLength: 0)
                    }
                }
            }
            .padding(.horizontal, 4)

            // Live description
            Text(descriptionText)
                .font(.system(size: 10.5))
                .foregroundStyle(Theme.textTertiary)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 11)
        .padding(.top, 10)
        .padding(.bottom, 9)
        .background(
            RoundedRectangle(cornerRadius: 13, style: .continuous)
                .fill(cardBackground)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 13, style: .continuous)
                .strokeBorder(cardBorderColor, lineWidth: 1.1)
        )
        .opacity(supported ? 1.0 : 0.54)
        .onChange(of: shouldPauseTimeline) { _, paused in
            if paused {
                phaseClock.resetTimestamp(settledOff: effort == .none || !supported)
            }
        }
    }
}
