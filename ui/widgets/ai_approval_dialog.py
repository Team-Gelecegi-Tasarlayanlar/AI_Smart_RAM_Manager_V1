"""Yüksek RAM durumunda kullanıcıya önerilen kapatma adaylarını gösteren onay diyaloğu."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.ai_ram_engine import AiEngineDecision
from services.localization_service import LocalizationManager
from ui.theme.tokens import DARK_TOKENS, ThemeTokens


class AiApprovalDialog(QDialog):
    """`ask_user` modunda önerilen süreçleri ve kazanılacak belleği gösteren şık diyalog."""

    approved = Signal(object)
    dismissed = Signal()

    def __init__(
        self,
        decision: AiEngineDecision,
        localization: LocalizationManager,
        tokens: ThemeTokens = DARK_TOKENS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.decision = decision
        self.loc = localization
        self._tokens = tokens
        self._decided = False

        self.setObjectName("AiApprovalDialog")
        self.setModal(False)
        self.setMinimumSize(580, 340)
        self.resize(620, 380)

        t = self.loc.t
        self.setWindowTitle(t("ai.dialog.approval.title"))

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        self.title_label = QLabel(t("ai.dialog.approval.title"), self)
        self.title_label.setObjectName("PageTitle")
        root.addWidget(self.title_label)

        total_mb = sum(max(0.0, c.process.memory_mb) for c in decision.candidates)
        self.subtitle_label = QLabel(
            t("ai.dialog.approval.subtitle").format(
                ram=f"{decision.ram_percent:.0f}",
                count=len(decision.candidates),
                mb=f"{total_mb:.1f}",
            ),
            self,
        )
        self.subtitle_label.setObjectName("MutedLabel")
        self.subtitle_label.setWordWrap(True)
        root.addWidget(self.subtitle_label)

        self.table = QTableWidget(len(decision.candidates), 4, self)
        self.table.setObjectName("DataTable")
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setHorizontalHeaderLabels(
            [
                t("ai.col.app"),
                t("ai.col.pid"),
                t("ai.col.memory"),
                t("ai.col.reason"),
            ]
        )
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 185)
        self.table.setColumnWidth(1, 70)
        self.table.setColumnWidth(2, 95)

        for row, cand in enumerate(decision.candidates):
            cp = cand.process
            self.table.setItem(row, 0, QTableWidgetItem(cp.display_name))
            pid_item = QTableWidgetItem(str(cp.pid))
            pid_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 1, pid_item)
            mem_item = QTableWidgetItem(f"{cp.memory_mb:.1f} MB")
            mem_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, 2, mem_item)
            self.table.setItem(row, 3, QTableWidgetItem(cp.reason))

        root.addWidget(self.table, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        self.dismiss_btn = QPushButton(t("ai.dialog.approval.dismiss_btn"), self)
        self.dismiss_btn.setObjectName("SecondaryButton")
        self.dismiss_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dismiss_btn.clicked.connect(self._on_dismiss)
        btn_row.addWidget(self.dismiss_btn)

        self.approve_btn = QPushButton(t("ai.dialog.approval.approve_btn"), self)
        self.approve_btn.setObjectName("SecondaryButton")
        self.approve_btn.setDefault(True)
        self.approve_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.approve_btn.clicked.connect(self._on_approve)
        btn_row.addWidget(self.approve_btn)

        root.addLayout(btn_row)
        self.apply_theme(tokens)

    def _on_approve(self) -> None:
        if self._decided:
            return
        self._decided = True
        self.approved.emit(self.decision)
        self.accept()

    def _on_dismiss(self) -> None:
        if self._decided:
            return
        self._decided = True
        self.dismissed.emit()
        self.reject()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = tokens
        self.setStyleSheet(
            f"QDialog#AiApprovalDialog {{ background-color: {tokens.content}; color: {tokens.text_primary}; }}"
        )
        self.approve_btn.setStyleSheet(
            f"background-color: {tokens.accent_primary}; color: {tokens.accent_on_fill}; "
            f"border: 1px solid {tokens.accent_primary}; border-radius: 5px; "
            f"padding: 6px 16px; font-weight: 600;"
        )
