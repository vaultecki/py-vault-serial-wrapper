# py-vault-serial-wrapper

Zwei kleine, unabhängige Python-Skripte für den Umgang mit MicroPython-Geräten über eine serielle Verbindung:

- **`REPLace.py`** – lädt einen lokalen Verzeichnisbaum über die REPL auf ein MicroPython-Gerät hoch.
- **`serial_connection_wrapper.py`** – eine Wrapper-Klasse um `pyserial` mit Hintergrund-Thread und Signal/Slot-Callbacks für laufenden Datenempfang.

Beides sind Hobby-Werkzeuge für den eigenen Gebrauch, keine gepflegte Bibliothek mit Stabilitätsgarantie. Ursprünglich basierend auf einem Upload-Skript von Clayton Darwin (claytondarwin.com), seitdem überarbeitet.

## Installation

```bash
pip install -e .
```

Für Entwicklung (Linting, Type-Checking, Tests):

```bash
pip install -e ".[dev]"
```

Voraussetzung: Python 3.9+, PySerial ≥ 3.5.

## REPLace.py – Datei-Upload

Kopiert Dateien aus einem lokalen Verzeichnis über die REPL-Konsole auf das Gerät. Funktioniert, indem für jede Datei Python-Code (`open()`, `write()`, `close()`) an die REPL gesendet wird – es ist kein echtes Dateiübertragungsprotokoll, sondern "getippter" Code. Das ist simpel und funktioniert, aber langsamer als z. B. `mpremote` oder `ampy`, und bei sehr großen Dateien oder instabilen Verbindungen ist mit Aussetzern zu rechnen.

```bash
python REPLace.py COM3                       # alles im aktuellen Verzeichnis hochladen
python REPLace.py COM3 --dry-run              # nur anzeigen, was passieren würde
python REPLace.py COM3 -d /pfad/zu/dateien
python REPLace.py COM3 -e boot.py config.json __pycache__
python REPLace.py COM3 -i main.py boot.py     # nur diese Dateien
python REPLace.py COM3 --smash-level 3
python REPLace.py COM3 -v
```

### CLI-Optionen

```
positional arguments:
  port                  Serieller Port (z. B. COM3, /dev/ttyUSB0)

optional arguments:
  -h, --help            Hilfe anzeigen
  -d, --directory DIR   Lokales Verzeichnis (Standard: aktuelles Verzeichnis)
  -e, --exclude ITEMS   Auszuschließende Basenamen (Standard: REPLace.py, __pycache__, .git)
  -i, --include ITEMS   Nur diese Basenamen hochladen (falls gesetzt)
  --no-smash            Kommentare/Leerzeilen nicht entfernen
  --smash-level LEVEL   1=Leerzeilen, 2=volle Kommentarzeilen, 3=Inline-Kommentare (Standard: 2)
  -n, --dry-run         Vorschau ohne Upload
  -v, --verbose         Debug-Ausgabe
```

### Smashing – bekannte Einschränkung

"Smashing" entfernt vor dem Upload Kommentare/Leerzeilen, um Speicher auf dem Gerät zu sparen. Die Implementierung ist eine simple, zeilenbasierte Textmanipulation – sie versteht kein Python im eigentlichen Sinn. **Level 3 (Inline-Kommentare entfernen) schneidet den Text am letzten `#` einer Zeile ab, unabhängig davon, ob das `#` in einem String-Literal steht.** Code wie `pattern = "#123"` wird bei Level 3 kaputt geschnitten. Bei Level 3 also vorher prüfen, ob eigener Code `#` in Strings verwendet, oder `--no-smash` / niedrigeren Level nutzen.

### Verwendung als Bibliothek

```python
from REPLace import Uploader

uploader = Uploader(
    port="COM3",
    file_system_dir="/pfad/zu/micropython/dateien",
    excludes=["test.py", "config"],
    smash=True,
    smash_level=2,
    dry_run=False,
    verbose=True,
)

if uploader.upload():
    print(f"{uploader.files_uploaded} Dateien hochgeladen")
```

## serial_connection_wrapper.py – Verbindungs-Handler

Verbindungsklasse um `pyserial`, mit eigenem Empfangs-Thread, Locking für gleichzeitiges Senden/Empfangen und einem simplen Signal/Slot-Mechanismus für Callbacks.

```python
from serial_connection_wrapper import SerialConnectionWrapper

with SerialConnectionWrapper(port="COM3") as conn:
    conn.recv_data.connect(lambda line: print(f">>> {line}"))
    conn.send("print('Hello')\r")
```

### Signale

Jede Instanz hat eigene Signale (`recv_data`, `connected`, `disconnected`, `error`) – Callbacks werden nicht zwischen mehreren Wrapper-Instanzen geteilt.

```python
conn = SerialConnectionWrapper(port="COM3")
conn.recv_data.connect(lambda line: print(f"Empfangen: {line}"))
conn.connected.connect(lambda: print("Verbunden"))
conn.disconnected.connect(lambda: print("Getrennt"))
conn.error.connect(lambda msg: print(f"Fehler: {msg}"))
conn.connect()
```

