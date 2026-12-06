"""Conversion planning and stream transformation orchestration for StitchCut.

Builds a single structured ConversionPlan from media sources and target settings,
determining:
- Target format, codec, sample rate, channels, bit depth.
- Whether the operation is a lossless stream copy or requires transcoding.
- Whether the operation incurs irreversible loss of audio information (lossy target,
  downsampling, channel downmixing, or bit depth reduction).
- Per-file transformation steps.
- Explicit FFmpeg filter string (aformat / aresample).
- Human-readable summary and detailed descriptions for UI confirmation and logs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
from typing import Sequence

from stitchcut.core.audio_metadata import stores_float_samples
from stitchcut.core.models import (
    AudioStreamInfo,
    MediaMetadata,
    aac_joined_in_mp4,
    unknown_wma_maker,
    wma_frame_samples,
    can_join_by_copy,
    extension_fits_content,
    format_user_friendly_codec,
    is_block_coded,
    is_lossy_codec,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FileConversionStep:
    """Details of the conversion required for a single source file."""
    source_path: Path
    codec: str
    sample_rate: int
    channels: int
    bit_depth: int | None
    target_codec: str
    target_sample_rate: int
    target_channels: int
    target_bit_depth: int | None
    needs_transcode: bool
    resampling_needed: bool
    channels_changed: bool
    bit_depth_reduced: bool
    is_lossy_source: bool
    is_lossy_target: bool
    # The same number of channels, but other speakers ("6.0 → 5.1"); None when unchanged.
    layout_change: tuple[str, str] | None = None
    # The file has no audio: this many seconds of silence take its place.
    silence_seconds: float | None = None
    # Floating point samples (float PCM, or WavPack, which stores floats as well), and in the target.
    stores_float: bool = False
    target_stores_float: bool = False

    @property
    def float_to_integer(self) -> bool:
        """Floating point samples stored as integers: values above 0 dBFS do not survive."""
        is_float = self.stores_float or self.codec.startswith("pcm_f")
        return is_float and not self.is_lossy_target and not (self.target_codec.startswith("pcm_f") or self.target_stores_float)

    @property
    def causes_quality_loss(self) -> bool:
        """True if this file experiences lossy encoding, downsampling, downmixing, or bit depth reduction."""
        return (
            self.is_lossy_target
            or self.bit_depth_reduced
            or self.float_to_integer
            or (self.channels > self.target_channels)
            or (self.sample_rate > self.target_sample_rate)
        )


@dataclass
class ConversionPlan:
    """Consolidated blueprint for merging media streams."""
    target_format: str
    target_codec: str
    target_sample_rate: int
    target_channels: int
    target_bit_depth: int | None
    is_stream_copy: bool
    is_lossy: bool
    has_lossy_operations: bool
    steps: list[FileConversionStep] = field(default_factory=list)
    bitrate_kbps: int | None = None
    quality_desc: str = ""
    # Layout of an input that has ``target_channels`` channels, used for the channel
    # counts without a standard layout in get_channel_layout (e.g. "quad").
    target_channel_layout: str | None = None
    # What the output file really gets.  The join works in target_sample_rate and
    # target_channels; an encoder with limits (MP3, Opus) then converts once more.
    output_sample_rate: int = 0
    output_channels: int = 0
    # Block-coded files saved as PCM: how many times the result outgrows them.
    pcm_size_ratio: float | None = None
    # Target OGG: the Vorbis quality (0-10) chosen for the best input, and that input.
    vorbis_quality: int | None = None
    vorbis_quality_source: Path | None = None
    # Target MP3 or AAC encoded again: why bitrate_kbps has its value, one of _BITRATE_REASONS,
    # and the input that decided it ("best" only).
    bitrate_reason: str | None = None
    bitrate_source: Path | None = None
    # (channels of the biggest input, what the target holds) when the target cannot take them.
    too_many_channels: tuple[int, int] | None = None
    # (sample rate the encoder would get, lowest, highest it takes) when it does not take it.
    unsupported_rate: tuple[int, int, int] | None = None
    # (name, rate) of a WMA file below WMA_LOWEST_RATE: FFmpeg would read it with a part missing.
    low_rate_wma: tuple[str, int] | None = None
    # AAC of several files into M4A: encoded again, because a copy is not continuous (see aac_joined_in_mp4).
    mp4_aac_encoded_again: bool = False
    # A WavPack target that stores floating point samples, as its float inputs do.
    stores_float: bool = False

    def __post_init__(self) -> None:
        self.output_sample_rate = self.output_sample_rate or self.target_sample_rate
        self.output_channels = self.output_channels or self.target_channels

    def get_step_change_signature(self, step: FileConversionStep, language: str | None = None) -> str:
        """Returns a string describing the stream parameter modifications for a single step."""
        if language is None:
            from stitchcut.i18n.catalog import get_application_language
            language = get_application_language()
        changes = []
        is_pl = language == "pl"
        if step.silence_seconds is not None:
            return (
                f"brak dźwięku, w jego miejsce cisza ({step.silence_seconds:.1f} s)"
                if is_pl
                else f"no audio, silence takes its place ({step.silence_seconds:.1f} s)"
            )
        if step.codec != step.target_codec:
            src_c = format_user_friendly_codec(step.codec, step.bit_depth)
            tgt_c = format_user_friendly_codec(step.target_codec, step.target_bit_depth)
            if src_c == tgt_c:
                changes.append("kodowane od nowa" if is_pl else "encoded again")
            else:
                changes.append(f"{'kodek' if is_pl else 'codec'}: {src_c} → {tgt_c}")
        if step.resampling_needed:
            changes.append(f"{'próbkowanie' if is_pl else 'sample rate'}: {step.sample_rate} → {step.target_sample_rate} Hz")
        if step.layout_change:
            changes.append(f"{'układ kanałów' if is_pl else 'channel layout'}: {step.layout_change[0]} → {step.layout_change[1]}")
        elif step.channels_changed:
            changes.append(f"{'kanały' if is_pl else 'channels'}: {step.channels} → {step.target_channels}")
        if step.bit_depth_reduced:
            changes.append(f"{'głębia' if is_pl else 'bit depth'}: {step.bit_depth} → {step.target_bit_depth} bit")
        if not changes and step.needs_transcode and not step.codec.startswith("pcm_"):
            return "kodowane od nowa" if is_pl else "encoded again"
        if not changes:
            return "bez zmian parametrów" if is_pl else "no stream changes"
        return ", ".join(changes)

    def get_grouped_steps(self, language: str | None = None) -> list[tuple[str, list[FileConversionStep]]]:
        """Groups files that undergo identical transformations."""
        if language is None:
            from stitchcut.i18n.catalog import get_application_language
            language = get_application_language()
        from collections import OrderedDict
        groups: OrderedDict[str, list[FileConversionStep]] = OrderedDict()
        for step in self.steps:
            sig = self.get_step_change_signature(step, language=language)
            groups.setdefault(sig, []).append(step)
        return list(groups.items())

    def get_channel_layout(self) -> str:
        """Returns the FFmpeg channel layout name matching ``target_channels``."""
        if self.target_channel_layout:
            return self.target_channel_layout
        defaults = {1: "mono", 2: "stereo", 6: "5.1", 8: "7.1"}
        if self.target_channels > _MAX_NAMED_CHANNELS:
            return _named_layout_for_positions(self.target_channels)
        return defaults.get(self.target_channels, f"{self.target_channels}c")

    def get_input_channel_filter(self, audio: AudioStreamInfo | None, index: int) -> str:
        """Keeps each channel of an input in its position in a result without real speaker names.

        FFmpeg's converter would treat these channels as speakers, mix them and drop some (measured:
        even its pan filter does when the layouts differ).  Same count: the channels only change
        their names.  Fewer channels: silent channels are joined on, the sound is untouched.
        Returns a part of a filter chain, to be followed by the conversion filter.
        """
        if audio is None or self.target_channel_layout or self.target_channels <= _MAX_NAMED_CHANNELS:
            return ""
        names = _ordered_channel_names(self.target_channels)
        if audio.channels >= self.target_channels:
            positions = "|".join(str(i) for i in range(self.target_channels))
            return f"channelmap=map={positions}:channel_layout={self.get_channel_layout()},"
        missing = self.target_channels - audio.channels
        mapping = "|".join(
            f"0.{position}-{name}" if position < audio.channels else f"1.{position - audio.channels}-{name}"
            for position, name in enumerate(names)
        )
        silence = f"anullsrc=channel_layout={_named_layout_for_positions(missing)}:sample_rate={audio.sample_rate}"
        return (
            f"anull[kept{index}];{silence}[silent{index}];"
            f"[kept{index}][silent{index}]join=inputs=2:channel_layout={self.get_channel_layout()}:map={mapping},"
        )

    def too_many_channels_text(self, language: str | None = None) -> str:
        """The sentence for the user when the target cannot take the channels of an input."""
        if self.too_many_channels is None:
            return ""
        return too_many_channels_sentence(self.target_format, *self.too_many_channels, language=language)

    def unsupported_rate_text(self, language: str | None = None) -> str:
        """The sentence for the user when the encoder of the target does not take the sample rate,
        or when a WMA file is below the rate WMA is read correctly at."""
        if self.low_rate_wma is not None:
            return low_rate_wma_sentence(*self.low_rate_wma, language=language)
        if self.unsupported_rate is None:
            return ""
        return unsupported_rate_sentence(self.target_format, *self.unsupported_rate, language=language)

    def get_sample_format(self) -> str:
        """FFmpeg sample format holding the target precision while files are joined.

        Lossy encoders take float samples.  32-bit integers carry 24-bit and 32-bit
        audio without rounding (the encoder stores as many bits as the target has).
        """
        if self.is_lossy:
            return "fltp"
        if self.stores_float:
            return "flt"
        if self.target_codec == "pcm_f64le":
            return "dbl"
        if self.target_codec == "pcm_s64le":
            return "s64"
        return "s32" if self.target_bit_depth and self.target_bit_depth > 16 else "s16"

    def get_input_conversion_filter(self) -> str:
        """Filter bringing one input to the target format before it is joined.

        The ``concat`` filter needs the same format on all its inputs.  Anything not
        converted here gets converted by FFmpeg to the format of the first file, which
        would lose the channels, the top band or the precision of the other files.
        """
        return (
            f"aresample={self.target_sample_rate},"
            f"aformat=sample_fmts={self.get_sample_format()}"
            f":sample_rates={self.target_sample_rate}"
            f":channel_layouts={self.get_channel_layout()}"
        )


    @property
    def reencodes_same_format(self) -> bool:
        """The files fit together, but FLAC is encoded again to get a correct header."""
        return self.is_stream_copy and self.target_codec == "flac"

    @property
    def joint_silence_ms(self) -> int | None:
        """MP3 or Opus copied: the longest silence each joint can get, in ms; None for anything else.

        Every file starts with the delay of its encoder and ends with the padding of its last
        frame.  A copy hides them only at the start and the end of the whole, so each joint keeps
        them as a short silence.  LAME delays MP3 by 1105 samples, the padding is less than a
        frame (1152 samples, 576 below 32 kHz); libopus by 312 samples, a frame is 960 (48 kHz).
        Measured with FFmpeg 9.0.2: MP3 at 44.1 kHz up to 50 ms, at 8 kHz up to 210 ms; Opus up
        to 20 ms.
        """
        if not self.is_stream_copy or len(self.steps) < 2:
            return None
        codec = self.steps[0].codec.lower()
        rate = self.steps[0].sample_rate
        if codec == "mp3" and rate > 0:
            samples = 1105 + (1152 if rate >= 32000 else 576)
        elif codec == "opus":
            samples, rate = 312 + 960, 48000
        else:
            return None
        return -(-samples * 1000 // rate)

    def joint_silence_text(self, language: str | None = None) -> str:
        """One sentence about the silence at the joints of a copy; empty when there is none."""
        if self.joint_silence_ms is None:
            return ""
        if language is None:
            from stitchcut.i18n.catalog import get_application_language
            language = get_application_language()
        if language == "pl":
            return (
                f"Na każdym złączeniu zostanie krótka cisza, do ok. {self.joint_silence_ms} ms "
                "(opóźnienie kodera i dopełnienie ostatniej ramki każdego pliku)."
            )
        return (
            f"Each joint gets a short silence, up to about {self.joint_silence_ms} ms "
            "(the encoder delay and the padding of the last frame of each file)."
        )

    @property
    def changes_sample_values(self) -> bool:
        """Nothing is thrown away, but the samples are recalculated, so it is not bit-exact."""
        if self.is_stream_copy:
            return False
        return any(s.resampling_needed or s.channels_changed or s.layout_change for s in self.steps)

    @property
    def has_mono_in_stereo(self) -> bool:
        """A mono file ends up in a stereo result, where FFmpeg lowers it by 3 dB on each channel."""
        return self.output_channels == 2 and self.target_channels == 2 and any(s.channels == 1 for s in self.steps)

    @property
    def silent_channel_steps(self) -> list[FileConversionStep]:
        """Files that get channels they do not have; those stay silent in the result.

        Not mono in a stereo result: both channels carry its sound there (see has_mono_in_stereo).
        """
        return [
            s for s in self.steps
            if s.silence_seconds is None
            and s.channels < self.output_channels
            and not (s.channels == 1 and self.output_channels == 2)
        ]

    def added_channels_text(self, is_pl: bool) -> str:
        """"2.1 → 5.1: a.wav, b.wav; stereo → 5.1: c.wav" for silent_channel_steps."""
        target = self.target_channel_layout or self._channels_short(self.output_channels, is_pl)
        groups: dict[str, list[str]] = {}
        for step in self.silent_channel_steps:
            source = step.layout_change[0] if step.layout_change else self._channels_short(step.channels, is_pl)
            groups.setdefault(f"{source} → {target}", []).append(step.source_path.name)
        return "; ".join(f"{change}: {', '.join(names[:3])}" for change, names in groups.items())

    @staticmethod
    def _channels_short(channels: int, is_pl: bool) -> str:
        if channels == 1:
            return "mono"
        if channels == 2:
            return "stereo"
        return f"{channels} {'kan.' if is_pl else 'ch'}"

    def _channels_long(self, channels: int, is_pl: bool) -> str:
        if channels == self.target_channels and channels > 2:
            name = self.get_channel_layout()
        else:
            name = {1: "mono", 2: "stereo"}.get(channels)
        unit = "kan." if is_pl else "ch"
        return f"{channels} {unit} ({name})" if name else f"{channels} {unit}"


    def bitrate_reason_text(self, language: str | None = None) -> str:
        """Why the MP3 or AAC bitrate has its value; empty for other targets."""
        if language is None:
            from stitchcut.i18n.catalog import get_application_language
            language = get_application_language()
        is_pl = language == "pl"
        if self.bitrate_reason == "best" and self.bitrate_source is not None:
            return (
                f"dobrana do najlepszego pliku wejściowego: {self.bitrate_source.name}"
                if is_pl
                else f"chosen for the best input file: {self.bitrate_source.name}"
            )
        if self.bitrate_reason == "minimum":
            return "najniższa używana przy kodowaniu od nowa" if is_pl else "the lowest used when encoding again"
        if self.bitrate_reason == "format_max":
            return (
                f"najwyższa, jaką ma MP3 przy {self.output_sample_rate} Hz"
                if is_pl
                else f"the highest MP3 has at {self.output_sample_rate} Hz"
            )
        return ""

    def get_detailed_description(self, language: str | None = None) -> str:
        """Comprehensive multi-line formatted text for dialogs, logs, and audit records."""
        if language is None:
            from stitchcut.i18n.catalog import get_application_language
            language = get_application_language()
        is_pl = language == "pl"

        def t(polish: str, english: str) -> str:
            return polish if is_pl else english

        def files(items: list[str]) -> str:
            return ", ".join(items[:3])

        lines: list[str] = []
        if self.mp4_aac_encoded_again:
            lines.append(t(
                "AAC z kilku plików w M4A jest kodowany od nowa: kopia zostawiłaby na każdym złączeniu krótką ciszę, "
                "a długość w nagłówku nie zgadzałaby się z dźwiękiem.",
                "AAC from several files in M4A is encoded again: a copy would leave a short silence at each joint, "
                "and the length in its header would not match the sound.",
            ))
        if self.reencodes_same_format:
            lines.append(t("Wszystkie pliki wejściowe mają zgodne parametry strumieni.", "All input files share compatible stream parameters."))
            lines.append(t(
                "FLAC zostanie zakodowany od nowa, bezstratnie: dźwięk pozostaje taki sam, a plik wynikowy ma poprawny nagłówek.",
                "FLAC will be encoded again, without loss: the sound stays the same and the result has a correct header.",
            ))
            return "\n".join(lines)
        if self.is_stream_copy:
            lines.append(t("Wszystkie pliki wejściowe mają zgodne parametry strumieni.", "All input files share compatible stream parameters."))
            if self.joint_silence_ms is not None:
                lines.append(t(
                    "Scalanie zostanie wykonane przez kopiowanie pakietów, bez ponownego kodowania: dźwięk plików nie traci jakości.",
                    "Merging will copy the packets, without re-encoding: the sound of the files loses no quality.",
                ))
                lines.append(self.joint_silence_text(language))
                return "\n".join(lines)
            lines.append(t(
                "Scalanie zostanie wykonane w trybie bezpośredniego kopiowania (bezstratnie, bez ponownego kodowania).",
                "Merging will be performed using direct stream copy (lossless, no re-encoding).",
            ))
            return "\n".join(lines)

        codec_desc = format_user_friendly_codec(self.target_codec, self.target_bit_depth)
        depth = f", {self.target_bit_depth}-bit" if self.target_bit_depth else ""
        channels = self._channels_long(self.output_channels, is_pl)
        lines.append(f"{t('Format docelowy', 'Target format')}: {self.target_format.upper()} ({t('kodek', 'codec')}: {codec_desc})")
        lines.append(f"{t('Parametry docelowe', 'Target parameters')}: {self.output_sample_rate} Hz, {channels}{depth}")
        if self.vorbis_quality is not None:
            reason = (
                f"{t('dobrana do najlepszego pliku wejściowego', 'chosen for the best input file')}: {self.vorbis_quality_source.name}"
                if self.vorbis_quality_source
                else t('najniższa używana przy kodowaniu od nowa', 'the lowest used when encoding again')
            )
            lines.append(f"{t('Jakość', 'Quality')}: {self.quality_desc}, {reason}")
        elif self.bitrate_reason is not None:
            lines.append(f"{t('Jakość', 'Quality')}: {self.quality_desc}, {self.bitrate_reason_text(language)}")

        if self.has_lossy_operations:
            lines.append(t(
                "\n⚠️ UWAGA: Operacja spowoduje nieodwracalną utratę jakości dźwięku:",
                "\n⚠️ WARNING: Operation will cause irreversible audio quality loss:",
            ))
            if self.is_lossy:
                lines.append(f" • {t('Kodowanie do formatu stratnego', 'Encoding to lossy format')} ({self.target_format.upper()}).")
            fewer_channels = [s.source_path.name for s in self.steps if s.channels > self.output_channels]
            if fewer_channels:
                lines.append(f" • {t('Mniej kanałów', 'Fewer channels')} ({channels}): {files(fewer_channels)}")
            lower_rate = [s.source_path.name for s in self.steps if s.sample_rate > self.output_sample_rate]
            if lower_rate:
                lines.append(f" • {t('Obniżenie częstotliwości próbkowania', 'Downsampling')}: {files(lower_rate)}")
            lower_depth = [s.source_path.name for s in self.steps if s.bit_depth_reduced]
            if lower_depth:
                lines.append(f" • {t('Obniżenie głębi bitowej', 'Bit depth reduction')}: {files(lower_depth)}")
            float_files = [s.source_path.name for s in self.steps if s.float_to_integer and not s.bit_depth_reduced]
            if float_files:
                lines.append(
                    f" • {t('Zamiana liczb zmiennoprzecinkowych na całkowite, wartości ponad 0 dBFS zostaną przycięte', 'Floating point samples become integers, values above 0 dBFS are clipped')}: "
                    f"{files(float_files)}"
                )
            if self.silent_channel_steps:
                lines.append(
                    f" • {t('Więcej kanałów niż w źródle, dodatkowe kanały będą ciche', 'More channels than the source, the extra channels are silent')}: "
                    f"{self.added_channels_text(is_pl)}"
                )
        elif self.changes_sample_values:
            lines.append(t(
                "\nTo nie jest kopia bit w bit: nic nie jest kodowane stratnie, ale próbki zostaną przeliczone.",
                "\nThis is not a bit-exact copy: nothing is encoded with loss, but the samples are recalculated.",
            ))
            resampled = [s.source_path.name for s in self.steps if s.resampling_needed]
            if resampled:
                lines.append(f" • {t('Przeliczenie na wyższą częstotliwość próbkowania', 'Conversion to a higher sample rate')}: {files(resampled)}")
            more_channels = [s.source_path.name for s in self.steps if s.channels_changed and (s.channels != 1 or self.output_channels > 2)]
            if more_channels:
                lines.append(f" • {t('Dodanie kanałów, poziomy kanałów mogą się zmienić', 'Channels are added, channel levels may change')}: {files(more_channels)}")
            if self.silent_channel_steps and self.output_channels > _MAX_NAMED_CHANNELS:
                lines.append(
                    f" • {t('Kanały pliku trafią na pierwsze miejsca, dodatkowe kanały będą ciche', 'The channels of the file take the first places, the extra channels are silent')}: "
                    f"{self.added_channels_text(is_pl)}"
                )
            other_layout = [s.source_path.name for s in self.steps if s.layout_change]
            if other_layout:
                lines.append(f" • {t('Inny układ kanałów, dźwięk trafi do najbliższych głośników', 'Another channel layout, the sound goes to the nearest speakers')}: {files(other_layout)}")
        else:
            lines.append(t(
                "\nKonwersja jest bezstratna: wszystkie próbki zachowują swoje wartości.",
                "\nConversion is lossless: every sample keeps its value.",
            ))

        if self.pcm_size_ratio:
            times = round(self.pcm_size_ratio)
            lines.append(t(
                f" • Pliki zostaną zapisane jako WAV PCM: bez przerw na złączeniach, ale wynik będzie około {times} razy większy niż pliki źródłowe.",
                f" • The files are saved as PCM WAV: no gaps at the joints, but the result is about {times} times larger than the source files.",
            ))

        if self.has_mono_in_stereo:
            mono_files = [s.source_path.name for s in self.steps if s.channels == 1]
            lines.append(
                f" • {t('Mono w wyniku stereo będzie o 3 dB ciszej niż w źródle (standard FFmpeg)', 'Mono in a stereo result is 3 dB quieter than in the source (FFmpeg standard)')}: "
                f"{files(mono_files)}"
            )

        lines.append(t("\nSzczegóły operacji dla plików wejściowych:", "\nPer-file transformation details:"))
        for i, step in enumerate(self.steps, 1):
            changes = self.get_step_change_signature(step, language=language)
            lines.append(f" {i}. {step.source_path.name}: {changes}")

        return "\n".join(lines)


# Opus and Vorbis store channels by their number, in fixed layouts.  The Opus encoder refuses
# anything else, and FFmpeg gives the Vorbis encoder any layout with the speakers renamed by
# number (the center of 4.0 becomes back left).  So a stream is first brought to a layout
# these formats have.  A layout that fits inside one keeps its channels and the others stay
# silent; a side channel uses the back speaker; a back center goes to both back speakers.
_NEAREST_STORED_LAYOUT = {
    "downmix": "stereo",
    "2.1": "5.1",
    "3.0(back)": "quad",
    "3.1": "5.1",
    "4.0": "5.1",
    "quad(side)": "quad",
    "4.1": "5.1",
    "5.0": "5.1",
    "5.0(side)": "5.1",
    "5.1(side)": "5.1",
    "6.0": "7.1",
    "6.0(front)": "7.1",
    "hexagonal": "7.1",
    "6.1": "7.1",
    "6.1(back)": "7.1",
    "6.1(front)": "7.1",
    "7.0": "7.1",
    "7.0(front)": "7.1",
    "7.1(wide)": "7.1",
    "7.1(wide-side)": "7.1",
    "octagonal": "7.1",
}
_LAYOUT_CHANNELS = {"mono": 1, "stereo": 2, "3.0": 3, "quad": 4, "5.0": 5, "5.1": 6, "6.1": 7, "7.1": 8}
# FFmpeg moves the channels of 5.0 and 6.1 in Opus (measured: the center of 5.0 comes back as
# back right), so Opus uses the next layout up.  In Vorbis both come back unchanged.
_OPUS_NOT_USED = {"5.0": "5.1", "6.1": "7.1"}
_DEFAULT_LAYOUT_BY_CHANNELS = {channels: name for name, channels in _LAYOUT_CHANNELS.items()}


def layout_for_encoder(target_format: str, layout: str | None, channels: int) -> str | None:
    """The layout a stream gets for the encoder of ``target_format``; None: leave it as it is."""
    if target_format not in ("opus", "ogg"):
        return layout
    stored = layout if layout in _LAYOUT_CHANNELS else _NEAREST_STORED_LAYOUT.get(layout or "")
    if stored is None and not layout:
        stored = _DEFAULT_LAYOUT_BY_CHANNELS.get(channels)
    if target_format == "opus":
        stored = _OPUS_NOT_USED.get(stored, stored)
    return stored


# Nominal bitrate in kb/s of Vorbis qualities 0 to 10, measured on FFmpeg's libvorbis.  It depends
# on the sample rate and the channels, so a bitrate alone does not say which quality it means.
_VORBIS_KBPS_BY_RATE = {
    8000: {1: (14, 16, 19, 22, 25, 28, 30, 33, 36, 39, 41), 2: (18, 22, 27, 31, 36, 41, 45, 50, 54, 59, 63)},
    11025: {1: (20, 23, 26, 29, 32, 35, 38, 41, 44, 47, 49), 2: (26, 32, 38, 44, 50, 57, 63, 69, 75, 81, 87)},
    16000: {1: (24, 32, 40, 48, 56, 64, 71, 78, 85, 92, 99), 2: (34, 45, 56, 66, 77, 88, 104, 121, 138, 155, 171)},
    22050: {1: (24, 30, 35, 40, 45, 50, 58, 66, 74, 82, 89), 2: (36, 45, 56, 66, 77, 88, 104, 121, 138, 155, 171)},
    32000: {1: (42, 52, 64, 72, 78, 86, 92, 110, 120, 140, 189), 2: (56, 70, 90, 112, 120, 150, 180, 200, 230, 300, 379)},
    44100: {
        1: (48, 60, 70, 80, 86, 96, 110, 120, 140, 160, 239),
        2: (64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 499),
        6: (120, 168, 228, 276, 324, 450, 576, 720, 840, 1080, 1439),
    },
}
_VORBIS_DEFAULT_QUALITY = 6
_VORBIS_MIN_QUALITY = 6
_VORBIS_BEST_QUALITY = 10
# libvorbis writes 0xFFFFFFFF as its nominal bitrate at rates it has no setting for (e.g. 96 kHz).
_BITRATE_NOT_SET = 2**31


# More channels than this have no speakers FFmpeg can mix down or convert between reliably.
_MAX_NAMED_CHANNELS = 8
# What each format holds (measured on FFmpeg's encoders); others take as many as FFmpeg handles.
_CHANNEL_LIMITS = {
    "mp3": 2, "wma": 2, "ac3": 6, "eac3": 6,
    "flac": 8, "mka": 8, "m4a": 8, "aac": 8, "mp4": 8, "opus": 8,
}
# The concat filter needs channels with names ("N channels" is refused), and FFmpeg's converter
# takes a set of names only when left and right come in pairs.  Files with more than 8 channels
# rarely have real speakers, so these names only keep each channel in its position.
_CHANNEL_NAME_PAIRS = (
    "FL+FR", "BL+BR", "FLC+FRC", "SL+SR", "TFL+TFR", "TBL+TBR", "DL+DR", "WL+WR", "SDL+SDR", "TSL+TSR", "BFL+BFR",
    "SSL+SSR", "TTL+TTR", "BIL+BIR",
)
_SINGLE_CHANNEL_NAMES = ("FC", "BC", "TC", "TFC", "TBC", "BFC", "LFE", "LFE2")
# FFmpeg's own order of the names: a file holds its channels in this order.
_CHANNEL_NAME_ORDER = (
    "FL", "FR", "FC", "LFE", "BL", "BR", "FLC", "FRC", "BC", "SL", "SR", "TC", "TFL", "TFC", "TFR", "TBL", "TBC", "TBR",
    "DL", "DR", "WL", "WR", "SDL", "SDR", "LFE2", "TSL", "TSR", "BFC", "BFL", "BFR", "SSL", "SSR", "TTL", "TTR", "BIL", "BIR",
)
# A conversion cannot have more channels than names; a plain copy of WAV has no such limit.
_MAX_CONVERTED_CHANNELS = 2 * len(_CHANNEL_NAME_PAIRS) + len(_SINGLE_CHANNEL_NAMES)


def _named_layout_for_positions(channels: int) -> str:
    """A set of ``channels`` FFmpeg channel names that its converter accepts."""
    pairs = min(channels // 2, len(_CHANNEL_NAME_PAIRS))
    singles = channels - 2 * pairs
    return "+".join((*_CHANNEL_NAME_PAIRS[:pairs], *_SINGLE_CHANNEL_NAMES[:singles]))


def _ordered_channel_names(channels: int) -> list[str]:
    """The names of _named_layout_for_positions in the order the channels have in a file."""
    return sorted(_named_layout_for_positions(channels).split("+"), key=_CHANNEL_NAME_ORDER.index)


def channel_limit_for(target_format: str, channels: int) -> int | None:
    """What ``target_format`` holds when it cannot take ``channels``; None when it can.

    Up to 8 channels nothing is refused: mixing those down is ordinary and said by the plan.
    """
    if channels <= _MAX_NAMED_CHANNELS:
        return None
    limit = _CHANNEL_LIMITS.get(target_format, _MAX_CONVERTED_CHANNELS)
    return limit if channels > limit else None


def too_many_channels_sentence(target_format: str, channels: int, limit: int, language: str | None = None) -> str:
    if language is None:
        from stitchcut.i18n.catalog import get_application_language
        language = get_application_language()
    name = target_format.upper()
    if limit == _MAX_CONVERTED_CHANNELS:
        return (
            f"Plik ma {channels} kanałów, a konwersja obsługuje najwyżej {limit}. Tak wielu kanałów nie da się przekonwertować, także do WAV: scal tylko pliki WAV o tych samych parametrach."
            if language == "pl"
            else f"A file has {channels} channels and conversion handles {limit} at most. So many channels cannot be converted, not even to WAV: merge only WAV files with the same parameters."
        )
    return (
        f"Plik ma {channels} kanałów, a {name} mieści najwyżej {limit}. Wybierz WAV (albo AIFF lub OGG, gdy pierwszy plik jest w tym formacie), który zachowa wszystkie kanały."
        if language == "pl"
        else f"A file has {channels} channels and {name} holds {limit} at most. Choose WAV (or AIFF or OGG when the first file is in that format), which keeps every channel."
    )


# WMA below this sample rate is not accepted, as a result or as an input.  FFmpeg's WMA
# decoder leaves out the first frame of a file, 512 samples up to 16 kHz (measured, 100 Hz to
# 48 kHz): 64 ms at 8 kHz, about as much as at 44.1 kHz (2048 samples, 46 ms), but 128 ms at
# 4 kHz, half a second at 1 kHz, and under 500 Hz a file shorter than a second vanishes.
WMA_LOWEST_RATE = 8000
_WMA_FRAME_BELOW_LOWEST_RATE = 512

# Sample rates the encoders take, measured on FFmpeg's encoders; others take any rate (they
# convert it themselves, or store it as it is).  Vorbis: libvorbis refuses above 200 kHz.  FLAC
# stores the rate in 20 bits.  WMA: the result has at most 48 kHz (see _encoder_output_rate);
# the encoder itself takes 3 Hz, but see WMA_LOWEST_RATE.
_ENCODER_RATE_RANGE = {"libvorbis": (1, 200_000), "flac": (1, 1_048_575), "wmav2": (WMA_LOWEST_RATE, 48_000)}


def sample_rate_range_for(target_codec: str) -> tuple[int, int] | None:
    """(lowest, highest) sample rate the encoder of ``target_codec`` takes; None: any."""
    return _ENCODER_RATE_RANGE.get(target_codec)


def unsupported_rate_for(target_codec: str, sample_rate: int) -> tuple[int, int, int] | None:
    """(rate, lowest, highest) when the encoder does not take ``sample_rate``; None when it does."""
    limits = sample_rate_range_for(target_codec)
    if limits is None or sample_rate <= 0 or limits[0] <= sample_rate <= limits[1]:
        return None
    return (sample_rate, *limits)


# The encoder a cut to this format runs.
_CUT_ENCODERS = {"flac": "flac", "ogg": "libvorbis"}


def cut_rate_problem(target_format: str, sample_rate: int) -> tuple[int, int, int] | None:
    """(rate, lowest, highest) when a cut to ``target_format`` cannot take ``sample_rate``."""
    return unsupported_rate_for(_CUT_ENCODERS.get(target_format, ""), sample_rate)


def unsupported_rate_sentence(target_format: str, rate: int, lowest: int, highest: int, language: str | None = None) -> str:
    if language is None:
        from stitchcut.i18n.catalog import get_application_language
        language = get_application_language()
    name = target_format.upper()
    if language == "pl":
        limit = f"mieści najwyżej {highest} Hz" if rate > highest else f"potrzebuje co najmniej {lowest} Hz"
        return f"Plik ma częstotliwość próbkowania {rate} Hz, a {name} {limit}. Wybierz WAV, który zachowa tę częstotliwość."
    limit = f"takes {highest} Hz at most" if rate > highest else f"needs at least {lowest} Hz"
    return f"A file has a sample rate of {rate} Hz and {name} {limit}. Choose WAV, which keeps this sample rate."


def low_rate_wma_file(metas: Sequence[MediaMetadata]) -> tuple[str, int] | None:
    """(file name, rate) of the first WMA file below WMA_LOWEST_RATE; None when there is none."""
    for meta in metas:
        audio = meta.primary_audio if meta is not None else None
        if audio is not None and (audio.codec_name or "").lower() in ("wmav1", "wmav2") and 0 < audio.sample_rate < WMA_LOWEST_RATE:
            return meta.path.name, audio.sample_rate
    return None


def low_rate_wma_sentence(name: str, rate: int, language: str | None = None) -> str:
    """Why a WMA file at a very low sample rate is not taken.  WAV would not help: the file is WMA."""
    if language is None:
        from stitchcut.i18n.catalog import get_application_language
        language = get_application_language()
    lost_ms = round(_WMA_FRAME_BELOW_LOWEST_RATE / rate * 1000)
    if language == "pl":
        return (
            f"Plik {name} to WMA o częstotliwości próbkowania {rate} Hz. FFmpeg odczytuje taki plik bez pierwszych "
            f"{lost_ms} ms nagrania, a krótszy znika całkiem. WMA jest przyjmowany od {WMA_LOWEST_RATE} Hz."
        )
    return (
        f"The file {name} is WMA at a sample rate of {rate} Hz. FFmpeg reads such a file without its first "
        f"{lost_ms} ms, and a shorter one vanishes completely. WMA is taken from {WMA_LOWEST_RATE} Hz."
    )


def _has_lfe(layout: str | None, channels: int) -> bool:
    """A layout with a low-frequency channel (5.1, 2.1, 7.1(wide)...); 6 channels without a name are 5.1."""
    return ".1" in (layout or "") or (not layout and channels == 6)


def ogg_lfe_is_louder(stored_layout: str | None, sources: Sequence[AudioStreamInfo | None]) -> bool:
    """libvorbis stores the LFE of 5.1 louder (not of 7.1); only when a source has an LFE to change."""
    return stored_layout == "5.1" and any(s is not None and _has_lfe(s.channel_layout, s.channels) for s in sources)


def ogg_lfe_sentence(language: str | None = None) -> str:
    """Measured on FFmpeg's libvorbis, a tone in the LFE of 5.1: +0.2 dB at 10 Hz, +1.7 dB at 60 Hz,
    +2.5 dB at 200 Hz (both Vorbis decoders alike); above, the encoder cuts the LFE off.  7.1: +0.06 dB."""
    if language is None:
        from stitchcut.i18n.catalog import get_application_language
        language = get_application_language()
    if language == "pl":
        return (
            "OGG zapisuje kanał LFE układu 5.1 głośniej: do około 2,5 dB, tym mocniej, im wyższy bas "
            "(cecha kodera libvorbis). Żeby LFE się nie zmienił, wybierz FLAC (bez straty) albo OPUS."
        )
    return (
        "OGG stores the LFE channel of 5.1 louder: up to about 2.5 dB, more for higher bass (a trait of the "
        "libvorbis encoder). To keep the LFE as it is, choose FLAC (lossless) or OPUS."
    )


def unknown_wma_note(metas: Sequence[MediaMetadata], language: str | None = None) -> str:
    """The sentence for WMA files whose metadata says neither FFmpeg nor Microsoft; "" when none.

    A WMA made by FFmpeg loses its first frame when FFmpeg reads it (see ``ffmpeg_wma_delay``);
    without the metadata the program cannot tell, so it says so instead of guessing.
    """
    unknown = [m for m in metas if unknown_wma_maker(m)]
    if not unknown:
        return ""
    if language is None:
        from stitchcut.i18n.catalog import get_application_language
        language = get_application_language()
    first = unknown[0]
    audio = first.primary_audio
    lost_ms = round((wma_frame_samples(audio.codec_name, audio.sample_rate) + 3) / audio.sample_rate * 1000)
    name = first.path.name + (f" (+{len(unknown) - 1})" if len(unknown) > 1 else "")
    if language == "pl":
        return (
            f"Plik {name} nie podaje, jakim programem go zakodowano. Jeśli zrobił go program oparty na FFmpeg, "
            f"pierwsze {lost_ms} ms nagrania zginą."
        )
    return f"The file {name} does not say which program encoded it. If a program based on FFmpeg made it, its first {lost_ms} ms will be lost."


def layout_with_added_channels(target_format: str, layout: str | None, channels: int) -> str | None:
    """The layout of the result when this format stores a stream with more channels; else None."""
    stored = layout_for_encoder(target_format, layout, channels)
    return stored if _LAYOUT_CHANNELS.get(stored or "", 0) > channels else None


def _vorbis_kbps(sample_rate: int, channels: int) -> tuple[float, ...]:
    """Nominal bitrates of the Vorbis qualities at these parameters."""
    band = next((rate for rate in _VORBIS_KBPS_BY_RATE if sample_rate <= rate), 44100)
    by_channels = _VORBIS_KBPS_BY_RATE[band]
    if channels in by_channels:
        return by_channels[channels]
    # Other channel counts have no coupling between channels (measured: 3 to 8 channels at 44.1 kHz).
    return tuple(kbps * channels for kbps in by_channels[1])


def _source_kbps(meta: MediaMetadata, audio: AudioStreamInfo) -> float | None:
    """Bitrate of the stream: its own, or the file's average when the file holds only this stream."""
    if audio.bit_rate and audio.bit_rate < _BITRATE_NOT_SET:
        return audio.bit_rate / 1000
    if not meta.video_streams and len(meta.audio_streams) == 1 and meta.duration > 0 and meta.size_bytes > 0:
        return meta.size_bytes * 8 / meta.duration / 1000
    return None


