"""Internationalization catalog and runtime translator for StitchCut.

Provides instantaneous, zero-restart language switching between English ('en')
and Polish ('pl') using Qt's QTranslator and LanguageChange dispatch mechanism.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QObject, QTranslator

logger = logging.getLogger(__name__)

# Complete translation mapping: English source string -> Polish translation
POLISH_TRANSLATIONS: dict[str, str] = {
    # Application & Tabs
    "StitchCut - Audio Stitching & Batch Slicing": "StitchCut - Scalanie i Wycinanie Nagrań Audio",
    "Merge": "Scalanie",
    "Cut": "Wycinanie",
    "Queue": "Kolejka",
    "History": "Historia",
    "Settings": "Ustawienia",
    "About": "O programie",
    "Ready": "Gotowy",
    "The queue or the history could not be saved because its file is in use, for example by an antivirus or OneDrive. Changes since the last save will be lost if you close now. Close anyway?": "Nie udało się zapisać kolejki lub historii, bo plik jest zajęty, na przykład przez antywirusa lub OneDrive. Jeśli zamkniesz teraz, zmiany od ostatniego zapisu przepadną. Zamknąć mimo to?",
    "the lowest used when encoding again": "najniższa używana przy kodowaniu od nowa",
    "The output folder must be a full path, for example C:/Music.": "Folder docelowy musi być pełną ścieżką, na przykład C:/Muzyka.",
    "Windows reserves the name '{0}', so it cannot be a folder. Choose another folder.": "Windows rezerwuje nazwę '{0}', więc nie może to być folder. Wybierz inny folder.",
    "The queue could not be saved because the disk of the data folder is full. It will be saved once there is room.": "Nie udało się zapisać kolejki, bo dysk folderu danych jest pełny. Zostanie zapisana, gdy będzie miejsce.",
    "The queue or the history could not be saved because the disk of the data folder is full. Changes since the last save will be lost if you close now. Close anyway?": "Nie udało się zapisać kolejki lub historii, bo dysk folderu danych jest pełny. Jeśli zamkniesz teraz, zmiany od ostatniego zapisu przepadną. Zamknąć mimo to?",
    "The queue could not be saved because its file is in use. It will be saved once the file is free.": "Nie udało się zapisać kolejki, bo jej plik jest zajęty. Zostanie zapisana, gdy plik się zwolni.",
    "The settings and the last session could not be read because their file is in use by another program, for example an antivirus or OneDrive. The default settings are used now. The saved ones are kept, so what you change now will not be saved. Restart StitchCut once the file is free.": "Nie udało się odczytać ustawień i ostatniej sesji, bo ich plik jest zajęty przez inny program, na przykład antywirusa lub OneDrive. Teraz działają ustawienia domyślne. Zapisane zostają nietknięte, więc to, co teraz zmienisz, nie zostanie zapisane. Uruchom StitchCut ponownie, gdy plik się zwolni.",
    "The saved queue could not be read because its file is in use by another program. It is kept, and its tasks will appear here once the file is free.": "Nie udało się odczytać zapisanej kolejki, bo jej plik jest zajęty przez inny program. Zostaje nietknięta, a jej zadania pojawią się tutaj, gdy plik się zwolni.",
    "The history could not be read because its file is in use by another program. It is kept, and it will appear here once the file is free.": "Nie udało się odczytać historii, bo jej plik jest zajęty przez inny program. Zostaje nietknięta i pojawi się tutaj, gdy plik się zwolni.",
    "Hide": "Ukryj",
    "Windows removes the dot or the space at the end of the folder name '{0}', so the result would be saved in another folder. Remove it from the end of the name.": "Windows usuwa kropkę lub spację z końca nazwy folderu '{0}', więc wynik trafiłby do innego folderu. Usuń ją z końca nazwy.",
    "The settings file was damaged, so the default settings are used. The old file is kept as {0}": "Plik ustawień był uszkodzony, więc działają ustawienia domyślne. Stary plik zachowano jako {0}",
    "The queue file was damaged, so the queue starts empty. The old file is kept as {0}": "Plik kolejki był uszkodzony, więc kolejka zaczyna się od nowa. Stary plik zachowano jako {0}",
    "The history file was damaged, so the history starts empty. The old file is kept as {0}": "Plik historii był uszkodzony, więc historia zaczyna się od nowa. Stary plik zachowano jako {0}",
    "More channels than the source, the extra channels are silent:": "Więcej kanałów niż w źródle, dodatkowe kanały będą ciche:",
    "chosen for the best input file:": "dobrana do najlepszego pliku wejściowego:",
    "The result has more channels than the source, the extra channels are silent.": "Wynik ma więcej kanałów niż źródło, dodatkowe kanały będą ciche.",
    "OPUS stores {0} as {1}, the extra channels are silent.": "OPUS zapisuje {0} jako {1}, dodatkowe kanały będą ciche.",
    "OGG stores {0} as {1}, the extra channels are silent.": "OGG zapisuje {0} jako {1}, dodatkowe kanały będą ciche.",
    "ch": "kan.",
    "Merge completed successfully!": "Scalanie zakończone pomyślnie!",
    "Cut completed successfully!": "Wycinanie zakończone pomyślnie!",
    "Merge failed": "Scalanie nie powiodło się",
    "Loaded '{0}' into Cut View": "Załadowano '{0}' do widoku wycinania",
    "&Clear All": "&Wyczyść wszystko",

    # Failures and missing tools
    "This FFmpeg has no {0} encoder, so nothing was saved. Install the full FFmpeg ('winget install Gyan.FFmpeg --source winget') or set its path in Settings.": "Ten FFmpeg nie ma kodera {0}, więc nic nie zostało zapisane. Zainstaluj pełny FFmpeg ('winget install Gyan.FFmpeg --source winget') albo wskaż jego plik w Ustawieniach.",
    "Show Details": "Pokaż szczegóły",
    "Error Details": "Szczegóły błędu",
    "Copy to Clipboard": "Kopiuj do schowka",
    "Open Settings": "Otwórz Ustawienia",
    "FFmpeg was not found, so merging and cutting will not work. Install it by running 'winget install Gyan.FFmpeg --source winget' in PowerShell and restart StitchCut, or set the paths to its files in Settings.": "Nie znaleziono FFmpeg, więc scalanie i wycinanie nie zadziałają. Zainstaluj go poleceniem 'winget install Gyan.FFmpeg --source winget' w PowerShell i uruchom StitchCut ponownie albo wskaż jego pliki w Ustawieniach.",
    "FFmpeg was not found, so these files cannot be analysed. See the Settings tab.": "Nie znaleziono FFmpeg, więc nie można odczytać tych plików. Zajrzyj do zakładki Ustawienia.",
    "Test failed: FFmpeg or FFprobe could not be started. Check the paths above or install FFmpeg as described below.": "Test nie powiódł się: nie można uruchomić FFmpeg albo FFprobe. Sprawdź ścieżki powyżej albo zainstaluj FFmpeg zgodnie z opisem poniżej.",
    "Test failed: FFmpeg or FFprobe does not work correctly (exit codes: ffmpeg {0}, ffprobe {1}).": "Test nie powiódł się: FFmpeg albo FFprobe nie działa poprawnie (kody wyjścia: ffmpeg {0}, ffprobe {1}).",

    # Truthful conversion labels
    "Auto / Original format": "Auto / Oryginalny format",
    "not bit-exact": "nie bit w bit",
    "bit depth": "głębia",
    "Compatible (FLAC is encoded again without loss, the sound stays the same)": "Zgodne (FLAC jest kodowany od nowa bezstratnie, dźwięk pozostaje taki sam)",
    "Mono in a stereo result is 3 dB quieter than in the source (FFmpeg standard).": "Mono w wyniku stereo będzie o 3 dB ciszej niż w źródle (standard FFmpeg).",
    "Fewer channels in:": "Mniej kanałów w:",
    "Floating point samples become integers, values above 0 dBFS are clipped, in:": "Zamiana liczb zmiennoprzecinkowych na całkowite, wartości ponad 0 dBFS zostaną przycięte, w:",
    "This is not a bit-exact copy: nothing is encoded with loss, but the samples are recalculated.": "To nie jest kopia bit w bit: nic nie jest kodowane stratnie, ale próbki zostaną przeliczone.",
    "Conversion is lossless: every sample keeps its value.": "Konwersja jest bezstratna: wszystkie próbki zachowują swoje wartości.",
    "Conversion Plan: the samples will be recalculated": "Plan konwersji: próbki zostaną przeliczone",
    "Nothing is encoded with loss, but the result is not a bit-exact copy of the sources.": "Nic nie jest kodowane stratnie, ale wynik nie jest kopią źródeł bit w bit.",

    # Cut View: formats
    '"Original" already gives this format for this file': '"Oryginalny" daje już ten format dla tego pliku',

    # Readable system and file messages
    "Audio and Video Files": "Pliki audio i wideo",
    "All Files": "Wszystkie pliki",
    "Executables": "Programy",
    "Lossless": "Bezstratnie",
    "end of file": "koniec pliku",
    "yes": "tak",
    "no": "nie",
    "Valid: {0} | Duration: {1} s | Samples: {2} | Size: {3} bytes": "Poprawny: {0} | Czas: {1} s | Próbki: {2} | Rozmiar: {3} B",
    "Cannot read this file: it is damaged, locked by another program, or not an audio or video file.": "Nie można odczytać tego pliku: jest uszkodzony, zablokowany przez inny program albo nie jest plikiem audio lub wideo.",

    # Paste Ranges: summary
    "Negative time": "Ujemny czas",
    "{0} to cut": "{0} do wycięcia",
    "lines with errors will be skipped and left here to correct ({0})": "linie z błędami zostaną pominięte i poczekają tu na poprawkę ({0})",
    "overlapping ranges ({0})": "nakładające się zakresy ({0})",

    # Merge View
    "Files to Merge": "Pliki do scalenia",
    "Add Files...": "Dodaj pliki...",
    "Add Folder...": "Dodaj folder...",
    "Move to Top": "Na samą górę",
    "Move Up": "W górę",
    "Move Down": "W dół",
    "Move to Bottom": "Na sam dół",
    "Remove": "Usuń",
    "Clear All": "Wyczyść wszystko",
    "Dismiss notification": "Zamknij powiadomienie",
    "[verification: exact PCM samples]": "[weryfikacja: dokładne próbki PCM]",
    "[verification: sample count]": "[weryfikacja: liczba próbek]",
    "[verification: same audio packets]": "[weryfikacja: te same pakiety dźwięku]",
    "[verification: tolerance ({0} / {1} ms)]": "[weryfikacja: tolerancyjna ({0} / {1} ms)]",
    "[verification: duration (±{0} ms)]": "[weryfikacja: czasowa (±{0} ms)]",
    "Sort By:": "Sortuj według:",
    "Manual / Drop Order": "Kolejność ręczna / dodania",
    "Date in Filename (Chronological)": "Data w nazwie pliku (chronologicznie)",
    "File Modification Time (mtime)": "Data modyfikacji pliku (mtime)",
    "Alphabetical": "Alfabetycznie",
    "Stream Compatibility:": "Zgodność strumieni:",
    "Compatible (Lossless concatenation supported)": "Zgodne (obsługiwane bezstratne łączenie)",
    "Warning: Metadata probing incomplete for one or more files": "Ostrzeżenie: Badanie metadanych niekompletne dla jednego lub więcej plików",
    "No files selected": "Nie wybrano żadnych plików",
    "The content of {0} is another format than the file extension says, so it is converted.": "Zawartość {0} jest w innym formacie, niż mówi rozszerzenie pliku, więc zostanie przekonwertowana.",
    "Add at least one more file: merging needs two or more files.": "Dodaj co najmniej jeszcze jeden plik: do scalenia potrzeba co najmniej dwóch plików.",
    "Output Naming Template:": "Szablon nazwy wynikowej:",
    "Date Range ({first_date_dmy}-{last_date_dmy})": "Zakres dat ({first_date_dmy}-{last_date_dmy})",
    "First File ({first_stem}_merged)": "Pierwszy plik ({first_stem}_merged)",
    "Folder Name ({folder_name}_{today})": "Nazwa folderu ({folder_name}_{today})",
    "Custom Name": "Własna nazwa",
    "Output Folder:": "Folder docelowy:",
    "Browse...": "Przeglądaj...",
    "Open Folder": "Otwórz folder",
    "Add to Queue": "Dodaj do kolejki",
    "Merge Now": "Scal teraz",
    "Merging in progress...": "Trwa scalanie...",
    "Send to Cut View": "Przekaż do wycinania",
    "Open Output Folder": "Otwórz folder wyniku",
    "Open Output File": "Otwórz plik",
    "Open File": "Otwórz plik",
    "{0} is not available now: its disk or server does not answer.": "{0} jest teraz niedostępny: jego dysk albo serwer nie odpowiada.",
    "Load into Cut": "Wczytaj do Wycinania",
    "Puts the recording, the range and the label of this cut into the Cut tab, to correct them and cut again.": "Wstawia nagranie, zakres i etykietę tego kawałka do zakładki Wycinanie, żeby je poprawić i wyciąć jeszcze raz.",
    "The recording of this cut does not exist or is not available now: {0}": "Nagranie tego kawałka nie istnieje albo jest teraz niedostępne: {0}",
    "A cut is still running. Load this one when it has finished.": "Cięcie jeszcze trwa. Wczytaj ten kawałek, gdy się skończy.",
    "Preview:": "Podgląd:",
    "Live Preview:": "Podgląd na żywo:",
    "Target Format:": "Format docelowy:",
    "ℹ️ Video files: {0}. Only the audio track will be used (the picture is left out).": "ℹ️ Pliki wideo: {0}. Użyta zostanie wyłącznie ścieżka dźwięku (obraz zostanie pominięty).",
    "Open / Play File": "Otwórz / Odtwórz plik",
    "Open File Location": "Otwórz lokalizację pliku",
    "Add More Files from This Folder...": "Dodaj więcej plików z tego folderu...",
    "Copy File Path": "Kopiuj ścieżkę pliku",
    "Remove Selected": "Usuń zaznaczone",
    "Could not open file manager:": "Nie można otworzyć menedżera plików:",

    # Compatibility & Duplicates
    "channel layout": "układ kanałów",
    "Re-encoding required:": "Wymagana konwersja:",
    "These files have their own coding settings, so they are encoded again.": "Te pliki mają własne ustawienia kodowania, więc zostaną zakodowane od nowa.",
    "lossy": "stratna",
    "lossless": "bezstratna",
    "Duplicate": "Duplikat",
    "Duplicate of the file in row {0}": "Duplikat pliku z wiersza {0}",
    "Duplicate of the file in rows {0}": "Duplikat pliku z wierszy {0}",
    "Different stream parameters": "Różne parametry strumieni",
    "merging requires conversion to selected target format": "scalanie wymaga konwersji do wybranego formatu docelowego",
    "WAV (16-bit)": "WAV (16-bit)",
    "WAV (24-bit)": "WAV (24-bit)",
    "WAV (32-bit)": "WAV (32-bit)",
    "WAV (32-bit float)": "WAV (32-bit float)",
    "WAV (PCM)": "WAV (PCM)",

    # Table Headers
    "#": "Nr",
    "File Name": "Nazwa pliku",
    "Duration": "Czas trwania",
    "Codec": "Kodek",
    "Sample Rate": "Próbkowanie",
    "Channels": "Kanały",
    "Bit Depth": "Głębia bitowa",
    "Size": "Rozmiar",
    "Status": "Status",

    # Cut View
    "Active Source Media": "Aktywne źródło",
    "Choose Source File...": "Wybierz plik źródłowy...",
    "Open Source Folder": "Otwórz folder źródła",
    "No media file selected. Drop a file here or browse.": "Nie wybrano pliku. Upuść plik tutaj lub przeglądaj.",
    "Single Slice / Range": "Pojedynczy wycinek / zakres",
    "Start Time (hh:mm:ss.ms):": "Początek (gg:mm:ss.ms):",
    "End Time (hh:mm:ss.ms):": "Koniec (gg:mm:ss.ms):",
    "To End of File": "Do końca pliku",
    "Label / Title (optional):": "Etykieta / Tytuł (opcjonalnie):",
    "Paste Range List...": "Wklej listę zakresów...",
    "Output Formats & Profiles": "Formaty wyjściowe i profile",
    "Original (Direct Copy / Lossless)": "Oryginalny (bezstratny / bezpośrednia kopia)",
    "Audio Outputs (Extract or Convert):": "Wyjścia audio (ekstrakcja lub konwersja):",
    "WAV (PCM Source Quality)": "WAV (jakość PCM źródła)",
    "FLAC (Lossless Compression)": "FLAC (kompresja bezstratna)",
    "MP3": "MP3",
    "M4A (AAC)": "M4A (AAC)",
    "OPUS (Voice / Compact)": "OPUS (głos / kompaktowy)",
    "MP3 Bitrate:": "Bitrate MP3:",
    "VBR (Variable Bitrate)": "VBR (zmienny bitrate)",
    "MP3 Channels:": "Kanały MP3:",
    "Original Channels": "Oryginalne kanały",
    "Stereo": "Stereo",
    "Mono": "Mono",
    "AAC Bitrate:": "Bitrate AAC:",
    "Cut Naming Template:": "Szablon nazw wycinków:",
    "Audio:": "Audio:",
    "No Audio": "Brak audio",
    "Video:": "Wideo:",
    "Video source (only audio track will be extracted)": "Źródło wideo (wyodrębniona zostanie tylko ścieżka audio)",
    "Duration:": "Czas trwania:",
    "Size:": "Rozmiar:",
    "files": "plików",
    "Cut Now": "Wytnij teraz",
    "Cutting in progress...": "Trwa wycinanie...",
    "Range is valid": "Zakres jest poprawny",
    "Invalid start time": "Niepoprawny czas początku",
    "Invalid end time": "Niepoprawny czas końca",
    "End time must be after start time": "Czas końca musi być późniejszy niż początek",
    "Range extends beyond file duration": "Zakres wykracza poza czas trwania pliku",

    # Paste Ranges Dialog
    "Paste Range List": "Wklej listę zakresów",
    "One range per line: the start time, a dash, the end time. Write only the times, without words such as from and to. 00:10:00 is ten minutes, 00:10 is ten seconds.\nInstead of a time you can write start (the beginning of the recording) or end (its end). The text after the times is the label: your own description, added to the file name. Examples:\n00:01:00 - 00:02:30 Intro\nstart - 04:53:25 First part\n01:05:35 - end Summary": "Jeden zakres w linii: czas początku, kreska, czas końca. Wpisuj same czasy, bez słów od i do. 00:10:00 to dziesięć minut, 00:10 to dziesięć sekund.\nZamiast czasu możesz wpisać start (początek nagrania) albo end (jego koniec). Tekst po czasach to etykieta: Twój własny opis, dodawany do nazwy pliku. Przykłady:\n00:01:00 - 00:02:30 Wstęp\nstart - 04:53:25 Pierwsza część\n01:05:35 - end Podsumowanie",
    "Parsed Ranges Preview:": "Podgląd przetworzonych zakresów:",
    "From": "Od",
    "To": "Do",
    "Label": "Etykieta",
    "Generated Filename": "Wygenerowana nazwa pliku",
    "Warnings / Status": "Ostrzeżenia / Status",
    "Naming Template:": "Szablon nazw:",
    "Your own description of the cut. It becomes a part of the file name.": "Twój własny opis kawałka. Staje się częścią nazwy pliku.",
    "Custom Pattern": "Własny wzorzec",
    "Cancel": "Anuluj",
    "Add & Cut Now": "Dodaj i wytnij teraz",
    "OK": "OK",
    "Close": "Zamknij",

    # Queue View
    "Type": "Typ",
    "Source": "Źródło",
    "Range / Description": "Zakres / Opis",
    "Format": "Format",
    "Progress": "Postęp",
    "Output File": "Plik wynikowy",
    "Start Queue": "Uruchom kolejkę",
    "Pause Queue": "Wstrzymaj kolejkę",
    "Cancel Current": "Anuluj bieżące",
    "Retry Task": "Ponów zadanie",
    "Remove Task": "Usuń zadanie",
    "Clear Finished": "Wyczyść zakończone",
    "Show FFmpeg Command & Log": "Pokaż polecenie FFmpeg i log",

    # History View
    "Search history...": "Szukaj w historii...",
    "All Statuses": "Wszystkie statusy",
    "Completed": "Ukończone",
    "Failed": "Niepowodzenie",
    "Cancelled": "Anulowane",
    "Interrupted": "Przerwane",
    "Pending": "Oczekujące",
    "Running": "W toku",
    "All Types": "Wszystkie typy",
    "Clear History": "Wyczyść historię",
    "Date & Time": "Data i czas",
    "Exec Time": "Czas wyk.",
    "Task Details & Execution Log": "Szczegóły zadania i log wykonania",
    "Command:": "Polecenie:",
    "Copy Command": "Kopiuj polecenie",
    "Validation Results:": "Wynik walidacji:",
    "Stderr Output Log:": "Log wyjściowy stderr:",

    # Settings View
    "Application Preferences": "Preferencje aplikacji",
    "Language:": "Język:",
    "English": "English",
    "Polski": "Polski",
    "Theme:": "Motyw:",
    "Dark": "Ciemny",
    "Light": "Jasny",
    "Startup Behavior:": "Zachowanie przy starcie:",
    "Restore last session": "Przywróć ostatnią sesję",
    "Show welcome start dialog": "Pokaż okno powitalne",
    "Clean start (empty workspace)": "Czysty start (pusty obszar roboczy)",
    "Show the conversion plan for lossless conversions too": "Pokazuj plan konwersji także dla konwersji bezstratnych",
    "FFmpeg Executable Path:": "Ścieżka do pliku ffmpeg:",
    "FFprobe Executable Path:": "Ścieżka do pliku ffprobe:",
    "Test & Verify Version": "Testuj i sprawdź wersję",
    "FFmpeg and FFprobe are properly installed and functional.": "FFmpeg i FFprobe są poprawnie zainstalowane i działają.",
    "Test failed: this FFmpeg is version {0}, and StitchCut needs FFmpeg {1} or newer. Install a newer FFmpeg as described below or set the path to a newer copy above.": "Test nie powiódł się: ten FFmpeg ma wersję {0}, a StitchCut potrzebuje FFmpeg {1} lub nowszego. Zainstaluj nowszy FFmpeg zgodnie z opisem poniżej albo wskaż powyżej ścieżkę do nowszej kopii.",
    "The FFmpeg version could not be read. StitchCut needs FFmpeg {0} or newer; with an older one some tasks will fail.": "Nie udało się odczytać wersji FFmpeg. StitchCut potrzebuje FFmpeg {0} lub nowszego; ze starszym część zadań się nie uda.",
    "FFmpeg installation instructions:": "Instrukcja instalacji FFmpeg:",
    "Run 'winget install Gyan.FFmpeg --source winget' in PowerShell, or download FFmpeg from ffmpeg.org.": "Wpisz w PowerShell 'winget install Gyan.FFmpeg --source winget' albo pobierz FFmpeg z ffmpeg.org.",

    # Welcome Dialog
    "Welcome to StitchCut": "Witaj w StitchCut",
    "How would you like to start your session?": "Jak chcesz rozpocząć swoją sesję?",
    "Continue with previous session": "Kontynuuj z poprzednią sesją",
    "Start by Merging files": "Zacznij od scalania plików",
    "Start by Slicing a source": "Zacznij od wycinania źródła",
    "Do not show this dialog again": "Nie pokazuj więcej tego okna",
    "Continue": "Kontynuuj",

    # About Dialog
    "About StitchCut": "O programie StitchCut",
    "Version": "Wersja",
    "StitchCut is a tool for merging and batch slicing of audio recordings. If you add a video file, only its audio track is used. Video merging and cutting is not supported yet.": "StitchCut to narzędzie do scalania i wycinania nagrań audio. Jeśli dodasz plik wideo, używana jest tylko jego ścieżka audio. Scalanie i cięcie wideo nie jest jeszcze obsługiwane.",
    "Licensed under the MIT License.": "Program wydany na licencji MIT.",
    "Uses Qt {0} and PySide6 {1} ({2}) under the GNU Lesser General Public License version 3, and Python {3} under the Python Software Foundation License. Their licenses, the other components and where their source code is: THIRD_PARTY_NOTICES.md.": "Korzysta z Qt {0} i PySide6 {1} ({2}) na licencji GNU Lesser General Public License w wersji 3 oraz z Pythona {3} na licencji Python Software Foundation License. Ich licencje, pozostałe składniki i miejsce, gdzie jest ich kod źródłowy: THIRD_PARTY_NOTICES.md.",
    "FFmpeg is not part of StitchCut: the program runs the FFmpeg installed on this computer.": "FFmpeg nie jest częścią StitchCut: program uruchamia FFmpeg zainstalowany na tym komputerze.",
    "Full license texts (GNU LGPL, GNU GPL and the others): {0}": "Pełne teksty licencji (GNU LGPL, GNU GPL i pozostałe): {0}",
    "Source code of Qt and PySide6: the file {0} in the Assets of the GitHub release of this program, and on download.qt.io (addresses in THIRD_PARTY_NOTICES.md).": "Kod źródłowy Qt i PySide6: plik {0} w Assets wydania tego programu na GitHubie, a także na download.qt.io (adresy w THIRD_PARTY_NOTICES.md).",
    "Open License Folder": "Otwórz folder licencji",

    # Error & Warning Messages
    "Error": "Błąd",
    "Warning": "Ostrzeżenie",
    "Information": "Informacja",
    "Are you sure you want to clear all history?": "Czy na pewno chcesz usunąć całą historię?",
    "Are you sure you want to clear the file list?": "Czy na pewno chcesz wyczyścić listę plików?",
    "End time is beyond file duration": "Czas końca wykracza poza czas trwania pliku",
    "Overlap with another range": "Zakres nakłada się na inny",
    "Duplicate range": "Zduplikowany zakres",
    "Invalid format": "Niepoprawny format",
    "Write it like this: 00:10:00 - 00:20:00 description": "Wpisz tak: 00:10:00 - 00:20:00 opis",
    "Analyzing file...": "Analizowanie pliku...",
    "Ambiguous line: more than one possible range": "Niejednoznaczny wiersz: pasuje do niego więcej niż jeden zakres",
    "No supported media files found in selected folder.": "Nie znaleziono obsługiwanych plików multimedialnych w wybranym folderze.",
    "Error: Invalid or unreadable media source": "Błąd: Nieprawidłowe lub nieczytelne źródło mediów",
    "No media file selected": "Nie wybrano pliku multimedialnego",
    "File Not Found": "Nie znaleziono pliku",
    "Folder Not Found": "Nie znaleziono folderu",
    "Output file does not exist: {0}": "Plik wyjściowy nie istnieje: {0}",
    "Output folder does not exist: {0}": "Folder wyjściowy nie istnieje: {0}",
    "Warning: FFmpeg is missing from PATH or settings": "Ostrzeżenie: Brak FFmpeg w zmiennej PATH lub ustawieniach",
    "Tasks Running": "Zadania w toku",
    "Tasks are currently running. Are you sure you want to exit and cancel them?": "Zadania są aktualnie przetwarzane. Czy na pewno chcesz wyjść i je anulować?",

    # Menu & Sections
    "File": "Plik",
    "Help": "Pomoc",
    "Exit": "Zakończ",
    "Naming & Destination": "Nazewnictwo i folder docelowy",
    "Output Settings": "Ustawienia wyjściowe",
    "FFmpeg & External Tools": "FFmpeg i narzędzia zewnętrzne",

    # Target Formats & Placeholders
    "FLAC (Lossless)": "FLAC (Bezstratny)",
    "MP3 (192–320 kbps)": "MP3 (192–320 kbps)",
    "M4A (AAC, 192 kbps or more)": "M4A (AAC, 192 kbps i więcej)",
    "OPUS (128 kbps)": "OPUS (128 kbps)",
    "MP4": "MP4",
    "codec": "kodek",
    "codec:": "kodek:",
    "sample rate": "próbkowanie",
    "channels": "kanały",
    "containers": "kontenery",
    "different stream parameters": "różne parametry",
    "audio tracks": "liczba ścieżek dźwięku",
    "audio track {0}": "ścieżka dźwięku {0}",
    "video tracks": "liczba ścieżek obrazu",
    "video track {0}": "ścieżka obrazu {0}",
    "video codec": "kodek obrazu",
    "resolution": "rozdzielczość",
    "frame rate": "liczba klatek",
    "fps": "kl./s",
    "pixel format": "format pikseli",
    "OGG (Vorbis, q6 or more)": "OGG (Vorbis, q6 i więcej)",
    "damaged samples (NaN, infinity or over 1000 times full scale): {0}": "uszkodzone próbki (NaN, nieskończoność albo ponad 1000 razy pełna skala): {0}",
    "Warning: damaged samples (NaN, infinity or over 1000 times full scale) in {0}. The result would have clicks or loud noise: repair the file in an audio editor, or remove it from the list.": "Uwaga: uszkodzone próbki (NaN, nieskończoność albo ponad 1000 razy pełna skala) w {0}. Wynik miałby trzaski albo głośny szum: napraw plik w programie do edycji dźwięku albo usuń go z listy.",
    "The file has damaged samples (NaN, infinity or over 1000 times full scale): {0}. The result would have clicks or loud noise: repair the file in an audio editor.": "Plik ma uszkodzone próbki (NaN, nieskończoność albo ponad 1000 razy pełna skala): {0}. Wynik miałby trzaski albo głośny szum: napraw plik w programie do edycji dźwięku.",
    "Conversion Plan:": "Plan konwersji:",
    "Error:": "Błąd:",
    "Conversion Plan Confirmation": "Potwierdzenie planu konwersji",
    "Conversion Operation Details:": "Szczegóły operacji konwersji:",
    "Do not show this window for lossless conversions": "Nie pokazuj tego okna dla konwersji bezstratnych",
    "WARNING: This operation will cause irreversible audio quality loss!": "UWAGA: Ta operacja spowoduje nieodwracalną utratę jakości dźwięku!",
    "Re-encoding to lossy format or reduction of audio parameters is required.": "Wymagane jest ponowne kodowanie do formatu stratnego lub redukcja parametrów audio.",
    "Lossless Conversion Plan": "Plan konwersji do formatu bezstratnego",
    "Parameters will be matched without mathematical loss of audio information.": "Parametry zostaną dopasowane bez matematycznej utraty informacji audio.",
    "Target format:": "Format docelowy:",
    "Target parameters:": "Parametry docelowe:",
    "Quality / Bitrate:": "Jakość / Bitrate:",
    "Notice: Original files will remain unchanged (non-destructive operation).": "Uwaga: Pliki oryginalne pozostaną bez zmian (operacja bezdestrukcyjna).",
    "WARNING: Operation will cause irreversible audio quality loss:": "UWAGA: Operacja spowoduje nieodwracalną utratę jakości dźwięku:",
    "Encoding to lossy format": "Kodowanie do formatu stratnego",
    "Sample rate reduction in:": "Obniżenie częstotliwości próbkowania w:",
    "Bit depth reduction in:": "Obniżenie głębi bitowej w:",
    "Transformation summary (grouped by change):": "Podsumowanie przekształceń (pogrupowane według zmian):",
    "more": "więcej",
    "stereo": "stereo",
    "mono": "mono",
    "Note: list contains duplicate files": "Uwaga: lista zawiera zduplikowane pliki",
    "Files without audio are replaced by silence of their length": "Pliki bez dźwięku zostaną zastąpione ciszą tej samej długości",
    "This file has no audio, so there is nothing to cut": "W tym pliku nie ma dźwięku, więc nie ma czego wycinać",
    "The sound of this film starts at {0}: the cut keeps the time of the film, with silence before it.": "Dźwięk tego filmu zaczyna się o {0}: kawałek trzyma czas filmu, przed dźwiękiem jest cisza.",
    "The sound of this film ends at {0}: the cut keeps the time of the film, with silence after it.": "Dźwięk tego filmu kończy się o {0}: kawałek trzyma czas filmu, po dźwięku jest cisza.",
    '"Original" cannot add silence to a copy of the sound, so it is encoded again, with loss: {0}.': '"Oryginalny" nie doda ciszy do kopii dźwięku, więc dźwięk zostanie zakodowany od nowa, stratnie: {0}.',
    '"Original" copies this sound without the silence where the film has none: FFmpeg cannot store {0}-bit ALAC again without loss. WAV or FLAC give the cut with the silence.': '"Oryginalny" skopiuje ten dźwięk bez ciszy tam, gdzie film nie ma dźwięku: FFmpeg nie zapisze ponownie bez straty ALAC {0}-bitowego. Kawałek z ciszą da WAV albo FLAC.',
    '"Original" stores the WMA of this film as FLAC, without loss: a copy of its packets would begin about two frames (90 ms) early.': '"Oryginalny" zapisze WMA tego filmu jako FLAC, bezstratnie: kopia jego pakietów zaczynałaby się około dwóch ramek (90 ms) za wcześnie.',
    '"Original" cannot add silence to a copy of the sound, so it is encoded again, without loss: {0}.':'"Oryginalny" nie doda ciszy do kopii dźwięku, więc dźwięk zostanie zakodowany od nowa, bezstratnie: {0}.',
    "Saved as PCM WAV: no gaps at the joints, but about {0} times larger.": "Zapis jako WAV PCM: bez przerw na złączeniach, ale około {0} razy większy plik.",
    "AAC in M4A is encoded again: a copy would leave a short silence at each joint and a wrong length in the header.": "AAC w M4A jest kodowany od nowa: kopia zostawiłaby krótką ciszę na każdym złączeniu i błędną długość w nagłówku.",
    "Compatible (copied without re-encoding; each joint gets a short silence, up to about {0} ms)": "Zgodne (kopia bez ponownego kodowania; na każdym złączeniu krótka cisza, do ok. {0} ms)",
    "Note: only the first audio track of each file is used": "Uwaga: z każdego pliku brana jest tylko pierwsza ścieżka dźwięku",
    "Could not open folder:": "Nie można otworzyć folderu:",
    "Could not open file:": "Nie można otworzyć pliku:",
    "Folder does not exist:": "Folder nie istnieje:",
    "File does not exist:": "Plik nie istnieje:",
    "Source file or folder does not exist.": "Plik źródłowy lub folder nie istnieje.",
    "Enter custom name without extension": "Wpisz własną nazwę (bez rozszerzenia)",
    "Default system PATH (ffmpeg)": "Domyślna ścieżka systemowa PATH (ffmpeg)",
    "Default system PATH (ffprobe)": "Domyślna ścieżka systemowa PATH (ffprobe)",
    "Added task to queue: {0}": "Dodano zadanie do kolejki: {0}",
    "Added {0} tasks to queue": "Dodano zadania do kolejki: {0}",
    "Keyboard shortcut: {0}": "Skrót klawiszowy: {0}",
    "FFmpeg was not found, so this file cannot be analysed. See the Settings tab.": "Nie znaleziono FFmpeg, więc nie można odczytać tego pliku. Zajrzyj do zakładki Ustawienia.",
    "List of files to merge": "Lista plików do scalenia",
    "Task queue": "Kolejka zadań",
    "Filter by status": "Filtr statusu",
    "Filter by type": "Filtr typu",
    "History of operations": "Historia operacji",
    "Skipped files the program does not handle: {0}": "Pominięto pliki, których program nie obsługuje: {0}",
    "Subfolders are not added: {0}": "Podfoldery nie są dodawane: {0}",
    "Cutting works on one file at a time; this one was taken: {0}": "Wycinanie pracuje na jednym pliku naraz; użyto tego: {0}",
    "does not exist": "nie istnieje",
    "empty file": "pusty plik",
    "locked by another program, or no permission": "zablokowany przez inny program albo brak uprawnień",
    "damaged, or not an audio or video file": "uszkodzony albo nie jest plikiem dźwięku ani wideo",
    "Warning: cannot read the file {0}: {1}.": "Uwaga: nie można odczytać pliku {0}: {1}.",
    "Warning: files that cannot be read ({0}): {1}.": "Uwaga: pliki, których nie można odczytać ({0}): {1}.",
    "Reading the files...": "Odczytywanie plików...",
    "Created {0}: {1}": "Utworzono {0}: {1}",
    "Not created ({0}): {1}": "Nie utworzono ({0}): {1}",
    "Unknown token in the naming pattern: {0}. Available: {1}.": "Nieznany znacznik we wzorcu nazwy: {0}. Dostępne: {1}.",
    "The name of the result is too long for the system: {0} characters, at most {1}. Shorten the name or the label.": "Nazwa wyniku jest za długa dla systemu: {0} znaków, najwyżej {1}. Skróć nazwę albo etykietę.",
    "The path of the file is too long for Windows without long paths: {0} characters, at most {1}. Move the file to a shorter folder or turn on long paths in Windows: {2}": "Ścieżka pliku jest za długa dla Windows bez długich ścieżek: {0} znaków, najwyżej {1}. Przenieś plik do krótszego folderu albo włącz długie ścieżki w Windows: {2}",
    "Tabs of the program": "Zakładki programu",
    "path longer than {0} characters, and long paths are off in Windows": "ścieżka dłuższa niż {0} znaków, a długie ścieżki są wyłączone w Windows",
    "The path of the result is too long for Windows without long paths: {0} characters, at most {1}. Choose a shorter folder or name, or turn on long paths in Windows.": "Ścieżka wyniku jest za długa dla Windows bez długich ścieżek: {0} znaków, najwyżej {1}. Wybierz krótszy folder albo nazwę, albo włącz długie ścieżki w Windows.",
    "e.g. {source}_{start}-{end}_{label}": "np. {source}_{start}-{end}_{label}",
    "00:01:00 - 00:02:30 Intro\nstart - 04:53:25 First part\n01:05:35 - end Outro": "00:01:00 - 00:02:30 Wstęp\nstart - 04:53:25 Pierwsza część\n01:05:35 - end Zakończenie",

    # Range Warning Codes & Enums
    "inverted_range": "Odwrócony zakres",
    "overlapping_range": "Nakładający się zakres",
    "exceeds_duration": "Czas wykracza poza plik",
    "unparsable_line": "Niepoprawny format wiersza",
    "ambiguous_line": "Niejednoznaczny wiersz",
    "invalid_start_time": "Niepoprawny czas początku",
    "invalid_end_time": "Niepoprawny czas końca",
    "duplicate_range": "Zduplikowany zakres",

    # Accessibility & Screen Reader Names
    "Start Time": "Czas początkowy",
    "End Time": "Czas końcowy",
    "Label / Title": "Etykieta / Tytuł",
    "Output Folder": "Katalog docelowy",
    "Search History Filter": "Filtr wyszukiwania w historii",
    "Custom Merged Filename": "Własna nazwa pliku scalonego",
    "Ranges Input Text": "Tekst z zakresami",
    "Custom Naming Template Pattern": "Własny wzorzec szablonu nazwy",
}


class StitchCutTranslator(QTranslator):
    """Runtime translator for StitchCut supporting .qm binary catalog with dictionary fallback."""

    def __init__(self, language: str = "en", parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.language = language
        # Qt's own texts: Yes/No buttons of message boxes, file dialogs.
        self._qt_translator: Optional[QTranslator] = None
        if language == "pl":
            qm_path = Path(__file__).parent / "stitchcut_pl.qm"
            if qm_path.exists():
                self.load(str(qm_path))
            qt_translator = QTranslator(self)
            qt_folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
            if qt_translator.load("qtbase_pl", qt_folder):
                self._qt_translator = qt_translator
            else:
                logger.warning("Qt's Polish translations not found in %s", qt_folder)

    def translate(
        self,
        context: str,
        source_text: str,
        disambiguation: Optional[str] = None,
        n: int = -1,
    ) -> str:
        """Translates source text into the active language."""
        if self.language == "pl":
            qm_res = super().translate(context, source_text, disambiguation, n)
            if qm_res:
                return qm_res
            if source_text in POLISH_TRANSLATIONS:
                return POLISH_TRANSLATIONS[source_text]
            if self._qt_translator is not None:
                qt_res = self._qt_translator.translate(context, source_text, disambiguation, n)
                if qt_res:
                    return qt_res
        return source_text


_active_translator: Optional[StitchCutTranslator] = None


def set_application_language(language: str) -> None:
    """Installs or switches the active QTranslator on QCoreApplication."""
    global _active_translator

    app = QCoreApplication.instance()
    if app is None:
        return

    if _active_translator is not None:
        app.removeTranslator(_active_translator)

    _active_translator = StitchCutTranslator(language=language, parent=app)
    app.installTranslator(_active_translator)
    logger.info("Switched application language to '%s'", language)


def get_application_language() -> str:
    """Returns the currently active language code ('en' or 'pl')."""
    if _active_translator is not None:
        return _active_translator.language
    return "pl"


def _translates_to_polish(tr_fn=None) -> bool:
    """True when the translation function (or the application) gives Polish texts."""
    polish = ("Scalanie", "Scal")
    if tr_fn is not None and tr_fn("Merge") in polish:
        return True
    app = QCoreApplication.instance()
    return app is not None and app.translate("MergeView", "Merge") in polish


def with_visible_ampersand(text: str) -> str:
    """Text for a button or group title that shows its & : Qt would take a single one as a keyboard hint."""
    return text.replace("&", "&&")


def format_range_count(count: int, tr_fn=None) -> str:
    """Formats a number of time ranges with proper plural declension in Polish or English."""
    if _translates_to_polish(tr_fn):
        if count == 1:
            return f"{count} zakres"
        if 2 <= count % 10 <= 4 and (count % 100 < 10 or count % 100 >= 20):
            return f"{count} zakresy"
        return f"{count} zakresów"
    return f"{count} range" if count == 1 else f"{count} ranges"


def format_file_count(count: int, tr_fn=None) -> str:
    """Formats file count with proper plural declension in Polish or English."""
    if _translates_to_polish(tr_fn):
        if count == 1:
            return f"{count} plik"
        elif 2 <= count % 10 <= 4 and (count % 100 < 10 or count % 100 >= 20):
            return f"{count} pliki"
        else:
            return f"{count} plików"
    else:
        return f"{count} file" if count == 1 else f"{count} files"


def format_sample_count(count: int, tr_fn=None) -> str:
    """"1 sample", "64 samples"; in Polish "1 próbka", "64 próbki", "65 próbek"."""
    if _translates_to_polish(tr_fn):
        if count == 1:
            return f"{count} próbka"
        if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
            return f"{count} próbki"
        return f"{count} próbek"
    return f"{count} sample" if count == 1 else f"{count} samples"


def format_verification_badge(raw_ver: str | None, tr_fn=None) -> str:
    """Translates and formats backend verification_level string into current UI language."""
    if not raw_ver:
        return ""
    tr = tr_fn or (lambda s: QCoreApplication.translate("Verification", s))
    if "dokładna" in raw_ver or "exact" in raw_ver:
        return tr("[verification: exact PCM samples]")
    if "pakiety" in raw_ver:
        return tr("[verification: same audio packets]")
    if "liczba próbek" in raw_ver:
        return tr("[verification: sample count]")
    m_tol = re.search(r"(\d+)\s*(?:próbek|samples)[^\d]*([\d\.]+)\s*ms", raw_ver, re.IGNORECASE)
    if m_tol:
        return tr("[verification: tolerance ({0} / {1} ms)]").format(format_sample_count(int(m_tol.group(1)), tr_fn), m_tol.group(2))
    m_dur = re.search(r"[±\+/-]?\s*([\d\.]+)\s*ms", raw_ver)
    if m_dur and ("czasowa" in raw_ver or "duration" in raw_ver):
        return tr("[verification: duration (±{0} ms)]").format(m_dur.group(1))
    return f"[{raw_ver}]"