### Konstruktor-Optionen

```python
SerialConnectionWrapper(
    port="COM3",
    baudrate=115200,
    timeout=0.1,             # Read-Timeout in Sekunden
    auto_reset=False,        # Gerät bei Verbindungsaufbau resetten
    recv_buffer_size=1024,   # Größe der Lese-Chunks im Empfangs-Thread
    recv_timeout=1.0,        # aktuell ungenutzt, siehe unten
)
```

`recv_timeout` wird derzeit nirgends ausgewertet – der Parameter existiert, hat aber keine Wirkung. Wird hier ehrlich erwähnt statt stillschweigend verschwiegen.

### Methoden

- `connect()` – Verbindung aufbauen, gibt `True`/`False` zurück
- `disconnect()` – Verbindung schließen, Thread beenden
- `send(data, timeout=0.1)` – String als UTF-8 senden
- `is_connected()` – Verbindungsstatus
- `flush()` – Puffer leeren

## Was diese Überarbeitung geändert hat

Ausgangspunkt war eine Version mit einigen Bugs, die hier behoben wurden:

- **Geteilte Signale:** `recv_data`, `connected`, etc. waren als Klassenattribute definiert – alle Instanzen von `SerialConnectionWrapper` teilten sich dieselben Callback-Listen. Jetzt pro Instanz.
- **Falsches Encoding beim Senden:** Daten wurden über `[ord(x) for x in data]` in eine Liste von Codepoints umgewandelt statt sauber UTF-8-kodiert. Für reinen ASCII-Text unauffällig, bei Umlauten/Sonderzeichen aber falsch (ein Byte statt Mehrbyte-UTF-8). Jetzt `data.encode('utf-8')`.
- **Verzeichnisse mehrfach angelegt:** In `REPLace.py` wurde beim Upload für jede Datei in einem Verzeichnis erneut derselbe `mkdir`-Befehl gesendet (Schleifenvariable war ungenutzt) – bei einem Verzeichnis mit 10 Dateien also 10 überflüssige Roundtrips. Jetzt einmal pro Verzeichnis.
- **String-Interpolation in generiertem Code:** Datei- und Verzeichnisnamen wurden ungequotet in den an die REPL gesendeten Python-Code eingesetzt (`f"open('{remote_path}', ...)"`). Ein Anführungszeichen im Dateinamen hätte den generierten Code kaputt gemacht. Jetzt über `!r` sauber gequotet.

## Tests

```bash
pytest
```

26 Tests, alle gegen eine simulierte serielle Schnittstelle (`tests/fake_serial.py`) – **kein echtes MicroPython-Gerät wurde für diese Überarbeitung angeschlossen oder getestet.** Die Tests prüfen Verbindungslogik, Signalverhalten, Smashing-Level, Verzeichnis-Anlage und die oben genannten Bugfixes. Sie sind kein Ersatz für einen Test am echten Gerät.

Linting und Type-Checking:

```bash
ruff check .
mypy .
```

Beide sind für `REPLace.py` und `serial_connection_wrapper.py` sauber konfiguriert (mypy im `strict`-Modus).

### Pre-Commit-Hook

`.githooks/pre-commit` lässt ruff, mypy und pytest vor jedem Commit laufen und bricht den Commit bei Fehlern ab. Ist Teil des Repos, muss aber pro Clone einmal aktiviert werden:

```bash
git config core.hooksPath .githooks
```

(`core.hooksPath` ist lokale Git-Konfiguration, kein Repo-Inhalt – daher kein automatisches Greifen bei neuen Clones.)

## Bekannte Einschränkungen

- Uploads laufen über REPL-Codeausführung, nicht über ein Binärprotokoll – langsam bei großen Dateien, empfindlich gegenüber Verbindungsabbrüchen.
- Smashing versteht kein echtes Python (siehe oben) – kann bei `#` in String-Literalen Code beschädigen.
- `SerialConnectionWrapper.__del__` ruft beim Garbage Collection ggf. `disconnect()` auf; falls das während des Interpreter-Shutdowns passiert, kann das (folgenlos, aber unschön) Fehlermeldungen auf stderr erzeugen. Ist ein bekanntes Python-Idiom-Problem, keine Besonderheit dieses Projekts.
- `recv_timeout`-Parameter ohne Wirkung (siehe oben).
- Keine Windows/macOS-Tests durchgeführt – die plattformspezifischen Hinweise unten sind unverändert aus der ursprünglichen Doku übernommen, nicht verifiziert.

## Plattform-Hinweise

### Linux
```bash
ls /dev/ttyUSB*
ls /dev/ttyACM*
sudo adduser $USER dialout   # dann aus- und wieder einloggen
```

### Windows
- Ports: `COM1`, `COM3`, … (Geräte-Manager)
- ggf. Administratorrechte nötig

### macOS
```bash
ls /dev/tty.usbserial*
ls /dev/tty.wchusbserial*
```

## Lizenz

Apache 2.0, siehe `LICENSE`. Ursprüngliches Upload-Konzept: Clayton Darwin (claytondarwin.com).
