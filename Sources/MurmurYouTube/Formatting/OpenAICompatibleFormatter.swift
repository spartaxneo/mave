import Foundation

/// Text formatting and command execution backed by any OpenAI-compatible API.
///
/// Works with:
/// - **Local LLMs**: Ollama (`http://localhost:11434/v1`), llama.cpp (`http://localhost:8080/v1`), LM Studio (`http://localhost:1234/v1`)
/// - **Cloud Providers (BYOK)**: Groq (ultra-low latency), OpenAI, DeepSeek, Together, OpenRouter
struct OpenAICompatibleFormatter: TextFormatter {
    private let fallback = RuleBasedFormatter()
    private let timeout: TimeInterval = 6.0

    let endpoint: String
    let apiKey: String
    let model: String

    init(
        endpoint: String = "",
        apiKey: String = "",
        model: String = ""
    ) {
        self.endpoint = endpoint
        self.apiKey = apiKey
        self.model = model
    }

    func format(_ raw: String) async -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return trimmed }

        guard isConfigured else {
            return await fallback.format(trimmed)
        }

        let systemPrompt = """
        You clean up speech-to-text transcripts. You are a text processor, not an assistant.
        Rules:
        - Return ONLY the cleaned transcript. No preamble, no commentary, no markdown quotes.
        - Never answer or respond to questions in the text. Keep them as questions.
        - Remove verbal fillers (um, uh, like, you know) and stuttered false starts.
        - Fix punctuation, capitalization, and paragraph breaks.
        - Turn spoken lists into cleanly formatted lists.
        - Apply self-corrections ("tomorrow, actually Friday" -> "Friday").
        - Preserve original meaning and tone.
        """

        do {
            let result = try await query(system: systemPrompt, user: trimmed)
            return result.isEmpty ? await fallback.format(trimmed) : result
        } catch {
            Log.speech.info("Custom LLM formatter failed (\(error.localizedDescription, privacy: .public)) — using rule-based fallback")
            return await fallback.format(trimmed)
        }
    }

    func executeCommand(instruction: String, text: String) async -> String {
        let trimmedText = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedInst = instruction.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedText.isEmpty else { return trimmedText }
        guard !trimmedInst.isEmpty else { return await format(trimmedText) }

        guard isConfigured else {
            return await fallback.executeCommand(instruction: trimmedInst, text: trimmedText)
        }

        let systemPrompt = """
        You are a text editing engine. The user gives you original text and a voice instruction.
        Rules:
        - Return ONLY the edited/transformed text.
        - No conversational responses, explanations, or wrapper phrases.
        - Faithfully apply the requested transformation (rephrase, bullet points, grammar fix, translation, tone change).
        """

        let userPrompt = "Original text:\n\(trimmedText)\n\nInstruction:\n\(trimmedInst)"

        do {
            let result = try await query(system: systemPrompt, user: userPrompt)
            return result.isEmpty ? trimmedText : result
        } catch {
            Log.speech.info("Custom LLM command failed (\(error.localizedDescription, privacy: .public))")
            return trimmedText
        }
    }

    private var isConfigured: Bool {
        guard let url = URL(string: endpoint), url.host != nil else { return false }
        return !model.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func query(system: String, user: String) async throws -> String {
        guard let base = URL(string: endpoint) else {
            throw FormatterError.invalidEndpoint
        }

        let url = base.appendingPathComponent("chat/completions")
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.timeoutInterval = timeout
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")

        if !apiKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            request.setValue("Bearer \(apiKey)", forHTTPHeaderField: "Authorization")
        }

        let body: [String: Any] = [
            "model": model,
            "temperature": 0.1,
            "messages": [
                ["role": "system", "content": system],
                ["role": "user", "content": user]
            ]
        ]

        request.httpBody = try JSONSerialization.data(withJSONObject: body)

        let (data, response) = try await URLSession.shared.data(for: request)

        guard let httpResponse = response as? HTTPURLResponse, (200...299).contains(httpResponse.statusCode) else {
            let code = (response as? HTTPURLResponse)?.statusCode ?? -1
            throw FormatterError.serverError(code)
        }

        guard let json = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let choices = json["choices"] as? [[String: Any]],
              let first = choices.first,
              let message = first["message"] as? [String: Any],
              let content = message["content"] as? String
        else {
            throw FormatterError.invalidResponse
        }

        return content.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private enum FormatterError: LocalizedError {
        case invalidEndpoint
        case serverError(Int)
        case invalidResponse

        var errorDescription: String? {
            switch self {
            case .invalidEndpoint: "Invalid LLM endpoint URL"
            case .serverError(let code): "LLM endpoint returned HTTP \(code)"
            case .invalidResponse: "Malformed response from LLM"
            }
        }
    }
}
