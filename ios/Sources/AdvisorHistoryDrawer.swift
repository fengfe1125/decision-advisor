import SwiftUI
import UIKit

// MARK: - ChatGPT 风格左侧历史对话抽屉容器

/// 包裹主 `TabView` 的侧边抽屉容器：
/// - 在「对话」页支持从左向右滑动平滑拉出历史记录，打开后支持向左滑回或轻点右侧聊天区边缘关闭。
/// - 点击聊天页左上角时钟按钮同样以弹簧动效展开，主视图整体右移并呈现连续圆角卡片与柔和阴影。
struct HistoryDrawerContainer<MainContent: View>: View {
    @ObservedObject var model: AdvisorModel
    @ViewBuilder var content: () -> MainContent

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @State private var containerWidth: CGFloat = 393
    @State private var safeAreaInsets: EdgeInsets = .init()
    @State private var dragProgress: CGFloat? = nil

    private var drawerWidth: CGFloat {
        min(max(containerWidth * 0.80, 290), 360)
    }

    private var progress: CGFloat {
        dragProgress ?? (model.isHistoryDrawerOpen ? 1 : 0)
    }

    private var isVisuallyOpen: Bool {
        progress > 0.001
    }

    private var snapAnimation: Animation {
        reduceMotion
            ? .easeOut(duration: 0.22)
            : .spring(response: 0.34, dampingFraction: 0.90)
    }

    var body: some View {
        ZStack(alignment: .leading) {
            AdvisorTheme.drawerSurface
                .ignoresSafeArea()

            HistoryDrawerSidebar(
                model: model,
                onClose: { closeDrawer() }
            )
            .frame(width: drawerWidth)
            .offset(x: -drawerWidth * 0.14 * (1 - progress))
            .opacity(0.45 + 0.55 * progress)
            .allowsHitTesting(model.isHistoryDrawerOpen && dragProgress == nil)
            .accessibilityHidden(!model.isHistoryDrawerOpen)

            content()
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .overlay {
                    if isVisuallyOpen {
                        Color.black
                            .opacity((colorScheme == .dark ? 0.18 : 0.012) * progress)
                            .ignoresSafeArea()
                            .contentShape(Rectangle())
                            .onTapGesture {
                                closeDrawer()
                            }
                            .accessibilityAddTraits(.isButton)
                            .accessibilityLabel("关闭历史对话侧边栏")
                    }
                }
                .clipShape(
                    FullBleedRoundedRect(
                        cornerRadius: isVisuallyOpen ? 38 * progress : 0,
                        topBleed: safeAreaInsets.top + (isVisuallyOpen ? 0 : 12),
                        bottomBleed: safeAreaInsets.bottom + (isVisuallyOpen ? 0 : 12)
                    )
                )
                .overlay {
                    if isVisuallyOpen && colorScheme == .dark {
                        FullBleedRoundedRect(
                            cornerRadius: 38 * progress,
                            topBleed: safeAreaInsets.top,
                            bottomBleed: safeAreaInsets.bottom
                        )
                        .strokeBorder(Color.white.opacity(0.11 * progress), lineWidth: 0.75)
                        .allowsHitTesting(false)
                    }
                }
                .shadow(
                    color: Color.black.opacity(
                        isVisuallyOpen ? (colorScheme == .dark ? 0.45 : 0.11) * progress : 0
                    ),
                    radius: 20,
                    x: -4,
                    y: 0
                )
                .offset(x: drawerWidth * progress)
        }
        .background {
            GeometryReader { proxy in
                Color.clear
                    .onAppear {
                        containerWidth = max(proxy.size.width, 320)
                        safeAreaInsets = proxy.safeAreaInsets
                    }
                    .onChange(of: proxy.size.width) { _, newWidth in
                        containerWidth = max(newWidth, 320)
                    }
                    .onChange(of: proxy.safeAreaInsets) { _, newInsets in
                        safeAreaInsets = newInsets
                    }
            }
        }
        .background {
            DrawerPanGestureHost(
                isDrawerOpen: model.isHistoryDrawerOpen,
                canOpenFromClosed: model.selectedTab == .chat,
                drawerWidth: drawerWidth,
                onBegin: {
                    dismissKeyboard()
                },
                onChange: { updatedProgress in
                    dragProgress = updatedProgress
                },
                onEnd: { finalProgress, velocityX in
                    let projected = finalProgress + (velocityX / max(drawerWidth, 1)) * 0.16
                    let threshold: CGFloat = model.isHistoryDrawerOpen ? 0.65 : 0.35
                    let shouldOpen = projected > threshold
                    let didOpen = shouldOpen && !model.isHistoryDrawerOpen
                    withAnimation(snapAnimation) {
                        model.isHistoryDrawerOpen = shouldOpen
                        dragProgress = nil
                    }
                    if didOpen {
                        UIImpactFeedbackGenerator(style: .light).impactOccurred()
                    }
                }
            )
            .allowsHitTesting(false)
        }
        .onChange(of: model.isHistoryDrawerOpen) { _, open in
            if open {
                dismissKeyboard()
                if model.online && model.accountMe == nil {
                    Task { await model.refreshAccountMe() }
                }
            }
        }
        .onChange(of: model.selectedTab) { _, tab in
            if tab != .chat && model.isHistoryDrawerOpen {
                closeDrawer()
            }
        }
    }