def _source_vorbis_quality(meta: MediaMetadata, audio: AudioStreamInfo) -> int:
    """The Vorbis quality that loses nothing visible of this stream.  Rounded up, never down."""
    if not is_lossy_codec(audio.codec_name):
        return _VORBIS_BEST_QUALITY
    kbps = _source_kbps(meta, audio)
    if kbps is None or audio.sample_rate <= 0 or audio.channels <= 0:
        return _VORBIS_DEFAULT_QUALITY
    table = _vorbis_kbps(audio.sample_rate, audio.channels)
    tolerance = 0.98  # a measured bitrate falls just below the nominal one
    return next((q for q, nominal in enumerate(table) if nominal >= kbps * tolerance), _VORBIS_BEST_QUALITY)


def _choose_vorbis_quality(metas: Sequence[MediaMetadata]) -> tuple[int, Path | None]:
    """The quality of the best input and that input; never below the minimum (then no input).

    Coding again always loses something: the same low quality a second time loses more than
    the minimum does (measured on a q3 source: error 828 at q3, 434 at q6).
    """
    rated = [(_source_vorbis_quality(m, m.primary_audio), m.path) for m in metas if m.primary_audio]
    best = max(rated, key=lambda item: item[0], default=None)
    if best is None or best[0] <= _VORBIS_MIN_QUALITY:
        return _VORBIS_MIN_QUALITY, None
    return best


