# Instrukcja użytkownika StitchCut

[English version](USER_GUIDE.md) · [README](../README.pl.md)

Ta instrukcja opisuje instalację FFmpeg na Windows, pierwsze uruchomienie StitchCut i typowe błędy. Komunikaty są cytowane tak, jak program pokazuje je po polsku; przy programie po angielsku zobacz angielską wersję tej instrukcji.

---

## 1. Skąd wziąć StitchCut

Pobierz `StitchCut-<wersja>-windows-x64.zip` z Assets wydania na [GitHub Releases](https://github.com/HajiLight/StitchCut/releases), rozpakuj do dowolnego folderu i uruchom `StitchCut.exe`. Nic nie jest instalowane, a folder programu nie zmienia się w czasie działania programu. Windows SmartScreen może ostrzec przy pierwszym uruchomieniu, bo plik nie ma podpisu cyfrowego; [README](../README.pl.md#pobieranie) wyjaśnia to ostrzeżenie i jak sprawdzić plik z `SHA256SUMS.txt`.

---

## 2. Instalacja FFmpeg

StitchCut wykonuje całą pracę na dźwięku przez FFmpeg, a pliki odczytuje przez ffprobe, który jest częścią FFmpeg. FFmpeg nie jest dołączony do StitchCut, więc instalujesz go raz samodzielnie. StitchCut potrzebuje FFmpeg 7.0 lub nowszego.

### Sposób A: winget (zalecany)

Otwórz PowerShell i uruchom:

```powershell
winget install Gyan.FFmpeg --source winget
```

To instaluje kompilację „full” wydania z gyan.dev i umieszcza `ffmpeg` i `ffprobe` w systemowej ścieżce `PATH`. Potem uruchom StitchCut ponownie: program, który już jest otwarty, nie widzi nowej `PATH`.

Nie pomijaj `--source winget`: bez tego starszy winget ze świeżo zainstalowanego Windows 11 może się zatrzymać na błędzie certyfikatu źródła Microsoft Store. Jeśli Windows nie zna polecenia `winget`, użyj sposobu B.

### Sposób B: pobranie kompilacji

1. Otwórz [ffmpeg.org/download.html](https://ffmpeg.org/download.html). W części o Windows strona prowadzi do dwóch kompilacji: [Windows builds from gyan.dev](https://www.gyan.dev/ffmpeg/builds/) i [Windows builds by BtbN](https://github.com/BtbN/FFmpeg-Builds/releases).
2. Weź kompilację wydania, nie kompilację drzewa rozwojowego. Na gyan.dev to „release essentials” albo „release full”; obie mają kodery potrzebne StitchCut. Na BtbN weź kompilację „gpl” z gałęzi wydania 7.0 lub nowszej; kompilacje „lgpl” pomijają część bibliotek.
3. Rozpakuj archiwum do folderu, który zostanie na stałe, np. `C:\Tools\ffmpeg`. Folder `bin` w środku zawiera `ffmpeg.exe` i `ffprobe.exe`.
4. Wskaż oba pliki w StitchCut, jak opisuje następna część. Zamiast tego możesz dodać folder `bin` do `PATH` systemu Windows i uruchomić StitchCut ponownie.

---

## 3. Wskazanie FFmpeg w StitchCut

Otwórz zakładkę **Ustawienia**, grupa **FFmpeg i narzędzia zewnętrzne**:

- **Ścieżka do pliku ffmpeg:** i **Ścieżka do pliku ffprobe:** puste pole oznacza kopię z systemowej `PATH` („Domyślna ścieżka systemowa PATH (ffmpeg)”). **Przeglądaj...** wybiera plik. Wpisana tu ścieżka jest używana dokładnie tak, jak jest: jeśli jest zła, StitchCut nie sięga po inną kopię.
- **Testuj i sprawdź wersję** uruchamia oba programy i pokazuje wynik pod przyciskiem. Zmiana ścieżek działa od razu, bez zapisywania i ponownego uruchamiania.

Co może pokazać test:

| Komunikat | Znaczenie |
|---|---|
| „FFmpeg i FFprobe są poprawnie zainstalowane i działają.” i pierwsza linia `ffmpeg -version` | Wszystko w porządku. |
| „Test nie powiódł się: ten FFmpeg ma wersję 6.1.1, a StitchCut potrzebuje FFmpeg 7.0 lub nowszego. Zainstaluj nowszy FFmpeg zgodnie z opisem poniżej albo wskaż powyżej ścieżkę do nowszej kopii.” (ze znalezioną wersją) | FFmpeg jest za stary. Zainstaluj nowszy (część 2) albo wskaż ścieżkę do nowszej kopii. |
| „Nie udało się odczytać wersji FFmpeg. StitchCut potrzebuje FFmpeg 7.0 lub nowszego; ze starszym część zadań się nie uda.” po komunikacie o powodzeniu | Linia wersji nie ma numeru wydania, np. kompilacja drzewa rozwojowego („ffmpeg version N-...”). StitchCut pozwala jej pracować; jeśli zadania się nie udają, użyj kompilacji wydania. |
| „Test nie powiódł się: nie można uruchomić FFmpeg albo FFprobe. Sprawdź ścieżki powyżej albo zainstaluj FFmpeg zgodnie z opisem poniżej.” | Ścieżka jest zła albo FFmpeg nie jest zainstalowany. |
| „Test nie powiódł się: FFmpeg albo FFprobe nie działa poprawnie (kody wyjścia: ffmpeg {0}, ffprobe {1}).” | Program się uruchomił, ale zakończył się błędem: plik to raczej nie FFmpeg albo kompilacja jest uszkodzona. |

Każde zadanie także odczytuje wersję FFmpeg, zanim ruszy. Przy wersji poniżej 7.0 zadanie zatrzymuje się, zanim FFmpeg je dostanie, z komunikatem „Ten FFmpeg ma wersję 6.1.1, a StitchCut potrzebuje FFmpeg 7.0 lub nowszego, więc nic nie zostało uruchomione. Zainstaluj nowszy FFmpeg ('winget install Gyan.FFmpeg --source winget') albo wskaż jego plik w Ustawieniach.” (ze znalezioną wersją).

---

## 4. Pierwsze uruchomienie

- Program startuje po angielsku, z ciemnym motywem. **Settings → Language:** (Ustawienia → Język:) od razu przełącza na Polski; **Motyw:** przełącza na jasny.
- **Zachowanie przy starcie:** decyduje, co pokaże następny start: „Przywróć ostatnią sesję” (domyślnie), „Pokaż okno powitalne” albo „Czysty start (pusty obszar roboczy)”.
- Gdy nie da się znaleźć FFmpeg, pasek u góry okna mówi „Nie znaleziono FFmpeg, więc scalanie i wycinanie nie zadziałają. Zainstaluj go poleceniem 'winget install Gyan.FFmpeg --source winget' w PowerShell i uruchom StitchCut ponownie albo wskaż jego pliki w Ustawieniach.”, z przyciskiem **Otwórz Ustawienia**. Pasek stanu mówi „Ostrzeżenie: Brak FFmpeg w zmiennej PATH lub ustawieniach”.
- Naraz działa tylko jedna kopia StitchCut. Ponowne uruchomienie wysuwa na wierzch otwarte okno.
- Ustawienia, sesja, kolejka, historia i dzienniki są w `%LOCALAPPDATA%\StitchCut\StitchCut`; [szczegóły](DETAILS.pl.md#prywatność) wymieniają każdy plik.

Pierwsze zadanie: w **Scalanie** dodaj dwa lub więcej plików przyciskiem **Dodaj pliki...** (Ctrl+O) albo przeciągając je na listę (przy „Kolejność ręczna / dodania”, domyślnej w **Sortuj według:**, pliki dodane naraz trafiają za te już obecne, w kolejności nazw; pozostałe tryby układają od nowa całą listę: według nazw, daty w nazwie pliku albo czasu modyfikacji), wybierz folder wyników i kliknij **Scal teraz** (Ctrl+Enter). W **Wycinanie** wybierz plik źródłowy, wpisz początek i koniec albo wklej listę zakresów przyciskiem **Wklej listę zakresów...**, wybierz formaty i kliknij **Wytnij teraz**. Zadania wykonują się w zakładce **Kolejka**; zakończone są w **Historia**.

---

## 5. Typowe błędy

Program pokazuje jedno zdanie; **Pokaż szczegóły** otwiera tekst techniczny i log FFmpeg. Komunikaty poniżej są cytowane tak, jak pokazuje je program; `{0}` oznacza nazwę, folder albo liczbę.

### Brak FFmpeg albo ffprobe

- „Nie znaleziono FFmpeg, więc nie można odczytać tych plików. Zajrzyj do zakładki Ustawienia.” (Scalanie) albo „Nie znaleziono FFmpeg, więc nie można odczytać tego pliku. Zajrzyj do zakładki Ustawienia.” (Wycinanie)
- „Nie znaleziono FFmpeg ani ffprobe. Zainstaluj FFmpeg albo wskaż jego pliki w zakładce Ustawienia.”
- „Nie można uruchomić FFmpeg. Zainstaluj go albo wskaż jego plik w zakładce Ustawienia.”

Co zrobić: zainstaluj FFmpeg (część 2) albo wskaż obie ścieżki w Ustawieniach i kliknij **Testuj i sprawdź wersję** (część 3). Po instalacji przez winget uruchom StitchCut ponownie.

- „Plik FFmpeg wskazany w Ustawieniach nie istnieje: {0}. Popraw ścieżkę albo wyczyść pole, żeby użyć FFmpeg z systemu.”

Co zrobić: popraw ścieżkę albo wyczyść pole, żeby StitchCut użył FFmpeg z systemowej `PATH`.

### FFmpeg nie ma kodera formatu

- „Ten FFmpeg nie ma kodera {0}, więc nic nie zostało zapisane. Zainstaluj pełny FFmpeg ('winget install Gyan.FFmpeg --source winget') albo wskaż jego plik w Ustawieniach.”

Co zrobić: niektóre kompilacje FFmpeg pomijają `libmp3lame` (MP3), `libopus` (OPUS) albo `libvorbis` (OGG). Zainstaluj kompilację, która je ma (część 2), albo wybierz inny format. `ffmpeg -encoders` wypisuje kodery Twojego FFmpeg.

### FFmpeg jest za stary

- „Ten FFmpeg ma wersję {0}, a StitchCut potrzebuje FFmpeg 7.0 lub nowszego, więc nic nie zostało uruchomione. Zainstaluj nowszy FFmpeg ('winget install Gyan.FFmpeg --source winget') albo wskaż jego plik w Ustawieniach.”

Co zrobić: zainstaluj FFmpeg 7.0 lub nowszy. Jeśli zainstalowanych jest kilka kopii, wskaż w Ustawieniach ścieżkę do nowszej: starsza kopia może być pierwsza w `PATH`.

### Za mało miejsca na dysku

- Przed zadaniem: „Za mało miejsca na dysku: potrzeba ok. {0} MB, wolne {1} MB ({2}). Zwolnij miejsce albo wybierz inny folder wyjściowy.”
- W trakcie zapisu: „Za mało miejsca na dysku w folderze {0}. Zwolnij miejsce albo wybierz inny folder.”

Co zrobić: zwolnij miejsce na tym dysku albo wybierz folder wyników na innym dysku. Szacunek zawiera zapas bezpieczeństwa.

### Nie można odczytać pliku

- „Uwaga: nie można odczytać pliku {0}: {1}.” albo, przy kilku plikach, „Uwaga: pliki, których nie można odczytać ({0}): {1}.”, gdzie przyczyna to jedno z: „nie istnieje”, „pusty plik”, „zablokowany przez inny program albo brak uprawnień”, „uszkodzony albo nie jest plikiem dźwięku ani wideo”.
- „Uwaga: uszkodzone próbki (NaN, nieskończoność albo ponad 1000 razy pełna skala) w {0}. Wynik miałby trzaski albo głośny szum: napraw plik w programie do edycji dźwięku albo usuń go z listy.”

Co zrobić: sprawdź, czy plik istnieje i odtwarza się w innym programie. Plik zablokowany przez inny program jest odczytywany ponownie, gdy po zamknięciu tamtego programu wrócisz do okna StitchCut. Plik z uszkodzonymi próbkami trzeba naprawić w programie do edycji dźwięku albo usunąć z listy.

### Niedostępny dysk sieciowy albo folder

- „Folder {0} jest niedostępny: nie istnieje albo dysk lub zasób sieciowy nie odpowiada. Wybierz inny folder.”
- „Brak uprawnień do zapisu w folderze {0}. Wybierz inny folder albo sprawdź jego uprawnienia.”

Co zrobić: sprawdź, czy dysk sieciowy jest podłączony i serwer odpowiada, albo wybierz folder lokalny. Serwer, który nie odpowiada, nie zawiesza okna, ale zadanie czeka na odpowiedź systemu (ok. 20 sekund), zanim pojawi się ten komunikat.

### Wynik nie przechodzi sprawdzenia

- Komunikat, który zaczyna się od „Błąd walidacji:” i podaje zachowany plik, którego nazwa zaczyna się od `BLAD_WALIDACJI_`.

Co zrobić: plik jest zachowany dla Ciebie i nigdy nie dostaje ostatecznej nazwy. Zajrzyj do szczegółów; przyczyna jest zwykle w plikach źródłowych (uszkodzony plik, plik, który kończy się wcześniej). Zachowany plik można usunąć, gdy nie jest potrzebny.

### StitchCut już działa

- „StitchCut już działa, ale nie odpowiada. Zamknij go w Menedżerze zadań albo poczekaj i spróbuj ponownie.”

Co zrobić: druga kopia trzyma folder danych. Poczekaj chwilę albo zakończ ją w Menedżerze zadań.

### Inne błędy

- „FFmpeg nie mógł przetworzyć plików i nic nie zostało zapisane. Przyczyna jest w szczegółach.”

Co zrobić: gdy FFmpeg podaje przyczynę, jej linia stoi po zdaniu, na przykład „FFmpeg: [wavpack] invalid block size: 4”. Otwórz **Pokaż szczegóły**; własne linie FFmpeg są na końcu. Jeśli zawiedzie sam program, zapisuje `crash.log` w folderze danych.