    private func closeDrawer() {
        dismissKeyboard()
        withAnimation(snapAnimation) {
            model.isHistoryDrawerOpen = false
            dragProgress = nil
        }
    }

    private func dismissKeyboard() {
        UIApplication.shared.sendAction(
            #selector(UIResponder.resignFirstResponder),
            to: nil,
            from: nil,
            for: nil
        )
    }
}

// MARK: - 全出血连续圆角裁剪（保留内部 TabView 原生安全区，同时卡片圆角延伸至顶/底边缘）

private struct FullBleedRoundedRect: InsettableShape {
    var cornerRadius: CGFloat
    var topBleed: CGFloat
    var bottomBleed: CGFloat
    var insetAmount: CGFloat = 0

    var animatableData: CGFloat {
        get { cornerRadius }
        set { cornerRadius = newValue }
    }

    func path(in rect: CGRect) -> Path {
        let expanded = CGRect(
            x: rect.minX + insetAmount,
            y: rect.minY - topBleed + insetAmount,
            width: max(0, rect.width - insetAmount * 2),
            height: max(0, rect.height + topBleed + bottomBleed - insetAmount * 2)
        )
        let radius = max(0, cornerRadius - insetAmount)
        return Path(roundedRect: expanded, cornerRadius: radius, style: .continuous)
    }

    func inset(by amount: CGFloat) -> Self {
        var copy = self
        copy.insetAmount += amount
        return copy
    }
}

// MARK: - 侧边栏内容视图

private struct HistoryDrawerSidebar: View {
    @ObservedObject var model: AdvisorModel
    let onClose: () -> Void

    @State private var isSearching = false
    @State private var searchQuery = ""
    @FocusState private var searchFocused: Bool

    @State private var renamingConversation: StoredConversation?
    @State private var renameDraft = ""
    @State private var deletingConversation: StoredConversation?

    private enum TimeBucket: Int, CaseIterable, Identifiable {
        case today, yesterday, last7Days, last30Days, older

        var id: Int { rawValue }

        var title: String {
            switch self {
            case .today: String(localized: "今天")
            case .yesterday: String(localized: "昨天")
            case .last7Days: String(localized: "最近 7 天")
            case .last30Days: String(localized: "最近 30 天")
            case .older: String(localized: "更早")
            }
        }
    }

    private struct ConversationSection: Identifiable {
        let bucket: TimeBucket
        let items: [StoredConversation]
        var id: Int { bucket.id }
    }

