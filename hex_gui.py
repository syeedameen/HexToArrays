#!/usr/bin/env python3
"""
Intel HEX -> Programmer Arrays
A small desktop GUI tool.

Features
  - Drag-and-drop a .hex file onto the window (or use the Browse button)
  - Parses the Intel HEX file into contiguous memory segments
  - Shows a summary (record count, address range, total bytes, segment list)
  - Lets you pick a segment and view its address array / data array
  - Exports the result as:
      * a JSON file  (address array + data array, per segment)
      * a C header   (uint32_t addr[] / uint8_t data[] arrays, per segment)
      * a raw .bin   (for a single selected contiguous segment)

Drag-and-drop requires the 'tkinterdnd2' package:
    pip install tkinterdnd2
If it isn't installed, the tool still works fully via the "Browse..." button;
drag-and-drop is simply disabled with a note in the status bar.

Run with a Python build that has Tk available, e.g.:
    python3.12 hex_gui.py
"""

import json
import os
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext

from ihex_parser import parse_intel_hex, IntelHexError, ParsedHex, HexSegment

# --- Optional drag-and-drop support -----------------------------------------
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    DND_AVAILABLE = True
except ImportError:
    DND_AVAILABLE = False


APP_TITLE = "Intel HEX -> Programmer Arrays"


