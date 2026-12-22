# StitchCut

[![Testy](https://github.com/HajiLight/StitchCut/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/HajiLight/StitchCut/actions/workflows/tests.yml) ![Licencja: MIT](https://img.shields.io/badge/License-MIT-blue.svg) ![Platforma: Windows](https://img.shields.io/badge/Platform-Windows-brightgreen.svg) ![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue.svg) ![Qt: PySide6 6.12](https://img.shields.io/badge/Qt-PySide6%206.12-green.svg)

[English version](README.md)

**StitchCut** scala pliki audio i wycina z nich fragmenty, bez ponownego kodowania tam, gdzie pozwala na to format. Każdy wynik jest sprawdzany, zanim dostanie ostateczną nazwę.

![Scalanie trzech plików: dodanie, plan konwersji i gotowy wynik](docs/images/merge-demo.gif)

## Funkcje

- **Scalanie bez ponownego kodowania:** pliki WAV, MP3, Opus, AC-3 i WMA o tych samych parametrach są łączone takie, jakie są.
- **Różne pliki razem:** są przekształcane do wspólnego formatu, a plan pokazuje wcześniej, co się zmieni i czy ucierpi jakość.
- **Cięcie co do próbki:** WAV i FLAC są cięte dokładnie, po jednym zakresie albo z całej wklejonej listy.
- **Sprawdzone wyniki:** wyniki bezstratne i kopiowane są porównywane z plikami źródłowymi, a nie tylko otwierane.
- **Duże pliki:** przetestowane scalenia WAV do 200 GB.
- **Kolejka i historia**, motyw ciemny i jasny, polski i angielski. Działa z samą klawiaturą i z Narratorem.

Z pliku wideo StitchCut używa tylko ścieżki dźwiękowej.

## Zrzuty ekranu

| Scalanie | Wycinanie: wklejona lista zakresów |
|---|---|
| ![Zakładka Scalanie z trzema plikami w różnych formatach](docs/images/merge.png) | ![Okno wklejonej listy zakresów z nazwą każdego kawałka](docs/images/cut-ranges.png) |
| **Plan konwersji przed rozpoczęciem pracy** | **Zakończone scalenie, sprawdzone próbka po próbce** |
| ![Plan konwersji: co zmienia się w każdym pliku](docs/images/conversion-plan.png) | ![Zielony baner zakończonego scalenia trzech plików FLAC](docs/images/merge-done.png) |

## Pobieranie

**Obsługiwany jest tylko Windows:** Windows 10 (wersja 1809) lub nowszy, 64-bitowy, i FFmpeg 7.0 lub nowszy.

1. Zainstaluj FFmpeg: uruchom `winget install Gyan.FFmpeg --source winget` w PowerShellu.
2. Pobierz `StitchCut-<wersja>-windows-x64.zip` z [najnowszego wydania](https://github.com/HajiLight/StitchCut/releases/latest).
3. Rozpakuj go i uruchom `StitchCut.exe`. Nic więcej nie jest instalowane.

> **Windows SmartScreen** może przy pierwszym uruchomieniu pokazać „System Windows ochronił ten komputer”, bo `StitchCut.exe` nie ma podpisu cyfrowego. Kliknij **Więcej informacji**, a następnie **Uruchom mimo to**.

Żeby sprawdzić pobrany plik, porównaj wynik `Get-FileHash` z `SHA256SUMS.txt` z tego samego wydania. [Instrukcja użytkownika](docs/USER_GUIDE.pl.md) opisuje inne sposoby instalacji FFmpeg, pierwsze uruchomienie i typowe błędy.

## Znane ograniczenia

- Pliki mono w wyniku stereo są o 3 dB ciszej (standard FFmpeg).
- MP3 i Opus łączone bez ponownego kodowania mają na każdym złączeniu krótką ciszę, zwykle do 50 ms. Żeby jej uniknąć, wybierz FLAC albo WAV jako format wyniku.
- MP3, AAC i inne formaty stratne cięte bez ponownego kodowania zaczynają się i kończą na ramce kodeka, zwykle w granicach 50 ms. Do dokładnego cięcia wybierz WAV albo FLAC.
- Po konwersji ze stratą sprawdzana jest tylko długość wyniku.
- Okładki nie trafiają do scalonego pliku.

Pełna lista, z pomiarami, jest w pliku [StitchCut szczegółowo](docs/DETAILS.pl.md#znane-ograniczenia).

## Dla programistów

StitchCut jest napisany w Pythonie z PySide6 (Qt), a całą pracę na dźwięku wykonuje FFmpeg. Około 3000 testów automatycznych uruchamia prawdziwy FFmpeg i porównuje dźwięk wyników ze źródłami.

Uruchomienie ze źródeł, z Pythonem 3.11 lub nowszym:

```powershell
git clone https://github.com/HajiLight/StitchCut.git
cd StitchCut
.\run.bat
```

Albo bez klonowania: `uvx --from git+https://github.com/HajiLight/StitchCut stitchcut`.

[CONTRIBUTING.md](CONTRIBUTING.md) opisuje kod, testy i budowanie wydania, a [docs/TRANSLATING.md](docs/TRANSLATING.md) tłumaczenia (oba po angielsku).

## Prywatność

StitchCut działa tylko na Twoim komputerze: bez telemetrii, bez sprawdzania aktualizacji, bez kont. Ustawienia, historia i dzienniki są w `%LOCALAPPDATA%\StitchCut\StitchCut`. [Każdy zapisywany plik i jak go usunąć](docs/DETAILS.pl.md#prywatność).

## Licencja

[MIT License](LICENSE). Copyright (c) 2026 HajiLight.

Wydanie zawiera też Qt i PySide6 6.12 (GNU LGPL w wersji 3), Pythona i inne części, wymienione z licencjami w [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Kod źródłowy Qt i PySide6 jest w Assets każdego wydania (`Qt-6.12.0-and-PySide6-6.12.0-sources.zip`) i na [download.qt.io](https://download.qt.io/official_releases/qt/6.12/6.12.0/submodules/).

FFmpeg nie jest częścią StitchCut i ma [własną licencję](https://ffmpeg.org/legal.html).
