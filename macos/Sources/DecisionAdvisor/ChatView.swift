import AppKit
import SwiftUI

struct ChatView: View {
    @Environment(AppState.self) private var state
    @State private var isComposerFocused = false
    @State private var isComposerComposing = false
    @State private var composerEditorHeight: CGFloat = 44
    @State private var isDropTargeted = false
    @State private var showAsOfPopover = false
    @State private var showModelEffortPopover = false
    @State private var isModeTriggerHovering = false
    @State private var isModelEffortTriggerHovering = false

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

    private var formattedAsOfShort: String {
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyy-MM-dd"
        return fmt.string(from: state.asOfDate)
    }

    private var currentTitle: String {
        if let id = state.currentSessionId,
           let sess = state.sessions.first(where: { $0.id == id }),
           !sess.title.isEmpty {
            return sess.title
        }
        return state.messages.isEmpty ? String(localized: "新对话") : String(localized: "当前对话")
    }

    private func submitComposer() {
        let trimmed = state.chatInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !state.isStreaming, !trimmed.isEmpty || !state.pendingImages.isEmpty else { return }
        showAsOfPopover = false
        showModelEffortPopover = false
        Task { await state.sendChat() }
    }

    var body: some View {
        GeometryReader { geo in
            HStack(spacing: 0) {
                chatColumn(availableHeight: geo.size.height)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)

                if let previewPath = state.chatPreviewMemoryPath {
                    let drawerWidth = min(420, max(300, geo.size.width * 0.42))
                    ChatMemoryPreviewPane(path: previewPath)
                        .frame(width: drawerWidth)
                        .frame(maxHeight: .infinity)
                        .transition(.move(edge: .trailing).combined(with: .opacity))
                }
            }
            .animation(.spring(response: 0.28, dampingFraction: 0.88), value: state.chatPreviewMemoryPath != nil)
        }
    }

    // MARK: Toolbar

    @ViewBuilder
    private func toolbar() -> some View {
        @Bindable var state = state

        ZStack {
            WindowDragHandle()

            HStack(spacing: 10) {
                SidebarRevealButtons(showNewChat: true)

                if !state.messages.isEmpty {
                    HStack(spacing: 6) {
                        Text(currentTitle)
                            .font(.system(size: 13.5, weight: .semibold))
                            .foregroundStyle(Theme.textPrimary)
                            .lineLimit(1)
                        Text("· \(state.messages.count) 条消息")
                            .font(.system(size: 11.5))
                            .foregroundStyle(Theme.textTertiary)
                            .lineLimit(1)
                    }
                    .padding(.leading, state.isSidebarVisible ? 10 : 0)
                    .frame(minWidth: 60, alignment: .leading)
                    .layoutPriority(-1)
                }

                Spacer(minLength: 8)
            }
            .padding(.leading, 14)
            .padding(.trailing, 12)
        }
        .frame(height: Theme.headerHeight)
    }

    // MARK: Native Anchored Composer Menus

    private var composerModeMenu: some View {
        Menu {
            Section("对话模式") {
                ForEach(ChatMode.allCases) { mode in
                    Toggle(
                        isOn: Binding(
                            get: { state.chatMode == mode },
                            set: { isOn in
                                if isOn { state.chatMode = mode }
                            }
                        )
                    ) {
                        Text(mode.label)
                        Text(mode.shortSubtitle)
                        Image(systemName: mode.icon)
                    }
                }
            }

            Divider()

            Button {
                Task { await state.startGuidedInterview(focusSlot: nil) }
            } label: {
                Text("让顾问主动发起冷启动访谈…")
                Text("由顾问先提 1～2 个温和问题，逐步建档")
                Image(systemName: "mic.badge.plus")
            }
        } label: {
            HStack(spacing: 5) {
                Image(systemName: state.chatMode.icon)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(Theme.accentInk)
                Text(state.chatMode.label)
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(Theme.accentInk)
                    .lineLimit(1)
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 8.5, weight: .semibold))
                    .foregroundStyle(Theme.accentInk.opacity(0.68))
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(Capsule().fill(Theme.selectionFill))
            .overlay(
                Capsule()
                    .strokeBorder(isModeTriggerHovering ? Theme.accentBorder : .clear, lineWidth: 0.85)
            )
            .contentShape(Capsule())
        }
        .menuStyle(.button)
        .buttonStyle(.plain)
        .menuIndicator(.hidden)
        .fixedSize()
        .onHover { isModeTriggerHovering = $0 }
        .help("切换对话模式：日常倾诉 / 9步决策 / 冷启动访谈 / 周期反思")
    }

    private var composerModelAndEffortPill: some View {
        Group {
            if state.config != nil {
                let isReady = activeProvider?.isConfigured == true
                let supported = activeProvider?.supportsReasoningEffort ?? true
                let currentEffort = state.reasoningEffort
                let presetDefault = activeProvider?.defaultReasoningEffort ?? .auto
                let isCustomActive = isReady && supported && currentEffort.isExplicit && currentEffort != .none
                let isHighlighted = isCustomActive || showModelEffortPopover

                let modelText: String = {
                    if let p = activeProvider, p.isConfigured {
                        if p.kind == "chatgpt_oauth",
                           let matched = state.config?.chatgptOauth?.availableModels.first(where: {
                               $0.slug == p.model.trimmingCharacters(in: .whitespacesAndNewlines)
                           }) {
                            return matched.displayName
                        }
                        return p.displayModelName
                    }
                    return configuredProviders.isEmpty ? String(localized: "未配置模型") : (activeProvider?.displayModelName ?? String(localized: "选择模型"))
                }()

                let effortSuffix: String? = {
                    guard isReady, supported else { return nil }
                    if currentEffort == .auto && presetDefault != .auto {
                        return String(localized: "自动·\(presetDefault.pillLabel)")
                    }
                    return currentEffort.pillLabel
                }()

                let helpText: String = {
                    let modelPart = activeProvider.map { "\($0.name) · \($0.displayModelName)" } ?? String(localized: "选择已配置的模型")
                    guard supported else { return String(localized: "\(modelPart)（不支持调节思考强度）") }
                    return String(localized: "\(modelPart) · 思考强度：\(currentEffort.label)")
                }()

                Button {
                    showAsOfPopover = false
                    showModelEffortPopover.toggle()
                } label: {
                    HStack(spacing: 5) {
                        Circle()
                            .fill(isReady ? Theme.success : Theme.warning)
                            .frame(width: 6, height: 6)

                        Text(modelText)
                            .font(.system(size: 11.5, weight: isCustomActive ? .semibold : .medium))
                            .foregroundStyle(
                                isHighlighted
                                ? Theme.accentInk
                                : (isModelEffortTriggerHovering ? Theme.textPrimary : Theme.textSecondary)
                            )
                            .lineLimit(1)
                            .truncationMode(.middle)

                        if let effortSuffix {
                            Text("·")
                                .font(.system(size: 11.5, weight: .medium))
                                .foregroundStyle(isHighlighted ? Theme.accentInk.opacity(0.45) : Theme.textTertiary)
                                .fixedSize()

                            HStack(spacing: 3) {
                                if currentEffort == .none {
                                    Image(systemName: "bolt.slash")
                                        .font(.system(size: 9.5, weight: .medium))
                                }
                                Text(effortSuffix)
                                    .font(.system(size: 11.5, weight: isCustomActive ? .semibold : .medium))
                                    .lineLimit(1)
                            }
                            .foregroundStyle(
                                isHighlighted
                                ? Theme.accentInk
                                : (isModelEffortTriggerHovering ? Theme.textPrimary : Theme.textSecondary)
                            )
                            .fixedSize(horizontal: true, vertical: false)
                        }

                        Image(systemName: "chevron.up.chevron.down")
                            .font(.system(size: 8.5, weight: .semibold))
                            .foregroundStyle(isHighlighted ? Theme.accentInk.opacity(0.68) : Theme.textTertiary)
                    }
                    .padding(.horizontal, 9.5)
                    .padding(.vertical, 5)
                    .background(
                        Capsule()
                            .fill(
                                isHighlighted
                                ? Theme.selectionFill
                                : (isModelEffortTriggerHovering ? Theme.hoverFill.opacity(0.92) : Theme.surfaceSubtle.opacity(0.85))
                            )
                    )
                    .overlay(
                        Capsule()
                            .strokeBorder(
                                isHighlighted
                                ? Theme.accentBorder.opacity(isModelEffortTriggerHovering || showModelEffortPopover ? 1 : 0.6)
                                : (isModelEffortTriggerHovering ? Theme.borderSubtle : .clear),
                                lineWidth: 0.85
                            )
                    )
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .frame(maxWidth: 232)
                .onHover { isModelEffortTriggerHovering = $0 }
                .help(helpText)
                .popover(isPresented: $showModelEffortPopover, attachmentAnchor: .rect(.bounds), arrowEdge: .top) {
                    ModelAndReasoningPopover(isPresented: $showModelEffortPopover)
                        .environment(state)
                }
            }
        }
    }

    // MARK: Main Column

    @ViewBuilder
    private func chatColumn(availableHeight: CGFloat) -> some View {
        // 输入框最高可占窗口约 45%，超出后在框内滚动。
        let composerMaxHeight = min(480, max(152, availableHeight * 0.45))
        VStack(spacing: 0) {
            toolbar()

            ZStack(alignment: .bottom) {
                if state.messages.isEmpty {
                    ChatHomeView(bottomInset: composerEditorHeight + (state.pendingImages.isEmpty ? 116 : 196))
                } else {
                    ScrollViewReader { proxy in
                        ScrollView {
                            LazyVStack(alignment: .leading, spacing: 24) {
                                ForEach(state.messages) { msg in
                                    MessageRowView(message: msg)
                                        .id(msg.id)
                                }
                                Color.clear.frame(height: 8).id("chat-bottom-anchor")
                            }
                            .frame(maxWidth: 760)
                            .frame(maxWidth: .infinity)
                            .padding(.horizontal, 28)
                            .padding(.top, 14)
                            .padding(.bottom, composerEditorHeight + (state.pendingImages.isEmpty ? 116 : 196))
                        }
                        .scrollIndicators(.automatic)
                        .onChange(of: state.messages.count) { _, _ in
                            withAnimation(.easeOut(duration: 0.2)) {
                                proxy.scrollTo("chat-bottom-anchor", anchor: .bottom)
                            }
                        }
                        .onChange(of: state.messages.last?.content) { _, _ in
                            proxy.scrollTo("chat-bottom-anchor", anchor: .bottom)
                        }
                    }
                }

                composer(maxEditorHeight: composerMaxHeight)
                    .frame(maxWidth: 760)
                    .padding(.horizontal, 28)
                    .padding(.bottom, 18)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .onChange(of: state.currentSessionId) { _, _ in
            showAsOfPopover = false
            showModelEffortPopover = false
        }
    }

    // MARK: Floating Glass Composer

    private func composer(maxEditorHeight: CGFloat) -> some View {
        @Bindable var state = state

        return VStack(spacing: 0) {
            if !state.pendingImages.isEmpty {
                ComposerAttachmentStrip(
                    images: state.pendingImages,
                    onRemove: { state.removePendingImage($0) }
                )
                .padding(.horizontal, 12)
                .padding(.top, 12)
                .transition(.opacity.combined(with: .move(edge: .bottom)))
            }

            ZStack(alignment: .topLeading) {
                if state.chatInput.isEmpty && !isComposerComposing {
                    Text(state.chatMode.placeholder)
                        .font(.system(size: 14))
                        .foregroundStyle(Theme.textTertiary)
                        .padding(.horizontal, 16)
                        .padding(.top, 11)
                        .allowsHitTesting(false)
                }

                ComposerTextEditor(
                    text: $state.chatInput,
                    isFocused: $isComposerFocused,
                    isComposing: $isComposerComposing,
                    height: $composerEditorHeight,
                    maxHeight: maxEditorHeight,
                    onSubmit: submitComposer,
                    onPasteImages: { state.addPendingImages($0) }
                )
                .frame(height: composerEditorHeight)
                .animation(.easeOut(duration: 0.10), value: composerEditorHeight)
            }

            HStack(spacing: 5) {
                Button {
                    pickImages()
                } label: {
                    Image(systemName: "photo.badge.plus")
                        .font(.system(size: 13))
                }
                .buttonStyle(GhostIconButtonStyle(size: 28))
                .help("添加图片（也可以直接粘贴或拖入）")
                .disabled(state.pendingImages.count >= AppState.maxPendingImages)

                composerModeMenu

                ComposerChip(
                    icon: state.useAsOfDate ? "calendar.badge.clock" : "calendar",
                    text: state.useAsOfDate ? String(localized: "回溯 \(formattedAsOfShort)") : String(localized: "回溯"),
                    isOn: state.useAsOfDate || showAsOfPopover
                ) {
                    showModelEffortPopover = false
                    showAsOfPopover.toggle()
                }
                .help("按历史日期回溯：仅检索该日期之前的记忆")
                .popover(isPresented: $showAsOfPopover, attachmentAnchor: .rect(.bounds), arrowEdge: .top) {
                    AsOfDatePopover(isPresented: $showAsOfPopover)
                        .environment(state)
                }

                ComposerChip(
                    icon: state.allowSensitive ? "lock.open" : "lock.shield",
                    text: state.allowSensitive ? String(localized: "含敏感") : String(localized: "敏感保护"),
                    isOn: state.allowSensitive,
                    tint: state.allowSensitive ? Theme.warning : Theme.accent
                ) {
                    state.allowSensitive.toggle()
                }
                .help("默认拦截 privacy: sensitive 记忆，开启后仅本轮放行")

                if !state.messages.isEmpty {
                    ComposerChip(
                        icon: state.isExtractingProposals ? "hourglass" : "sparkles",
                        text: state.isExtractingProposals ? String(localized: "提炼中…") : String(localized: "提炼记忆"),
                        isOn: false
                    ) {
                        showAsOfPopover = false
                        showModelEffortPopover = false
                        Task { await state.extractProposals() }
                    }
                    .disabled(state.isExtractingProposals || state.isStreaming)
                    .help("从当前对话提炼记忆提案（只读上次提炼之后的新消息，半自动确认写入）")
                    .contextMenu {
                        Button("重新提炼最近消息") {
                            Task { await state.extractProposals(reprocess: true) }
                        }
                        .disabled(state.isExtractingProposals || state.isStreaming)
                    }
                }

                Spacer(minLength: 6)

                composerModelAndEffortPill

                let canSend = !state.isStreaming
                    && (!state.chatInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !state.pendingImages.isEmpty)
                Button(action: submitComposer) {
                    ZStack {
                        Circle()
                            .fill(canSend ? Theme.accent : Theme.surfaceSubtle)
                            .frame(width: 32, height: 32)
                        if state.isStreaming {
                            ProgressView()
                                .controlSize(.small)
                        } else {
                            Image(systemName: "arrow.up")
                                .font(.system(size: 13.5, weight: .bold))
                                .foregroundStyle(canSend ? Theme.onAccent : Theme.textTertiary)
                        }
                    }
                }
                .buttonStyle(.plain)
                .disabled(!canSend)
                .help("发送消息（↩ 发送 · ⇧↩ 换行）")
            }
            .padding(.horizontal, 9)
            .padding(.top, 2)
            .padding(.bottom, 9)
        }
        .glassPanel(cornerRadius: 22, tint: Theme.cardBg)
        .overlay(
            RoundedRectangle(cornerRadius: 22, style: .continuous)
                .strokeBorder(
                    isDropTargeted ? Theme.accent : Theme.accentBorder.opacity(isComposerFocused ? 1 : 0),
                    style: StrokeStyle(lineWidth: isDropTargeted ? 1.6 : 1.2, dash: isDropTargeted ? [6, 4] : [])
                )
        )
        .animation(.spring(response: 0.26, dampingFraction: 0.86), value: state.pendingImages.count)
        .onDrop(of: [.fileURL, .image], isTargeted: $isDropTargeted) { providers in
            ImageAttachmentLoader.load(from: providers) { images in
                state.addPendingImages(images)
            }
            return true
        }
    }

    private func pickImages() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.image]
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.prompt = String(localized: "添加")
        guard panel.runModal() == .OK else { return }
        let images = panel.urls.compactMap { ImageAttachmentEncoder.encode(fileURL: $0) }
        if images.count < panel.urls.count {
            state.showBanner(String(localized: "有图片无法读取，已跳过"))
        }
        state.addPendingImages(images)
    }
}

