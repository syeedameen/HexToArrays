# HexToArray

A small cross-platform desktop GUI tool: drag and drop an Intel HEX (`.hex`)
file, and it parses it into contiguous memory **segments**, each with an
**address array** and a **data array** — the form a device programmer needs
to flash a chip.

## Features

- Drag-and-drop or file-picker loading of `.hex` files
- Full Intel HEX parsing (all standard record types, checksum-validated)
- Automatic merging of consecutive bytes into contiguous memory segments
- View each segment's address array / data array in hex or decimal
- Export to **JSON**, a ready-to-use **C header**, or a raw **.bin** file
- Packageable into a single standalone executable (no Python required to run it) via PyInstaller

## Files

- `ihex_parser.py` — the Intel HEX parser (no GUI dependency; reusable standalone).
- `hex_gui.py` — the Tkinter GUI application.
- `sample.hex` — a small example file to try it with.

## Requirements

- Python 3 with **Tk** support.
  - On Windows/macOS, the official python.org installer already includes Tk — nothing extra to install.
  - On Ubuntu/Debian Linux, Tk is a separate package:
    ```
    sudo apt-get install python3-tk
    ```
- (Optional, for drag-and-drop) the `tkinterdnd2` package:
  ```
  pip install tkinterdnd2
  ```
  Without it, the app still works fully — use the **Browse...** button instead of dragging a file in.

## Run

```bash
python3 hex_gui.py
```

You can also pass a file on the command line to auto-load it:

```bash
python3 hex_gui.py sample.hex
```

## Using the parser standalone (no GUI)

```python
from ihex_parser import parse_intel_hex_file

parsed = parse_intel_hex_file("firmware.hex")

for seg in parsed.segments:
    print(f"0x{seg.address:08X} .. 0x{seg.end_address:08X}  ({seg.length} bytes)")

# Fully expanded per-byte arrays (all segments concatenated):
addresses, data = parsed.to_flat_arrays()

# Or a sparse address->byte dict:
mem = parsed.to_memory_dict()
```

## limitations

- Supports Intel HEX record types `00` (Data), `01` (EOF), `02` (Extended
  Segment Address), `03` (Start Segment Address), `04` (Extended Linear
  Address), `05` (Start Linear Address) — this covers essentially all
  real-world `.hex` files produced by compilers/toolchains (GCC, Keil, IAR,
  MPLAB, Arduino, etc.).
- Checksums are verified for every record; a mismatched checksum raises a
  clear error naming the line number.
- If your file is non-contiguous (has gaps), you'll simply see multiple
  segments — this is normal and expected for things like fuse bytes stored
  far from the main program memory.