    private var trimmedQuery: String {
        searchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var filteredConversations: [StoredConversation] {
        guard !trimmedQuery.isEmpty else { return model.conversations }
        return model.conversations.filter { conversation in
            if conversation.title.localizedCaseInsensitiveContains(trimmedQuery) {
                return true
            }
            return conversation.messages.contains {
                $0.content.localizedCaseInsensitiveContains(trimmedQuery)
            }
        }
    }

    private var pinnedConversations: [StoredConversation] {
        filteredConversations.filter { model.isPinned($0.id) }
    }

    private var chronologicalSections: [ConversationSection] {
        let unpinned = filteredConversations.filter { !model.isPinned($0.id) }
        let calendar = Calendar.current
        let now = Date()
        let startOfToday = calendar.startOfDay(for: now)
        let sevenDaysAgo = calendar.date(byAdding: .day, value: -7, to: startOfToday) ?? .distantPast
        let thirtyDaysAgo = calendar.date(byAdding: .day, value: -30, to: startOfToday) ?? .distantPast

        var grouped: [TimeBucket: [StoredConversation]] = [:]
        for item in unpinned {
            let bucket: TimeBucket
            if let date = AdvisorModel.parseISO8601(item.updatedAt) {
                if date >= startOfToday {
                    bucket = .today
                } else if calendar.isDateInYesterday(date) {
                    bucket = .yesterday
                } else if date >= sevenDaysAgo {
                    bucket = .last7Days
                } else if date >= thirtyDaysAgo {
                    bucket = .last30Days
                } else {
                    bucket = .older
                }
            } else {
                bucket = .older
            }
            grouped[bucket, default: []].append(item)
        }

        return TimeBucket.allCases.compactMap { bucket in
            guard let items = grouped[bucket], !items.isEmpty else { return nil }
            return ConversationSection(bucket: bucket, items: items)
        }
    }

    var body: some View {
        ZStack(alignment: .bottom) {
            VStack(spacing: 0) {
                headerBar
                    .padding(.leading, 20)
                    .padding(.trailing, 14)
                    .padding(.top, 2)
                    .padding(.bottom, 8)

                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        if filteredConversations.isEmpty {
                            emptyState
                        } else {
                            if !pinnedConversations.isEmpty {
                                sectionTitle(String(localized: "置顶"))
                                ForEach(pinnedConversations) { conversation in
                                    conversationRow(conversation, isPinnedSection: true)
                                }

                                if !chronologicalSections.isEmpty {
                                    Rectangle()
                                        .fill(AdvisorTheme.subtleBorder)
                                        .frame(height: 0.6)
                                        .padding(.horizontal, 16)
                                        .padding(.vertical, 10)
                                }
                            }

                            ForEach(chronologicalSections) { section in
                                sectionTitle(section.bucket.title)
                                ForEach(section.items) { conversation in
                                    conversationRow(conversation, isPinnedSection: false)
                                }
                            }
                        }
                    }
                    .padding(.top, 4)
                    .padding(.bottom, 92)
                }
                .scrollDismissesKeyboard(.interactively)
                .refreshable {
                    await model.sync()
                }
            }

            bottomFloatingBar
        }
        .onChange(of: model.isHistoryDrawerOpen) { _, open in
            if !open {
                isSearching = false
                searchQuery = ""
                searchFocused = false
            }
        }
        .alert("重命名对话", isPresented: Binding(
            get: { renamingConversation != nil },
            set: { if !$0 { renamingConversation = nil } }
        )) {
            TextField("对话标题", text: $renameDraft)
            Button("取消", role: .cancel) {
                renamingConversation = nil
            }
            Button("保存") {
                if let target = renamingConversation {
                    let draft = renameDraft
                    renamingConversation = nil
                    Task { await model.rename(target, to: draft) }
                }
            }
        }
        .alert("删除这条对话？", isPresented: Binding(
            get: { deletingConversation != nil },
            set: { if !$0 { deletingConversation = nil } }
        )) {
            Button("取消", role: .cancel) {
                deletingConversation = nil
            }
            Button("删除", role: .destructive) {
                if let target = deletingConversation {
                    deletingConversation = nil
                    Task { await model.delete(target) }
                }
            }
        } message: {
            if let target = deletingConversation {
                Text("「\(target.title.isEmpty ? "未命名对话" : target.title)」将被永久删除，无法恢复。")
            }
        }
    }

    // MARK: - 顶部标题与搜索

    private var headerBar: some View {
        HStack(spacing: 10) {
            if isSearching {
                HStack(spacing: 8) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(AdvisorTheme.tertiaryInk)

                    TextField("搜索历史对话", text: $searchQuery)
                        .font(.system(size: 15))
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .submitLabel(.search)
                        .focused($searchFocused)

                    if !searchQuery.isEmpty {
                        Button {
                            searchQuery = ""
                        } label: {
                            Image(systemName: "xmark.circle.fill")
                                .font(.system(size: 15))
                                .foregroundStyle(AdvisorTheme.tertiaryInk)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("清空搜索")
                    }
                }
                .padding(.horizontal, 12)
                .frame(height: 40)
                .background(AdvisorTheme.paper, in: Capsule())
                .overlay(Capsule().strokeBorder(AdvisorTheme.subtleBorder, lineWidth: 0.7))

                Button("取消") {
                    withAnimation(.snappy(duration: 0.22)) {
                        searchQuery = ""
                        isSearching = false
                        searchFocused = false
                    }
                }
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(AdvisorTheme.accentInk)
                .buttonStyle(.plain)
            } else {
                HStack(spacing: 7) {
                    Text("成长顾问")
                        .font(.system(size: 22, weight: .bold))
                        .foregroundStyle(AdvisorTheme.ink)
                        .lineLimit(1)

                    if !model.online {
                        Image(systemName: "wifi.slash")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(AdvisorTheme.tertiaryInk)
                            .accessibilityLabel("离线中")
                    }
                }

                Spacer(minLength: 8)

                Button {
                    withAnimation(.snappy(duration: 0.22)) {
                        isSearching = true
                    }
                    Task { @MainActor in
                        try? await Task.sleep(for: .milliseconds(60))
                        searchFocused = true
                    }
                } label: {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 16, weight: .medium))
                        .foregroundStyle(AdvisorTheme.ink)
                        .frame(width: 44, height: 44)
                        .floatingGlassCircle()
                }
                .buttonStyle(.plain)
                .accessibilityLabel("搜索历史对话")
            }
        }
        .frame(minHeight: 44)
    }

    // MARK: - 分组标题与单行

    private func sectionTitle(_ title: String) -> some View {
        Text(title)
            .font(.system(size: 13, weight: .semibold))
            .foregroundStyle(AdvisorTheme.secondaryInk)
            .padding(.horizontal, 20)
            .padding(.top, 12)
            .padding(.bottom, 6)
    }

    private func conversationRow(_ conversation: StoredConversation, isPinnedSection: Bool) -> some View {
        let isActive = model.activeID == conversation.id
        let isStreaming = conversation.messages.contains { $0.state == .streaming }
        let chatMode = ChatMode(rawValue: conversation.mode) ?? .chat
        let displayTitle = conversation.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            ? String(localized: "未命名对话")
            : conversation.title

        return Button {
            UISelectionFeedbackGenerator().selectionChanged()
            model.selectedTab = .chat
            onClose()
            Task { await model.open(conversation) }
        } label: {
            HStack(spacing: 10) {
                if isPinnedSection {
                    Image(systemName: "bubble.left")
                        .font(.system(size: 15, weight: .regular))
                        .foregroundStyle(isActive ? AdvisorTheme.accentInk : AdvisorTheme.secondaryInk)
                        .frame(width: 20)
                }

                Text(displayTitle)
                    .font(.system(size: 15.5, weight: isActive ? .semibold : .regular))
                    .foregroundStyle(isActive ? AdvisorTheme.accentInk : AdvisorTheme.ink)
                    .lineLimit(1)
                    .truncationMode(.tail)

                Spacer(minLength: 6)

                if isStreaming {
                    Circle()
                        .fill(AdvisorTheme.accent)
                        .frame(width: 7, height: 7)
                        .accessibilityLabel("回复生成中")
                } else if conversation.isLocal {
                    Image(systemName: "icloud.and.arrow.up")
                        .font(.system(size: 12))
                        .foregroundStyle(AdvisorTheme.tertiaryInk)
                        .accessibilityLabel("等待上传")
                } else if chatMode != .chat {
                    Text(chatMode.shortLabel)
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(AdvisorTheme.tertiaryInk)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(AdvisorTheme.chipFill, in: Capsule())
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 11)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                RoundedRectangle(cornerRadius: 12, style: .continuous)
                    .fill(isActive ? AdvisorTheme.drawerSelectionFill : Color.clear)
            )
            .contentShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 8)
        .contextMenu {
            Button {
                UIImpactFeedbackGenerator(style: .light).impactOccurred()
                model.togglePin(conversation)
            } label: {
                Label(
                    model.isPinned(conversation.id) ? "取消置顶" : "置顶对话",
                    systemImage: model.isPinned(conversation.id) ? "pin.slash" : "pin"
                )
            }

            Button {
                renameDraft = conversation.title
                renamingConversation = conversation
            } label: {
                Label("重命名", systemImage: "pencil")
            }
            .disabled(!conversation.isLocal && !model.online)

            Divider()

            Button(role: .destructive) {
                deletingConversation = conversation
            } label: {
                Label("删除", systemImage: "trash")
            }
            .disabled(!conversation.isLocal && !model.online)
        }
    }

    // MARK: - 空状态

    private var emptyState: some View {
        VStack(spacing: 10) {
            if trimmedQuery.isEmpty {
                XiaosiMascot(size: 58, floating: false)
                Text("还没有历史对话")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(AdvisorTheme.ink)
                Text("和顾问聊过的内容会自动归档在这里")
                    .font(.footnote)
                    .foregroundStyle(AdvisorTheme.secondaryInk)
                    .multilineTextAlignment(.center)
            } else {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 26, weight: .regular))
                    .foregroundStyle(AdvisorTheme.tertiaryInk)
                    .padding(.bottom, 2)
                Text("没有找到「\(trimmedQuery)」")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(AdvisorTheme.ink)
                Text("换个关键词试试")
                    .font(.footnote)
                    .foregroundStyle(AdvisorTheme.secondaryInk)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 24)
        .padding(.top, 72)
    }

    // MARK: - 底部悬浮栏（新对话胶囊 + 个人头像按钮）

    private var bottomFloatingBar: some View {
        ZStack(alignment: .bottom) {
            LinearGradient(
                colors: [
                    AdvisorTheme.drawerSurface.opacity(0),
                    AdvisorTheme.drawerSurface.opacity(0.88),
                    AdvisorTheme.drawerSurface,
                ],
                startPoint: .top,
                endPoint: .bottom
            )
            .frame(height: 92)
            .allowsHitTesting(false)
            .ignoresSafeArea(edges: .bottom)

            HStack(spacing: 12) {
                Button {
                    UIImpactFeedbackGenerator(style: .light).impactOccurred()
                    model.selectedTab = .chat
                    model.newConversation()
                    onClose()
                } label: {
                    HStack(spacing: 7) {
                        Image(systemName: "square.and.pencil")
                            .font(.system(size: 15, weight: .semibold))
                        Text("新对话")
                            .font(.system(size: 15.5, weight: .semibold))
                    }
                    .foregroundStyle(AdvisorTheme.onAccent)
                    .padding(.horizontal, 18)
                    .frame(height: 44)
                    .background(AdvisorTheme.accent, in: Capsule())
                    .shadow(color: AdvisorTheme.accent.opacity(0.22), radius: 10, y: 4)
                }
                .buttonStyle(.plain)
                .disabled(model.isReplying)
                .opacity(model.isReplying ? 0.55 : 1)
                .accessibilityLabel("发起新对话")

                Spacer(minLength: 8)

                Button {
                    UIImpactFeedbackGenerator(style: .light).impactOccurred()
                    onClose()
                    model.selectedTab = .settings
                } label: {
                    ZStack {
                        Circle()
                            .fill(AdvisorTheme.secondaryInk.opacity(0.75))
                            .frame(width: 30, height: 30)

                        if model.accountInitials.isEmpty {
                            Image(systemName: "person.fill")
                                .font(.system(size: 13, weight: .semibold))
                                .foregroundStyle(.white)
                        } else {
                            Text(model.accountInitials)
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(.white)
                        }
                    }
                    .frame(width: 44, height: 44)
                    .floatingGlassCircle()
                }
                .buttonStyle(.plain)
                .accessibilityLabel("账号与设置")
            }
            .padding(.horizontal, 16)
            .padding(.bottom, 12)
        }
    }
}