private struct ComposerChip: View {
    let icon: String
    let text: String
    let isOn: Bool
    var tint: Color = Theme.accent
    let action: () -> Void
    @Environment(\.isEnabled) private var isEnabled
    @State private var isHovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 5) {
                Image(systemName: icon)
                    .font(.system(size: 11, weight: .medium))
                Text(text)
                    .font(.system(size: 11.5, weight: isOn ? .semibold : .medium))
            }
            .foregroundStyle(!isEnabled ? Theme.textTertiary : (isOn ? tint : Theme.textSecondary))
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(
                Capsule().fill(isOn ? tint.opacity(0.13) : (isHovering && isEnabled ? Theme.hoverFill.opacity(0.7) : .clear))
            )
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .onHover { isHovering = $0 }
    }
}

// MARK: - Native Composer TextEditor (Return = Send · Shift+Return = Newline · IME Safe)

private final class ComposerScrollView: NSScrollView {
    override func layout() {
        super.layout()
        guard let textView = documentView as? SubmitAwareTextView else { return }
        let targetWidth = contentSize.width
        let targetMinHeight = max(44, contentSize.height)
        if textView.minSize.height != targetMinHeight {
            textView.minSize = NSSize(width: 0, height: targetMinHeight)
        }
        if targetWidth > 1 && abs(textView.frame.size.width - targetWidth) > 0.5 {
            textView.frame = NSRect(
                x: 0,
                y: 0,
                width: targetWidth,
                height: max(textView.frame.size.height, targetMinHeight)
            )
            textView.textContainer?.containerSize = NSSize(
                width: max(1, targetWidth - textView.textContainerInset.width * 2),
                height: CGFloat.greatestFiniteMagnitude
            )
            textView.recalculateHeight()
        } else if textView.frame.size.height < targetMinHeight {
            textView.frame.size.height = targetMinHeight
        }
    }
}

