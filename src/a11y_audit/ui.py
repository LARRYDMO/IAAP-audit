"""Native local desktop UI for running accessibility pre-audits."""

from __future__ import annotations

import os
import queue
import threading
import webbrowser
from pathlib import Path
from tkinter import END, BooleanVar, StringVar, Tk, filedialog, messagebox
from tkinter.scrolledtext import ScrolledText
from tkinter.ttk import Button, Checkbutton, Entry, Frame, Label, Progressbar

from . import config as cfg
from .safety import authorize_scan_targets, load_authorized_domains
from .scan import run_scan


def parse_urls(text: str) -> list[str]:
    """Return non-empty, non-comment URLs from pasted text."""
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


class AuditWindow:
    """Tkinter window that runs one scan in a worker thread."""

    def __init__(self, root: Tk) -> None:
        self.root = root
        self.root.title("A11Y Audit - Automated Pre-Audit")
        self.root.minsize(760, 560)
        self.messages: queue.Queue[tuple[str, object]] = queue.Queue()
        self.running = False
        self.last_report: Path | None = None

        self.output_var = StringVar(value="output")
        self.report_var = StringVar(value="output/report.pdf")
        self.no_ai_var = BooleanVar(value=False)
        self.authorize_target_var = BooleanVar(value=False)
        self.status_var = StringVar(value="Ready")
        self._build()
        self.root.after(100, self._drain_messages)

    def _build(self) -> None:
        """Build the form controls."""
        frame = Frame(self.root, padding=16)
        frame.pack(fill="both", expand=True)

        Label(
            frame,
            text="A11Y Audit",
            font=("Segoe UI", 20, "bold"),
        ).pack(anchor="w")
        Label(
            frame,
            text=(
                "Run a local WCAG 2.2 automated pre-audit. "
                "For websites outside your saved list, confirm permission below."
            ),
            wraplength=700,
        ).pack(anchor="w", pady=(2, 14))

        Label(frame, text="URLs (one per line)").pack(anchor="w")
        self.urls_text = ScrolledText(frame, height=7, wrap="none")
        self.urls_text.pack(fill="x", pady=(4, 10))
        self.urls_text.bind("<<Modified>>", self._urls_changed)

        url_buttons = Frame(frame)
        url_buttons.pack(fill="x", pady=(0, 10))
        Button(url_buttons, text="Load URL file", command=self._load_urls).pack(side="left")
        Label(url_buttons, text="Use full URLs such as https://example.com").pack(
            side="left", padx=10
        )
        Checkbutton(
            frame,
            text="I have permission to scan all listed websites for this run.",
            variable=self.authorize_target_var,
        ).pack(anchor="w", pady=(0, 8))

        self._path_row(frame, "Output directory", self.output_var, self._choose_output)
        self._path_row(frame, "PDF report path", self.report_var, self._choose_report)

        Checkbutton(
            frame,
            text="Skip contextual AI (deterministic checks only)",
            variable=self.no_ai_var,
        ).pack(anchor="w", pady=(8, 4))

        actions = Frame(frame)
        actions.pack(fill="x", pady=(12, 8))
        self.start_button = Button(actions, text="Start scan", command=self.start_scan)
        self.start_button.pack(side="left")
        self.open_button = Button(
            actions, text="Open last report", command=self.open_report, state="disabled"
        )
        self.open_button.pack(side="left", padx=8)
        Label(actions, textvariable=self.status_var).pack(side="left", padx=10)

        self.progress = Progressbar(frame, mode="indeterminate")
        self.progress.pack(fill="x", pady=(0, 8))
        Label(frame, text="Progress").pack(anchor="w")
        self.log = ScrolledText(frame, height=12, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True, pady=(4, 0))

    @staticmethod
    def _path_row(parent: Frame, label: str, variable: StringVar, command: object) -> None:
        """Add a labeled path input and browse button."""
        row = Frame(parent)
        row.pack(fill="x", pady=3)
        Label(row, text=label, width=18, anchor="w").pack(side="left")
        Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)
        Button(row, text="Browse", command=command).pack(side="left", padx=(6, 0))

    def _urls_changed(self, _event: object) -> None:
        """Require fresh confirmation after a change to the URL list."""
        if self.urls_text.edit_modified():
            self.authorize_target_var.set(False)
            self.urls_text.edit_modified(False)

    def _load_urls(self) -> None:
        """Load URLs from a text file into the editor."""
        filename = filedialog.askopenfilename(
            title="Select URL file",
            filetypes=(("Text files", "*.txt"), ("All files", "*.*")),
        )
        if not filename:
            return
        try:
            text = Path(filename).read_text(encoding="utf-8")
        except OSError as exc:
            messagebox.showerror("Could not read URL file", str(exc))
            return
        self.urls_text.delete("1.0", END)
        self.urls_text.insert("1.0", text)

    def _choose_output(self) -> None:
        """Choose the evidence output directory."""
        directory = filedialog.askdirectory(title="Select output directory")
        if directory:
            self.output_var.set(directory)

    def _choose_report(self) -> None:
        """Choose the PDF report path."""
        filename = filedialog.asksaveasfilename(
            title="Save PDF report",
            defaultextension=".pdf",
            filetypes=(("PDF files", "*.pdf"), ("All files", "*.*")),
        )
        if filename:
            self.report_var.set(filename)

    def _append_log(self, message: str) -> None:
        """Append a message to the read-only progress log."""
        self.log.configure(state="normal")
        self.log.insert(END, message + "\n")
        self.log.see(END)
        self.log.configure(state="disabled")

    def start_scan(self) -> None:
        """Validate the form and start a background scan."""
        if self.running:
            return
        urls = parse_urls(self.urls_text.get("1.0", END))
        if not urls:
            messagebox.showerror("No URLs", "Enter at least one URL to scan.")
            return
        output_dir = Path(self.output_var.get().strip() or "output")
        report_path = Path(self.report_var.get().strip() or "output/report.pdf")
        self.running = True
        self.last_report = None
        self.start_button.configure(state="disabled")
        self.open_button.configure(state="disabled")
        self.progress.start(10)
        self.status_var.set("Running...")
        self._append_log(f"Starting scan for {len(urls)} URL(s)")
        no_ai = self.no_ai_var.get()
        authorize_target = self.authorize_target_var.get()
        self.authorize_target_var.set(False)
        thread = threading.Thread(
            target=self._run_worker,
            args=(urls, output_dir, report_path, no_ai, authorize_target),
            daemon=True,
        )
        thread.start()

    def _run_worker(
        self,
        urls: list[str],
        output_dir: Path,
        report_path: Path,
        no_ai: bool,
        authorize_target: bool,
    ) -> None:
        """Run the scan away from Tk's event loop."""
        try:
            authorized = authorize_scan_targets(
                urls, load_authorized_domains(), authorize_target=authorize_target
            )
            result = run_scan(
                urls,
                cfg.load_config(),
                authorized=authorized,
                output_dir=output_dir,
                report_path=report_path,
                no_ai=no_ai,
                progress=lambda message: self.messages.put(("progress", message)),
            )
            self.messages.put(("complete", result))
        except Exception as exc:
            self.messages.put(("error", exc))

    def _drain_messages(self) -> None:
        """Apply worker messages on the Tk event loop."""
        try:
            while True:
                kind, payload = self.messages.get_nowait()
                if kind == "progress":
                    self._append_log(str(payload))
                elif kind == "complete":
                    _, report = payload  # type: ignore[misc]
                    self.last_report = Path(report) if report else None
                    self._finish("Completed", self.last_report is not None)
                else:
                    self._finish("Failed", False)
                    messagebox.showerror("Scan failed", str(payload))
        except queue.Empty:
            pass
        self.root.after(100, self._drain_messages)

    def _finish(self, status: str, has_report: bool) -> None:
        """Restore controls after a scan completes."""
        self.running = False
        self.progress.stop()
        self.start_button.configure(state="normal")
        self.open_button.configure(state="normal" if has_report else "disabled")
        self.status_var.set(status)
        self._append_log(status)

    def open_report(self) -> None:
        """Open the last generated report with the system's default viewer."""
        if not self.last_report or not self.last_report.exists():
            messagebox.showerror("Report not found", "The last report file is not available.")
            return
        if os.name == "nt":
            os.startfile(self.last_report)  # type: ignore[attr-defined]
        else:
            webbrowser.open(self.last_report.resolve().as_uri())


def launch() -> None:
    """Launch the local desktop UI."""
    root = Tk()
    AuditWindow(root)
    root.mainloop()


def main() -> None:
    """Console entry point for the desktop UI."""
    launch()


if __name__ == "__main__":
    main()
