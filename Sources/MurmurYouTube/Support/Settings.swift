import Foundation
import Observation

/// Which speech engine transcribes an utterance.
enum SpeechEngineChoice: String, CaseIterable, Sendable {
    case apple
    case parakeet

    var displayName: String {
        switch self {
        case .apple: "Apple (streaming)"
        case .parakeet: "Parakeet (batch)"
        }
    }

    /// Apple shows text while you talk; Parakeet only resolves on release.
    var showsLiveText: Bool { self == .apple }
}

/// Which cleanup engine formats and post-processes transcripts.
enum CleanupTier: String, CaseIterable, Sendable {
    case ruleBased
    case appleFoundation
    case customLLM

    var displayName: String {
        switch self {
        case .ruleBased: "Rules"
        case .appleFoundation: "Apple Intelligence"
        case .customLLM: "Ollama / Cloud LLM"
        }
    }
}

@MainActor
@Observable
final class Settings {
    static let shared = Settings()

    var pushToTalkKey: PushToTalkKey {
        didSet { defaults.set(pushToTalkKey.rawValue, forKey: Keys.pushToTalkKey) }
    }

    var commandModeKey: PushToTalkKey? {
        didSet { defaults.set(commandModeKey?.rawValue, forKey: Keys.commandModeKey) }
    }

    var engine: SpeechEngineChoice {
        didSet { defaults.set(engine.rawValue, forKey: Keys.engine) }
    }

    var cleanupTier: CleanupTier {
        didSet { defaults.set(cleanupTier.rawValue, forKey: Keys.cleanupTier) }
    }

    var customLLMEndpoint: String {
        didSet { defaults.set(customLLMEndpoint, forKey: Keys.customLLMEndpoint) }
    }

    var customLLMKey: String {
        didSet { defaults.set(customLLMKey, forKey: Keys.customLLMKey) }
    }

    var customLLMModel: String {
        didSet { defaults.set(customLLMModel, forKey: Keys.customLLMModel) }
    }

    /// Run every engine on each recording and show them side by side, instead of
    /// transcribing with one. Nothing is typed into the focused app in this mode.
    var compareMode: Bool {
        didSet { defaults.set(compareMode, forKey: Keys.compareMode) }
    }

    /// Run the cleanup pass before injecting. Off = raw engine output.
    var cleanupEnabled: Bool {
        didSet { defaults.set(cleanupEnabled, forKey: Keys.cleanupEnabled) }
    }

    /// Kept for compatibility.
    var smartCleanup: Bool {
        get { cleanupTier == .appleFoundation || cleanupTier == .customLLM }
        set { cleanupTier = newValue ? .appleFoundation : .ruleBased }
    }

    /// Play a short tick when capture starts and stops.
    var soundEnabled: Bool {
        didSet { defaults.set(soundEnabled, forKey: Keys.soundEnabled) }
    }

    private let defaults = UserDefaults.standard

    private enum Keys {
        static let pushToTalkKey = "pushToTalkKey"
        static let commandModeKey = "commandModeKey"
        static let cleanupEnabled = "cleanupEnabled"
        static let cleanupTier = "cleanupTier"
        static let customLLMEndpoint = "customLLMEndpoint"
        static let customLLMKey = "customLLMKey"
        static let customLLMModel = "customLLMModel"
        static let soundEnabled = "soundEnabled"
        static let engine = "engine"
        static let smartCleanup = "smartCleanup"
        static let compareMode = "compareMode"
    }

    private init() {
        let raw = defaults.string(forKey: Keys.pushToTalkKey) ?? PushToTalkKey.rightOption.rawValue
        pushToTalkKey = PushToTalkKey(rawValue: raw) ?? .rightOption

        let cmdRaw = defaults.string(forKey: Keys.commandModeKey)
        commandModeKey = cmdRaw != nil ? PushToTalkKey(rawValue: cmdRaw!) : .fn

        // Apple by default: no download, no dependency, live text while speaking.
        engine = SpeechEngineChoice(rawValue: defaults.string(forKey: Keys.engine) ?? "") ?? .apple
        cleanupEnabled = defaults.object(forKey: Keys.cleanupEnabled) as? Bool ?? true

        if let tierRaw = defaults.string(forKey: Keys.cleanupTier), let tier = CleanupTier(rawValue: tierRaw) {
            cleanupTier = tier
        } else if let legacySmart = defaults.object(forKey: Keys.smartCleanup) as? Bool, legacySmart {
            cleanupTier = .appleFoundation
        } else {
            cleanupTier = .ruleBased
        }

        customLLMEndpoint = defaults.string(forKey: Keys.customLLMEndpoint) ?? "http://localhost:11434/v1"
        customLLMKey = defaults.string(forKey: Keys.customLLMKey) ?? ""
        customLLMModel = defaults.string(forKey: Keys.customLLMModel) ?? "llama3.2"

        compareMode = defaults.object(forKey: Keys.compareMode) as? Bool ?? false
        soundEnabled = defaults.object(forKey: Keys.soundEnabled) as? Bool ?? true
    }
}