private final class SubmitAwareTextView: NSTextView {
    var onSubmit: (() -> Void)?
    var onFocusChange: ((Bool) -> Void)?
    var onHeightChange: ((CGFloat) -> Void)?
    var onCompositionChange: ((Bool) -> Void)?

    var onPasteImages: (([ChatImageAttachment]) -> Void)?
    private let minEditorHeight: CGFloat = 44
    var maxEditorHeight: CGFloat = 152
    private var currentKeyFlags: NSEvent.ModifierFlags = []

    override func keyDown(with event: NSEvent) {
        currentKeyFlags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        defer { currentKeyFlags = [] }
        super.keyDown(with: event)
    }

    func applyTypingStyle() {
        let paragraph = NSMutableParagraphStyle()
        paragraph.lineSpacing = 4
        defaultParagraphStyle = paragraph
        let font = NSFont.systemFont(ofSize: 14)
        let color = Theme.textPrimaryNS
        self.font = font
        self.textColor = color
        self.insertionPointColor = Theme.accentInkNS
        self.typingAttributes = [
            .font: font,
            .foregroundColor: color,
            .paragraphStyle: paragraph,
        ]
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        applyTypingStyle()
        if let storage = textStorage, storage.length > 0 {
            storage.addAttribute(.foregroundColor, value: Theme.textPrimaryNS, range: NSRange(location: 0, length: storage.length))
        }
    }

