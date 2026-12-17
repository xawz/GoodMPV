# GoodMPV

A compact video player for Windows, based on [mpv](https://mpv.io), with a library of your movies and shows and a Watch together mode.

## Download

1. Get **GoodMPV-windows.zip** from the [latest release](../../releases/latest).
2. Unzip it somewhere like Documents and open **GoodMPV.exe**.

Windows may say "Windows protected your PC" because the app isn't signed. Press "More info", then "Run anyway".

After that, GoodMPV tells you when there is a new version and updates itself.

Your settings, accounts and history stay in the "data" folder next to GoodMPV.exe, on your PC.

## Build it yourself

You need Windows and Python 3.10.

1. `python -m venv .venv`, then `.venv\Scripts\pip install -r requirements.txt`
2. Put `libmpv-2.dll` (mpv v0.42) in a folder named `lib`. Builds are linked on [mpv.io](https://mpv.io/installation/).
3. Run it with `.venv\Scripts\python main.py`, or make the app folder with `build.ps1`.

## Licence

GoodMPV is free software under the [GNU GPL v3](LICENSE). It uses [mpv](https://github.com/mpv-player/mpv), [python-mpv](https://github.com/jaseg/python-mpv), [Qt for Python](https://doc.qt.io/qtforpython-6/), [NumPy](https://numpy.org) and [webrtcvad](https://github.com/wiseman/py-webrtcvad), each under its own licence.
