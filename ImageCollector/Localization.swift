import Foundation

enum L10n {
    static func string(_ key: String, bundle: Bundle = .main) -> String {
        NSLocalizedString(key, bundle: bundle, comment: "")
    }

    static func format(_ key: String, bundle: Bundle = .main, _ arguments: CVarArg...) -> String {
        String(format: string(key, bundle: bundle), locale: Locale.current, arguments: arguments)
    }
}
