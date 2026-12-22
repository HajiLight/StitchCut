# StitchCut szczegółowo

[English version](DETAILS.md) · [README](../README.pl.md) · [Instrukcja użytkownika](USER_GUIDE.pl.md)

Co dokładnie dzieje się z dźwiękiem, co jest sprawdzane, wszystkie znane ograniczenia i każdy plik, który program zapisuje.

---

## Co robi StitchCut

### Scalanie

- Pliki o tym samym kodeku, częstotliwości próbkowania, liczbie kanałów i głębi bitowej są łączone bez ponownego kodowania: WAV (PCM), MP3, Opus, AC-3, E-AC-3 i WMA. Pakiety dźwięku ze źródeł trafiają do wyniku bez zmian; MP3 i Opus mają na każdym złączeniu krótką ciszę (zob. Znane ograniczenia). M4A (AAC) z kilku plików jest kodowany od nowa (ze stratą, z bitrate najlepszego pliku, co najmniej 192 kb/s): kopia zostawiłaby ciszę na każdym złączeniu i długość w nagłówku niezgodną z dźwiękiem. Dźwięk z filmów (MP4, MKV, MOV, WebM, AVI) jest zawsze dekodowany i kodowany od nowa, także przy tym samym kodeku we wszystkich plikach: przy Auto AAC staje się M4A (AAC), Opus OPUS, Vorbis OGG, MP3 MP3, FLAC FLAC, a PCM WAV; każdy inny kodek (np. AC-3 albo E-AC-3) staje się OPUS z MKV i WebM, a M4A (AAC) z MP4, MOV i AVI. Etykieta i plan mówią, czy to ze stratą.
- FLAC, ALAC i WavPack są kodowane od nowa bez straty: próbki zostają te same, ale pliki dostają poprawny nagłówek. OGG Vorbis jest zawsze kodowany od nowa ze stratą, bo każdy plik Vorbis ma własne tablice kodowania. ADPCM, GSM i G.723 w WAV stają się WAV PCM.
- Pliki o różnych parametrach (np. 44,1 kHz z 48 kHz, mono ze stereo, 16 bit z 24 bit) są przed połączeniem osobno przekształcane do wspólnego formatu. Wcześniej widzisz plan, który mówi, co się zmieni: bez straty, nie bit w bit (np. zmiana częstotliwości) albo ze stratą. Plan konwersji bezstratnych można ukryć polem „Nie pokazuj tego okna dla konwersji bezstratnych”; żeby znów go widzieć, zaznacz „Pokazuj plan konwersji także dla konwersji bezstratnych” w Ustawieniach.
- Format wyniku: Auto (format pierwszego pliku), FLAC, WAV, MP3, M4A (AAC) albo OPUS. Gdy MP3 albo M4A jest kodowany od nowa, bitrate idzie za najlepszym plikiem i wynosi co najmniej 192 kb/s (MP3 poniżej 32 kHz dostaje mniej, a plan mówi ile); OGG dostaje jakość najlepszego pliku, co najmniej q6.
- Kolejność (**Sortuj według:**): „Kolejność ręczna / dodania” (domyślnie) zostawia listę tak, jak ją układasz: pliki dodane naraz (jedno przeciągnięcie, jeden wybór w oknie, folder) trafiają za pliki już obecne na liście, między sobą w kolejności nazw, jaką pokazuje Eksplorator plików, z liczbami czytanymi jak liczby (`track2` przed `track10`); kilka przeciągniętych folderów idzie po kolei według ich ścieżek. Pozostałe tryby po każdym dodaniu układają od nowa całą listę: „Alfabetycznie” według nazw (ta sama zasada), „Data w nazwie pliku (chronologicznie)” według daty w nazwie pliku (plik bez daty w nazwie według czasu modyfikacji), „Data modyfikacji pliku (mtime)” według czasu modyfikacji pliku.
- Nazwa wyniku pochodzi z szablonu (zakres dat, pierwszy plik, nazwa folderu) albo jest wpisana ręcznie.