    override func becomeFirstResponder() -> Bool {
        let accepted = super.becomeFirstResponder()
        if accepted {
            onFocusChange?(true)
        }
        return accepted
    }

    override func resignFirstResponder() -> Bool {
        let resigned = super.resignFirstResponder()
        if resigned {
            onFocusChange?(false)
        }
        return resigned
    }

    override func setMarkedText(_ string: Any, selectedRange: NSRange, replacementRange: NSRange) {
        super.setMarkedText(string, selectedRange: selectedRange, replacementRange: replacementRange)
        onCompositionChange?(hasMarkedText())
        recalculateHeight()
    }

    override func unmarkText() {
        super.unmarkText()
        onCompositionChange?(hasMarkedText())
    }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        let isReturnKey = event.keyCode == 36 || event.keyCode == 76
        if isReturnKey && flags.contains(.command) && window?.firstResponder === self {
            if !hasMarkedText() {
                onSubmit?()
                return true
            }
        }
        return super.performKeyEquivalent(with: event)
    }

    override func doCommand(by selector: Selector) {
        if selector == #selector(NSResponder.insertNewline(_:)) {
            if hasMarkedText() {
                super.doCommand(by: selector)
                return
            }
            let flags = currentKeyFlags.isEmpty
                ? (NSApp.currentEvent?.modifierFlags.intersection(.deviceIndependentFlagsMask) ?? [])
                : currentKeyFlags
            let wantsNewline = flags.contains(.shift) || flags.contains(.option) || flags.contains(.control)
            if wantsNewline {
                super.doCommand(by: selector)
                recalculateHeight()
                scrollRangeToVisible(selectedRange())
                return
            }
            onSubmit?()
            return
        }
        super.doCommand(by: selector)
        if selector == #selector(NSResponder.insertNewlineIgnoringFieldEditor(_:))
            || selector == #selector(NSResponder.insertLineBreak(_:)) {
            recalculateHeight()
            scrollRangeToVisible(selectedRange())
        }
    }

    override func paste(_ sender: Any?) {
        let images = ImageAttachmentEncoder.images(from: NSPasteboard.general)
        if !images.isEmpty, let onPasteImages {
            onPasteImages(images)
            return
        }
        pasteAsPlainText(sender)
        recalculateHeight()
    }

    func recalculateHeight() {
        if string.isEmpty && !hasMarkedText() {
            onHeightChange?(minEditorHeight)
            return
        }
        guard let layoutManager, let textContainer else { return }
        layoutManager.ensureLayout(for: textContainer)
        let used = layoutManager.usedRect(for: textContainer).height
        let extraMaxY = layoutManager.extraLineFragmentTextContainer === textContainer
            ? layoutManager.extraLineFragmentRect.maxY
            : 0
        let contentHeight = max(used, extraMaxY)
        let verticalInset = textContainerInset.height * 2
        let target = min(maxEditorHeight, max(minEditorHeight, ceil(contentHeight + verticalInset)))
        onHeightChange?(target)
    }
}

private struct ComposerTextEditor: NSViewRepresentable {
    @Binding var text: String
    @Binding var isFocused: Bool
    @Binding var isComposing: Bool
    @Binding var height: CGFloat
    var maxHeight: CGFloat = 152
    let onSubmit: () -> Void
    var onPasteImages: (([ChatImageAttachment]) -> Void)? = nil

    func makeCoordinator() -> Coordinator {
        Coordinator(self)
    }

    func makeNSView(context: Context) -> ComposerScrollView {
        let scrollView = ComposerScrollView()
        scrollView.borderType = .noBorder
        scrollView.drawsBackground = false
        scrollView.hasVerticalScroller = true
        scrollView.hasHorizontalScroller = false
        scrollView.autohidesScrollers = true
        scrollView.scrollerStyle = .overlay

        let textView = SubmitAwareTextView()
        textView.delegate = context.coordinator
        textView.drawsBackground = false
        textView.isRichText = false
        textView.importsGraphics = false
        textView.allowsUndo = true
        textView.isEditable = true
        textView.isSelectable = true
        textView.isVerticallyResizable = true
        textView.isHorizontallyResizable = false
        textView.autoresizingMask = [.width]
        textView.textContainerInset = NSSize(width: 11, height: 11)
        textView.textContainer?.lineFragmentPadding = 5
        textView.textContainer?.widthTracksTextView = true
        textView.textContainer?.containerSize = NSSize(width: 0, height: CGFloat.greatestFiniteMagnitude)
        textView.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        textView.minSize = NSSize(width: 0, height: 44)
        textView.applyTypingStyle()

        let coordinator = context.coordinator
        textView.maxEditorHeight = maxHeight
        textView.onPasteImages = { [weak coordinator] images in
            coordinator?.parent.onPasteImages?(images)
        }
        textView.onSubmit = { [weak coordinator] in
            coordinator?.parent.onSubmit()
        }
        textView.onFocusChange = { [weak coordinator] focused in
            DispatchQueue.main.async {
                guard let coordinator, coordinator.parent.isFocused != focused else { return }
                coordinator.parent.isFocused = focused
            }
        }
        textView.onCompositionChange = { [weak coordinator] composing in
            DispatchQueue.main.async {
                guard let coordinator, coordinator.parent.isComposing != composing else { return }
                coordinator.parent.isComposing = composing
            }
        }
        textView.onHeightChange = { [weak coordinator] newHeight in
            DispatchQueue.main.async {
                guard let coordinator, abs(coordinator.parent.height - newHeight) > 0.5 else { return }
                coordinator.parent.height = newHeight
            }
        }

        textView.string = text
        scrollView.documentView = textView
        return scrollView
    }

    func updateNSView(_ scrollView: ComposerScrollView, context: Context) {
        context.coordinator.parent = self
        guard let textView = scrollView.documentView as? SubmitAwareTextView else { return }
        if abs(textView.maxEditorHeight - maxHeight) > 0.5 {
            textView.maxEditorHeight = maxHeight
            DispatchQueue.main.async { textView.recalculateHeight() }
        }

        if text.isEmpty && (!textView.string.isEmpty || textView.hasMarkedText()) {
            textView.unmarkText()
            textView.string = ""
            textView.applyTypingStyle()
            scrollView.contentView.scroll(to: .zero)
            scrollView.reflectScrolledClipView(scrollView.contentView)
            textView.recalculateHeight()
        } else if !textView.hasMarkedText() && textView.string != text {
            textView.string = text
            textView.applyTypingStyle()
            let end = NSRange(location: (text as NSString).length, length: 0)
            textView.setSelectedRange(end)
            textView.recalculateHeight()
        }
    }

    @MainActor
    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: ComposerTextEditor

        init(_ parent: ComposerTextEditor) {
            self.parent = parent
        }

