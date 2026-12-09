from types import SimpleNamespace
import unittest
from unittest.mock import patch

from google.genai import errors

from app.agent.chatbot import Chatbot
from app.gemini import (
    AUTO_MODEL,
    FALLBACK_MODELS,
    discover_available_models,
    filter_and_sort_models,
    is_auth_error,
    is_quota_error,
    is_recoverable_model_error,
)


def _fake_model(name: str, supported_actions: list[str] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        supported_actions=supported_actions if supported_actions is not None else ["generateContent"],
    )


class FakeChatSession:
    def __init__(self, model: str, behavior: dict[str, list[object]], history: list[object] | None = None):
        self.model = model
        self._behavior = behavior
        self._history = list(history) if history else []

    def get_history(self, curated: bool = True) -> list[object]:
        return list(self._history)

    def send_message(self, message: str) -> SimpleNamespace:
        outcomes = self._behavior.get(self.model)
        if not outcomes:
            raise AssertionError(f"Unexpected call for model {self.model}")

        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome

        self._history.append({"role": "user", "text": message})
        self._history.append({"role": "model", "text": outcome})
        return SimpleNamespace(text=outcome, automatic_function_calling_history=[])


class FakeClient:
    def __init__(self, behavior: dict[str, list[object]]):
        self.behavior = behavior
        self.created_sessions: list[tuple[str, list[object] | None]] = []
        self.chats = SimpleNamespace(create=self._create_chat)

    def _create_chat(self, *, model: str, config: object = None, history: list[object] | None = None) -> FakeChatSession:
        self.created_sessions.append((model, list(history) if history else None))
        return FakeChatSession(model=model, behavior=self.behavior, history=history)