### Wycinanie

- Zakresy wpisuje się albo wkleja jako listę: jeden zakres w linii, czasy jako `hh:mm:ss.ms` albo `mm:ss.ms` (także ponad 100 godzin), między nimi kreska (`-`, `–`, `—`) albo tabulator, i opcjonalna etykieta. Czytane są same czasy: słowa takie jak `od` i `do` nie są, a linia z nimi jest oznaczana jako zła. `start` oznacza początek nagrania, a `end` jego koniec (`start - 04:53:25`, `01:05:35 - end`); działają też `początek` i `koniec`. W nazwie pliku stoi prawdziwy czas końca. Nazwa kawałka to nazwa nagrania, początek i koniec, a potem etykieta (`nagranie_00h01m00s-00h02m30s_Wstęp.wav`); można wybrać inne wzory. Złe linie i nachodzące na siebie zakresy są oznaczane. Nazwy wyników nigdy się nie powtarzają.
- WAV, FLAC, WavPack i AIFF (także inne nieskompresowane PCM) są cięte dokładnie co do próbki. Inne formaty z „Oryginalny (bezstratny / bezpośrednia kopia)” są kopiowane pakiet po pakiecie, więc kawałek zaczyna się i kończy na granicach ramek kodeka (zob. Znane ograniczenia). Kawałek przekształcany do WAV, FLAC, MP3, M4A, OPUS albo OGG jest dekodowany ze źródła.
- Z pliku wideo (MP4, MKV, MOV, WebM, AVI) „Oryginalny (bezstratny / bezpośrednia kopia)” zachowuje kodek ścieżki dźwiękowej w pasującym do niego pliku (AAC i ALAC do `.m4a`, AC3 do `.ac3`, E-AC3 do `.eac3`, FLAC do `.flac`, MP3 do `.mp3`, Opus do `.opus`, Vorbis do `.ogg`, PCM do `.wav`, inne kodeki, np. MP2, do `.mka`); ścieżki PCM i FLAC są zapisywane dokładnie co do próbki. Kawałek pliku wideo trzyma czas filmu: tam, gdzie film nie ma dźwięku (dźwięk zaczyna się po obrazie albo kończy przed nim), kawałek ma ciszę, najdalej do końca filmu; „Oryginalny (bezstratny / bezpośrednia kopia)” koduje wtedy dźwięk takiego kawałka od nowa (AAC, MP3, Opus, Vorbis, AC3 i E-AC3 stratnie, ALAC bezstratnie, kodeki trafiające do `.mka` jako FLAC bezstratnie), o czym mówią karta Wycinanie i zadanie; cisza krótsza niż jedna ramka kodeka nie jest dodawana do takiej kopii, bo i tak jest ona dokładna do jednej ramki.
- „Przekaż do wycinania” przekazuje wynik scalania prosto do zakładki Wycinanie.

### Sprawdzanie wyniku

Każdy wynik jest sprawdzany, zanim dostanie swoją ostateczną nazwę.

- WAV (PCM): liczba próbek, a każdy plik wejściowy porównany ze swoim miejscem w wyniku.
- FLAC, ALAC i WavPack ze źródeł bezstratnych oraz kawałki z nich: zdekodowane próbki są porównywane ze źródłami.
- Wyniki połączone albo wycięte bez ponownego kodowania (MP3, Opus, WMA, AC-3, ...; M4A tylko przy wycinaniu): pakiety dźwięku są porównywane bajt po bajcie ze źródłami, a kopiowany kawałek musi zaczynać się w pakiecie, w którym zaczyna się jego zakres.
- Konwersja ze stratą (np. WAV do MP3, każde scalenie OGG): sprawdzana jest tylko długość.
- Wynik, który nie przejdzie sprawdzenia, zostaje jako `BLAD_WALIDACJI_*` (`VALIDATION_FAILED_*`, gdy program jest po angielsku), nigdy nie jest usuwany i nigdy nie dostaje ostatecznej nazwy.

