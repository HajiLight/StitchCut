"""Modal confirmation dialog presenting the conversion plan before merge execution."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from stitchcut.core.models import format_user_friendly_codec
from stitchcut.i18n.catalog import format_file_count
from stitchcut.services.conversion_plan import ConversionPlan
from stitchcut.ui.theme import set_tone


class ConversionPlanDialog(QDialog):
    """Dialog showing the conversion plan and warning users about potential quality loss."""

    def __init__(self, parent: QWidget | None = None, plan: ConversionPlan | None = None) -> None:
        super().__init__(parent)
        self.plan = plan
        self.chk_do_not_show: QCheckBox | None = None
        self._init_ui()

    def _init_ui(self) -> None:
        self.setMinimumSize(560, 440)
        self.resize(600, 500)

        layout_main = QVBoxLayout(self)
        layout_main.setSpacing(12)
        layout_main.setContentsMargins(16, 16, 16, 16)

        # Header banner
        has_loss = self.plan.has_lossy_operations if self.plan else False
        sound_changes = self.plan.changes_sample_values if self.plan else False
        self.lbl_banner = QLabel()
        self.lbl_banner.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_banner.setWordWrap(True)
        layout_main.addWidget(self.lbl_banner)

        # Detailed plan text
        self.lbl_details = QLabel()
        self.lbl_details.setStyleSheet("font-weight: bold;")
        layout_main.addWidget(self.lbl_details)

        self.txt_plan = QTextEdit()
        self.txt_plan.setReadOnly(True)
        self.txt_plan.setStyleSheet(
            "font-family: Consolas, monospace; font-size: 11px; background-color: #18181b; color: #e4e4e7; border-radius: 4px; padding: 8px;"
        )
        layout_main.addWidget(self.txt_plan)
        self.lbl_details.setBuddy(self.txt_plan)  # the label is the name a screen reader reads

        # Suppress checkbox (only for lossless operations!)
        if not has_loss and not sound_changes:
            self.chk_do_not_show = QCheckBox()
            layout_main.addWidget(self.chk_do_not_show)

        # Action buttons
        layout_buttons = QHBoxLayout()
        layout_buttons.addStretch()

        self.btn_cancel = QPushButton()
        self.btn_cancel.clicked.connect(self.reject)
        layout_buttons.addWidget(self.btn_cancel)

        self.btn_continue = QPushButton()
        self.btn_continue.setDefault(True)
        if has_loss:
            self.btn_continue.setStyleSheet("background-color: #dc2626; color: white; font-weight: bold;")
        else:
            self.btn_continue.setStyleSheet("background-color: #2563eb; color: white; font-weight: bold;")
        self.btn_continue.clicked.connect(self.accept)
        layout_buttons.addWidget(self.btn_continue)

        layout_main.addLayout(layout_buttons)

        self.retranslate_ui()

    def _build_plan_text(self) -> str:
        if not self.plan:
            return ""
        p = self.plan
        lines = []

        # 1. Target specifications
        lbl_target_format = self.tr("Target format:")
        lbl_codec = self.tr("codec:")
        codec_friendly = format_user_friendly_codec(p.target_codec, p.target_bit_depth)
        lines.append(f"{lbl_target_format} {p.target_format.upper()} ({lbl_codec} {codec_friendly})")

        lbl_target_params = self.tr("Target parameters:")
        sr_str = f"{p.output_sample_rate} Hz"
        ch_str = self.tr("stereo") if p.output_channels == 2 else (self.tr("mono") if p.output_channels == 1 else f"{p.output_channels} {self.tr('ch')}")
        bd_str = f", {p.target_bit_depth}-bit" if p.target_bit_depth else ""
        lines.append(f"{lbl_target_params} {sr_str}, {ch_str}{bd_str}")

        # Quality / Bitrate
        if p.quality_desc:
            lbl_quality = self.tr("Quality / Bitrate:")
            quality = self.tr("Lossless") if p.quality_desc.startswith("Lossless") else p.quality_desc
            lines.append(f"{lbl_quality} {quality}")
            if p.vorbis_quality_source is not None:
                best_label = self.tr("chosen for the best input file:")
                lines.append(f"   {best_label} {p.vorbis_quality_source.name}")
            elif p.vorbis_quality is not None:
                lines.append(f"   {self.tr('the lowest used when encoding again')}")
            elif p.bitrate_reason is not None:
                lines.append(f"   {p.bitrate_reason_text()}")

        # Non-destructive operation notice
        notice_text = self.tr("Notice: Original files will remain unchanged (non-destructive operation).")
        lines.append(f"\n{notice_text}")

        # Quality impact
        if p.has_lossy_operations:
            warn_hdr = self.tr("WARNING: Operation will cause irreversible audio quality loss:")
            lines.append(f"\n⚠️ {warn_hdr}")
            if p.is_lossy:
                lossy_text = self.tr("Encoding to lossy format")
                lines.append(f" • {lossy_text} ({p.target_format.upper()}).")
            downmix_files = [s.source_path.name for s in p.steps if s.channels > p.output_channels]
            if downmix_files:
                dm_label = self.tr("Fewer channels in:")
                lines.append(f" • {dm_label} {', '.join(downmix_files[:3])}")
            downsample_files = [s.source_path.name for s in p.steps if s.sample_rate > p.output_sample_rate]
            if downsample_files:
                ds_label = self.tr("Sample rate reduction in:")
                lines.append(f" • {ds_label} {', '.join(downsample_files[:3])}")
            depth_files = [s.source_path.name for s in p.steps if s.bit_depth_reduced]
            if depth_files:
                bd_label = self.tr("Bit depth reduction in:")
                lines.append(f" • {bd_label} {', '.join(depth_files[:3])}")
            float_files = [s.source_path.name for s in p.steps if s.float_to_integer and not s.bit_depth_reduced]
            if float_files:
                float_label = self.tr("Floating point samples become integers, values above 0 dBFS are clipped, in:")
                lines.append(f" • {float_label} {', '.join(float_files[:3])}")
        elif p.changes_sample_values:
            changed_text = self.tr("This is not a bit-exact copy: nothing is encoded with loss, but the samples are recalculated.")
            lines.append(f"\n{changed_text}")
        else:
            lossless_text = self.tr("Conversion is lossless: every sample keeps its value.")
            lines.append(f"\n{lossless_text}")

        if p.has_mono_in_stereo:
            mono_text = self.tr("Mono in a stereo result is 3 dB quieter than in the source (FFmpeg standard).")
            lines.append(f" • {mono_text}")

        from stitchcut.i18n.catalog import get_application_language
        lang = get_application_language()
        if p.silent_channel_steps:
            added_label = self.tr("More channels than the source, the extra channels are silent:")
            lines.append(f" • {added_label} {p.added_channels_text(lang == 'pl')}")

        # Grouped transformations
        group_summary = self.tr("Transformation summary (grouped by change):")
        lines.append(f"\n{group_summary}")
        from stitchcut.i18n.catalog import get_application_language
        lang = get_application_language()
        groups = p.get_grouped_steps(language=lang)
        for sig, steps_in_group in groups:
            count = len(steps_in_group)
            sample_names = ", ".join(s.source_path.name for s in steps_in_group[:2])
            if count > 2:
                more_label = self.tr("more")
                sample_names += f" +{count - 2} {more_label}"
            lines.append(f" • {format_file_count(count, self.tr)} [{sample_names}]: {sig}")

        return "\n".join(lines)

    def is_do_not_show_checked(self) -> bool:
        """Returns True if the user opted to suppress the dialog for lossless conversions."""
        return bool(self.chk_do_not_show and self.chk_do_not_show.isChecked())

    def changeEvent(self, event: QEvent) -> None:
        """Handles live language changes."""
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

    def retranslate_ui(self) -> None:
        """Refreshes all texts dynamically."""
        self.setWindowTitle(self.tr("Conversion Plan Confirmation"))
        if self.chk_do_not_show:
            self.chk_do_not_show.setText(self.tr("Do not show this window for lossless conversions"))
        self.lbl_details.setText(self.tr("Conversion Operation Details:"))
        self.btn_cancel.setText(self.tr("Cancel"))
        self.btn_continue.setText(self.tr("Continue"))

        has_loss = self.plan.has_lossy_operations if self.plan else False
        sound_changes = self.plan.changes_sample_values if self.plan else False
        if has_loss:
            title = self.tr("WARNING: This operation will cause irreversible audio quality loss!")
            sub = self.tr("Re-encoding to lossy format or reduction of audio parameters is required.")
            self.lbl_banner.setText(f"⚠️ <b>{title}</b><br>{sub}")
            set_tone(self.lbl_banner, "error", "background-color: rgba(239, 68, 68, 0.15); border: 1px solid #ef4444; border-radius: 6px; padding: 10px;")
        elif sound_changes:
            title = self.tr("Conversion Plan: the samples will be recalculated")
            sub = self.tr("Nothing is encoded with loss, but the result is not a bit-exact copy of the sources.")
            self.lbl_banner.setText(f"ℹ️ <b>{title}</b><br>{sub}")
            set_tone(self.lbl_banner, "warning", "background-color: rgba(245, 158, 11, 0.15); border: 1px solid #f59e0b; border-radius: 6px; padding: 10px;")
        else:
            title = self.tr("Lossless Conversion Plan")
            sub = self.tr("Parameters will be matched without mathematical loss of audio information.")
            self.lbl_banner.setText(f"ℹ️ <b>{title}</b><br>{sub}")
            set_tone(self.lbl_banner, "accent", "background-color: rgba(59, 130, 246, 0.15); border: 1px solid #3b82f6; border-radius: 6px; padding: 10px;")

        self.txt_plan.setPlainText(self._build_plan_text())