class ModelDiscoveryTests(unittest.TestCase):
    def test_filter_and_sort_models_excludes_non_chat_and_prioritizes_stable_newest(self) -> None:
        raw_models = [
            _fake_model("models/gemini-2.0-flash-exp"),
            _fake_model("models/gemini-2.5-pro"),
            _fake_model("models/gemini-2.5-flash-preview-tts"),
            _fake_model("models/gemini-2.5-flash-image-preview"),
            _fake_model("models/gemini-2.5-flash-native-audio-preview-09-2025"),
            _fake_model("models/gemini-2.5-computer-use-preview-10-2025"),
            _fake_model("models/gemini-2.0-flash-thinking-exp-01-21"),
            _fake_model("models/gemini-embedding-001", ["embedContent"]),
            _fake_model("models/gemma-3-27b-it"),
            _fake_model("models/imagen-3.0-generate-002"),
            _fake_model("models/gemini-2.5-flash-lite"),
            _fake_model("models/gemini-2.5-flash"),
            _fake_model("models/gemini-2.5-flash"),
            _fake_model("models/gemini-2.0-flash"),
            _fake_model("models/gemini-2.0-flash-001"),
            _fake_model("models/gemini-3-flash-preview"),
            _fake_model("models/gemini-3.5-flash"),
            _fake_model("models/gemini-no-generate", ["countTokens"]),
        ]

        result = filter_and_sort_models(raw_models)

        self.assertEqual(
            result,
            [
                "gemini-3.5-flash",
                "gemini-2.5-flash",
                "gemini-2.5-flash-lite",
                "gemini-2.5-pro",
                "gemini-2.0-flash",
                "gemini-2.0-flash-001",
                "gemini-3-flash-preview",
                "gemini-2.0-flash-exp",
            ],
        )

    def test_discover_available_models_skips_placeholder_key(self) -> None:
        with patch("app.gemini.get_client") as mock_get_client:
            models, discovered = discover_available_models("YOUR_GEMINI_API_KEY")

        mock_get_client.assert_not_called()
        self.assertFalse(discovered)
        self.assertEqual(models, list(FALLBACK_MODELS))

    def test_discover_available_models_uses_api_list_and_falls_back_on_error(self) -> None:
        fake_client = SimpleNamespace(
            models=SimpleNamespace(
                list=lambda: [
                    _fake_model("models/gemini-2.5-pro"),
                    _fake_model("models/gemini-2.5-flash"),
                ]
            )
        )
        with patch("app.gemini.get_client", return_value=fake_client):
            models, discovered = discover_available_models("real-key")

        self.assertTrue(discovered)
        self.assertEqual(models, ["gemini-2.5-flash", "gemini-2.5-pro"])

        failing_client = SimpleNamespace(
            models=SimpleNamespace(list=lambda: (_ for _ in ()).throw(RuntimeError("network down")))
        )
        with patch("app.gemini.get_client", return_value=failing_client):
            models, discovered = discover_available_models("real-key")

        self.assertFalse(discovered)
        self.assertEqual(models, list(FALLBACK_MODELS))

    def test_error_classification(self) -> None:
        quota_err = errors.APIError(
            429,
            {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )
        not_found_err = errors.APIError(
            404,
            {"error": {"code": 404, "message": "Model not found", "status": "NOT_FOUND"}},
        )
        auth_err = errors.APIError(
            401,
            {"error": {"code": 401, "message": "API_KEY_INVALID", "status": "UNAUTHENTICATED"}},
        )

        self.assertTrue(is_quota_error(quota_err))
        self.assertTrue(is_recoverable_model_error(quota_err))
        self.assertTrue(is_recoverable_model_error(not_found_err))
        self.assertTrue(is_auth_error(auth_err))
        self.assertFalse(is_recoverable_model_error(auth_err))


class ChatbotAutoModelTests(unittest.TestCase):
    def test_auto_mode_falls_back_on_quota_and_not_found_and_sticks_to_working_model(self) -> None:
        quota_err = errors.APIError(
            429,
            {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )
        not_found_err = errors.APIError(
            404,
            {"error": {"code": 404, "message": "Model not found", "status": "NOT_FOUND"}},
        )
        fake_client = FakeClient(
            behavior={
                "gemini-2.5-flash": [quota_err],
                "gemini-2.5-flash-lite": [not_found_err],
                "gemini-2.5-pro": ["Halo dari pro", "Balasan kedua dari pro"],
            }
        )

        with patch("app.agent.chatbot.get_client", return_value=fake_client):
            bot = Chatbot(
                api_key="real-key",
                available_models=["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"],
            )

            first = bot.chat("Halo", AUTO_MODEL)
            self.assertEqual(first, "Halo dari pro")
            self.assertEqual(bot.current_model, "gemini-2.5-pro")
            self.assertEqual(bot.last_used_model, "gemini-2.5-pro")
            self.assertEqual(bot.last_model_fallback_from, "gemini-2.5-flash")
            self.assertEqual(bot.unavailable_models, {"gemini-2.5-flash", "gemini-2.5-flash-lite"})

            second = bot.chat("Terima kasih", AUTO_MODEL)
            self.assertEqual(second, "Balasan kedua dari pro")
            self.assertIsNone(bot.last_model_fallback_from)
            # Only 3 sessions created (the 2 failed + 1 working reused across turns)
            self.assertEqual(len(fake_client.created_sessions), 3)

    def test_auto_mode_preserves_curated_history_on_mid_conversation_fallback(self) -> None:
        quota_err = errors.APIError(
            429,
            {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )
        fake_client = FakeClient(
            behavior={
                "gemini-2.5-flash": ["Halo pertama", quota_err],
                "gemini-2.5-flash-lite": ["Halo lanjutan"],
            }
        )

        with patch("app.agent.chatbot.get_client", return_value=fake_client):
            bot = Chatbot(
                api_key="real-key",
                available_models=["gemini-2.5-flash", "gemini-2.5-flash-lite"],
            )

            self.assertEqual(bot.chat("Halo", AUTO_MODEL), "Halo pertama")
            self.assertEqual(bot.chat("Apa kabar?", AUTO_MODEL), "Halo lanjutan")

        self.assertEqual(len(fake_client.created_sessions), 2)
        fallback_model, restored_history = fake_client.created_sessions[1]
        self.assertEqual(fallback_model, "gemini-2.5-flash-lite")
        self.assertEqual(
            restored_history,
            [
                {"role": "user", "text": "Halo"},
                {"role": "model", "text": "Halo pertama"},
            ],
        )

    def test_auto_mode_fails_fast_on_auth_error(self) -> None:
        auth_err = errors.APIError(
            401,
            {"error": {"code": 401, "message": "API key not valid", "status": "UNAUTHENTICATED"}},
        )
        fake_client = FakeClient(
            behavior={
                "gemini-2.5-flash": [auth_err],
                "gemini-2.5-flash-lite": ["Should never be called"],
            }
        )

        with patch("app.agent.chatbot.get_client", return_value=fake_client):
            bot = Chatbot(
                api_key="bad-key",
                available_models=["gemini-2.5-flash", "gemini-2.5-flash-lite"],
            )
            with self.assertRaises(errors.APIError):
                bot.chat("Halo", AUTO_MODEL)

        self.assertEqual([model for model, _ in fake_client.created_sessions], ["gemini-2.5-flash"])

    def test_manual_model_does_not_fallback(self) -> None:
        quota_err = errors.APIError(
            429,
            {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )
        fake_client = FakeClient(
            behavior={
                "gemini-2.5-flash": [quota_err],
                "gemini-2.5-flash-lite": ["Should not be tried"],
            }
        )

        with patch("app.agent.chatbot.get_client", return_value=fake_client):
            bot = Chatbot(
                api_key="real-key",
                available_models=["gemini-2.5-flash", "gemini-2.5-flash-lite"],
            )
            with self.assertRaises(errors.APIError):
                bot.chat("Halo", "gemini-2.5-flash")

        self.assertEqual([model for model, _ in fake_client.created_sessions], ["gemini-2.5-flash"])

    def test_auto_mode_resets_unavailable_models_when_all_exhausted(self) -> None:
        quota_err = errors.APIError(
            429,
            {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )
        fake_client = FakeClient(
            behavior={
                "gemini-2.5-flash": [quota_err, "Recovered"],
                "gemini-2.5-flash-lite": [quota_err],
            }
        )

        with patch("app.agent.chatbot.get_client", return_value=fake_client):
            bot = Chatbot(
                api_key="real-key",
                available_models=["gemini-2.5-flash", "gemini-2.5-flash-lite"],
            )
            with self.assertRaises(errors.APIError):
                bot.chat("Halo", AUTO_MODEL)

            self.assertEqual(bot.chat("Coba lagi", AUTO_MODEL), "Recovered")
            self.assertEqual(bot.last_used_model, "gemini-2.5-flash")


if __name__ == "__main__":
    unittest.main()