### Kolejka, historia i komunikaty

- Zadania wykonują się po kolei w tle, z postępem odczytywanym z FFmpeg. Kolejkę można uruchomić, wstrzymać, zmienić jej kolejność, ponowić i anulować zadanie.
- Historia jest zapisywana na dysku (`history.json`, do 1000 zadań), z każdą próbą ponawianego zadania. **Wczytaj do Wycinania** wstawia nagranie, zakres i etykietę wcześniejszego kawałka z powrotem do zakładki Wycinanie.
- Przed startem zadania sprawdzane jest wolne miejsce na dysku.
- Po błędzie dostajesz jedno zdanie w języku programu, a pełny log FFmpeg za przyciskiem. Nieoczekiwane błędy są zapisywane do `crash.log`.
- Polski i angielski, przełączane bez ponownego uruchomienia. Niektóre teksty techniczne, w tym log samego FFmpeg, zostają po angielsku.
- Motyw ciemny i jasny. Klawiatura: Tab i Shift+Tab przechodzą przez każdą kontrolkę i wychodzą z list (strzałki działają wewnątrz listy), Ctrl+Tab przełącza zakładki, Ctrl+O dodaje pliki (Scalanie) albo wybiera źródło (Wycinanie), Ctrl+Enter uruchamia zadanie zakładki, Ctrl+Q zamyka program, F1 otwiera „O programie”, Esc zamyka okno dialogowe.
- Czytniki ekranu: każda kontrolka i każde pole okien dialogowych ma nazwę, a błąd albo zakończone zadanie jest ogłaszane, gdy tylko się pojawi (sprawdzone przez Windows UI Automation i Narratorem).

---

## Znane ograniczenia