        func textDidChange(_ notification: Notification) {
            guard let textView = notification.object as? SubmitAwareTextView else { return }
            let composing = textView.hasMarkedText()
            if parent.isComposing != composing {
                parent.isComposing = composing
            }
            if !composing {
                let current = textView.string
                if parent.text != current {
                    parent.text = current
                }
            }
            textView.recalculateHeight()
        }
    }
}

// MARK: - Anchored Historical Backfill Popover

private struct AsOfDatePopover: View {
    @Environment(AppState.self) private var state
    @Binding var isPresented: Bool

    private static let presets: [(label: String, component: Calendar.Component, value: Int)] = [
        (String(localized: "1 周前"), .day, -7),
        (String(localized: "1 个月前"), .month, -1),
        (String(localized: "3 个月前"), .month, -3),
        (String(localized: "1 年前"), .year, -1),
    ]

    private func applyPreset(component: Calendar.Component, value: Int) {
        if let target = Calendar.current.date(byAdding: component, value: value, to: Date()) {
            state.asOfDate = target
            state.useAsOfDate = true
        }
    }

    var body: some View {
        @Bindable var state = state

        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .center, spacing: 10) {
                Image(systemName: state.useAsOfDate ? "calendar.badge.clock" : "calendar")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(state.useAsOfDate ? Theme.accentInk : Theme.accent)
                    .frame(width: 28, height: 28)
                    .background(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .fill(state.useAsOfDate ? Theme.selectionFill : Theme.surfaceSubtle)
                    )

                VStack(alignment: .leading, spacing: 2) {
                    Text("按历史日期回溯")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    Text("仅检索该日期之前的记忆，还原当时视角")
                        .font(.system(size: 11))
                        .foregroundStyle(Theme.textTertiary)
                }

                Spacer(minLength: 6)

                Toggle("", isOn: $state.useAsOfDate)
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .controlSize(.small)
            }

            HStack(spacing: 6) {
                ForEach(Self.presets, id: \.label) { preset in
                    AsOfPresetPill(title: preset.label) {
                        applyPreset(component: preset.component, value: preset.value)
                    }
                }
            }

            HStack {
                Text("截止日期")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(Theme.textSecondary)
                Spacer()
                DatePicker(
                    "",
                    selection: Binding(
                        get: { state.asOfDate },
                        set: { newDate in
                            state.asOfDate = newDate
                            state.useAsOfDate = true
                        }
                    ),
                    in: ...Date(),
                    displayedComponents: .date
                )
                .labelsHidden()
                .datePickerStyle(.compact)
                .controlSize(.small)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 7)
            .background(Theme.surfaceSubtle.opacity(0.75), in: RoundedRectangle(cornerRadius: 9, style: .continuous))

            if state.useAsOfDate {
                HStack {
                    Spacer()
                    Button("恢复当前时间") {
                        state.useAsOfDate = false
                        isPresented = false
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                }
            }
        }
        .padding(14)
        .frame(width: 296)
    }
}

private struct AsOfPresetPill: View {
    let title: String
    let action: () -> Void
    @State private var isHovering = false

    var body: some View {
        Button(action: action) {
            Text(title)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(isHovering ? Theme.accentInk : Theme.textSecondary)
                .padding(.horizontal, 8.5)
                .padding(.vertical, 4)
                .background(
                    Capsule().fill(isHovering ? Theme.selectionFill : Theme.surfaceSubtle)
                )
                .overlay(
                    Capsule().strokeBorder(isHovering ? Theme.accentBorder.opacity(0.6) : .clear, lineWidth: 0.7)
                )
                .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .onHover { isHovering = $0 }
    }
}

// MARK: - Editorial Message Row

private struct MessageRowView: View {
    @Environment(AppState.self) private var state
    let message: ChatMessageItem
    @State private var showReasoning = false
    @State private var isHovering = false
    @State private var copied = false

    var body: some View {
        if message.role == "user" {
            VStack(alignment: .trailing, spacing: 8) {
                if !message.images.isEmpty {
                    HStack {
                        Spacer(minLength: 90)
                        MessageImageGrid(images: message.images)
                    }
                }
                if !message.content.isEmpty {
                    userBubble
                }
            }
        } else {
            assistantBody
        }
    }

    private var userBubble: some View {
            HStack {
                Spacer(minLength: 90)
                Text(message.content)
                    .font(.system(size: 14.5))
                    .lineSpacing(4.5)
                    .foregroundStyle(Theme.userBubbleText)
                    .textSelection(.enabled)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 11)
                    .background(
                        UnevenRoundedRectangle(
                            topLeadingRadius: 19, bottomLeadingRadius: 19,
                            bottomTrailingRadius: 6, topTrailingRadius: 19,
                            style: .continuous
                        )
                        .fill(Theme.userBubble)
                    )
                    .overlay(
                        UnevenRoundedRectangle(
                            topLeadingRadius: 19, bottomLeadingRadius: 19,
                            bottomTrailingRadius: 6, topTrailingRadius: 19,
                            style: .continuous
                        )
                        .strokeBorder(Theme.borderSubtle.opacity(0.65), lineWidth: 0.5)
                    )
            }
    }

    private var assistantBody: some View {
            VStack(alignment: .leading, spacing: 11) {
                // Assistant Header Line
                HStack(spacing: 8) {
                    CompassEmblem(size: 24)
                    Text("成长决策顾问")
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    if !message.model.isEmpty || !message.providerName.isEmpty {
                        Text([message.providerName, message.model].filter { !$0.isEmpty }.joined(separator: " · "))
                            .font(.system(size: 11))
                            .foregroundStyle(Theme.textTertiary)
                    }
                    Spacer()
                    if !message.content.isEmpty && !message.isStreaming {
                        Button {
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(message.content, forType: .string)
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
                            .foregroundStyle(copied ? Theme.success : Theme.textTertiary)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Theme.surfaceSubtle.opacity(isHovering || copied ? 0.9 : 0), in: Capsule())
                        }
                        .buttonStyle(.plain)
                        .opacity(isHovering || copied ? 1 : 0)
                    }
                }

                // Optional Thinking Process (glass disclosure card)
                if !message.reasoning.isEmpty {
                    VStack(alignment: .leading, spacing: 0) {
                        Button {
                            withAnimation(.easeInOut(duration: 0.18)) {
                                showReasoning.toggle()
                            }
                        } label: {
                            HStack(spacing: 7) {
                                Image(systemName: "chevron.right")
                                    .font(.system(size: 9.5, weight: .semibold))
                                    .rotationEffect(.degrees(showReasoning ? 90 : 0))
                                    .foregroundStyle(Theme.textTertiary)
                                Image(systemName: "sparkles")
                                    .font(.system(size: 11))
                                    .foregroundStyle(Theme.accent)
                                Text("思考过程")
                                    .font(.system(size: 12, weight: .medium))
                                    .foregroundStyle(Theme.textSecondary)
                                Spacer()
                                Text(message.isStreaming ? "思考中…" : "\(message.reasoning.count) 字")
                                    .font(.system(size: 11).monospacedDigit())
                                    .foregroundStyle(Theme.textTertiary)
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 9)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)

                        if showReasoning {
                            Text(message.reasoning)
                                .font(.system(size: 12.5))
                                .lineSpacing(4.5)
                                .foregroundStyle(Theme.textSecondary)
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.horizontal, 14)
                                .padding(.bottom, 12)
                                .padding(.leading, 18)
                        }
                    }
                    .glassCard(cornerRadius: 12)
                }

