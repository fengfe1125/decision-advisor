import AppKit
import Foundation

/// 界面语言偏好。中文是源语言（字符串键即中文原文），英文译文在 Resources/Localizable.xcstrings。
/// 切换后写入 AppleLanguages，重启 App 生效。
enum AppLanguage: String, CaseIterable, Identifiable, Sendable {
    case system
    case chinese = "zh-Hans"
    case english = "en"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .system: return String(localized: "跟随系统")
        case .chinese: return "简体中文"
        case .english: return "English"
        }
    }

    private static let storageKey = "AppLanguageOverride"

    /// 用户在 App 内选择的语言（默认跟随系统）。
    static var preferred: AppLanguage {
        get { AppLanguage(rawValue: UserDefaults.standard.string(forKey: storageKey) ?? "") ?? .system }
        set {
            UserDefaults.standard.set(newValue.rawValue, forKey: storageKey)
            if newValue == .system {
                UserDefaults.standard.removeObject(forKey: "AppleLanguages")
            } else {
                UserDefaults.standard.set([newValue.rawValue], forKey: "AppleLanguages")
            }
        }
    }

    /// 本次启动实际生效的界面语言代码（zh-Hans / en）。
    static var active: String { Bundle.main.preferredLocalizations.first ?? "zh-Hans" }

    static var isChineseUI: Bool { active.hasPrefix("zh") }

    /// 与界面语言一致的日期/数字格式。
    static var locale: Locale { Locale(identifier: isChineseUI ? "zh_CN" : "en_US") }

    /// 重新启动 App 让语言切换生效。
    @MainActor
    static func relaunch() {
        let config = NSWorkspace.OpenConfiguration()
        config.createsNewApplicationInstance = true
        NSWorkspace.shared.openApplication(at: Bundle.main.bundleURL, configuration: config) { _, _ in
            Task { @MainActor in NSApp.terminate(nil) }
        }
    }
}

/// 翻译服务器返回的固定中文标签（记忆分类、核心档案槽位、顾问风格等）。
/// 只对已收录进字符串表的文案生效，其余原样返回。
func L(_ serverText: String) -> String {
    Bundle.main.localizedString(forKey: serverText, value: serverText, table: nil)
}