def cut_vorbis_quality(source: MediaMetadata | None) -> int:
    """Vorbis quality of a cut to OGG: as in a merge, the quality of the source, at least q6."""
    return _choose_vorbis_quality([source] if source is not None else [])[0]


# MP3 and AAC encoded again: the bitrate of the best input, never below this.
_MIN_REENCODE_KBPS = 192
# Constant bitrates of MPEG-1 Layer III from the minimum up.  Under 32 kHz MP3 is MPEG-2 (at most
# 160 kb/s) or MPEG-2.5 (at most 64 kb/s): libmp3lame then writes its maximum (measured).
_MP3_KBPS = (192, 224, 256, 320)
_MP3_MAX_KBPS_BELOW = ((16000, 64), (32000, 160))
# AAC has no fixed steps; these keep the bitrate a round number.  A lossless input asks for
# this much per channel (320 kb/s for stereo).
_AAC_KBPS_STEP = 32
_AAC_LOSSLESS_KBPS_PER_CHANNEL = 160
_BITRATE_REASONS = ("best", "minimum", "format_max")


def _source_bitrate_need(meta: MediaMetadata, audio: AudioStreamInfo, lossless_kbps: int) -> float:
    """The bitrate that keeps what this stream has: its own, or ``lossless_kbps`` without loss."""
    if not is_lossy_codec(audio.codec_name):
        return lossless_kbps
    kbps = _source_kbps(meta, audio)
    # A measured bitrate falls just below the nominal one; an unknown one counts as the minimum.
    return kbps * 0.98 if kbps is not None else _MIN_REENCODE_KBPS


