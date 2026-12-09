import streamlit as st
import logging
import time

from app.agent.chatbot import Chatbot
from app.gemini import (
    AUTO_MODEL,
    discover_available_models,
    is_quota_error,
    resolve_api_key,
)
from app.ui.sidebar import render_sidebar
from app.ui.chat import (
    display_chat_history,
    get_chat_input,
    show_typing_indicator,
    display_user_message,
    show_toast,
)
from app.ui.welcome import show_welcome_screen, show_suggested_prompts
from app.ui.developer import show_debug_info

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def _sync_available_models(api_key: str) -> tuple[list[str], bool]:
    effective_api_key = resolve_api_key(api_key)
    if (
        st.session_state.get("available_models_key") != effective_api_key
        or "available_models" not in st.session_state
    ):
        models, discovered = discover_available_models(api_key)
        st.session_state.available_models = models
        st.session_state.available_models_discovered = discovered
        st.session_state.available_models_key = effective_api_key
        st.session_state.chatbot.set_available_models(models)

    return (
        st.session_state.available_models,
        st.session_state.get("available_models_discovered", False),
    )


st.set_page_config(
    page_title="RSA Jadwal Dokter Chatbot",
    page_icon="🏥",
    layout="wide",
    initial_sidebar_state="expanded",
)

if "chatbot" not in st.session_state:
    st.session_state.chatbot = Chatbot(st.session_state.get("gemini_api_key", ""))

if "messages" not in st.session_state:
    st.session_state.messages = []

if "model" not in st.session_state:
    st.session_state.model = AUTO_MODEL

if "temperature" not in st.session_state:
    st.session_state.temperature = 0.2

if "max_tokens" not in st.session_state:
    st.session_state.max_tokens = 2048

if "developer_mode" not in st.session_state:
    st.session_state.developer_mode = False

if "show_tool_calls" not in st.session_state:
    st.session_state.show_tool_calls = True

if "show_latency" not in st.session_state:
    st.session_state.show_latency = True

def reset_chat() -> None:
    """Reset chat session and clear history."""
    st.session_state.chatbot.unavailable_models.clear()
    st.session_state.chatbot.reset_chat_session()
    st.session_state.messages = []
    show_toast("Percakapan baru dimulai", "🗑")


def handle_model_change(new_model: str) -> None:
    """Handle model change with toast notification."""
    if new_model != st.session_state.model:
        st.session_state.model = new_model
        st.session_state.chatbot.reset_chat_session()
        label = "Auto (Model Tersedia)" if new_model == AUTO_MODEL else new_model
        show_toast(f"Model diganti ke {label}", "🔄")


def handle_api_key_change(new_api_key: str) -> None:
    if new_api_key != st.session_state.get("gemini_api_key_last_applied", ""):
        st.session_state.chatbot.set_api_key(new_api_key)
        st.session_state.available_models_key = None
        st.session_state.gemini_api_key_last_applied = new_api_key
        show_toast("Konfigurasi Gemini diperbarui", "🔑")


def send_message_to_chatbot(user_message: str) -> None:
    """
    Send message to chatbot and handle response.

    Args:
        user_message: The user's input message
    """

    st.session_state.messages.append({
        "role": "user",
        "content": user_message,
    })

    display_user_message(user_message)

    try:
        start_time = time.time()

        response_placeholder = show_typing_indicator("Memproses permintaan...")
        response = st.session_state.chatbot.chat(
            user_message,
            st.session_state.model,
        )
        response_placeholder.markdown(response)

        latency = time.time() - start_time

        st.session_state.messages.append({
            "role": "assistant",
            "content": response,
        })

        used_model = (
            st.session_state.chatbot.last_used_model
            or st.session_state.chatbot.current_model
            or st.session_state.model
        )
        debug_model = (
            f"{used_model} (auto)"
            if st.session_state.model == AUTO_MODEL and used_model != AUTO_MODEL
            else used_model
        )

        if st.session_state.chatbot.last_model_fallback_from:
            show_toast(f"Model otomatis beralih ke {used_model}", "🔄")

        if st.session_state.get("developer_mode", False) and not st.session_state.chatbot.last_turn_was_clarification:
            show_debug_info(
                chat_context=st.session_state.chatbot.last_chat_context,
                model=debug_model,
                latency=latency,
                tool_calls=(
                    st.session_state.chatbot.last_automatic_function_calling_history
                    if st.session_state.get("show_tool_calls", True)
                    else None
                ),
            )

        if not st.session_state.chatbot.last_turn_was_clarification:
            show_toast("Jadwal berhasil ditemukan", "✅")

    except Exception as e:
        logger.error(f"Error sending message to chatbot: {e}")

        if is_quota_error(e):
            if st.session_state.model == AUTO_MODEL:
                st.error(
                    "Semua model Gemini yang tersedia sedang kehabisan kuota atau ditolak. Isi Gemini API Key sendiri di sidebar, atau tunggu quota tersedia kembali."
                )
            else:
                st.error(
                    "Kuota Gemini habis atau request ditolak. Coba pilih mode Auto, ganti model lain, atau isi Gemini API Key sendiri di sidebar."
                )
        else:
            st.error(f"Terjadi kesalahan: {str(e)}")

def main() -> None:
    """Main application entry point."""

    current_api_key = st.session_state.get("gemini_api_key", "")
    handle_api_key_change(current_api_key)
    available_models, models_discovered = _sync_available_models(current_api_key)

    sidebar_settings = render_sidebar(
        available_models=available_models,
        active_model=st.session_state.chatbot.get_preferred_auto_model(),
        models_discovered=models_discovered,
    )

    handle_api_key_change(sidebar_settings["gemini_api_key"])
    _sync_available_models(sidebar_settings["gemini_api_key"])

    if sidebar_settings["new_chat"]:
        reset_chat()
        st.rerun()

    handle_model_change(sidebar_settings["model"])

    st.markdown("## 🏥 RSA UGM Doctor Schedule Assistant")
    st.caption("Cari jadwal dokter, spesialis, ataupun klinik menggunakan AI.")
    st.divider()

    if not st.session_state.messages:
        show_welcome_screen()
        suggested = show_suggested_prompts()
        if suggested:
            send_message_to_chatbot(suggested)
    else:
        display_chat_history(st.session_state.messages)

    user_input = get_chat_input()
    if user_input:
        send_message_to_chatbot(user_input)

if __name__ == "__main__":
    main()