                // Main Assistant Content
                if message.content.isEmpty && message.isStreaming {
                    HStack(spacing: 9) {
                        ProgressView()
                            .controlSize(.small)
                        Text(
                            (state.reasoningEffort == .high || state.reasoningEffort == .xhigh)
                            ? "正在结合你的记忆深入思考…"
                            : "正在结合你的记忆思考…"
                        )
                            .font(.system(size: 13.5))
                            .foregroundStyle(Theme.textSecondary)
                    }
                    .padding(.vertical, 4)
                } else {
                    RichMarkdownView(text: message.content)
                }

                // Referenced Local Memories (glass chips)
                if !message.references.isEmpty {
                    FlowLayout(spacing: 7, lineSpacing: 7) {
                        ForEach(message.references) { ref in
                            ReferenceChip(
                                reference: ref,
                                isSelected: state.chatPreviewMemoryPath == ref.path
                            ) {
                                Task { await state.openChatMemoryPreview(path: ref.path) }
                            }
                        }
                    }
                    .padding(.top, 4)
                }
            }
            .padding(.leading, 2)
            .onHover { isHovering = $0 }
    }
}

private struct ReferenceChip: View {
    let reference: MemoryReference
    var isSelected: Bool = false
    let action: () -> Void
    @State private var isHovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: "book.closed")
                    .font(.system(size: 10.5))
                    .foregroundStyle(Theme.accent)
                    .frame(width: 22, height: 22)
                    .background(Theme.accentSoft, in: RoundedRectangle(cornerRadius: 6, style: .continuous))
                VStack(alignment: .leading, spacing: 1) {
                    Text(reference.title)
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(Theme.textPrimary)
                        .lineLimit(1)
                    let meta = [reference.category, reference.reasons?.first].compactMap { $0 }.filter { !$0.isEmpty }
                    if !meta.isEmpty {
                        Text(meta.joined(separator: " · "))
                            .font(.system(size: 10.5))
                            .foregroundStyle(Theme.textTertiary)
                            .lineLimit(1)
                    }
                }
            }
            .padding(.leading, 7)
            .padding(.trailing, 11)
            .padding(.vertical, 6)
            .glassCard(cornerRadius: 11, isSelected: isSelected, isHovering: isHovering)
        }
        .buttonStyle(.plain)
        .onHover { isHovering = $0 }
        .help(isSelected ? "关闭记忆预览" : "预览记忆原文")
    }
}

private struct ChatMemoryPreviewPane: View {
    @Environment(AppState.self) private var state
    let path: String

    private var activeDetail: MemoryDetail? {
        guard let detail = state.chatPreviewMemoryDetail, detail.path == path else { return nil }
        return detail
    }

