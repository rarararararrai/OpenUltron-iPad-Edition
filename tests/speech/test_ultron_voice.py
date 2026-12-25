"""Language-aware voice selection for the hosted Ultron voice."""

from ultron.ultron_voice import (
    HINDI_VOICE,
    JAPANESE_VOICE,
    VOICE,
    is_hindi,
    is_japanese,
    select_voice,
)


def test_japanese_text_uses_japanese_neural_voice():
    assert is_japanese("こんにちは。Ultronです。")
    assert is_japanese("今日の天気を教えて")
    assert select_voice("こんにちは。Ultronです。") == JAPANESE_VOICE


def test_hindi_text_keeps_hindi_voice_priority():
    assert is_hindi("नमस्ते सर")
    assert select_voice("नमस्ते सर") == HINDI_VOICE


def test_english_text_uses_configured_or_explicit_voice():
    assert not is_japanese("Hello, I am Ultron.")
    assert select_voice("Hello, I am Ultron.") == VOICE
    assert select_voice("Hello, I am Ultron.", "en-GB-RyanNeural") == "en-GB-RyanNeural"
