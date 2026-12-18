"""Small modal dialog for configuring the optional Gemini API key."""

from __future__ import annotations

from typing import Callable

import customtkinter as ctk

from ui import theme


class ApiKeyDialog(ctk.CTkToplevel):
    """Modal window to save or clear the Gemini API key."""

    def __init__(
        self,
        parent: ctk.CTk,
        current_key: str,
        on_save: Callable[[str], None],
    ) -> None:
        super().__init__(parent)
        self.on_save = on_save
        self.title("Pengaturan Gemini API Key")
        self.geometry("460x240")
        self.resizable(False, False)
        self.configure(fg_color=theme.BG_WINDOW)
        self.transient(parent)
        self.grab_set()

        card = ctk.CTkFrame(
            self,
            fg_color=theme.BG_PANEL,
            border_color=theme.BORDER_DIVIDER,
            border_width=1,
            corner_radius=theme.CORNER_CARD,
        )
        card.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            card,
            text="Gemini API Key (Opsional)",
            font=(theme.FONT_FAMILY, 15, "bold"),
            text_color=theme.TEXT_PRIMARY,
        ).pack(anchor="w", padx=18, pady=(16, 4))

        ctk.CTkLabel(
            card,
            text="Digunakan oleh fitur 'Isi Teks Otomatis (AI)' (gemini-3.5-flash-lite).\nKosongkan jika ingin mode offline / input manual.",
            font=(theme.FONT_FAMILY, 12),
            text_color=theme.TEXT_SECONDARY,
            justify="left",
        ).pack(anchor="w", padx=18, pady=(0, 12))

        entry_row = ctk.CTkFrame(card, fg_color="transparent")
        entry_row.pack(fill="x", padx=18)

        self._show_var = ctk.BooleanVar(value=False)
        self.key_entry = ctk.CTkEntry(
            entry_row,
            placeholder_text="AIza...",
            fg_color=theme.BG_INPUT,
            border_color=theme.BORDER_SUBTLE,
            text_color=theme.TEXT_PRIMARY,
            show="•",
            height=36,
            corner_radius=10,
            font=(theme.FONT_FAMILY, 12),
        )
        self.key_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        if current_key:
            self.key_entry.insert(0, current_key)

        ctk.CTkCheckBox(
            entry_row,
            text="Tampilkan",
            variable=self._show_var,
            command=self._toggle_show,
            text_color=theme.TEXT_SECONDARY,
            fg_color=theme.ACCENT_PRIMARY,
            hover_color=theme.BORDER_FOCUS,
            checkmark_color=theme.ACCENT_PRIMARY_TEXT,
            border_color=theme.BORDER_SUBTLE,
            font=(theme.FONT_FAMILY, 12),
            width=80,
        ).pack(side="right")

        btn_row = ctk.CTkFrame(card, fg_color="transparent")
        btn_row.pack(fill="x", padx=18, pady=(16, 14))

        ctk.CTkButton(
            btn_row,
            text="Batal",
            fg_color=theme.BTN_NEUTRAL,
            hover_color=theme.BTN_NEUTRAL_HOVER,
            text_color=theme.TEXT_PRIMARY,
            corner_radius=theme.CORNER_BTN_TONAL,
            width=90,
            height=34,
            font=(theme.FONT_FAMILY, 12),
            command=self.destroy,
        ).pack(side="right", padx=(8, 0))

        ctk.CTkButton(
            btn_row,
            text="Simpan Key",
            fg_color=theme.BTN_PRIMARY,
            hover_color=theme.BTN_PRIMARY_HOVER,
            text_color="#FFFFFF",
            corner_radius=theme.CORNER_BTN_TONAL,
            width=116,
            height=34,
            font=(theme.FONT_FAMILY, 12, "bold"),
            command=self._handle_save,
        ).pack(side="right")

        self.key_entry.focus_set()
        self.bind("<Return>", lambda _e: self._handle_save())
        self.bind("<Escape>", lambda _e: self.destroy())

    def _toggle_show(self) -> None:
        self.key_entry.configure(show="" if self._show_var.get() else "•")

    def _handle_save(self) -> None:
        self.on_save(self.key_entry.get().strip())
        self.destroy()