    var body: some View {
        VStack(spacing: 0) {
            // Aligned 52pt Top Header
            ZStack {
                WindowDragHandle()
                HStack(spacing: 8) {
                    HStack(spacing: 5) {
                        Image(systemName: "doc.text")
                            .font(.system(size: 11))
                            .foregroundStyle(Theme.accent)
                        Text(activeDetail?.path ?? path)
                            .font(.system(size: 11.5, design: .monospaced))
                            .foregroundStyle(Theme.textSecondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                    .padding(.horizontal, 9)
                    .padding(.vertical, 5)
                    .glassCapsule()

                    Spacer(minLength: 4)

                    Button {
                        Task { await state.jumpToMemory(path: path) }
                    } label: {
                        Label("在记忆库中打开", systemImage: "arrow.up.right.square")
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                    .help("跳转到记忆库查看与编辑，可一键返回当前对话")

                    Button {
                        withAnimation(.spring(response: 0.26, dampingFraction: 0.88)) {
                            state.closeChatMemoryPreview()
                        }
                    } label: {
                        Image(systemName: "xmark")
                            .font(.system(size: 11.5, weight: .semibold))
                    }
                    .buttonStyle(GhostIconButtonStyle(size: 28))
                    .help("关闭记忆预览")
                }
                .padding(.horizontal, 14)
            }
            .frame(height: Theme.headerHeight)

            Rectangle()
                .fill(Theme.borderSubtle.opacity(0.75))
                .frame(height: 0.5)

            if let detail = activeDetail {
                ScrollView {
                    MemoryDocumentContentView(
                        detail: detail,
                        fontSize: 14,
                        horizontalPadding: 20,
                        verticalPadding: 18,
                        showSensitiveBadge: true
                    )
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            } else if let err = state.chatPreviewMemoryError {
                VStack(spacing: 12) {
                    Image(systemName: "exclamationmark.triangle")
                        .font(.system(size: 22))
                        .foregroundStyle(Theme.warning)
                    Text("无法读取该记忆")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    Text(err)
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.textSecondary)
                        .multilineTextAlignment(.center)
                    Button("重试") {
                        Task { await state.openChatMemoryPreview(path: path) }
                    }
                    .buttonStyle(SubtleOutlineButtonStyle(compact: true))
                }
                .padding(24)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                VStack(spacing: 10) {
                    ProgressView()
                    Text("正在加载记忆…")
                        .font(.system(size: 13))
                        .foregroundStyle(Theme.textSecondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .background(Theme.canvasBg)
        .overlay(alignment: .leading) {
            Rectangle()
                .fill(Theme.sidebarEdge)
                .frame(width: 0.5)
        }
    }
}

// MARK: - Semi-Auto Memory Proposal Confirmation Sheet

struct ProposalConfirmationSheet: View {
    @Environment(AppState.self) private var state
    @Environment(\.dismiss) private var dismiss

    @State private var showFolded = false

    private var selectedCount: Int {
        state.proposals.filter(\.selected).count
    }

    private var foldedCount: Int {
        state.proposals.filter(\.isFolded).count
    }

    var body: some View {
        @Bindable var state = state

        VStack(spacing: 0) {
            // Header
            HStack(spacing: 12) {
                ZStack {
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .fill(Theme.accentSoft)
                        .frame(width: 36, height: 36)
                    Image(systemName: "sparkles")
                        .font(.system(size: 16, weight: .medium))
                        .foregroundStyle(Theme.accent)
                }

                VStack(alignment: .leading, spacing: 2) {
                    Text("确认写入记忆提案")
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    Text("勾选后将写入 iCloud 纯 Markdown，并自动刷新语义索引与本地 Git 快照")
                        .font(.system(size: 12))
                        .foregroundStyle(Theme.textSecondary)
                }

                Spacer()

                Button {
                    dismiss()
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 12, weight: .semibold))
                }
                .buttonStyle(GhostIconButtonStyle(size: 28))
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 16)
            .background(Theme.canvasBg)

            Rectangle().fill(Theme.borderSubtle).frame(height: 1)

            // Proposals List
            ScrollView {
                VStack(spacing: 14) {
                    ForEach($state.proposals) { $prop in
                        if !prop.isFolded {
                            ProposalCardView(proposal: $prop)
                        }
                    }

                    if foldedCount > 0 {
                        Button {
                            withAnimation(.easeInOut(duration: 0.16)) { showFolded.toggle() }
                        } label: {
                            HStack(spacing: 6) {
                                Image(systemName: showFolded ? "chevron.down" : "chevron.right")
                                    .font(.system(size: 9.5, weight: .semibold))
                                Text("\(foldedCount) 条核心自我只是重复确认，默认不写入")
                                Spacer()
                            }
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(Theme.textSecondary)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)

                        if showFolded {
                            ForEach($state.proposals) { $prop in
                                if prop.isFolded {
                                    ProposalCardView(proposal: $prop)
                                }
                            }
                        }
                    }
                }
                .padding(20)
            }
            .background(Theme.canvasBg)

            Rectangle().fill(Theme.borderSubtle).frame(height: 1)

            // Footer
            HStack {
                Text("已勾选 \(selectedCount) / \(state.proposals.count) 条记忆")
                    .font(.system(size: 12.5))
                    .foregroundStyle(Theme.textSecondary)

                Spacer()

                Button("暂不写入") { dismiss() }
                    .buttonStyle(SubtleOutlineButtonStyle())

                Button {
                    Task { await state.commitSelectedProposals() }
                } label: {
                    if state.isCommittingProposals {
                        HStack(spacing: 6) {
                            ProgressView().controlSize(.small)
                            Text("写入中…")
                        }
                    } else {
                        Text("确认写入 (\(selectedCount))")
                    }
                }
                .buttonStyle(SprucePrimaryButtonStyle())
                .disabled(state.isCommittingProposals || selectedCount == 0)
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 14)
            .background(Theme.sidebarBg.opacity(0.65))
        }
        .frame(width: 740, height: 610)
        .background(Theme.canvasBg)
        .tint(Theme.accent)
    }
}

/// 写入前去重检查的结论：重复建议跳过，或已改写为更新 / 合并进已有文档。
private struct ProposalDedupNotice: View {
    let dedup: ProposalDedupInfo

    private var headline: String {
        if dedup.blindUpdate == true {
            return dedup.action == "skip"
                ? String(localized: "原文已包含这些信息，建议跳过")
                : String(localized: "已与原文合并，避免覆盖原有内容")
        }
        switch dedup.action {
        case "skip": return String(localized: "已有相似记忆，建议跳过：\(dedup.targetPath)")
        case "update": return String(localized: "已改为更新已有记忆（原计划新建 \(dedup.originalPath)）")
        default: return String(localized: "已合并进已有记忆（原计划新建 \(dedup.originalPath)）")
        }
    }

    private var tint: Color { dedup.action == "skip" ? Theme.warning : Theme.accent }
    private var fill: Color { dedup.action == "skip" ? Theme.warningSoft : Theme.accentSoft }

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: dedup.action == "skip" ? "doc.on.doc" : "arrow.triangle.merge")
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(tint)
                .padding(.top, 1)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(headline)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    if dedup.backfill {
                        Text("补录旧信息")
                            .font(.system(size: 10.5, weight: .semibold))
                            .foregroundStyle(Theme.textSecondary)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 1.5)
                            .background(Theme.surfaceSubtle, in: Capsule())
                    }
                }
                if !dedup.reason.isEmpty {
                    Text(dedup.reason)
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(10)
        .background(fill.opacity(0.7), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
    }
}

/// 核心自我变化分类（JEV gate）：冲突高亮并引用原文，重复确认则弱化显示。
private struct ProposalJevNotice: View {
    let jev: ProposalJevInfo

    private var headline: String {
        switch jev.changeType {
        case "conflict": return String(localized: "与现有画像冲突")
        case "boundary_change": return String(localized: "规则适用范围变化")
        case "new_rule": return String(localized: "新增规则")
        case "reinforcement": return String(localized: "只是重复确认已有画像，默认不写入")
        case "none": return String(localized: "对核心自我没有实质变化，默认不写入")
        default: return String(localized: "未能自动判断变化类型，请人工核对")
        }
    }

    private var icon: String {
        switch jev.changeType {
        case "conflict": return "exclamationmark.triangle.fill"
        case "boundary_change": return "arrow.left.and.right.square"
        case "new_rule": return "plus.square"
        case "reinforcement", "none": return "checkmark.seal"
        default: return "questionmark.square"
        }
    }

    private var tint: Color {
        switch jev.changeType {
        case "conflict": return Theme.danger
        case "boundary_change", "unclassified": return Theme.warning
        case "new_rule": return Theme.accent
        default: return Theme.textSecondary
        }
    }

    private var fill: Color {
        switch jev.changeType {
        case "conflict": return Theme.dangerSoft
        case "boundary_change", "unclassified": return Theme.warningSoft
        case "new_rule": return Theme.accentSoft
        default: return Theme.surfaceSubtle
        }
    }

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: icon)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(tint)
                .padding(.top, 1)
            VStack(alignment: .leading, spacing: 5) {
                Text(headline)
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(Theme.textPrimary)
                if !jev.conflictQuote.isEmpty {
                    HStack(alignment: .top, spacing: 6) {
                        Rectangle().fill(tint).frame(width: 2)
                        VStack(alignment: .leading, spacing: 3) {
                            Text("原文：\(jev.conflictQuote)")
                                .foregroundStyle(Theme.textPrimary)
                            if !jev.newStatement.isEmpty {
                                Text("现在：\(jev.newStatement)")
                                    .foregroundStyle(Theme.textSecondary)
                            }
                        }
                        .font(.system(size: 12))
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                    }
                } else if jev.quoteVerified == false {
                    Text("模型引用的原文在文件中找不到，已隐藏，请打开 Diff 核对")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textSecondary)
                }
                if !jev.reason.isEmpty {
                    Text(jev.reason)
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(10)
        .background(fill.opacity(0.7), in: RoundedRectangle(cornerRadius: 8, style: .continuous))
    }
}

private struct ProposalCardView: View {
    @Binding var proposal: MemoryProposal
    @State private var showDiff = false
    @State private var showEditor = false

    private var levelLabel: String {
        switch proposal.level {
        case 3: return String(localized: "Level 3 · 核心自我")
        case 1: return String(localized: "Level 1 · 收件箱")
        default: return String(localized: "Level 2 · 常规记忆")
        }
    }

    private var levelTint: Color {
        proposal.level == 3 ? Theme.danger : (proposal.level == 1 ? Theme.textSecondary : Theme.accent)
    }

    private var levelBg: Color {
        proposal.level == 3 ? Theme.dangerSoft : (proposal.level == 1 ? Theme.surfaceSubtle : Theme.accentSoft)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top, spacing: 10) {
                Button {
                    proposal.selected.toggle()
                } label: {
                    Image(systemName: proposal.selected ? "checkmark.square.fill" : "square")
                        .font(.system(size: 17))
                        .foregroundStyle(proposal.selected ? Theme.accent : Theme.textTertiary)
                }
                .buttonStyle(.plain)
                .padding(.top, 1)

                VStack(alignment: .leading, spacing: 3) {
                    Text(proposal.title)
                        .font(.system(size: 14.5, weight: .semibold))
                        .foregroundStyle(Theme.textPrimary)
                    Text("\(proposal.action == "append" ? "追加" : (proposal.exists ? "更新" : "新建")) · \(proposal.path)")
                        .font(.system(size: 11.5, design: .monospaced))
                        .foregroundStyle(Theme.textTertiary)
                }

                Spacer()

                Text(levelLabel)
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(levelTint)
                    .padding(.horizontal, 9)
                    .padding(.vertical, 3.5)
                    .background(levelBg, in: Capsule())
            }

            Text(proposal.summary)
                .font(.system(size: 13))
                .lineSpacing(4)
                .foregroundStyle(Theme.textSecondary)

            if let jev = proposal.jev {
                ProposalJevNotice(jev: jev)
            }

            if let dedup = proposal.dedup, dedup.action != "store" {
                ProposalDedupNotice(dedup: dedup)
            }

            HStack(spacing: 10) {
                HStack(spacing: 4) {
                    Image(systemName: "star.fill")
                        .font(.system(size: 10))
                        .foregroundStyle(Theme.warning)
                    Text("显著性 \(proposal.importance)/10")
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.textSecondary)
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 3.5)
                .background(Theme.surfaceSubtle.opacity(0.75), in: Capsule())

                if !proposal.emotions.isEmpty {
                    Text(proposal.emotions.joined(separator: " · "))
                        .font(.system(size: 11.5))
                        .foregroundStyle(Theme.accent)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3.5)
                        .background(Theme.accentSoft.opacity(0.75), in: Capsule())
                }

                Spacer()

                let privacyLabel: String = {
                    switch proposal.privacy {
                    case "normal": return String(localized: "normal · 常规")
                    case "sensitive": return String(localized: "sensitive · 拦截云端")
                    default: return String(localized: "private · 默认私密")
                    }
                }()
                NeutralMenuPicker(title: privacyLabel) {
                    Button { proposal.privacy = "normal" } label: {
                        if proposal.privacy == "normal" { Label("normal · 常规", systemImage: "checkmark") } else { Text("normal · 常规") }
                    }
                    Button { proposal.privacy = "private" } label: {
                        if proposal.privacy == "private" { Label("private · 默认私密", systemImage: "checkmark") } else { Text("private · 默认私密") }
                    }
                    Button { proposal.privacy = "sensitive" } label: {
                        if proposal.privacy == "sensitive" { Label("sensitive · 拦截云端", systemImage: "checkmark") } else { Text("sensitive · 拦截云端") }
                    }
                }
                .frame(width: 170)
            }