def _choose_reencode_bitrate(
    metas: Sequence[MediaMetadata], target_format: str, sample_rate: int, channels: int,
) -> tuple[int, str, Path | None]:
    """Bitrate for MP3 or AAC encoded again: (kb/s, one of _BITRATE_REASONS, the deciding input)."""
    if target_format == "mp3":
        cap = next((kbps for below, kbps in _MP3_MAX_KBPS_BELOW if sample_rate < below), None)
        if cap is not None:
            return cap, "format_max", None
        lossless_kbps = _MP3_KBPS[-1]
    else:
        lossless_kbps = max(_MIN_REENCODE_KBPS, _AAC_LOSSLESS_KBPS_PER_CHANNEL * channels)
    rated = [(_source_bitrate_need(m, m.primary_audio, lossless_kbps), m.path) for m in metas if m.primary_audio]
    need, source = max(rated, key=lambda item: item[0], default=(0.0, None))
    if need <= _MIN_REENCODE_KBPS:
        return _MIN_REENCODE_KBPS, "minimum", None
    if target_format == "mp3":
        return next((kbps for kbps in _MP3_KBPS if kbps >= need), _MP3_KBPS[-1]), "best", source
    steps = -(-int(need) // _AAC_KBPS_STEP)
    return steps * _AAC_KBPS_STEP, "best", source


def _encoder_output_rate(target_format: str, sample_rate: int) -> int:
    """Sample rate of the file after the encoder (measured on FFmpeg's encoders)."""
    if target_format == "opus":
        return 48000
    if target_format == "mp3":
        return min(sample_rate, 48000)
    if target_format in ("m4a", "aac", "mp4"):
        return min(sample_rate, 96000)
    if target_format in ("wma", "ac3", "eac3"):
        return min(sample_rate, 48000)
    return sample_rate


def _encoder_output_channels(target_format: str, channels: int) -> int:
    """Channels of the file after the encoder: libmp3lame stores two at most, AC-3 six."""
    if target_format == "mp3":
        return min(channels, 2)
    return min(channels, 6) if target_format in ("ac3", "eac3") else channels


def build_conversion_plan(
    input_metadatas: Sequence[MediaMetadata],
    target_format: str = "auto",
    custom_target_path: Path | None = None,
    output_path: Path | None = None,
) -> ConversionPlan:
    """Constructs a consolidated ConversionPlan based on input stream metadata and target format."""
    target_dest = output_path or custom_target_path
    if not input_metadatas:
        return ConversionPlan(
            target_format="wav",
            target_codec="pcm_s16le",
            target_sample_rate=44100,
            target_channels=2,
            target_bit_depth=16,
            is_stream_copy=True,
            is_lossy=False,
            has_lossy_operations=False,
        )

    first_meta = input_metadatas[0]
    first_ext = first_meta.path.suffix.lstrip(".").lower()
    all_same_ext = len({m.path.suffix.lower() for m in input_metas_clean(input_metadatas)}) == 1

    # Resolve target format
    effective_target_fmt = target_format.lower() if target_format not in ("auto", None, "") else (first_ext or "wav")
    if target_dest is not None and target_dest.suffix:
        effective_target_fmt = target_dest.suffix.lstrip(".").lower()

    # Determine codecs and target capabilities
    audio_streams: list[AudioStreamInfo] = []
    for m in input_metadatas:
        if m.primary_audio:
            audio_streams.append(m.primary_audio)

    all_same_codec = len({s.codec_name for s in audio_streams}) <= 1
    all_same_sr = len({s.sample_rate for s in audio_streams if s.sample_rate > 0}) <= 1
    all_same_ch = len({s.channels for s in audio_streams if s.channels > 0}) <= 1
    all_same_depth = len({s.bit_depth for s in audio_streams}) <= 1
    all_same_layout = len({s.channel_layout for s in audio_streams if s.channel_layout}) <= 1

    copy_possible = (
        all_same_ext
        and all_same_codec
        and all_same_sr
        and all_same_ch
        and all_same_depth
        and all_same_layout
        and (effective_target_fmt == first_ext)
        and can_join_by_copy(audio_streams)
        # By the content, not the name: MP3 called .wav would be copied into a WAV as MP3.
        and all(extension_fits_content(effective_target_fmt, s.codec_name) for s in audio_streams)
    )
    # The packets would fit, but a copy of AAC into one M4A is not continuous.
    mp4_aac_encoded_again = copy_possible and aac_joined_in_mp4(audio_streams, effective_target_fmt)
    is_stream_copy = copy_possible and not mp4_aac_encoded_again

    # Codec mappings
    codec_map = {
        "wav": "pcm_s16le",
        "flac": "flac",
        "mp3": "libmp3lame",
        "m4a": "aac",
        "aac": "aac",
        "opus": "libopus",
        "ogg": "libvorbis",
        "mp4": "aac",
        "wma": "wmav2",
        "ac3": "ac3",
        "eac3": "eac3",
        "mka": "flac",
        "aiff": "pcm_s16be",
        "wv": "wavpack",
    }
    # .aif and .aifc are AIFF too.  A file type without its own entry (e.g. .w64 or .caf added with
    # "All files") gets PCM with the bit depth of the inputs, as WAV does; before, it got 16-bit PCM
    # while the plan said 24-bit and lossless.
    codec_key = {"aif": "aiff", "aifc": "aiff"}.get(effective_target_fmt, effective_target_fmt)
    pcm_like_wav = codec_key == "wav" or codec_key not in codec_map
    target_codec = codec_map.get(codec_key, "pcm_s16le")
    # "Auto" with lossless files led by ALAC stays ALAC.  Choosing M4A in the list means AAC.
    if (
        effective_target_fmt == "m4a"
        and target_format in ("auto", None, "")
        and audio_streams
        and audio_streams[0].codec_name == "alac"
        and not any(is_lossy_codec(s.codec_name) for s in audio_streams)
    ):
        target_codec = "alac"
    is_lossy_target = is_lossy_codec(target_codec) or is_lossy_codec(effective_target_fmt)

    # Determine target sample rate (preserve first or max sample rate)
    sample_rates = [s.sample_rate for s in audio_streams if s.sample_rate > 0]
    target_sr = sample_rates[0] if sample_rates else 44100
    if not all_same_sr and sample_rates:
        target_sr = max(sample_rates)

    # Determine target channels: upmix to stereo if any stereo input exists
    channels_list = [s.channels for s in audio_streams if s.channels > 0]
    target_channels = max(channels_list) if channels_list else 2
    # A named layout only: ffprobe can also report "unknown" or "6 channels (FL+...)".
    target_channel_layout = next(
        (
            s.channel_layout
            for s in audio_streams
            if s.channels == target_channels
            and s.channel_layout
            and s.channel_layout != "unknown"
            and re.fullmatch(r"[\w.()+-]+", s.channel_layout)
        ),
        None,
    )

    if effective_target_fmt in ("opus", "ogg") and not is_stream_copy:
        target_channel_layout = layout_for_encoder(effective_target_fmt, target_channel_layout, target_channels)
        target_channels = _LAYOUT_CHANNELS.get(target_channel_layout, target_channels)

    # The WMA encoder takes two channels at most and, unlike MP3, converts nothing by itself.
    if effective_target_fmt == "wma" and target_channels > 2:
        target_channels = 2
        target_channel_layout = "stereo"

    # Target bit depth
    target_bit_depth: int | None = None
    if not is_lossy_target:
        bit_depths = [s.bit_depth for s in audio_streams if s.bit_depth]
        target_bit_depth = max(bit_depths) if bit_depths else 16
        if pcm_like_wav:
            if target_bit_depth == 24:
                target_codec = "pcm_s24le"
            elif target_bit_depth == 32:
                target_codec = "pcm_s32le"
            elif target_bit_depth == 64:
                # 64-bit floats also hold every integer up to 32 bits; 64-bit integers do not fit them.
                has_s64 = any((s.codec_name or "").startswith("pcm_s64") for s in audio_streams)
                target_codec = "pcm_s64le" if has_s64 else "pcm_f64le"
            else:
                target_bit_depth = 16
                target_codec = "pcm_s16le"
        elif target_codec in ("flac", "alac"):
            # FFmpeg's FLAC and ALAC encoders store 16 or 24 bits.
            target_bit_depth = 24 if target_bit_depth > 16 else 16
        elif codec_key == "aiff":
            target_bit_depth = 16 if target_bit_depth <= 16 else (24 if target_bit_depth <= 24 else 32)
            target_codec = f"pcm_s{target_bit_depth}be"

    # WavPack stores floats too: float inputs stay floats.  A 32-bit float holds every integer
    # of up to 24 bits; with a 32-bit integer input or a 64-bit float the join stays in integers
    # and the plan says that the floats become integers.
    target_stores_float = (
        target_codec == "wavpack"
        and not is_lossy_target
        and any(stores_float_samples(s) for s in audio_streams)
        and all((s.bit_depth or 16) <= (32 if stores_float_samples(s) else 24) for s in audio_streams)
    )

    output_sr = _encoder_output_rate(effective_target_fmt, target_sr)
    output_ch = _encoder_output_channels(effective_target_fmt, target_channels)

    steps: list[FileConversionStep] = []
    has_lossy_operations = is_lossy_target

    for m in input_metadatas:
        audio = m.primary_audio
        c_name = audio.codec_name if audio else "unknown"
        sr = audio.sample_rate if audio else output_sr
        ch = audio.channels if audio else output_ch
        bd = audio.bit_depth if audio else None

        needs_tc = not is_stream_copy
        resample_needed = (sr != output_sr)
        ch_changed = (ch != output_ch)
        bd_reduced = bool(bd and target_bit_depth and bd > target_bit_depth)
        is_lossy_src = is_lossy_codec(c_name)
        layout_change = None
        src_layout = audio.channel_layout if audio else None
        if output_ch == target_channels and target_channels > 2 and target_channel_layout and src_layout:
            if src_layout != target_channel_layout:
                layout_change = (src_layout, target_channel_layout)

        step = FileConversionStep(
            source_path=m.path,
            codec=c_name,
            sample_rate=sr,
            channels=ch,
            bit_depth=bd,
            target_codec=target_codec,
            target_sample_rate=output_sr,
            target_channels=output_ch,
            target_bit_depth=target_bit_depth,
            needs_transcode=needs_tc,
            resampling_needed=resample_needed,
            channels_changed=ch_changed,
            bit_depth_reduced=bd_reduced,
            is_lossy_source=is_lossy_src,
            is_lossy_target=is_lossy_target,
            layout_change=layout_change,
            silence_seconds=None if audio else m.duration,
            stores_float=stores_float_samples(audio),
            target_stores_float=target_stores_float,
        )
        steps.append(step)
        if step.causes_quality_loss:
            has_lossy_operations = True

    bitrate_kbps: int | None = None
    quality_desc: str = ""
    vorbis_quality: int | None = None
    vorbis_quality_source: Path | None = None
    bitrate_reason: str | None = None
    bitrate_source: Path | None = None
    if effective_target_fmt == "mp3" or (effective_target_fmt in ("m4a", "mp4", "aac") and target_codec == "aac"):
        bitrate_kbps, bitrate_reason, bitrate_source = _choose_reencode_bitrate(
            input_metadatas, effective_target_fmt, output_sr, output_ch,
        )
        quality_desc = f"{bitrate_kbps} kbps CBR" if effective_target_fmt == "mp3" else f"{bitrate_kbps} kbps AAC"
    elif effective_target_fmt == "opus":
        bitrate_kbps = 128
        quality_desc = "128 kbps VBR"
    elif effective_target_fmt == "wma":
        bitrate_kbps = 192
        quality_desc = "192 kbps WMA"
    elif target_codec == "libvorbis":
        vorbis_quality, vorbis_quality_source = _choose_vorbis_quality(input_metadatas)
        kbps = _vorbis_kbps(output_sr, output_ch)[vorbis_quality]
        quality_desc = f"q{vorbis_quality} (~{round(kbps)} kbps)"
    elif not has_lossy_operations and not any(s.resampling_needed or s.channels_changed or s.layout_change for s in steps):
        quality_desc = "Lossless (PCM / Lossless)"

    too_many_channels: tuple[int, int] | None = None
    if not is_stream_copy and channels_list:
        limit = channel_limit_for(effective_target_fmt, max(channels_list))
        if limit is not None:
            too_many_channels = (max(channels_list), limit)

    # A copy runs no encoder.  FLAC + FLAC is encoded again, but no FLAC file is beyond the limits.
    unsupported_rate = None if is_stream_copy else unsupported_rate_for(target_codec, output_sr)

    pcm_size_ratio: float | None = None
    if target_codec.startswith("pcm_") and any(is_block_coded(s.codec_name) for s in audio_streams):
        source_bytes = sum(m.size_bytes for m in input_metadatas)
        seconds = sum(m.duration for m in input_metadatas)
        result_bytes = seconds * target_sr * target_channels * (target_bit_depth or 16) / 8
        if source_bytes > 0 and result_bytes > 0:
            pcm_size_ratio = result_bytes / source_bytes

    return ConversionPlan(
        target_format=effective_target_fmt,
        target_codec=target_codec,
        target_sample_rate=target_sr,
        target_channels=target_channels,
        target_bit_depth=target_bit_depth,
        is_stream_copy=is_stream_copy,
        is_lossy=is_lossy_target,
        has_lossy_operations=has_lossy_operations,
        steps=steps,
        bitrate_kbps=bitrate_kbps,
        quality_desc=quality_desc,
        target_channel_layout=target_channel_layout,
        output_sample_rate=output_sr,
        output_channels=output_ch,
        pcm_size_ratio=pcm_size_ratio,
        vorbis_quality=vorbis_quality,
        vorbis_quality_source=vorbis_quality_source,
        bitrate_reason=bitrate_reason,
        bitrate_source=bitrate_source,
        too_many_channels=too_many_channels,
        unsupported_rate=unsupported_rate,
        low_rate_wma=low_rate_wma_file(input_metadatas),
        mp4_aac_encoded_again=mp4_aac_encoded_again,
        stores_float=target_stores_float,
    )


def input_metas_clean(metas: Sequence[MediaMetadata]) -> list[MediaMetadata]:
    """Helper returning non-empty metadata items."""
    return [m for m in metas if m is not None]
