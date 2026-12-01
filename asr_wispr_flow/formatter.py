import re
from typing import List, Tuple

HALLUCINATIONS = [
    r"thank you for watching.*",
    r"thanks for watching.*",
    r"please subscribe.*",
    r"like and subscribe.*",
    r"subtitles by.*",
    r"translated by.*",
    r"captioned by.*",
    r"amara\.org.*",
    r"watching\!",
    r"bye\!",
    r"see you next time.*",
    r"you\.",
    r"thank you\.",
]

FILLER_WORDS = [
    r"\b(um|uh|erm|er|umm|uhh)\b",
    r"\b(like|you know|sort of|kind of|i mean|basically)\b(?=\s*,|\s+[a-z])",
]

# Adopted from OpenWhispr: self-corrections
SELF_CORRECTIONS = [
    r".*?\b(?:no wait|wait no|actually wait)\s+(.*)",
    r".*?\b(?:i meant|i mean to say)\s+(.*)",
]

VOICE_COMMANDS = [
    (r"\b(new paragraph|next paragraph)\b", "\n\n"),
    (r"\b(new line|newline|next line)\b", "\n"),
    (r"\b(full stop|period)\b", "."),
    (r"\b(comma)\b", ","),
    (r"\b(question mark)\b", "?"),
    (r"\b(exclamation mark|exclamation point)\b", "!"),
    (r"\b(colon)\b", ":"),
    (r"\b(semicolon)\b", ";"),
    (r"\b(open quote|start quote)\b", '"'),
    (r"\b(close quote|end quote)\b", '"'),
    (r"\b(open paren|open parenthesis)\b", "("),
    (r"\b(close paren|close parenthesis)\b", ")"),
    (r"\b(bullet point|bullet)\b", "\n• "),
]

class WisprFormatter:
    """
    Implements Wispr Flow's formatting engine:
    - Voice commands parsing ("new line", "period", "bullet point")
    - Verbal disfluency / filler word removal ("um", "uh", "you know")
    - Self-correction trimming ("no wait Friday" -> "Friday")
    - Stutter / repeated word elimination ("the the" -> "the")
    - Custom vocabulary boosting
    - Style formatting: Clean, Casual, Verbatim, Professional, Bullet Points, Code
    - Hallucination filtering
    """

    @staticmethod
    def is_hallucination(text: str) -> bool:
        t_clean = text.strip().lower()
        if not t_clean:
            return True
        for pattern in HALLUCINATIONS:
            if re.fullmatch(pattern, t_clean, re.IGNORECASE):
                return True
        words = t_clean.split()
        if len(words) >= 4 and len(set(words)) == 1:
            return True
        return False

    @staticmethod
    def apply_voice_commands(text: str) -> Tuple[str, bool]:
        """
        Processes voice commands. Returns (transformed_text, is_scratch_that)
        """
        # Scratch that / delete that
        if re.search(r"\b(scratch that|delete that|cancel that)\b", text, re.IGNORECASE):
            return ("", True)

        # Self-corrections (OpenWhispr pattern)
        for pattern in SELF_CORRECTIONS:
            m = re.match(pattern, text, flags=re.IGNORECASE)
            if m:
                text = m.group(1).strip()

        formatted = text
        for pattern, replacement in VOICE_COMMANDS:
            formatted = re.sub(pattern, replacement, formatted, flags=re.IGNORECASE)

        # Fix spacing around punctuation added by commands
        formatted = re.sub(r"\s+([.,!?:;])", r"\1", formatted)
        formatted = re.sub(r"([.,!?:;])([^\s0-9])", r"\1 \2", formatted)
        return (formatted.strip(), False)

    @classmethod
    def format_text(
        cls,
        text: str,
        style: str = "clean",
        custom_words: List[str] = None
    ) -> str:
        """
        Formats text according to Wispr Flow style:
        - clean: Removes fillers, fixes punctuation, natural flow
        - casual: Everyday contractions, friendly, light punctuation
        - verbatim: Raw exact words including fillers
        - professional: Polished formal structure
        - bullets: Markdown bullet points
        - code: Code keywords & casing (snake_case, camelCase)
        """
        if not text or cls.is_hallucination(text):
            return ""

        # Step 1: Voice Commands & Self-Corrections
        text, is_scratch = cls.apply_voice_commands(text)
        if is_scratch or not text:
            return ""

        # Step 2: Custom Vocabulary Exact-Case Injection
        if custom_words:
            for word in custom_words:
                w_stripped = word.strip()
                if w_stripped:
                    pattern = re.compile(rf"\b{re.escape(w_stripped)}\b", re.IGNORECASE)
                    text = pattern.sub(w_stripped, text)

        # Step 3: Apply Style
        if style == "verbatim":
            return text

        if style in ["clean", "casual", "professional", "bullets"]:
            # Remove filler words
            for pattern in FILLER_WORDS:
                text = re.sub(pattern, "", text, flags=re.IGNORECASE)

            # Eliminate repeated words (e.g. "I I think", "the the")
            text = re.sub(r"\b(\w+)\s+\1\b", r"\1", text, flags=re.IGNORECASE)

            # Clean extra spaces
            text = re.sub(r"\s+", " ", text).strip()

            # Ensure first letter is capitalized
            if text and text[0].islower():
                text = text[0].upper() + text[1:]

            # Ensure trailing punctuation
            if text and text[-1] not in ".!?":
                text += "."

        if style == "casual":
            # Casual contractions & friendly flow
            text = re.sub(r"\s+\.", ".", text)
            # Drop trailing period for casual text messages if short
            if len(text.split()) <= 6 and text.endswith("."):
                text = text[:-1]

        if style == "bullets":
            sentences = re.split(r"(?<=[.!?])\s+", text)
            bullets = [f"• {s.strip()}" for s in sentences if s.strip()]
            return "\n".join(bullets)

        if style == "professional":
            contractions = {
                r"\bgonna\b": "going to",
                r"\bwanna\b": "want to",
                r"\bgotta\b": "must",
                r"\bkinda\b": "somewhat",
                r"\bya\b": "you",
            }
            for pattern, repl in contractions.items():
                text = re.sub(pattern, repl, text, flags=re.IGNORECASE)

        if style == "code":
            text = re.sub(r"snake case (\w+)\s+(\w+)", r"\1_\2", text, flags=re.IGNORECASE)
            text = re.sub(r"camel case (\w+)\s+(\w+)", lambda m: m.group(1).lower() + m.group(2).capitalize(), text, flags=re.IGNORECASE)

        return text