            // Expanders for Diff & Markdown
            HStack(spacing: 10) {
                if !proposal.diff.isEmpty {
                    Button {
                        withAnimation(.easeInOut(duration: 0.16)) { showDiff.toggle() }
                    } label: {
                        HStack(spacing: 4) {
                            Image(systemName: showDiff ? "chevron.down" : "chevron.right")
                                .font(.system(size: 9.5, weight: .semibold))
                            Text("查看变更 Diff")
                        }
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(Theme.textSecondary)
                    }
                    .buttonStyle(.plain)
                }

                Button {
                    withAnimation(.easeInOut(duration: 0.16)) { showEditor.toggle() }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: showEditor ? "chevron.down" : "chevron.right")
                            .font(.system(size: 9.5, weight: .semibold))
                        Text("查看或微调 Markdown")
                    }
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(Theme.textSecondary)
                }
                .buttonStyle(.plain)
            }

            if showDiff && !proposal.diff.isEmpty {
                DiffPreviewBox(diff: proposal.diff)
            }

            if showEditor {
                TextEditor(text: $proposal.content)
                    .font(.system(size: 12, design: .monospaced))
                    .scrollContentBackground(.hidden)
                    .frame(minHeight: 160)
                    .padding(10)
                    .background(Theme.codeBg, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 8, style: .continuous)
                            .strokeBorder(Theme.borderSubtle, lineWidth: 0.8)
                    )
            }
        }
        .padding(16)
        .background(Theme.cardBg, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 14, style: .continuous)
                .strokeBorder(proposal.selected ? Theme.accentBorder : Theme.borderSubtle, lineWidth: 0.9)
        )
        .opacity(proposal.selected ? 1.0 : 0.65)
    }
}

private struct DiffPreviewBox: View {
    let diff: String

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 1) {
                ForEach(Array(diff.components(separatedBy: "\n").enumerated()), id: \.offset) { _, line in
                    let isAdd = line.hasPrefix("+") && !line.hasPrefix("+++")
                    let isDel = line.hasPrefix("-") && !line.hasPrefix("---")
                    Text(line.isEmpty ? " " : line)
                        .font(.system(size: 11.5, design: .monospaced))
                        .foregroundStyle(isAdd ? Theme.success : (isDel ? Theme.danger : Theme.textSecondary))
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 1.5)
                        .background(isAdd ? Theme.successSoft.opacity(0.6) : (isDel ? Theme.dangerSoft.opacity(0.6) : .clear))
                }
            }
            .padding(.vertical, 6)
        }
        .background(Theme.codeBg, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(Theme.borderSubtle, lineWidth: 0.8)
        )
    }
}