class HexGuiApp:
    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("920x640")
        self.root.minsize(760, 520)

        self.parsed: ParsedHex | None = None
        self.current_file: str | None = None
        self.selected_segment_index: int | None = None

        self._build_widgets()
        self._setup_drag_and_drop()

    # ------------------------------------------------------------------ UI
    def _build_widgets(self):
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        root_pad = ttk.Frame(self.root, padding=10)
        root_pad.pack(fill="both", expand=True)

        # --- Drop zone / file picker row ---
        drop_frame = ttk.LabelFrame(root_pad, text="Intel HEX file", padding=10)
        drop_frame.pack(fill="x", pady=(0, 10))

        self.drop_label = tk.Label(
            drop_frame,
            text="Drag & drop a .hex file here\n(or click Browse...)",
            relief="groove",
            bd=2,
            height=4,
            bg="#f5f5f5",
            fg="#444444",
            font=("TkDefaultFont", 11),
            justify="center",
        )
        self.drop_label.pack(side="left", fill="both", expand=True, padx=(0, 10))

        btn_col = ttk.Frame(drop_frame)
        btn_col.pack(side="right", fill="y")
        ttk.Button(btn_col, text="Browse...", command=self._browse_file).pack(fill="x", pady=2)
        ttk.Button(btn_col, text="Re-parse", command=self._reparse_current).pack(fill="x", pady=2)
        ttk.Button(btn_col, text="Clear", command=self._clear).pack(fill="x", pady=2)

        # --- Summary row ---
        summary_frame = ttk.LabelFrame(root_pad, text="Summary", padding=10)
        summary_frame.pack(fill="x", pady=(0, 10))
        self.summary_var = tk.StringVar(value="No file loaded.")
        ttk.Label(summary_frame, textvariable=self.summary_var, justify="left").pack(anchor="w")

        # --- Main split: segment list (left) + arrays (right) ---
        main_split = ttk.Frame(root_pad)
        main_split.pack(fill="both", expand=True)

        # Segment list
        seg_frame = ttk.LabelFrame(main_split, text="Memory segments (contiguous blocks)", padding=8)
        seg_frame.pack(side="left", fill="y", padx=(0, 10))

        columns = ("start", "end", "length")
        self.seg_tree = ttk.Treeview(seg_frame, columns=columns, show="headings", height=18, selectmode="browse")
        self.seg_tree.heading("start", text="Start Addr")
        self.seg_tree.heading("end", text="End Addr")
        self.seg_tree.heading("length", text="Length (B)")
        self.seg_tree.column("start", width=100, anchor="center")
        self.seg_tree.column("end", width=100, anchor="center")
        self.seg_tree.column("length", width=90, anchor="center")
        self.seg_tree.pack(side="left", fill="y")
        self.seg_tree.bind("<<TreeviewSelect>>", self._on_segment_select)

        seg_scroll = ttk.Scrollbar(seg_frame, orient="vertical", command=self.seg_tree.yview)
        seg_scroll.pack(side="right", fill="y")
        self.seg_tree.configure(yscrollcommand=seg_scroll.set)

        # Arrays view
        arrays_frame = ttk.LabelFrame(main_split, text="Address / Data arrays for selected segment", padding=8)
        arrays_frame.pack(side="left", fill="both", expand=True)

        fmt_row = ttk.Frame(arrays_frame)
        fmt_row.pack(fill="x", pady=(0, 6))
        ttk.Label(fmt_row, text="Display format:").pack(side="left")
        self.format_var = tk.StringVar(value="hex")
        ttk.Radiobutton(fmt_row, text="Hex", variable=self.format_var, value="hex",
                        command=self._refresh_array_view).pack(side="left", padx=6)
        ttk.Radiobutton(fmt_row, text="Decimal", variable=self.format_var, value="dec",
                        command=self._refresh_array_view).pack(side="left", padx=6)

        self.array_text = scrolledtext.ScrolledText(arrays_frame, wrap="word", font=("Consolas", 10))
        self.array_text.pack(fill="both", expand=True)
        self.array_text.configure(state="disabled")

        # --- Export row ---
        export_frame = ttk.LabelFrame(root_pad, text="Export", padding=10)
        export_frame.pack(fill="x", pady=(10, 0))
        ttk.Button(export_frame, text="Export ALL segments as JSON",
                   command=self._export_json).pack(side="left", padx=4)
        ttk.Button(export_frame, text="Export ALL segments as C header (.h)",
                   command=self._export_c_header).pack(side="left", padx=4)
        ttk.Button(export_frame, text="Export SELECTED segment as .bin",
                   command=self._export_selected_bin).pack(side="left", padx=4)

        # --- Status bar ---
        self.status_var = tk.StringVar(value="Ready." if DND_AVAILABLE else
                                        "Ready. (Install 'tkinterdnd2' for drag-and-drop support.)")
        status_bar = ttk.Label(self.root, textvariable=self.status_var, relief="sunken", anchor="w", padding=4)
        status_bar.pack(fill="x", side="bottom")

    # ---------------------------------------------------------- Drag & Drop
    def _setup_drag_and_drop(self):
        if not DND_AVAILABLE:
            return
        try:
            self.drop_label.drop_target_register(DND_FILES)
            self.drop_label.dnd_bind("<<Drop>>", self._on_drop)
            # also allow dropping anywhere on the window
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<Drop>>", self._on_drop)
        except Exception as exc:  # pragma: no cover - platform dependent
            self.status_var.set(f"Drag-and-drop unavailable: {exc}")

    def _on_drop(self, event):
        # event.data may contain multiple paths wrapped in {} if they have spaces
        raw = event.data
        paths = self.root.tk.splitlist(raw)
        if not paths:
            return
        path = paths[0]
        if not path.lower().endswith((".hex", ".ihex", ".a43", ".mcs")):
            if not messagebox.askyesno(
                "Unexpected extension",
                f"'{os.path.basename(path)}' doesn't look like a .hex file.\nTry to parse it anyway?",
            ):
                return
        self._load_file(path)

    # --------------------------------------------------------------- Files
    def _browse_file(self):
        path = filedialog.askopenfilename(
            title="Select Intel HEX file",
            filetypes=[("Intel HEX files", "*.hex *.ihex *.a43 *.mcs"), ("All files", "*.*")],
        )
        if path:
            self._load_file(path)

    def _reparse_current(self):
        if self.current_file:
            self._load_file(self.current_file)
        else:
            messagebox.showinfo(APP_TITLE, "No file loaded yet.")

    def _clear(self):
        self.parsed = None
        self.current_file = None
        self.selected_segment_index = None
        self.seg_tree.delete(*self.seg_tree.get_children())
        self._set_array_text("")
        self.summary_var.set("No file loaded.")
        self.drop_label.configure(text="Drag & drop a .hex file here\n(or click Browse...)")
        self.status_var.set("Cleared.")

    def _load_file(self, path: str):
        self.status_var.set(f"Parsing {os.path.basename(path)} ...")
        self.root.update_idletasks()
        try:
            with open(path, "r", encoding="ascii", errors="replace") as f:
                text = f.read()
            parsed = parse_intel_hex(text)
        except IntelHexError as exc:
            messagebox.showerror(APP_TITLE, f"Failed to parse Intel HEX file:\n\n{exc}")
            self.status_var.set("Parse failed.")
            return
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Could not read file:\n\n{exc}")
            self.status_var.set("File read failed.")
            return

        self.parsed = parsed
        self.current_file = path
        self.drop_label.configure(text=f"Loaded:\n{os.path.basename(path)}")
        self._populate_segments()
        self._update_summary()
        self.status_var.set(f"Parsed {parsed.record_count} records, {len(parsed.segments)} segment(s).")

    # ------------------------------------------------------------- Display
    def _update_summary(self):
        p = self.parsed
        if p is None or not p.segments:
            self.summary_var.set("File parsed but no data records were found.")
            return
        lines = [
            f"Records parsed: {p.record_count}    |    Segments: {len(p.segments)}    |    Total data bytes: {p.total_bytes}",
            f"Overall address range: 0x{p.min_address:08X} - 0x{p.max_address:08X}",
        ]
        if p.start_linear_address is not None:
            lines.append(f"Start Linear Address (entry point): 0x{p.start_linear_address:08X}")
        if p.start_segment_address is not None:
            lines.append(f"Start Segment Address (CS:IP): 0x{p.start_segment_address:08X}")
        self.summary_var.set("\n".join(lines))

    def _populate_segments(self):
        self.seg_tree.delete(*self.seg_tree.get_children())
        if not self.parsed:
            return
        for i, seg in enumerate(self.parsed.segments):
            self.seg_tree.insert(
                "", "end", iid=str(i),
                values=(f"0x{seg.address:08X}", f"0x{seg.end_address:08X}", seg.length),
            )
        if self.parsed.segments:
            first = self.seg_tree.get_children()[0]
            self.seg_tree.selection_set(first)
            self.seg_tree.focus(first)

    def _on_segment_select(self, _event=None):
        sel = self.seg_tree.selection()
        if not sel:
            self.selected_segment_index = None
            self._set_array_text("")
            return
        self.selected_segment_index = int(sel[0])
        self._refresh_array_view()

    def _refresh_array_view(self):
        if self.parsed is None or self.selected_segment_index is None:
            return
        seg = self.parsed.segments[self.selected_segment_index]
        addr_fmt = (lambda a: f"0x{a:08X}")
        data_fmt = (lambda b: f"0x{b:02X}") if self.format_var.get() == "hex" else (lambda b: str(b))

        addresses = [seg.address + i for i in range(seg.length)]
        data = list(seg.data)

        addr_str = ", ".join(addr_fmt(a) for a in addresses)
        data_str = ", ".join(data_fmt(b) for b in data)

        text = (
            f"Segment: start=0x{seg.address:08X}  end=0x{seg.end_address:08X}  length={seg.length} bytes\n\n"
            f"address_array = [\n    {addr_str}\n]\n\n"
            f"data_array = [\n    {data_str}\n]\n"
        )
        self._set_array_text(text)

    def _set_array_text(self, text: str):
        self.array_text.configure(state="normal")
        self.array_text.delete("1.0", "end")
        self.array_text.insert("1.0", text)
        self.array_text.configure(state="disabled")

    # --------------------------------------------------------------- Export
    def _require_parsed(self) -> bool:
        if self.parsed is None or not self.parsed.segments:
            messagebox.showinfo(APP_TITLE, "Load and parse a .hex file first.")
            return False
        return True

    def _export_json(self):
        if not self._require_parsed():
            return
        path = filedialog.asksaveasfilename(
            title="Export as JSON",
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
        )
        if not path:
            return
        payload = {
            "source_file": os.path.basename(self.current_file) if self.current_file else None,
            "total_bytes": self.parsed.total_bytes,
            "segments": [],
        }
        for seg in self.parsed.segments:
            addresses = [seg.address + i for i in range(seg.length)]
            payload["segments"].append({
                "start_address": seg.address,
                "end_address": seg.end_address,
                "length": seg.length,
                "address_array": addresses,
                "data_array": list(seg.data),
            })
        try:
            with open(path, "w") as f:
                json.dump(payload, f, indent=2)
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Could not write file:\n\n{exc}")
            return
        self.status_var.set(f"Exported JSON -> {path}")
        messagebox.showinfo(APP_TITLE, "JSON export complete.")

    def _export_c_header(self):
        if not self._require_parsed():
            return
        path = filedialog.asksaveasfilename(
            title="Export as C header",
            defaultextension=".h",
            filetypes=[("C header", "*.h")],
        )
        if not path:
            return
        base = os.path.splitext(os.path.basename(path))[0]
        guard = "".join(c if c.isalnum() else "_" for c in base).upper() + "_H"

        lines = [
            f"#ifndef {guard}",
            f"#define {guard}",
            "",
            "#include <stdint.h>",
            "",
            f"/* Auto-generated from {os.path.basename(self.current_file) if self.current_file else 'unknown'} */",
            f"#define {base.upper()}_SEGMENT_COUNT {len(self.parsed.segments)}u",
            "",
        ]
        for i, seg in enumerate(self.parsed.segments):
            addresses = [seg.address + j for j in range(seg.length)]
            addr_items = ", ".join(f"0x{a:08X}" for a in addresses)
            data_items = ", ".join(f"0x{b:02X}" for b in seg.data)
            lines += [
                f"/* Segment {i}: start=0x{seg.address:08X} end=0x{seg.end_address:08X} length={seg.length} */",
                f"#define {base.upper()}_SEG{i}_START 0x{seg.address:08X}u",
                f"#define {base.upper()}_SEG{i}_LENGTH {seg.length}u",
                f"static const uint32_t {base}_seg{i}_addr[{seg.length}] = {{ {addr_items} }};",
                f"static const uint8_t  {base}_seg{i}_data[{seg.length}] = {{ {data_items} }};",
                "",
            ]
        lines.append(f"#endif /* {guard} */")
        lines.append("")

        try:
            with open(path, "w") as f:
                f.write("\n".join(lines))
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Could not write file:\n\n{exc}")
            return
        self.status_var.set(f"Exported C header -> {path}")
        messagebox.showinfo(APP_TITLE, "C header export complete.")

    def _export_selected_bin(self):
        if not self._require_parsed():
            return
        if self.selected_segment_index is None:
            messagebox.showinfo(APP_TITLE, "Select a segment in the list first.")
            return
        seg = self.parsed.segments[self.selected_segment_index]
        path = filedialog.asksaveasfilename(
            title="Export selected segment as binary",
            defaultextension=".bin",
            filetypes=[("Binary", "*.bin")],
            initialfile=f"segment_0x{seg.address:08X}.bin",
        )
        if not path:
            return
        try:
            with open(path, "wb") as f:
                f.write(bytes(seg.data))
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"Could not write file:\n\n{exc}")
            return
        self.status_var.set(f"Exported binary -> {path}")
        messagebox.showinfo(APP_TITLE, "Binary export complete.")


def main():
    if DND_AVAILABLE:
        root = TkinterDnD.Tk()
    else:
        root = tk.Tk()
    app = HexGuiApp(root)

    # If a file path was passed on the command line, load it immediately.
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        root.after(200, lambda: app._load_file(sys.argv[1]))

    root.mainloop()


if __name__ == "__main__":
    main()