// MARK: - UIKit 方向锁定平滑拖拽手势宿主

/// 在根 `UIViewController.view` 上挂载单个带方向锁定的 `UIPanGestureRecognizer`：
/// - 竖向滑动立即让位给 `ScrollView`，零延迟不卡顿；
/// - 横向滑出抽屉时屏蔽 `ScrollView` 同步斜向滚动；
/// - 自动避让底部原生 Tab Bar 滑选区、已聚焦 `UITextView` 选词光标、横向滚动代码块及任何已弹出的 Sheet/Alert。
private struct DrawerPanGestureHost: UIViewRepresentable {
    var isDrawerOpen: Bool
    var canOpenFromClosed: Bool
    var drawerWidth: CGFloat
    var onBegin: () -> Void
    var onChange: (CGFloat) -> Void
    var onEnd: (CGFloat, CGFloat) -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(self)
    }

    func makeUIView(context: Context) -> AnchorView {
        let view = AnchorView()
        view.backgroundColor = .clear
        view.isUserInteractionEnabled = false
        view.onAttachToWindow = { [weak coordinator = context.coordinator] anchor in
            coordinator?.attachIfNeeded(from: anchor)
        }
        view.onDetachFromWindow = { [weak coordinator = context.coordinator] in
            coordinator?.detach()
        }
        return view
    }

    func updateUIView(_ uiView: AnchorView, context: Context) {
        context.coordinator.parent = self
        if uiView.window != nil {
            context.coordinator.attachIfNeeded(from: uiView)
        }
    }

    static func dismantleUIView(_ uiView: AnchorView, coordinator: Coordinator) {
        coordinator.detach()
    }

    final class AnchorView: UIView {
        var onAttachToWindow: ((AnchorView) -> Void)?
        var onDetachFromWindow: (() -> Void)?

        override func didMoveToWindow() {
            super.didMoveToWindow()
            if window != nil {
                onAttachToWindow?(self)
            } else {
                onDetachFromWindow?()
            }
        }
    }

    @MainActor
    final class Coordinator: NSObject, UIGestureRecognizerDelegate {
        var parent: DrawerPanGestureHost
        private weak var attachedView: UIView?
        private weak var enclosingVC: UIViewController?
        private var panRecognizer: UIPanGestureRecognizer?
        private var dragStartProgress: CGFloat = 0

        init(_ parent: DrawerPanGestureHost) {
            self.parent = parent
        }

        func attachIfNeeded(from anchor: UIView) {
            guard let vc = findEnclosingViewController(from: anchor) ?? anchor.window?.rootViewController,
                  let targetView = vc.view else { return }
            if attachedView === targetView, panRecognizer != nil {
                return
            }
            detach()
            let pan = UIPanGestureRecognizer(target: self, action: #selector(handlePan(_:)))
            pan.delegate = self
            pan.maximumNumberOfTouches = 1
            pan.cancelsTouchesInView = true
            targetView.addGestureRecognizer(pan)
            attachedView = targetView
            enclosingVC = vc
            panRecognizer = pan
        }

        func detach() {
            if let pan = panRecognizer, let view = attachedView {
                view.removeGestureRecognizer(pan)
            }
            panRecognizer = nil
            attachedView = nil
            enclosingVC = nil
        }

        private func findEnclosingViewController(from view: UIView) -> UIViewController? {
            var responder: UIResponder? = view
            while let next = responder?.next {
                if let vc = next as? UIViewController {
                    return vc
                }
                responder = next
            }
            return nil
        }

        private func hasPresentedModal() -> Bool {
            var cursor = enclosingVC
            while let vc = cursor {
                if vc.presentedViewController != nil {
                    return true
                }
                cursor = vc.parent
            }
            return false
        }

        private func hasAncestor(_ view: UIView, matching predicate: (UIView) -> Bool) -> Bool {
            var current: UIView? = view
            while let node = current {
                if predicate(node) { return true }
                current = node.superview
            }
            return false
        }

        private func nearestHorizontalScrollView(from view: UIView) -> UIScrollView? {
            var current: UIView? = view
            while let node = current {
                if let sv = node as? UIScrollView,
                   sv.isScrollEnabled,
                   sv.contentSize.width > sv.bounds.width + 2 {
                    return sv
                }
                current = node.superview
            }
            return nil
        }

        // MARK: - UIGestureRecognizerDelegate

        func gestureRecognizerShouldBegin(_ gestureRecognizer: UIGestureRecognizer) -> Bool {
            guard let pan = gestureRecognizer as? UIPanGestureRecognizer,
                  let hostView = attachedView,
                  !hasPresentedModal() else {
                return false
            }

            let velocity = pan.velocity(in: hostView)
            // 必须有明确的横向拖动意图
            guard abs(velocity.x) > 15, abs(velocity.x) > abs(velocity.y) * 1.15 else {
                return false
            }

            if parent.isDrawerOpen {
                // 抽屉已展开时，向左滑即可关闭（避免抢占已聚焦搜索框内的光标拖动）
                guard velocity.x < 0 else { return false }
                let location = pan.location(in: hostView)
                if let hitView = hostView.hitTest(location, with: nil),
                   hasAncestor(hitView, matching: { $0 is UITextField && $0.isFirstResponder }) {
                    return false
                }
                return true
            } else {
                // 抽屉关闭时，仅在对话页响应向右滑出
                guard parent.canOpenFromClosed, velocity.x > 0 else {
                    return false
                }

                let location = pan.location(in: hostView)

                // 避开底部 Tab Bar（保护 iOS 26+ 液态玻璃底栏横向滑切标签页手势）
                if location.y > hostView.bounds.height - hostView.safeAreaInsets.bottom - 66 {
                    return false
                }

                if let hitView = hostView.hitTest(location, with: nil) {
                    if hasAncestor(hitView, matching: { node in
                        node is UITabBar
                            || node is UISlider
                            || node is UISwitch
                            || (node is UITextView && node.isFirstResponder)
                    }) {
                        return false
                    }

                    // 横向滚动容器（如长代码块、引用胶囊条）未回到最左侧时优先滚动自身
                    if let horizontalScroll = nearestHorizontalScrollView(from: hitView) {
                        let leftEdge = -horizontalScroll.adjustedContentInset.left
                        if horizontalScroll.contentOffset.x > leftEdge + 2 {
                            return false
                        }
                    }
                }

                return true
            }
        }

        func gestureRecognizer(
            _ gestureRecognizer: UIGestureRecognizer,
            shouldBeRequiredToFailBy otherGestureRecognizer: UIGestureRecognizer
        ) -> Bool {
            guard parent.isDrawerOpen || parent.canOpenFromClosed, !hasPresentedModal() else {
                return false
            }
            if otherGestureRecognizer is UIScreenEdgePanGestureRecognizer {
                return false
            }
            if otherGestureRecognizer is UIPanGestureRecognizer,
               otherGestureRecognizer.view is UIScrollView {
                return true
            }
            return false
        }

        // MARK: - Pan Action

        @objc private func handlePan(_ pan: UIPanGestureRecognizer) {
            guard let hostView = attachedView else { return }
            let width = max(parent.drawerWidth, 1)
            let translationX = pan.translation(in: hostView).x

            switch pan.state {
            case .began:
                dragStartProgress = parent.isDrawerOpen ? 1 : 0
                parent.onBegin()
                let raw = dragStartProgress + translationX / width
                parent.onChange(min(max(raw, 0), 1))
            case .changed:
                let raw = dragStartProgress + translationX / width
                parent.onChange(min(max(raw, 0), 1))
            case .ended, .cancelled, .failed:
                let raw = dragStartProgress + translationX / width
                let clamped = min(max(raw, 0), 1)
                let velocityX = pan.state == .ended ? pan.velocity(in: hostView).x : 0
                parent.onEnd(clamped, velocityX)
            default:
                break
            }
        }
    }
}
