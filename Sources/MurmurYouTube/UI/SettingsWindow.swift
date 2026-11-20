import SwiftUI

/// Settings — hotkey, command key, model, and cleanup tier.
struct SettingsWindow: View {
    @Bindable var controller: DictationController
    @State private var settings = Settings.shared

    var body: some View {
        ZStack {
            DS.Color.chassis.ignoresSafeArea()

            ScrollView {
                VStack(alignment: .leading, spacing: DS.Space.wide) {
                    panel(label: "Push to talk") {
                        HStack(spacing: DS.Space.snug) {
                            ForEach(PushToTalkKey.allCases, id: \.self) { key in
                                TransportKey(
                                    title: key.displayName,
                                    isEngaged: settings.pushToTalkKey == key,
                                    engagedColor: DS.Color.ink
                                ) {
                                    settings.pushToTalkKey = key
                                    controller.reloadHotkey()
                                }
                                .background {
                                    if settings.pushToTalkKey == key {
                                        RoundedRectangle(cornerRadius: DS.Radius.control)
                                            .fill(DS.Color.selection)
                                    }
                                }
                            }
                        }
                        note("Hold this key anywhere to dictate. Audio is transcribed and inserted at cursor.")
                    }

                    panel(label: "Voice Command Mode (Wispr Flow style)") {
                        HStack(spacing: DS.Space.snug) {
                            ForEach(PushToTalkKey.allCases, id: \.self) { key in
                                TransportKey(
                                    title: key.displayName,
                                    isEngaged: settings.commandModeKey == key,
                                    engagedColor: DS.Color.ink
                                ) {
                                    settings.commandModeKey = key
                                    controller.reloadHotkey()
                                }
                                .background {
                                    if settings.commandModeKey == key {
                                        RoundedRectangle(cornerRadius: DS.Radius.control)
                                            .fill(DS.Color.selection)
                                    }
                                }
                            }
                        }
                        note("Highlight text in any application and hold this key to speak an instruction (e.g. \"make formal\", \"fix typos\", \"format as bullets\"). The selection will be replaced in-place.")
                    }

                    panel(label: "Speech Engine") {
                        HStack(spacing: DS.Space.snug) {
                            ForEach(SpeechEngineChoice.allCases, id: \.self) { choice in
                                TransportKey(
                                    title: choice == .apple ? "Apple" : "Parakeet",
                                    isEngaged: settings.engine == choice,
                                    engagedColor: DS.Color.ink
                                ) {
                                    settings.engine = choice
                                }
                                .background {
                                    if settings.engine == choice {
                                        RoundedRectangle(cornerRadius: DS.Radius.control)
                                            .fill(DS.Color.selection)
                                    }
                                }
                            }
                        }
                        note(settings.engine == .apple
                            ? "Apple's on-device transcriber. Streams text while you speak; no download."
                            : "Parakeet on the Neural Engine. Resolves on release; ~470 MB model.")
                    }

                    panel(label: "Cleanup & Transformation Tier") {
                        Toggle(isOn: $settings.cleanupEnabled) {
                            Silkscreen(text: "Clean up transcripts")
                        }
                        .toggleStyle(.switch)

                        if settings.cleanupEnabled {
                            HStack(spacing: DS.Space.snug) {
                                ForEach(CleanupTier.allCases, id: \.self) { tier in
                                    TransportKey(
                                        title: tier.displayName,
                                        isEngaged: settings.cleanupTier == tier,
                                        engagedColor: DS.Color.ink
                                    ) {
                                        settings.cleanupTier = tier
                                    }
                                    .background {
                                        if settings.cleanupTier == tier {
                                            RoundedRectangle(cornerRadius: DS.Radius.control)
                                                .fill(DS.Color.selection)
                                        }
                                    }
                                }
                            }

                            if settings.cleanupTier == .customLLM {
                                VStack(alignment: .leading, spacing: DS.Space.snug) {
                                    Silkscreen(text: "Endpoint URL")
                                    TextField("http://localhost:11434/v1", text: $settings.customLLMEndpoint)
                                        .textFieldStyle(.roundedBorder)
                                        .font(DS.Font.body)

                                    Silkscreen(text: "Model Name")
                                    TextField("llama3.2 or gpt-4o-mini", text: $settings.customLLMModel)
                                        .textFieldStyle(.roundedBorder)
                                        .font(DS.Font.body)

                                    Silkscreen(text: "API Key (optional)")
                                    SecureField("Bearer token / API key", text: $settings.customLLMKey)
                                        .textFieldStyle(.roundedBorder)
                                        .font(DS.Font.body)
                                }
                                .padding(.top, DS.Space.tight)
                            }
                        }

                        note("Cleans filler words, fixes punctuation, and powers Voice Command transformations. The dictionary's corrections run on all text.")
                    }
                }
                .padding(DS.Space.panel)
            }
        }
        .frame(width: 580, height: 620)
    }

    private func panel<Content: View>(
        label: String,
        @ViewBuilder content: () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: DS.Space.base) {
            Silkscreen(text: label, large: true)
            content()
        }
        .padding(DS.Space.roomy)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(BrushedPanel())
    }

    private func note(_ text: String) -> some View {
        Text(text)
            .font(DS.Font.label)
            .foregroundStyle(DS.Color.inkSecondary)
            .fixedSize(horizontal: false, vertical: true)
    }
}
