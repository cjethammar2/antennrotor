# Antennrotor

Control a SPID rotor (Rot1Prog) from the web browser on any computer on the home network.

**[På svenska längre ner](#på-svenska)**

![The page with compass, stop button and headings](docs/page.png)

> **Not yet tested with a real rotor.** The program has only been tested against a simulated control box. Make the first turns next to the box, 10 degrees at a time.

## How it fits together

```
SPID box --USB--> connected computer (runs the program) --home network--> any computer (web browser)
```

## Install (Windows)

Do this on the computer that is connected to the SPID box.

1. Install Python 3, with the computer connected to the internet:
   - Click **Download Python install manager** on [python.org/downloads](https://www.python.org/downloads/), open the file and click **Install**.
   - Click Start, type `cmd` and press Enter. In the window that opens, type `py` and press Enter. This downloads Python itself. If it asks questions, just press Enter.
   - When the window shows `>>>`, Python is ready. Close the window.
2. Click **Code → Download ZIP** on this page and unzip the file, for example in Documents.
3. Connect the SPID box by USB and set it to **Auto** with the F button.
4. Double-click **Test connection**. Choose the SPID box's port, not the radio's. The number of degrees should match the box's display. The test turns nothing.
5. Double-click **Start rotor** and open the address it shows in the browser on any computer at home.

Windows may warn about files downloaded from the internet. If so, choose **More info → Run anyway**.

Full instructions are in [the guide (PDF)](docs/Antennrotor%20guide.pdf) and in `READ ME.txt`.

## If something goes wrong: the debug log

The program writes what it does to `antennrotor-log.txt`, in the same folder as the program. To send it to someone:

- **If the page opens:** click **Download the debug log** at the bottom and email the file.
- **If it doesn't**, or if **Test connection** fails: email `antennrotor-log.txt` from the program folder.
- **If there is no log file**, Python probably didn't start. Send a photo of the window instead.

The log contains every byte sent to and received from the control box, the computer's serial ports, the settings, commands from the page and any errors. It also contains the home network's local IP addresses and which browsers opened the page. It is never sent anywhere automatically. It takes up about 4 MB at most, and the oldest lines are dropped first.

Reading it:

| Log line | Means |
|---|---|
| `got 57 05 04 06 20 = 186 degrees` | A correct reply |
| `got nothing` | The box is silent: it is off, the wrong port is chosen, or the cable is bad |
| `got 57 05 04 06 05 then 02 03 …` | A reply in another format: probably the wrong protocol in the box |
| Different odd bytes every time | Probably the wrong speed. A Rot2Prog normally uses 600 baud, not 1200 |
| `(unread since last time: …)` | Bytes that arrived when no reply was expected, or too late |
| `Code 1a2b3c4d5e` | The version. `git log --find-object=1a2b3c4d5e` shows the commit |

## Safety

- Check that the limits set in the SPID box suit the cables in the mast.
- Never open port 8073 to the internet. The program has no password and only lets in computers on the home network.
- If contact is lost during a turn, the rotor continues to the chosen heading and stops there.

## Commands

| Command | Does |
|---|---|
| `python rotor.py` | Starts. Asks for the port the first time |
| `python rotor.py --simulate` | Tries the page without a rotor |
| `python rotor.py --port COM5` | Uses that port, and remembers it |
| `python rotor.py --test` | Reads the heading once, turns nothing |
| `python rotor.py --choose-port` | Chooses the port again |

Needs Python 3 and `pyserial`. The start files install `pyserial` if it is missing. Settings are saved in `rotor.json`.

## Development

On a Mac or Linux, install `pyserial` once:

```
python3 -m venv .venv
.venv/bin/pip install pyserial
```

### Simulator

`simulator.py` is a pretend control box on a real serial port. Start it in one terminal and the program in another:

```
.venv/bin/python simulator.py
.venv/bin/python rotor.py --port simulated-spid
```

`rotor.py --simulate` is quicker for just looking at the page, but skips the serial port. In the simulator's terminal you can type a fault, or its first letter, while the program runs:

| Type | The box |
|---|---|
| `silence` | receives but never replies, as if it is off |
| `garbage` | replies with random bytes, as with the wrong speed or a bad cable |
| `wrong` | replies as a Rot2Prog and doesn't turn |
| `unplug` / `plug` | loses its USB cable, and gets it back. The rotor keeps turning meanwhile |
| `manual` / `auto` | is not in Auto, so it replies but doesn't turn |
| `ok` | replies correctly again |

The commands and replies match the Rot1Prog driver in [Hamlib](https://github.com/Hamlib/Hamlib/blob/master/rotators/spid/spid.c). How the box behaves otherwise, such as its speed and reply time, is a guess until there is a log from the real one.

### Tests

They run the program against the simulator, all at the same time, in about 15 seconds:

```
.venv/bin/python tests/test_rotor.py
```

### PDF guide

The PDF guide is made from `docs/guide.html`: open it in Chrome and print to PDF with background graphics on and headers and footers off.

## På svenska

Styr en SPID-rotor (Rot1Prog) från webbläsaren på valfri dator i hemnätet. Programmet är på engelska. Här står knapparnas namn som de ser ut på skärmen.

> **Inte testat mot en riktig rotor än.** Programmet är bara testat mot en simulerad styrlåda. Gör de första vridningarna bredvid lådan, 10 grader åt gången.

### Installera (Windows)

Gör detta på datorn som är ansluten till SPID-lådan.

1. Installera Python 3, med datorn ansluten till internet:
   - Klicka på **Download Python install manager** på [python.org/downloads](https://www.python.org/downloads/), öppna filen och klicka på **Installera**.
   - Klicka på Start, skriv `cmd` och tryck Enter. Skriv `py` i fönstret som öppnas och tryck Enter. Då hämtas själva Python. Kommer det frågor på engelska, tryck bara Enter.
   - När det står `>>>` i fönstret är Python klart. Stäng fönstret.
2. Klicka på **Code → Download ZIP** här på sidan och packa upp filen, till exempel i Dokument.
3. Anslut SPID-lådan med USB och ställ den i läge **Auto** med F-knappen.
4. Dubbelklicka på **Test connection** (testa kontakten). Välj SPID-lådans port, inte radions. Gradtalet ska vara samma som på lådans display. Testet vrider ingenting.
5. Dubbelklicka på **Start rotor** (starta rotorn) och öppna adressen som visas i webbläsaren på valfri dator i hemnätet.

Windows kan varna för filer som laddats ner från internet. Välj då **Mer information → Kör ändå**.

Hela instruktionen finns på svenska i `READ ME.txt`. [Guiden (PDF)](docs/Antennrotor%20guide.pdf) är på engelska.

### Om något inte fungerar: skicka loggen

Programmet skriver vad det gör i `antennrotor-log.txt`, i samma mapp som programmet.

- **Om sidan går att öppna:** klicka på **Download the debug log** längst ner och mejla filen.
- **Om den inte gör det**, eller om **Test connection** misslyckas: mejla `antennrotor-log.txt` från programmets mapp.
- **Om det inte finns någon loggfil** har Python troligen inte startat. Skicka då ett foto av fönstret.

Loggen innehåller all trafik med styrlådan, datorns portar, inställningarna och adresser i hemnätet. Den skickas aldrig automatiskt.

### Säkerhet

- Kontrollera att gränserna i SPID-lådan passar kablarna i masten.
- Öppna aldrig port 8073 mot internet. Programmet har inget lösenord och släpper bara in datorer i hemnätet.
- Bryts kontakten under en vridning fortsätter rotorn till vald riktning och stannar där.
