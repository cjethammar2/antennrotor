# Antennrotor

Styr en SPID-rotor (Rot1Prog) från webbläsaren på valfri dator i hemnätet.

![Sidan med kompass, stoppknapp och riktningsval](docs/sida.png)

> **Inte testat mot en riktig rotor än.** Programmet är bara testat mot en simulerad styrlåda. Gör de första vridningarna bredvid lådan, 10 grader åt gången.

## Så hänger det ihop

```
SPID-lådan --USB--> datorn i förrådet (kör programmet) --hemnätet--> bärbar dator (webbläsare)
```

## Installera på förrådsdatorn (Windows)

1. Installera [Python 3](https://www.python.org/downloads/).
2. Klicka på **Code → Download ZIP** här på sidan och packa upp filen, till exempel i Dokument.
3. Anslut SPID-lådan med USB och ställ den i läge **Auto** med F-knappen.
4. Dubbelklicka på **Testa kontakten**. Välj SPID-lådans port, inte radions. Gradtalet ska vara samma som på lådans display. Testet vrider ingenting.
5. Dubbelklicka på **Starta rotor** och öppna adressen som visas på den bärbara.

Windows kan varna för filer som laddats ner från internet. Välj då **Mer information → Kör ändå**.

Hela instruktionen finns i [guiden (PDF)](docs/Antennrotor%20guide.pdf) och i `LÄS MIG.txt`.

## Säkerhet

- Kontrollera att gränserna i SPID-lådan passar kablarna i masten.
- Öppna aldrig port 8073 mot internet. Programmet har inget lösenord och släpper bara in datorer i hemnätet.
- Bryts kontakten under en vridning fortsätter rotorn till vald riktning och stannar där.

## Kommandon

| Kommando | Gör |
|---|---|
| `python rotor.py` | Startar. Frågar efter port första gången |
| `python rotor.py --simulera` | Provar sidan utan rotor |
| `python rotor.py --test` | Läser riktningen en gång, vrider ingenting |
| `python rotor.py --valj-port` | Väljer port på nytt |

Kräver Python 3 och `pyserial`. Startfilerna installerar `pyserial` om det saknas. Inställningarna sparas i `rotor.json`.

## Tester

Testerna kör programmet mot en simulerad styrlåda på en pseudoterminal och fungerar på Linux och macOS:

```
pip install pyserial
python tests/test_rotor.py
```