- **Czego sprawdzenie nie widzi.** Po konwersji ze stratą sprawdzana jest tylko długość wyniku. Zła kolejność plików albo inna treść o tej samej długości nie zostałyby tam zauważone.
- **Okładki** nie trafiają do scalonego pliku. Wycięty kawałek zachowuje okładkę w wynikach FLAC, MP3, M4A, AIFF (w znaczniku ID3), OGG i OPUS; OGG i OPUS mają ją jako komentarz METADATA_BLOCK_PICTURE, do 16 MiB (większa okładka jest pomijana, kawałek powstaje bez niej, a mówi o tym dziennik programu, `stitchcut.log`). Wynik WAV jej nie ma: WAV nie ma standardowego miejsca na okładkę, to cecha formatu, a nie błąd programu. Wynik WavPack też jej nie ma: FFmpeg nie umie zapisać okładki do WavPack.
- **Mono w wyniku stereo jest o 3 dB ciszej** niż w źródle. To standard FFmpeg przy rozkładaniu jednego kanału na dwa i jest zachowany celowo; plan konwersji mówi o tym przed scaleniem.
- **Cięcie formatów stratnych przez „Oryginalny (bezstratny / bezpośrednia kopia)”** (kopia pakietów) jest dokładne tylko do ramki kodeka. Długość ramki przy 44,1 kHz: MP3 26 ms, AAC 23 ms, ALAC 93 ms, WMA 46 ms; Opus 20 ms; AC-3 32 ms przy 48 kHz. Zmierzone z FFmpeg 9.0.2: kopiowany kawałek MP3 zaczyna się do 13 ms od zakresu, AC-3 w granicach jednej ramki (do 34 ms przy 44,1 kHz, także kilka minut od początku surowego pliku .ac3), a kawałek ALAC kończy się do jednej ramki za zakresem. Kopiowane kawałki OGG (Vorbis) i Opus zaczynają się do jednego pakietu po początku zakresu (od 20 do 35 ms), nigdy przed nim. Kopiowany kawałek WMA zrobionego przez FFmpeg (także wyniku WMA programu StitchCut) zaczyna się w granicach jednej ramki od zakresu: do 47 ms później w odtwarzaczach opartych na FFmpeg, do 37 ms wcześniej w Windows. WMA, którego metadane nie wskazują ani FFmpeg, ani Microsoftu, zaczyna się do 72 ms później (Windows: do 29 ms). FFmpeg czyta WMA zrobiony przez Windows Media Foundation w pakietach po około 0,37 s, więc jego kopiowany kawałek zaczyna się do 0,39 s później. Dla cięcia dokładnego co do próbki wybierz WAV albo FLAC jako format wyniku: kawałek źródła stratnego przekształcany do innego formatu zawiera, od pierwszej do ostatniej próbki, te próbki, które dla tego zakresu daje dekodowanie całego źródła.
- **WMA.** Plik WMA, którego metadane nie wskazują ani FFmpeg, ani Microsoftu, może stracić pierwszą ramkę (ok. 46 ms); plan o tym mówi. Kopiowany kawałek WMA zaczyna się na pakiecie. Scalenie WMA kopią ma na złączeniu dopełnienie ostatniej ramki każdego pliku (ok. 43 ms), część samego pliku. Pliki WMA zrobione przez FFmpeg, także wyniki WMA programu StitchCut, tracą pierwszą ramkę, gdy czyta je inny program oparty na FFmpeg; Windows odtwarza je w całości. Z pliku wideo „Oryginalny (bezstratny / bezpośrednia kopia)” zapisuje WMA zrobiony przez FFmpeg jako FLAC w `.mka`, bezstratnie: kopia jego pakietów zaczynała się około dwóch ramek za wcześnie (86 ms przy 44,1 kHz). WMA poniżej 8000 Hz jest odrzucany z podpowiedzią WAV.
- **MP3 i Opus scalane kopią.** Każdy plik zaczyna się opóźnieniem swojego kodera i kończy dopełnieniem ostatniej ramki; kopia ukrywa je tylko na początku i na końcu wyniku, więc na każdym złączeniu zostaje krótka cisza. Zmierzone z FFmpeg 9.0.2 (pliki z LAME i libopus): MP3 przy 44,1 i 48 kHz do 50 ms, przy 32 kHz do 67 ms, przy 22,05 kHz do 76 ms, przy 8 kHz do 210 ms; Opus do 20 ms. Etykieta i plan podają górną granicę dla plików z listy. Żeby złączenia były bez przerwy, wybierz FLAC albo WAV jako format wyniku: każdy plik jest wtedy dekodowany osobno.
- **OGG i kanał LFE.** OGG zapisuje kanał LFE dźwięku 5.1 do około 2,5 dB głośniej, tym mocniej, im wyższy bas (cecha kodera libvorbis); plan o tym mówi. Żeby LFE się nie zmienił, wybierz FLAC albo OPUS.
- **Bardzo długie scalenia.** Gdy jedno scalenie ma tyle plików, że wiersz poleceń Windows jest za krótki (setki plików), FFmpeg czyta je przez skrypt filtra. Jeśli taka lista zawiera pliki WMA zrobione przez FFmpeg albo pliki WAV o nietypowym nagłówku, program prosi o scalenie w mniejszych grupach.
- **Kanały.** Wyniki FLAC, M4A, OPUS, MKA, MP3, WMA i AC-3 z więcej niż 8 kanałami są odrzucane z podpowiedzią WAV; konwersja obsługuje do 36 kanałów. OPUS i OGG zapisują niektóre układy z większą liczbą kanałów (np. 2.1 jako 5.1); dodatkowe kanały są ciche, a plan o tym mówi.
- **Częstotliwości próbkowania**, których koder nie zapisze (np. OGG powyżej 200 kHz), są odrzucane z podpowiedzią WAV.
- **Uszkodzone próbki.** Pliki zmiennoprzecinkowe z wartościami NaN, nieskończonymi albo ponad 1000 razy większymi od pełnej skali są odrzucane: wynik miałby trzaski albo głośny szum.
- **Ścieżki dłuższe niż 259 znaków** działają tylko z włączonymi długimi ścieżkami Windows (`LongPathsEnabled`, domyślnie wyłączone). Bez nich program mówi o tym przed startem zadania: przy pliku na liście, przy źródle cięcia i przy wyniku razem z jego plikami roboczymi.
- **Kawałki z dalekiej części bardzo długiego pliku innego niż WAV** (FLAC, WavPack, AIFF, dźwięk z filmu) sprawdzają się dłużej, gdy wynik jest bezstratny: sprawdzenie dekoduje źródło od początku. W pliku WAV przechodzi od razu do miejsca cięcia.
- **Sprawdzone poza testami automatycznymi:** scalenia WAV po 20, 100 i 200 GB, porównane ze źródłami próbka po próbce; Windows 11 bez Pythona i bez Visual C++ Runtime, z ZIP-em oznaczonym jako pobrany z internetu (Windows Sandbox); wersja 0.1.1 na czystym Windows 11 26H2 i Windows Server 2019 (kompilacja 17763, ta sama co w Windows 10 1809): start mimo ostrzeżenia SmartScreen, scalanie, cięcie z wklejonej listy, wynik 3,9 GB i kończenie FFmpeg razem z programem; skalowanie ekranu 150 % i 200 % na prawdziwych monitorach, od 100 % do 250 % przez współczynnik skali Qt; dysk talerzowy, NAS w sieci (przez adres i przez zmapowaną literę, także przy zajętym serwerze), zmapowany dysk, którego serwer zniknął, oraz naprawdę pełny dysk (przed zadaniem, w trakcie pracy FFmpeg i z folderem danych na nim); trzy godziny pracy w jednym oknie (pamięć, uchwyty i wątki przestają rosnąć); obsługa samą klawiaturą, z Narratorem i przeciąganiem plików z Eksploratora; scalone i wycięte wyniki odsłuchane w VLC.
- **Linux i macOS** nie są obsługiwane: tam FFmpeg nie kończyłby się razem z programem (to robi obiekt zadania Windows), a program nigdy na nich nie działał.
- **Nie testowane:** sam Windows 10 (tylko Windows Server 2019 z tą samą kompilacją co wersja 1809); Windows 11 starszy niż 25H2; czytniki ekranu inne niż Narrator (NVDA, JAWS); odsłuch w odtwarzaczach innych niż VLC (dekodery samego Windows sprawdzono tylko pomiarem).

