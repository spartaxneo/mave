# PRD: Murmur Ultimate Dictation (Wispr Flow + Handy + Native Speed)

## Objective
Transform Murmur into the ultimate speech-to-text dictation application by combining:
1. **Wispr Flow's superpowers**: Smart context-aware LLM cleanup, self-correction handling, and Voice Command Mode (editing selected text).
2. **Handy's flexibility**: Privacy-first offline operation, multi-model support, transcription history & search.
3. **Murmur's native performance**: Zero-overhead Swift 6 / SwiftUI macOS architecture, Apple Silicon Neural Engine acceleration, focus-safe floating HUD, and 1980s field recorder design system.

---

## Acceptance Criteria & Requirements

### Module 1: Voice Command Mode ("Wispr Flow" feature)
- [x] **1.1 Accessibility Selection Reader**: Read highlighted text from any focused application using `AXUIElement` (`kAXSelectedTextAttribute`).
- [x] **1.2 Command Mode Hotkey & State**: Introduce a dedicated hotkey trigger or modifier combination (e.g. `fn` or `Right ⌘`) for Command Mode.
- [x] **1.3 Command Execution**: Take the selected text + spoken command (e.g., "make this bullet points", "fix grammar", "translate to Spanish") and transform it via LLM.
- [x] **1.4 In-Place Replacement**: Replace the selected text directly in the active app using AX or pasteboard injection.

### Module 2: Multi-Tier Smart Cleanup Pipeline
- [x] **2.1 Pluggable LLM Formatters**:
  - `FoundationModelFormatter` (Apple Intelligence on-device).
  - `OpenAICompatibleFormatter`: Local LLM (Ollama, llama.cpp, LocalAI) or Cloud (Groq, OpenAI, Claude) with user API key / custom endpoint.
  - `RuleBasedFormatter`: Deterministic zero-latency fallback.
- [x] **2.2 Settings Configuration**: Settings UI to select cleanup mode (Rule-based, Apple Foundation Models, Local/Cloud LLM endpoint) with endpoint URL, model name, and API key fields.

### Module 3: Transcription History & Searchable Log
- [x] **3.1 Persistent Storage**: Store completed dictations (timestamp, audio duration, raw transcript, formatted text, engine used, mode) locally in JSONL.
- [x] **3.2 UI History View**: Integrated in the Main Window with search, filtering, and one-click copy.

### Module 4: First-Run Permissions & Onboarding Helper
- [x] **4.1 Permissions Status HUD / Window**: Clear visual verification for Accessibility and Microphone permissions with direct deep-links to System Settings in MainWindow.
- [x] **4.2 Graceful Recovery**: Re-checking and auto-arming the event tap once permissions are granted without restarting the app.

### Module 5: Verification & Safety Gates
- [x] **5.1 Test Vectors**: All tests in `Tests/MurmurDictionaryTests` and `shared/dictionary-test-vectors.json` continue to pass.
- [x] **5.2 Swift 6 Strict Concurrency**: Compiles cleanly with zero concurrency warnings under Swift 6.
- [x] **5.3 Focus Invariance**: The HUD panel remains non-activating (`canBecomeKey == false`) and never steals focus.