---

## FFmpeg

StitchCut potrzebuje FFmpeg 7.0 lub nowszego: scalanie bardzo wielu plików podaje FFmpeg graf filtrów w pliku (`-/filter_complex`), a tę formę opcji wprowadził FFmpeg 7.0. Ze starszym FFmpeg zadanie zatrzymuje się, zanim ruszy, i podaje znalezioną wersję. Gdy wersji nie da się odczytać (np. kompilacja z drzewa rozwojowego FFmpeg), zadanie rusza, a zakładka Ustawienia pokazuje ostrzeżenie.

Kodery FFmpeg potrzebne formatom:

| Format | Koder FFmpeg |
|---|---|
| MP3 | `libmp3lame` |
| M4A (AAC) | `aac` |
| M4A (ALAC) | `alac` |
| OPUS | `libopus` |
| OGG (Vorbis) | `libvorbis` |
| FLAC | `flac` |
| WMA | `wmav2` |
| AC3 / E-AC3 | `ac3` / `eac3` |
| WavPack (WV) | `wavpack` |
| WAV, AIFF | `pcm_*` (w każdej kompilacji FFmpeg) |

`libmp3lame`, `libopus` i `libvorbis` to biblioteki zewnętrzne, których niektóre kompilacje FFmpeg nie mają. Kompilacje gyan.dev, do których prowadzi [ffmpeg.org/download.html](https://ffmpeg.org/download.html), je zawierają, także kompilacja „essentials”. Gdy kodera brakuje, zadanie kończy się zdaniem „Ten FFmpeg nie ma kodera MP3, więc nic nie zostało zapisane.” i nic nie jest zapisywane. Polecenie `ffmpeg -encoders` wypisuje kodery Twojego FFmpeg.

---

## Prywatność

StitchCut działa wyłącznie na tym komputerze. Niczego nie wysyła przez sieć: bez telemetrii, bez sprawdzania aktualizacji, bez kont. Sprawdzone w kodzie i na działającym programie (`tests/program/test_privacy.py`; program z paczki przez 20 s bez żadnego połączenia sieciowego swojego procesu). Nie uruchamia innych programów niż FFmpeg i ffprobe oraz Eksplorator plików albo domyślny program pliku, gdy poprosisz o pokazanie lub otwarcie pliku.

Co zapisuje, w folderze danych `%LOCALAPPDATA%\StitchCut\StitchCut` (np. `C:\Users\<nazwa>\AppData\Local\StitchCut\StitchCut`):

| Plik | Co zawiera |
|---|---|
| `workspace.json` | ostatnią sesję: pliki Scalania i Wycinania, foldery wyników, zakresy i etykiety cięcia, ostatnio używane pliki, ustawienia (język, motyw, ekran startowy, ścieżki FFmpeg i ffprobe, rozmiar okna, czy pokazywać plan konwersji bezstratnej) |
| `queue_state.json` | kolejkę: każde zadanie z pełnymi ścieżkami jego plików |
| `history.json` | do 1000 zakończonych zadań: pełne ścieżki, komendę FFmpeg i jej log |
| `logs\stitchcut.log` (oraz `.1` do `.3`) | dziennik programu, najwyżej 4 pliki po 2 MB: pełne ścieżki plików i folderów, komendy FFmpeg, błędy |
| `crash.log` | tylko po nieoczekiwanym błędzie: techniczny opis błędu, ze ścieżkami |
| `stitchcut.lock` | w czasie działania programu: pilnuje, żeby z tego folderu korzystała tylko jedna kopia; zawiera numer procesu, nazwę programu i nazwę komputera; znika przy zamknięciu, a po awarii zostaje do następnego startu |
| `*.corrupted` | tylko gdy któryś plik wyżej był uszkodzony: uszkodzona kopia, zachowana dla Ciebie |

W trakcie zadania w folderze są też krótkotrwałe pliki pomocnicze (`concat_*.txt`, `filter_*.txt`, `.tmp_*`), a w folderze wyników wynik pod nazwą `.tmp_` do czasu sprawdzenia. Znikają po zakończeniu zadania albo przy następnym starcie po awarii.

Sam StitchCut nic nie zapisuje w rejestrze Windows. Zapisuje tam okno wyboru plików i folderów, jak w każdym programie: Qt, biblioteka okien programu, pamięta ostatni folder i foldery w nim odwiedzone w kluczu `HKCU\Software\QtProject\OrganizationDefaults\FileDialog`, wspólnym dla wszystkich programów zbudowanych na Qt; samo okno Windows pamięta ostatni folder pod nazwą `StitchCut.exe` i ostatnie pliki według typu w `HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\ComDlg32` (`LastVisitedPidlMRU`, `OpenSavePidlMRU`), tak jak dla każdego programu.

Żeby usunąć wszystko, co StitchCut zapisał: usuń folder danych. Sam folder programu nie zmienia się w czasie działania. Żeby wyczyścić foldery okna plików, usuń klucz `HKCU\Software\QtProject\OrganizationDefaults\FileDialog`; dotyczy to wszystkich programów zbudowanych na Qt, które otworzą wtedy okno plików w swoim domyślnym folderze. Listy okna Windows prowadzi sam Windows, dla każdego programu; StitchCut ich nie czyści.
