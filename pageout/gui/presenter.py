"""Presenter/Controller module for the PageOut GUI.

Implements the Model-View-Presenter pattern:
- View = tkinter widgets (app.py)
- Presenter = this module (presenter.py)
- Model = core pipeline and config logic
"""

from datetime import datetime
import json
import os
import subprocess
import sys
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
from typing import Any, Dict, Optional, Tuple

from notion_client import Client

from pageout.core.config import (
    APP_NAME,
    APP_STAGE,
    APP_VERSION,
    CONFIG_DIR,
    DEFAULTS,
    SORT_BUILTIN,
    load_config,
    save_config,
)
from pageout.core.diagnostics import run_diagnostics
from pageout.core.naming import build_name
from pageout.core.pipeline import Exporter
from pageout.core.profiles import (
    delete_profile,
    list_profiles,
    load_profile,
    merge_profile_into_config,
    save_profile,
)
from pageout.core.queue import ExportJob, ExportQueue, JobPriority, JobStatus
from pageout.core.scheduler import (
    ScheduleStatus,
    add_schedule,
    disable_schedule,
    enable_schedule,
    get_schedule,
    list_schedules,
    remove_schedule,
)
from pageout.core.secrets import redact
from pageout.core.sources import (
    add_source,
    delete_source,
    extract_id_from_url,
    get_recent_sources,
    get_source,
    list_sources,
    toggle_pin,
)
from pageout.gui.i18n import EN, _
from pageout.gui.widgets import ToolTip
from pageout.sources.notion_api import load_property_names, page_fields


class Presenter:
    """Presenter class that manages GUI state and coordinates with the pipeline."""

    def __init__(self, root, app_ui):
        self.root = root
        self.app = app_ui
        self.cfg = {}
        self.timing_report = None
        self._unsaved_changes = False
        self._last_config_save = None
        self._window_geometry = None
        self._diagnostics_results = None

        self.export_queue = ExportQueue(
            progress_callback=self._on_queue_progress,
            log_callback=self._on_queue_log,
            completion_callback=self._on_queue_complete,
        )

        self._bind_config_traces()
        self._load_window_geometry()
        self.export_queue.start_processing(max_workers=1)

    # ---- shared dialog helpers for consistent UI ----
    def _create_dialog(self, title: str, size: Optional[str] = None, resizable: bool = True) -> tk.Toplevel:
        """Create a consistently styled modal dialog centered over the main window."""
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(resizable, resizable)
        dialog.bind("<Escape>", lambda _e: dialog.destroy())
        if size:
            dialog.geometry(size)
        return dialog

    def _center_dialog(self, dialog: tk.Toplevel):
        """Center a Toplevel window over the parent root window."""
        dialog.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - dialog.winfo_width()) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - dialog.winfo_height()) // 2
        dialog.geometry(f"+{max(20, x)}+{max(20, y)}")

    def _dialog_checkbox(self, parent, text: str, variable: tk.Variable, command=None) -> ttk.Checkbutton:
        """Create a checkbox matching the main window's unified App.TCheckbutton style."""
        if hasattr(self.app, "check"):
            return self.app.check(parent, text=text, variable=variable, command=command)
        kw = {"command": command} if command is not None else {}
        return ttk.Checkbutton(parent, text=text, variable=variable, style="App.TCheckbutton", cursor="hand2", **kw)

    def _dialog_buttons(self, parent, buttons: list) -> ttk.Frame:
        """Create a uniform bottom action bar: [(label, callback, is_primary), ...]."""
        bar = ttk.Frame(parent)
        bar.pack(side="bottom", fill="x", padx=14, pady=(6, 12))
        for label, cmd, is_primary in reversed(buttons):
            style = "Accent.TButton" if is_primary else "App.TButton"
            ttk.Button(bar, text=label, style=style, command=cmd).pack(side="right", padx=(6, 0))
        return bar

    # ---- config tracking & persistence ----
    def _bind_config_traces(self):
        for key in DEFAULTS:
            if key in self.app.V:
                self.app.V[key].trace_add(
                    "write",
                    lambda _name, _index, _mode, k=key: self._on_config_changed(k),
                )
        if "prefs_tooltip_delay" in self.app.V:
            self.app.V["prefs_tooltip_delay"].trace_add("write", self._update_tooltip_delays)

    def _on_config_changed(self, key: str):
        self._unsaved_changes = True
        auto_save_var = self.app.V.get("prefs_auto_save")
        if auto_save_var.get() if auto_save_var else True:
            if hasattr(self, "_auto_save_after_id"):
                self.root.after_cancel(self._auto_save_after_id)
            self._auto_save_after_id = self.root.after(500, self._auto_save_config)

    def _auto_save_config(self):
        try:
            c = self.app.collect()
            save_config(c)
            self._unsaved_changes = False
            self._last_config_save = datetime.now()
        except Exception:
            pass

    def _update_tooltip_delays(self, *_args):
        delay_var = self.app.V.get("prefs_tooltip_delay")
        try:
            delay = int(delay_var.get()) if delay_var else 500
        except Exception:
            delay = 500
        if hasattr(self.app, "_tooltips"):
            for tooltip in self.app._tooltips:
                tooltip.update_delay(delay)

    def save_config(self, force: bool = False) -> Optional[str]:
        try:
            c = self.app.collect()
            return save_config(c)
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save config: {e}")
            return None

    def reset_config_from_file(self):
        try:
            self.cfg = load_config()
            for key, default in DEFAULTS.items():
                if key in self.app.V:
                    val = self.cfg.get(key, default)
                    if isinstance(default, bool):
                        self.app.V[key].set(bool(val))
                    elif isinstance(default, int):
                        self.app.V[key].set(int(val))
                    elif isinstance(default, float):
                        self.app.V[key].set(float(val))
                    elif isinstance(default, list):
                        self.app.V[key].set(json.dumps(val) if isinstance(val, list) else str(val))
                    else:
                        self.app.V[key].set(str(val))
            self._unsaved_changes = False
            self._last_config_save = datetime.now()
        except Exception:
            pass

    def validate_basic(self, c: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
        if not c.get("token", "").strip() or not c.get("database", "").strip():
            return False, EN.get("missing_info_msg", "Enter the Notion token and a database / page ID or URL.")
        if not c.get("save_dir", "").strip():
            return False, EN.get("missing_folder_msg", "Choose an output folder on the Output tab.")
        return True, None

    # ---- export & queue ----
    def start_export(self):
        """Validate current settings and enqueue an export job."""
        try:
            c = self.app.collect()
        except Exception:
            messagebox.showerror("Invalid value", EN.get("invalid_value_msg", "Check the numeric fields."))
            return False

        if not c.get("token", "").strip() or not c.get("database", "").strip():
            messagebox.showerror(
                "Missing info",
                EN.get("missing_info_msg", "Enter the Notion token and a database / page ID or URL."),
            )
            return False

        if not c.get("save_dir", "").strip():
            messagebox.showerror(
                "Missing folder",
                EN.get("missing_folder_msg", "Choose an output folder on the Output tab."),
            )
            return False

        warn = save_config(c)
        if warn:
            if not messagebox.askyesno("Secrets not saved", warn + "\n\nQueue export anyway?"):
                return False

        if hasattr(self.app, "props_list") and self.app.loaded_props:
            c["_all_props"] = list(self.app.loaded_props)
            c["_shown_props"] = self.app.props_list.selected_labels()

        if self.app.loaded_pages and self.app.loaded_source == c["database"].strip():
            sel = self.app.pages_list.selected_indices() if hasattr(self.app, "pages_list") else []
            if not sel:
                messagebox.showerror(
                    "No pages ticked",
                    EN.get(
                        "no_pages_selected",
                        "Tick at least one page in the Pages tab, or clear the list by loading pages again.",
                    ),
                )
                return False
            selected = [self.app.loaded_pages[i] for i in sel]
            c["_selected_page_ids"] = [p["id"] for p in selected]

        name = f"Export {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        job_id = self.export_queue.add_job(name, c, priority=JobPriority.HIGH)
        self.app.append_log(f"Queued: {name} (ID: {job_id})")
        self.app.status.set(f"Queued ({job_id})")
        self.app.cancel_btn.config(state="normal")
        self._update_queue_status()

        if hasattr(self.app, "refresh_queue_display"):
            self.app.refresh_queue_display()

        return True

    def cancel_export(self):
        """Cancel the currently running queued export job."""
        running = self.export_queue.get_running_job()
        if running:
            self.export_queue.cancel_job(running.id)
            self.app.append_log(f"Cancelling job {running.id} after the current page...")
        else:
            self.app.cancel.set()
            self.app.append_log(EN.get("cancel", "Cancelling after the current page..."))

    def _on_queue_progress(self, job_id: str, progress: float, message: str):
        def _apply():
            job = self.export_queue.get_job(job_id)
            if job:
                self._update_queue_ui(job)
            self._update_queue_status()

        self.root.after(0, _apply)

    def _on_queue_log(self, job_id: str, message: str):
        self.root.after(0, lambda: self.app.append_log(f"[{job_id}] {message}"))

    def _on_queue_complete(self, job: ExportJob):
        self.root.after(0, lambda: self._handle_job_complete(job))
        self.root.after(0, self._update_queue_status)

    def _update_queue_status(self):
        stats = self.export_queue.get_stats()
        running = stats.get("running", 0)
        pending = stats.get("pending", 0)
        if hasattr(self.app, "queue_status"):
            if running > 0:
                self.app.queue_status.set(f"Queue: {running} running, {pending} pending")
            elif pending > 0:
                self.app.queue_status.set(f"Queue: {pending} pending")
            else:
                self.app.queue_status.set("")
        if hasattr(self.app, "cancel_btn"):
            self.app.cancel_btn.config(state="normal" if (running > 0 or pending > 0) else "disabled")

    def _update_queue_ui(self, job: ExportJob):
        if hasattr(self.app, "queue_tree") and self.app.queue_tree.winfo_exists():
            for item in self.app.queue_tree.get_children():
                if self.app.queue_tree.item(item, "values")[0] == job.id:
                    progress_pct = int(job.progress * 100)
                    self.app.queue_tree.item(
                        item,
                        values=(
                            job.id,
                            job.name,
                            job.status.value,
                            f"{progress_pct}%",
                            f"{job.current_page}/{job.total_pages}",
                            job.message[:50],
                        ),
                    )
                    break

        running = self.export_queue.get_running_job()
        if running and running.id == job.id:
            self.app.bar.config(maximum=100, value=job.progress * 100)
            self.app.status.set(job.message or f"{int(job.progress * 100)}%")

    def _handle_job_complete(self, job: ExportJob):
        self._update_queue_ui(job)

        if job.status == JobStatus.COMPLETED:
            self.app.bar.config(maximum=100, value=100)
            self.app.status.set("Done")
            self.app.append_log(f"Job '{job.name}' completed: {job.message}")
            if job.result:
                out_dir = job.result.get("out_dir", "")
                if out_dir:
                    self.app.open_folder(out_dir)
        elif job.status == JobStatus.FAILED:
            self.app.status.set("Failed")
            self.app.append_log(f"Job '{job.name}' failed: {job.error}")
            messagebox.showerror("Export Failed", f"Job '{job.name}' failed:\n{job.error}")
        elif job.status == JobStatus.CANCELLED:
            self.app.status.set("Cancelled")
            self.app.append_log(f"Job '{job.name}' cancelled")

        if hasattr(self.app, "refresh_queue_display"):
            self.app.refresh_queue_display()

    def add_to_queue(self, name: str = None, priority: JobPriority = JobPriority.NORMAL):
        try:
            c = self.app.collect()
        except Exception:
            messagebox.showerror("Invalid value", EN.get("invalid_value_msg", "Check the numeric fields."))
            return

        if not self.validate_basic(c)[0]:
            messagebox.showerror("Missing info", self.validate_basic(c)[1])
            return

        warn = save_config(c)
        if warn and not messagebox.askyesno("Secrets not saved", warn + "\n\nAdd to queue anyway?"):
            return

        if not name:
            name = f"Export {datetime.now().strftime('%Y-%m-%d %H:%M')}"

        if hasattr(self.app, "props_list") and self.app.loaded_props:
            c["_all_props"] = list(self.app.loaded_props)
            c["_shown_props"] = self.app.props_list.selected_labels()

        if self.app.loaded_pages and self.app.loaded_source == c["database"].strip():
            sel = self.app.pages_list.selected_indices() if hasattr(self.app, "pages_list") else []
            if not sel:
                messagebox.showerror(
                    "No pages ticked",
                    EN.get(
                        "no_pages_selected",
                        "Tick at least one page in the Pages tab, or clear the list by loading pages again.",
                    ),
                )
                return
            selected = [self.app.loaded_pages[i] for i in sel]
            c["_selected_page_ids"] = [p["id"] for p in selected]

        job_id = self.export_queue.add_job(name, c, priority=priority)
        self.app.append_log(f"Added to queue: {name} (ID: {job_id})")
        self._update_queue_status()

        if hasattr(self.app, "refresh_queue_display"):
            self.app.refresh_queue_display()

        messagebox.showinfo("Added to Queue", f"Job '{name}' added to export queue.\nID: {job_id}")

    # ---- schedules ----
    def show_schedule(self):
        dialog = self._create_dialog(_("schedule_title"), "820x500")

        toolbar = ttk.Frame(dialog)
        toolbar.pack(fill="x", padx=14, pady=(12, 6))

        ttk.Button(
            toolbar,
            text=_("schedule_add_button"),
            style="Accent.TButton",
            command=lambda: self._show_add_schedule_dialog(dialog),
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            toolbar, text=_("schedule_refresh"), style="App.TButton", command=self._refresh_schedule_tree
        ).pack(side="left")

        tree_frame = ttk.Frame(dialog)
        tree_frame.pack(fill="both", expand=True, padx=14, pady=4)

        columns = ("id", "name", "source", "format", "schedule", "status", "last_run")
        self.app.schedule_tree = ttk.Treeview(tree_frame, columns=columns, show="headings", height=14)
        headings = {
            "id": (_("schedule_column_id"), 70),
            "name": (_("schedule_column_name"), 150),
            "source": (_("schedule_column_source"), 160),
            "format": (_("schedule_column_format"), 100),
            "schedule": (_("schedule_column_schedule"), 110),
            "status": (_("schedule_column_status"), 80),
            "last_run": (_("schedule_column_last_run"), 110),
        }
        for col, (text, width) in headings.items():
            self.app.schedule_tree.heading(col, text=text)
            self.app.schedule_tree.column(col, width=width)

        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.app.schedule_tree.yview)
        self.app.schedule_tree.configure(yscrollcommand=vsb.set)
        self.app.schedule_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        self.app.schedule_tree.bind("<Double-1>", lambda _e: self._show_schedule_details(dialog))

        action_frame = ttk.Frame(dialog)
        action_frame.pack(fill="x", padx=14, pady=(6, 12))

        ttk.Button(
            action_frame,
            text=_("schedule_action_enable"),
            style="App.TButton",
            command=lambda: self._schedule_set_status(True),
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            action_frame,
            text=_("schedule_action_disable"),
            style="App.TButton",
            command=lambda: self._schedule_set_status(False),
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            action_frame,
            text=_("schedule_action_edit"),
            style="App.TButton",
            command=lambda: self._edit_selected_schedule(dialog),
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            action_frame,
            text=_("schedule_action_remove"),
            style="App.TButton",
            command=self._schedule_remove,
        ).pack(side="left")
        ttk.Button(action_frame, text=_("schedule_close"), style="App.TButton", command=dialog.destroy).pack(
            side="right"
        )

        self._refresh_schedule_tree()
        self._center_dialog(dialog)

    def _refresh_schedule_tree(self):
        tree = getattr(self.app, "schedule_tree", None)
        if not tree or not tree.winfo_exists():
            return

        for item in tree.get_children():
            tree.delete(item)

        schedules = list_schedules()
        if not schedules:
            tree.insert("", "end", values=("", _("no_schedules"), "", "", "", "", ""))
            return

        for s in schedules:
            formats_str = ", ".join(s.formats) if s.formats else "md"
            tree.insert(
                "",
                "end",
                values=(
                    s.id,
                    s.name,
                    s.source[:40] + "..." if len(s.source) > 40 else s.source,
                    formats_str,
                    s.schedule,
                    s.status.value,
                    s.last_run or "never",
                ),
            )

    def _edit_selected_schedule(self, parent):
        tree = getattr(self.app, "schedule_tree", None)
        if not tree:
            return
        selection = tree.selection()
        if not selection:
            return
        task_id = tree.item(selection[0])["values"][0]
        if not task_id:
            return
        task = get_schedule(task_id)
        if task:
            self._show_add_schedule_dialog(parent, edit_task=task)

    def _show_add_schedule_dialog(self, parent=None, edit_task=None):
        title = _("schedule_action_edit") if edit_task else _("schedule_add_button")
        dialog = self._create_dialog(title, "520x470")

        form = ttk.Frame(dialog)
        form.pack(fill="both", expand=True, padx=16, pady=(12, 4))

        ttk.Label(form, text=_("schedule_name_label")).pack(anchor="w", pady=(6, 2))
        name_var = tk.StringVar(value=edit_task.name if edit_task else "")
        ttk.Entry(form, textvariable=name_var).pack(fill="x", pady=(0, 6))

        ttk.Label(form, text=_("schedule_source_label")).pack(anchor="w", pady=(6, 2))
        source_var = tk.StringVar(
            value=edit_task.source if edit_task else self.app.V["database"].get()
        )
        ttk.Entry(form, textvariable=source_var).pack(fill="x", pady=(0, 6))

        ttk.Label(form, text=_("schedule_output_label")).pack(anchor="w", pady=(6, 2))
        out_row = ttk.Frame(form)
        out_row.pack(fill="x", pady=(0, 6))
        output_var = tk.StringVar(
            value=edit_task.output_dir if edit_task else self.app.V["save_dir"].get()
        )
        ttk.Entry(out_row, textvariable=output_var).pack(side="left", fill="x", expand=True)
        ttk.Button(
            out_row, text="Browse…", style="App.TButton", command=lambda: self._browse_schedule_output(output_var)
        ).pack(side="left", padx=(6, 0))

        ttk.Label(form, text=_("schedule_formats_label")).pack(anchor="w", pady=(6, 2))
        formats_var = tk.StringVar(value=",".join(edit_task.formats) if edit_task and edit_task.formats else "md,pdf")
        ttk.Entry(form, textvariable=formats_var).pack(fill="x", pady=(0, 6))

        ttk.Label(form, text=_("schedule_schedule_label")).pack(anchor="w", pady=(6, 2))
        schedule_var = tk.StringVar(value=edit_task.schedule if edit_task else "daily")
        ttk.Entry(form, textvariable=schedule_var).pack(fill="x", pady=(0, 8))

        preview_frame = ttk.LabelFrame(form, text=" " + _("schedule_preview") + " ", style="Group.TLabelframe")
        preview_frame.pack(fill="x", pady=(6, 4))
        preview_label = ttk.Label(preview_frame, text="", style="Hint.TLabel", wraplength=450)
        preview_label.pack(anchor="w")

        def update_preview(*_args):
            source = source_var.get()
            out = output_var.get()
            fmt = formats_var.get()
            sched = schedule_var.get()
            short_src = source[:30] + ("..." if len(source) > 30 else "")
            preview_label.config(text=f"Will export '{fmt}' to '{out}' ({sched}) from {short_src}")

        for var in (name_var, source_var, output_var, formats_var, schedule_var):
            var.trace_add("write", update_preview)
        update_preview()

        def save_and_close():
            try:
                if edit_task:
                    remove_schedule(edit_task.id)
                add_schedule(
                    name=name_var.get().strip(),
                    source=source_var.get().strip(),
                    output_dir=output_var.get().strip(),
                    formats=[f.strip() for f in formats_var.get().split(",") if f.strip()],
                    schedule=schedule_var.get().strip(),
                )
                messagebox.showinfo("Schedule Saved", _("schedule_added"))
                dialog.destroy()
                self._refresh_schedule_tree()
            except Exception as e:
                messagebox.showerror("Error", str(e))

        self._dialog_buttons(
            dialog,
            [
                (_("schedule_cancel"), dialog.destroy, False),
                (_("schedule_save"), save_and_close, True),
            ],
        )
        self._center_dialog(dialog)
        dialog.wait_window()

    def _browse_schedule_output(self, var):
        folder = filedialog.askdirectory()
        if folder:
            var.set(folder)

    def _show_schedule_details(self, _parent=None):
        tree = getattr(self.app, "schedule_tree", None)
        if not tree:
            return
        selection = tree.selection()
        if not selection:
            return
        task_id = tree.item(selection[0])["values"][0]
        if not task_id:
            return
        task = get_schedule(task_id)
        if not task:
            return

        details = [
            f"Name: {task.name}",
            f"ID: {task.id}",
            f"Source: {task.source}",
            f"Output: {task.output_dir}",
            f"Formats: {', '.join(task.formats)}",
            f"Schedule: {task.schedule}",
            f"Status: {task.status.value}",
            f"Last Run: {task.last_run or 'never'}",
            f"Log File: {task.log_file}",
        ]
        messagebox.showinfo("Schedule Details", "\n".join(details))

    def _schedule_remove(self):
        tree = getattr(self.app, "schedule_tree", None)
        if not tree:
            return
        selection = tree.selection()
        if not selection:
            return
        values = tree.item(selection[0])["values"]
        task_id, task_name = values[0], values[1]
        if not task_id:
            return
        if messagebox.askyesno("Remove Schedule", f"Remove schedule '{task_name}'?"):
            remove_schedule(task_id)
            self._refresh_schedule_tree()

    def _schedule_set_status(self, enable: bool):
        tree = getattr(self.app, "schedule_tree", None)
        if not tree:
            return
        selection = tree.selection()
        if not selection:
            return
        values = tree.item(selection[0])["values"]
        task_id, task_name = values[0], values[1]
        if not task_id:
            return

        if enable:
            ok = enable_schedule(task_id or task_name)
            messagebox.showinfo("Enabled", _("schedule_enabled")) if ok else messagebox.showerror(
                "Error", _("schedule_error")
            )
        else:
            ok = disable_schedule(task_id or task_name)
            messagebox.showinfo("Disabled", _("schedule_disabled")) if ok else messagebox.showerror(
                "Error", _("schedule_error")
            )
        self._refresh_schedule_tree()

    def _schedule_toggle_status(self, _parent=None):
        tree = getattr(self.app, "schedule_tree", None)
        if not tree:
            return
        selection = tree.selection()
        if not selection:
            return
        values = tree.item(selection[0])["values"]
        if not values[0]:
            return
        current_status = values[5]
        self._schedule_set_status(current_status != ScheduleStatus.ACTIVE.value)

    # ---- queue dialog ----
    def show_queue(self):
        dialog = self._create_dialog("Export Queue", "840x520")

        toolbar = ttk.Frame(dialog)
        toolbar.pack(fill="x", padx=14, pady=(12, 6))

        ttk.Button(
            toolbar,
            text="Add Current Settings",
            style="Accent.TButton",
            command=lambda: [self.add_to_queue(), self.refresh_queue_display(dialog)],
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            toolbar, text="Pause", style="App.TButton", command=lambda: self._queue_pause_selected(dialog)
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar, text="Resume", style="App.TButton", command=lambda: self._queue_resume_selected(dialog)
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar, text="Cancel", style="App.TButton", command=lambda: self._queue_cancel_selected(dialog)
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar, text="Retry", style="App.TButton", command=lambda: self._queue_retry_selected(dialog)
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar, text="Remove", style="App.TButton", command=lambda: self._queue_remove_selected(dialog)
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar, text="Clear History", style="App.TButton", command=lambda: self._queue_clear_history(dialog)
        ).pack(side="left")
        ttk.Button(
            toolbar, text="Refresh", style="App.TButton", command=lambda: self.refresh_queue_display(dialog)
        ).pack(side="right")

        tree_frame = ttk.Frame(dialog)
        tree_frame.pack(fill="both", expand=True, padx=14, pady=4)

        columns = ("id", "name", "status", "progress", "pages", "message")
        self.app.queue_tree = ttk.Treeview(tree_frame, columns=columns, show="headings", height=18)
        col_defs = {
            "id": ("ID", 70),
            "name": ("Name", 190),
            "status": ("Status", 95),
            "progress": ("Progress", 75),
            "pages": ("Pages", 80),
            "message": ("Message", 280),
        }
        for col, (text, width) in col_defs.items():
            self.app.queue_tree.heading(col, text=text)
            self.app.queue_tree.column(col, width=width)

        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.app.queue_tree.yview)
        self.app.queue_tree.configure(yscrollcommand=vsb.set)
        self.app.queue_tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        status_frame = ttk.Frame(dialog)
        status_frame.pack(fill="x", padx=14, pady=(4, 12))
        self.app.queue_status_var = tk.StringVar(value="")
        ttk.Label(status_frame, textvariable=self.app.queue_status_var, style="Hint.TLabel").pack(side="left")
        ttk.Button(status_frame, text="Close", style="App.TButton", command=dialog.destroy).pack(side="right")

        self.app.queue_tree.bind("<Double-1>", lambda _e: self._show_job_details(dialog))

        self.refresh_queue_display(dialog)
        self._center_dialog(dialog)

        def auto_refresh():
            if dialog.winfo_exists():
                self.refresh_queue_display(dialog)
                dialog.after(1000, auto_refresh)

        dialog.after(1000, auto_refresh)

    def refresh_queue_display(self, _dialog=None):
        tree = getattr(self.app, "queue_tree", None)
        if not tree or not tree.winfo_exists():
            return

        selected_ids = {tree.item(item, "values")[0] for item in tree.selection()}

        for item in tree.get_children():
            tree.delete(item)

        jobs = self.export_queue.get_all_jobs()
        for job in jobs:
            status = job.status.value
            progress_pct = int(job.progress * 100)
            pages = f"{job.current_page}/{job.total_pages}" if job.total_pages > 0 else "—"
            msg = f"Error: {job.error[:60]}" if job.error else (job.message[:80] if job.message else "")

            tag_map = {
                JobStatus.RUNNING: ("running",),
                JobStatus.COMPLETED: ("completed",),
                JobStatus.FAILED: ("failed",),
                JobStatus.CANCELLED: ("cancelled",),
                JobStatus.PAUSED: ("paused",),
            }
            item_id = tree.insert(
                "",
                "end",
                values=(job.id, job.name, status, f"{progress_pct}%", pages, msg),
                tags=tag_map.get(job.status, ()),
            )
            if job.id in selected_ids:
                tree.selection_add(item_id)

        tree.tag_configure("running", background="#e8f5e9")
        tree.tag_configure("completed", background="#e3f2fd")
        tree.tag_configure("failed", background="#ffebee")
        tree.tag_configure("cancelled", background="#f5f5f5")
        tree.tag_configure("paused", background="#fff3e0")

        stats = self.export_queue.get_stats()
        status_text = (
            f"Total: {sum(stats.values())}  |  Pending: {stats.get('pending', 0)}  |  "
            f"Running: {stats.get('running', 0)}  |  Completed: {stats.get('completed', 0)}  |  "
            f"Failed: {stats.get('failed', 0)}  |  Cancelled: {stats.get('cancelled', 0)}"
        )
        if hasattr(self.app, "queue_status_var"):
            self.app.queue_status_var.set(status_text)

    def _selected_queue_job(self) -> Optional[ExportJob]:
        tree = getattr(self.app, "queue_tree", None)
        if not tree:
            return None
        selection = tree.selection()
        if not selection:
            return None
        job_id = tree.item(selection[0])["values"][0]
        return self.export_queue.get_job(job_id)

    def _queue_remove_selected(self, dialog):
        job = self._selected_queue_job()
        if not job:
            return
        if job.status == JobStatus.RUNNING:
            messagebox.showwarning("Cannot Remove", "Cannot remove a running job. Cancel it first.")
            return
        if messagebox.askyesno("Remove Job", f"Remove job '{job.name}' from queue?"):
            self.export_queue.remove_job(job.id)
            self.refresh_queue_display(dialog)

    def _queue_pause_selected(self, dialog):
        job = self._selected_queue_job()
        if job and job.status == JobStatus.PENDING:
            self.export_queue.pause_job(job.id)
            self.refresh_queue_display(dialog)

    def _queue_resume_selected(self, dialog):
        job = self._selected_queue_job()
        if job and job.status == JobStatus.PAUSED:
            self.export_queue.resume_job(job.id)
            self.refresh_queue_display(dialog)

    def _queue_cancel_selected(self, dialog):
        job = self._selected_queue_job()
        if job and job.status in (JobStatus.RUNNING, JobStatus.PENDING, JobStatus.PAUSED):
            self.export_queue.cancel_job(job.id)
            self.refresh_queue_display(dialog)

    def _queue_retry_selected(self, dialog):
        job = self._selected_queue_job()
        if job and job.status in (JobStatus.FAILED, JobStatus.CANCELLED):
            self.export_queue.retry_job(job.id)
            self.refresh_queue_display(dialog)

    def _queue_clear_history(self, dialog):
        if messagebox.askyesno("Clear History", "Remove all completed, failed, and cancelled jobs from the queue?"):
            self.export_queue.clear_history()
            self.refresh_queue_display(dialog)

    def _show_job_details(self, _parent):
        job = self._selected_queue_job()
        if not job:
            return

        detail_dialog = self._create_dialog(f"Job Details: {job.name}", "520x420")

        text = tk.Text(detail_dialog, wrap="word", bg="#f9fafb")
        if hasattr(self.app, "style_text_widget"):
            self.app.style_text_widget(text, monospace=True)
        text.pack(fill="both", expand=True, padx=14, pady=(12, 6))

        details = [
            f"ID:        {job.id}",
            f"Name:      {job.name}",
            f"Status:    {job.status.value}",
            f"Priority:  {job.priority.name}",
            f"Created:   {job.created_at}",
            f"Started:   {job.started_at or '—'}",
            f"Completed: {job.completed_at or '—'}",
            f"Progress:  {int(job.progress * 100)}%",
            f"Pages:     {job.current_page}/{job.total_pages}",
            f"Message:   {job.message}",
        ]
        if job.error:
            details.append(f"Error:     {job.error}")
        if job.result:
            details.extend(
                [
                    f"Output:    {job.result.get('out_dir', '—')}",
                    f"Total:     {job.result.get('total', 0)}",
                    f"Skipped:   {job.result.get('skipped', 0)}",
                    f"Failed:    {job.result.get('failed', 0)}",
                    f"Timing:    {job.result.get('timing', '—')}",
                ]
            )

        text.insert("1.0", "\n".join(details))
        text.config(state="disabled")

        self._dialog_buttons(detail_dialog, [("Close", detail_dialog.destroy, True)])
        self._center_dialog(detail_dialog)

    # ---- timing report ----
    def show_timing_report(self):
        dialog = self._create_dialog(_("timing_report_title", "Export Timing Report"), "720x520")

        toolbar = ttk.Frame(dialog)
        toolbar.pack(fill="x", padx=14, pady=(12, 6))

        text_frame = ttk.Frame(dialog)
        text_frame.pack(fill="both", expand=True, padx=14, pady=4)

        text_area = tk.Text(text_frame, wrap="word", bg="#f9fafb")
        if hasattr(self.app, "style_text_widget"):
            self.app.style_text_widget(text_area, monospace=True)
        scrollbar = ttk.Scrollbar(text_frame, orient="vertical", command=text_area.yview)
        text_area.config(yscrollcommand=scrollbar.set)
        text_area.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        ttk.Button(
            toolbar,
            text=_("timing_report_load", "Load Report…"),
            style="App.TButton",
            command=lambda: self._load_timing_report(text_area),
        ).pack(side="left")

        self._dialog_buttons(dialog, [("Close", dialog.destroy, True)])
        self._load_last_timing_report(text_area)
        self._center_dialog(dialog)

    def _load_timing_report(self, text_area):
        save_var = self.app.V.get("save_dir") if hasattr(self.app, "V") else None
        initial = save_var.get() if save_var and save_var.get() else os.path.expanduser("~")
        file_path = filedialog.askopenfilename(
            title="Select Timing Report",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
            initialdir=initial,
            parent=self.root,
        )
        if not file_path:
            return

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._display_timing_report(text_area, data)
        except Exception as e:
            messagebox.showerror("Error", f"Failed to load timing report: {e}")

    def _load_last_timing_report(self, text_area):
        save_var = self.app.V.get("save_dir") if hasattr(self.app, "V") else None
        save_dir = save_var.get() if save_var else ""
        if save_dir:
            timing_path = os.path.join(save_dir, "timing_report.json")
            if os.path.exists(timing_path):
                try:
                    with open(timing_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    self._display_timing_report(text_area, data)
                    return
                except Exception:
                    pass

        text_area.insert(
            "1.0",
            _(
                "timing_report_no_data",
                "No timing data available.\n\n"
                "Enable 'Save timing_report.json with export profiling data' in the Output tab to generate timing reports.",
            ),
        )
        text_area.config(state="disabled")

    def _display_timing_report(self, text_area, data: dict):
        text_area.config(state="normal")
        text_area.delete("1.0", "end")

        lines = [
            "============================================================",
            "                    EXPORT TIMING REPORT                    ",
            "============================================================",
            "",
        ]

        total_ms = sum(
            data.get(k, {}).get("total_ms", 0) for k in ("notion_api", "images", "pdf", "merge", "other")
        )
        api_wait = data.get("api_wait_ms", 0)

        lines.append(f"{_('timing_report_total', 'Total Time:')} {total_ms:.0f} ms ({total_ms / 1000:.2f} s)")
        if api_wait:
            lines.append(f"API Rate-limiter Wait: {api_wait:.0f} ms ({api_wait / 1000:.2f} s)")
        lines.append("")
        lines.append(f"{_('timing_report_categories', 'Categories:')}")
        lines.append("")

        categories = [
            ("Notion API", "notion_api", "calls"),
            ("Images", "images", "images"),
            ("PDF Generation", "pdf", "pages"),
            ("PDF Merge", "merge", "merges"),
            ("Other", "other", "ops"),
        ]

        for label, key, unit in categories:
            cat = data.get(key, {})
            count = cat.get("count", 0)
            total = cat.get("total_ms", 0)
            avg = cat.get("avg_ms", 0)
            bytes_dl = cat.get("bytes_downloaded", 0)

            if count > 0:
                lines.append(f"  {label}:")
                lines.append(f"    Count:      {count} {unit}")
                lines.append(f"    Total:      {total:.2f} ms")
                lines.append(f"    Average:    {avg:.2f} ms/op")
                if bytes_dl > 0:
                    lines.append(f"    Downloaded: {bytes_dl / (1024 * 1024):.2f} MB")
                lines.append("")

        if total_ms > 0:
            lines.append("Percentage Breakdown:")
            for label, key, _unit in categories:
                ms = data.get(key, {}).get("total_ms", 0)
                if ms > 0:
                    lines.append(f"  {label}: {(ms / total_ms) * 100:.1f}%")

        text_area.insert("1.0", "\n".join(lines))
        text_area.config(state="disabled")

    # ---- Notion data actions ----
    def load_properties(self):
        c = self.app.collect()
        if not self.app.need_basic(c):
            return

        def work():
            client = Client(auth=c["token"])
            return load_property_names(client, c["database"], c["source_type"])

        def done(names, err):
            if err:
                messagebox.showerror("Could not load properties", str(err))
                return
            self.app.loaded_props = names
            self.app.props_list.set_items(names)
            self.app.sort_combo.config(values=SORT_BUILTIN + names)
            self.app.filter_combo.config(values=[""] + names + ["Title", "Date"])
            hint = (
                "Placeholders: {title} {date} {index} {created} {edited} {parent}\n"
                "Your properties: "
                + " ".join("{%s}" % n for n in names)
                + "\nFormats: {date:%d-%m-%Y}   {title:40} (truncate)"
            )
            self.app.hint.set(hint)
            self.app.append_log(f"Loaded {len(names)} properties.")

        self.app.bg(work, done)

    load_props = load_properties

    def load_pages(self):
        c = self.app.collect()
        if not self.app.need_basic(c):
            return

        def done(pages, err):
            if err:
                messagebox.showerror("Could not load pages", str(err))
                return
            self.app.loaded_pages, self.app.loaded_source = pages, c["database"].strip()
            labels = []
            for p in pages:
                f = page_fields(p)
                labels.append(f"{f.get('date') or '—'}   {f.get('title', '')}")
            self.app.pages_list.set_items(labels)
            self.app.append_log(f"Loaded {len(pages)} pages. Deselect the ones you don't want.")

        self.app.bg(lambda: Exporter(c).fetch_roots(), done)

    def preview_names(self):
        try:
            c = self.app.collect()
        except Exception:
            messagebox.showerror("Invalid value", EN.get("invalid_value_msg", "Check the numeric fields."))
            return

        if not self.app.need_basic(c):
            return

        def work():
            return Exporter(c).fetch_roots()[:8]

        def done(pages, err):
            if err:
                messagebox.showerror("Preview failed", str(err))
                return
            names = [build_name(c["name_format"], page_fields(p, i, 2)) for i, p in enumerate(pages, 1)]
            img = [
                build_name(
                    c["img_format"], dict(page_fields(p, i, 2), page=n, n="01", caption="caption", original="image")
                )
                for i, (p, n) in enumerate(zip(pages, names), 1)
            ][:3]
            messagebox.showinfo(
                "Name preview",
                "Files:\n" + "\n".join(names) + "\n\nImages:\n" + "\n".join(x + ".png" for x in img),
            )

        self.app.bg(work, done)

    def choose_folder(self):
        d = filedialog.askdirectory(title="Choose output folder")
        if d:
            self.app.V["save_dir"].set(d)

    def choose_icon_file(self):
        p = filedialog.askopenfilename(
            title="Choose custom icon image",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.webp *.svg"), ("All files", "*.*")],
        )
        if p:
            self.app.V["icon_custom_file"].set(p)

    def select_pages(self, all_: bool = False):
        if hasattr(self.app, "pages_list"):
            self.app.pages_list.select_all(all_)

    def on_close(self):
        try:
            confirm_var = self.app.V.get("prefs_confirm_exit")
            if confirm_var and confirm_var.get():
                if not messagebox.askyesno("Confirm Exit", "Are you sure you want to exit?"):
                    return

            if self.export_queue.is_running():
                if not messagebox.askyesno(
                    "Running Export",
                    "An export job is currently running. Exit anyway? (The job will be cancelled.)",
                ):
                    return
                running_job = self.export_queue.get_running_job()
                if running_job:
                    self.export_queue.cancel_job(running_job.id)

            self.export_queue.stop_processing(wait=False)
            self._save_window_geometry()

            warn = self.save_config()
            if warn:
                if not messagebox.askyesno("Unsaved changes", f"You have unsaved changes.\n{warn}\n\nExit anyway?"):
                    return
            self.root.destroy()
        except Exception:
            self.root.destroy()

    # ---- menu & profile actions ----
    def new_config(self):
        if self._unsaved_changes:
            if not messagebox.askyesno("Unsaved changes", "Discard unsaved changes and start fresh?"):
                return
        for key, default in DEFAULTS.items():
            if key in self.app.V:
                if isinstance(default, list):
                    self.app.V[key].set(json.dumps(default))
                else:
                    self.app.V[key].set(default)
        if hasattr(self.app, "css_text"):
            self.app.css_text.delete("1.0", "end")
            self.app.css_text.insert("1.0", DEFAULTS.get("custom_css", ""))
        self._unsaved_changes = False

    def open_config_folder(self):
        try:
            if sys.platform.startswith("win"):
                os.startfile(CONFIG_DIR)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", CONFIG_DIR])
            else:
                subprocess.Popen(["xdg-open", CONFIG_DIR])
        except Exception as e:
            messagebox.showerror("Error", f"Could not open config folder: {e}")

    def save_profile(self):
        name = simpledialog.askstring("Save Profile", "Enter profile name:", parent=self.root)
        if not name:
            return
        try:
            save_profile(name, self.app.collect())
            messagebox.showinfo("Profile Saved", f"Profile '{name}' saved successfully.")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save profile: {e}")

    def load_profile(self):
        profiles = list_profiles()
        if not profiles:
            messagebox.showinfo("No Profiles", "No profiles found. Save a profile first.")
            return

        dialog = self._create_dialog("Load Profile", "340x400")
        ttk.Label(dialog, text="Select a profile to load:").pack(anchor="w", padx=14, pady=(12, 6))

        listbox = tk.Listbox(dialog, relief="solid", borderwidth=1, highlightthickness=0)
        for p in profiles:
            listbox.insert(tk.END, p)
        listbox.pack(fill="both", expand=True, padx=14, pady=4)

        def on_load():
            selection = listbox.curselection()
            if selection:
                self._load_profile_file(profiles[selection[0]])
                dialog.destroy()

        listbox.bind("<Double-1>", lambda _e: on_load())
        self._dialog_buttons(dialog, [("Cancel", dialog.destroy, False), ("Load", on_load, True)])
        self._center_dialog(dialog)
        self.root.wait_window(dialog)

    def _load_profile_file(self, profile_name: str):
        try:
            profile_data = load_profile(profile_name)
            cfg = load_config()
            merge_profile_into_config(profile_data, cfg)

            for key, val in cfg.items():
                if key in self.app.V:
                    default = DEFAULTS.get(key)
                    if isinstance(default, bool):
                        self.app.V[key].set(bool(val))
                    elif isinstance(default, int):
                        self.app.V[key].set(int(val))
                    elif isinstance(default, float):
                        self.app.V[key].set(float(val))
                    elif isinstance(default, list):
                        self.app.V[key].set(json.dumps(val) if isinstance(val, list) else str(val))
                    else:
                        self.app.V[key].set(str(val))

            messagebox.showinfo("Profile Loaded", f"Profile '{profile_name}' loaded successfully.")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to load profile: {e}")

    def manage_profiles(self):
        dialog = self._create_dialog("Manage Profiles", "420x420")
        ttk.Label(dialog, text="Saved Profiles:").pack(anchor="w", padx=14, pady=(12, 6))

        listbox = tk.Listbox(dialog, relief="solid", borderwidth=1, highlightthickness=0)
        profiles = list_profiles()
        for p in profiles:
            listbox.insert(tk.END, p)
        listbox.pack(fill="both", expand=True, padx=14, pady=4)

        def on_delete():
            selection = listbox.curselection()
            if selection:
                profile_name = profiles[selection[0]]
                if messagebox.askyesno("Delete Profile", f"Delete profile '{profile_name}'?"):
                    delete_profile(profile_name)
                    listbox.delete(selection[0])
                    profiles.pop(selection[0])

        def on_duplicate():
            selection = listbox.curselection()
            if selection:
                profile_name = profiles[selection[0]]
                new_name = f"{profile_name}_copy"
                profile_data = load_profile(profile_name)
                save_profile(new_name, profile_data)
                listbox.insert(tk.END, new_name)
                profiles.append(new_name)

        bar = ttk.Frame(dialog)
        bar.pack(side="bottom", fill="x", padx=14, pady=(6, 12))
        ttk.Button(bar, text="Delete", style="App.TButton", command=on_delete).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Duplicate", style="App.TButton", command=on_duplicate).pack(side="left")
        ttk.Button(bar, text="Close", style="Accent.TButton", command=dialog.destroy).pack(side="right")
        self._center_dialog(dialog)

    # ---- source management ----
    def save_source(self):
        c = self.app.collect()
        url = c.get("database", "").strip()
        if not url:
            messagebox.showinfo("No Source", "Enter a database/page link first.")
            return

        default_name = extract_id_from_url(url) or "My Source"
        name = simpledialog.askstring("Save Source", "Enter source name:", initialvalue=default_name, parent=self.root)
        if not name:
            return

        try:
            add_source(name, url, c.get("source_type", "Auto-detect"), pinned=False)
            messagebox.showinfo("Source Saved", f"Source '{name}' saved successfully.")
            self._refresh_source_dropdown()
        except Exception as e:
            messagebox.showerror("Error", f"Failed to save source: {e}")

    def load_source(self):
        sources = list_sources()
        if not sources:
            messagebox.showinfo("No Sources", "No sources found. Save a source first.")
            return

        dialog = self._create_dialog("Load Source", "520x420")
        ttk.Label(dialog, text="Select a source to load:").pack(anchor="w", padx=14, pady=(12, 6))

        listbox = tk.Listbox(dialog, relief="solid", borderwidth=1, highlightthickness=0)
        for s in sources:
            pin_mark = "📌 " if s.get("pinned") else ""
            src_type = s.get("source_type", "Auto-detect")
            url_preview = s.get("url", "")[:60]
            listbox.insert(tk.END, f"{pin_mark}{s['name']}  ({src_type})  {url_preview}")
        listbox.pack(fill="both", expand=True, padx=14, pady=4)

        def on_load():
            selection = listbox.curselection()
            if selection:
                self._load_source_file(sources[selection[0]]["name"])
                dialog.destroy()

        listbox.bind("<Double-1>", lambda _e: on_load())
        self._dialog_buttons(dialog, [("Cancel", dialog.destroy, False), ("Load", on_load, True)])
        self._center_dialog(dialog)
        self.root.wait_window(dialog)

    def _load_source_file(self, source_name: str):
        try:
            src = get_source(source_name)
            if not src:
                messagebox.showerror("Error", f"Source '{source_name}' not found.")
                return
            self.app.V["database"].set(src.get("url", ""))
            self.app.V["source_type"].set(src.get("source_type", "Auto-detect"))
            messagebox.showinfo("Source Loaded", f"Source '{source_name}' loaded successfully.")
            self._refresh_source_dropdown()
        except Exception as e:
            messagebox.showerror("Error", f"Failed to load source: {e}")

    def manage_sources(self):
        dialog = self._create_dialog("Manage Sources", "640x460")
        ttk.Label(dialog, text="Saved Sources:").pack(anchor="w", padx=14, pady=(12, 6))

        tree_frame = ttk.Frame(dialog)
        tree_frame.pack(fill="both", expand=True, padx=14, pady=4)

        columns = ("name", "type", "url", "pinned")
        tree = ttk.Treeview(tree_frame, columns=columns, show="headings", height=15)
        for col, (text, width) in {
            "name": ("Name", 160),
            "type": ("Type", 100),
            "url": ("URL / ID", 270),
            "pinned": ("Pinned", 60),
        }.items():
            tree.heading(col, text=text)
            tree.column(col, width=width)

        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        def refresh_tree():
            for item in tree.get_children():
                tree.delete(item)
            for s in list_sources():
                pin_mark = "📌" if s.get("pinned") else ""
                tree.insert(
                    "",
                    "end",
                    values=(s.get("name", ""), s.get("source_type", "Auto-detect"), s.get("url", "")[:80], pin_mark),
                )
            self._refresh_source_dropdown()

        refresh_tree()

        def on_add():
            name = simpledialog.askstring("Add Source", "Enter source name:", parent=dialog)
            if not name:
                return
            url = simpledialog.askstring("Add Source", "Enter Notion URL or ID:", parent=dialog)
            if not url:
                return
            try:
                add_source(name, url, "Auto-detect", pinned=False)
                refresh_tree()
            except Exception as e:
                messagebox.showerror("Error", f"Failed to add source: {e}")

        def on_delete():
            selection = tree.selection()
            if selection:
                source_name = tree.item(selection[0])["values"][0]
                if messagebox.askyesno("Delete Source", f"Delete source '{source_name}'?"):
                    delete_source(source_name)
                    refresh_tree()

        def on_pin():
            selection = tree.selection()
            if selection:
                source_name = tree.item(selection[0])["values"][0]
                toggle_pin(source_name)
                refresh_tree()

        bar = ttk.Frame(dialog)
        bar.pack(side="bottom", fill="x", padx=14, pady=(6, 12))
        ttk.Button(bar, text="Add", style="App.TButton", command=on_add).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Delete", style="App.TButton", command=on_delete).pack(side="left", padx=(0, 6))
        ttk.Button(bar, text="Pin/Unpin", style="App.TButton", command=on_pin).pack(side="left")
        ttk.Button(bar, text="Close", style="Accent.TButton", command=dialog.destroy).pack(side="right")
        self._center_dialog(dialog)

    def show_add_source_dialog(self):
        dialog = self._create_dialog(_("add_source"), "440x230", resizable=False)

        form = ttk.Frame(dialog)
        form.pack(fill="both", expand=True, padx=16, pady=(12, 4))

        ttk.Label(form, text="Source Name:").pack(anchor="w", pady=(4, 2))
        name_var = tk.StringVar()
        ttk.Entry(form, textvariable=name_var).pack(fill="x", pady=(0, 8))

        ttk.Label(form, text="Notion URL or ID:").pack(anchor="w", pady=(4, 2))
        url_var = tk.StringVar()
        ttk.Entry(form, textvariable=url_var).pack(fill="x")

        def save_and_close():
            name = name_var.get().strip()
            url = url_var.get().strip()
            if not name or not url:
                messagebox.showwarning("Warning", "Both name and URL are required.")
                return
            try:
                add_source(name, url, "Auto-detect", pinned=False)
                self._refresh_source_dropdown()
                messagebox.showinfo("Added", f"Source '{name}' added successfully.")
                dialog.destroy()
            except Exception as e:
                messagebox.showerror("Error", f"Failed to add source: {e}")

        self._dialog_buttons(dialog, [("Close", dialog.destroy, False), (_("add_source"), save_and_close, True)])
        self._center_dialog(dialog)
        dialog.wait_window()

    def _refresh_source_dropdown(self):
        if hasattr(self.app, "source_combo") and self.app.source_combo.winfo_exists():
            sources = get_recent_sources(limit=20)
            self.app.source_combo.config(values=[s["name"] for s in sources])

    def export_settings(self):
        file_path = filedialog.asksaveasfilename(
            title="Export Settings",
            defaultextension=".json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if file_path:
            try:
                with open(file_path, "w", encoding="utf-8") as f:
                    json.dump(self.app.collect(), f, indent=2)
                messagebox.showinfo("Exported", "Settings exported successfully.")
            except Exception as e:
                messagebox.showerror("Error", f"Failed to export settings: {e}")

    def import_settings(self):
        file_path = filedialog.askopenfilename(
            title="Import Settings",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if file_path:
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)

                for key, val in data.items():
                    if key in self.app.V:
                        default = DEFAULTS.get(key)
                        if isinstance(default, bool):
                            self.app.V[key].set(bool(val))
                        elif isinstance(default, int):
                            self.app.V[key].set(int(val))
                        elif isinstance(default, float):
                            self.app.V[key].set(float(val))
                        elif isinstance(default, list):
                            self.app.V[key].set(json.dumps(val) if isinstance(val, list) else str(val))
                        else:
                            self.app.V[key].set(str(val))

                messagebox.showinfo("Imported", "Settings imported successfully.")
            except Exception as e:
                messagebox.showerror("Error", f"Failed to import settings: {e}")

    # ---- preferences dialog ----
    def show_preferences(self):
        dialog = self._create_dialog(_("preferences"), "700x600")
        self._preferences_dialog = dialog

        self._original_values = {}
        self._section_modified = {}

        for key, var in self.app.V.items():
            if key in DEFAULTS:
                default = DEFAULTS[key]
                current = var.get()
                if isinstance(default, bool):
                    self._original_values[key] = bool(current)
                elif isinstance(default, int):
                    self._original_values[key] = int(current) if current != "" else default
                elif isinstance(default, float):
                    self._original_values[key] = float(current) if current != "" else default
                else:
                    self._original_values[key] = str(current) if current else ""

        main_frame = ttk.Frame(dialog)
        main_frame.pack(fill="both", expand=True, padx=14, pady=(12, 4))

        # Search bar
        search_frame = ttk.Frame(main_frame)
        search_frame.pack(fill="x", pady=(0, 8))
        ttk.Label(search_frame, text=_("preferences_search"), font=("", 9, "bold")).pack(side="left", padx=(0, 6))
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_a: self._on_search_change())
        search_entry = ttk.Entry(search_frame, textvariable=self.search_var, width=36)
        search_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(search_frame, text="✕", width=3, style="App.TButton", command=self._clear_search).pack(
            side="left", padx=(6, 0)
        )

        self.search_status = tk.StringVar()
        ttk.Label(search_frame, textvariable=self.search_status, style="Hint.TLabel").pack(side="left", padx=(8, 0))

        notebook = ttk.Notebook(main_frame)
        notebook.pack(fill="both", expand=True)
        self._preferences_notebook = notebook

        self._tabs = {}
        self._all_settings = []

        # ============ APPEARANCE TAB ============
        app_tab = ttk.Frame(notebook)
        notebook.add(app_tab, text=_("preferences_appearance"))
        self._tabs["appearance"] = app_tab

        color_frame = ttk.LabelFrame(app_tab, text=" " + _("preferences_accent") + " ", style="Group.TLabelframe")
        color_frame.pack(fill="x", padx=12, pady=8)
        color_frame._section_key = "accent_color"
        color_frame._section_label = _("preferences_accent")
        self._section_modified["accent_color"] = False

        color_label = ttk.Label(color_frame, text=_("accent_color"), anchor="w")
        color_label.grid(row=0, column=0, sticky="w", pady=2)
        ToolTip(color_label, _("accent_color_help"))

        color_var = self.app.V["accent_color"]
        ttk.Entry(color_frame, textvariable=color_var, width=12).grid(row=0, column=1, sticky="w", pady=2, padx=(8, 0))

        self.color_swatch = tk.Label(color_frame, width=4, relief="solid", borderwidth=1, bg=color_var.get())
        self.color_swatch.grid(row=0, column=2, sticky="w", padx=(6, 0), ipady=1)

        color_var.trace_add("write", lambda *_: self._update_color_swatch(color_var.get()))
        color_var.trace_add("write", lambda *_: self._mark_modified("accent_color"))

        def pick_color():
            color = colorchooser.askcolor(color_var.get(), dialog, _("color_picker_title"))
            if color[1]:
                color_var.set(color[1])
                self._update_color_swatch(color[1])
                self._mark_modified("accent_color")

        ttk.Button(color_frame, text="Choose…", style="App.TButton", command=pick_color).grid(
            row=0, column=3, sticky="w", padx=(6, 0)
        )

        # ============ BEHAVIOR TAB ============
        beh_tab = ttk.Frame(notebook)
        notebook.add(beh_tab, text=_("preferences_behavior"))
        self._tabs["behavior"] = beh_tab

        auto_save_frame = ttk.LabelFrame(
            beh_tab, text=" " + _("preferences_auto_save_section") + " ", style="Group.TLabelframe"
        )
        auto_save_frame.pack(fill="x", padx=12, pady=8)
        auto_save_frame._section_key = "prefs_auto_save"
        auto_save_frame._section_label = _("preferences_auto_save_section")
        self._section_modified["prefs_auto_save"] = False

        auto_save_var = self.app.V["prefs_auto_save"]
        self._dialog_checkbox(auto_save_frame, text=_("prefs_auto_save"), variable=auto_save_var).pack(
            anchor="w", pady=2
        )
        auto_save_var.trace_add("write", lambda *_: self._mark_modified("prefs_auto_save"))
        ttk.Label(auto_save_frame, text=_("prefs_auto_save_help"), anchor="w", style="Hint.TLabel").pack(
            anchor="w", padx=(22, 0), pady=(0, 2)
        )

        window_frame = ttk.LabelFrame(
            beh_tab, text=" " + _("preferences_window_section") + " ", style="Group.TLabelframe"
        )
        window_frame.pack(fill="x", padx=12, pady=8)
        window_frame._section_key = "window_management"
        window_frame._section_label = _("preferences_window_section")
        self._section_modified["window_management"] = False

        rem_var = self.app.V["prefs_remember_window"]
        conf_var = self.app.V["prefs_confirm_exit"]
        self._dialog_checkbox(window_frame, text=_("prefs_remember_window"), variable=rem_var).pack(anchor="w", pady=2)
        self._dialog_checkbox(window_frame, text=_("prefs_confirm_exit"), variable=conf_var).pack(anchor="w", pady=2)
        rem_var.trace_add("write", lambda *_: self._mark_modified("window_management"))
        conf_var.trace_add("write", lambda *_: self._mark_modified("window_management"))
        ttk.Label(window_frame, text=_("window_management_help"), anchor="w", style="Hint.TLabel").pack(
            anchor="w", padx=(22, 0), pady=(0, 2)
        )

        tooltip_frame = ttk.LabelFrame(beh_tab, text=" Tooltips ", style="Group.TLabelframe")
        tooltip_frame.pack(fill="x", padx=12, pady=8)
        tooltip_frame._section_key = "tooltip_delay"
        tooltip_frame._section_label = "Tooltips"
        self._section_modified["tooltip_delay"] = False

        row_tt = ttk.Frame(tooltip_frame)
        row_tt.pack(fill="x", pady=2)
        ttk.Label(row_tt, text=_("prefs_tooltip_delay")).pack(side="left", padx=(0, 8))
        delay_var = self.app.V["prefs_tooltip_delay"]
        ttk.Spinbox(row_tt, from_=100, to=5000, increment=100, textvariable=delay_var, width=8).pack(side="left")
        delay_var.trace_add("write", lambda *_: self._mark_modified("tooltip_delay"))
        ttk.Label(tooltip_frame, text=_("tooltip_delay_help"), anchor="w", style="Hint.TLabel").pack(
            anchor="w", pady=(2, 0)
        )

        # ============ SHORTCUTS TAB ============
        shortcuts_tab = ttk.Frame(notebook)
        notebook.add(shortcuts_tab, text=_("preferences_shortcuts"))
        self._tabs["shortcuts"] = shortcuts_tab

        main_shortcuts = ttk.LabelFrame(
            shortcuts_tab, text=" " + _("preferences_main_shortcuts") + " ", style="Group.TLabelframe"
        )
        main_shortcuts.pack(fill="x", padx=12, pady=8)

        shortcuts_data = [
            (_("shortcut_export"), "Ctrl+E", _("shortcut_export_help")),
            (_("shortcut_save"), "Ctrl+S", _("shortcut_save_help")),
            (_("shortcut_load_props"), "Ctrl+L", _("shortcut_load_props_help")),
            (_("shortcut_refresh"), "F5", _("shortcut_refresh_help")),
            (_("shortcut_cancel"), "Esc", _("shortcut_cancel_help")),
            (_("shortcut_find"), "Ctrl+F", _("shortcut_find_help")),
            (_("shortcut_preferences"), "Ctrl+,", _("shortcut_preferences_help")),
        ]

        for i, (name, key, help_text) in enumerate(shortcuts_data):
            ttk.Label(main_shortcuts, text=key, font=("Consolas", 9, "bold")).grid(
                row=i, column=0, sticky="w", padx=(4, 12), pady=3
            )
            ttk.Label(main_shortcuts, text=name, font=("", 9, "bold")).grid(
                row=i, column=1, sticky="w", padx=(0, 12), pady=3
            )
            ttk.Label(main_shortcuts, text=help_text, style="Hint.TLabel").grid(row=i, column=2, sticky="w", pady=3)

        # ============ BOTTOM ACTION BAR ============
        btn_bar = ttk.Frame(dialog)
        btn_bar.pack(side="bottom", fill="x", padx=14, pady=(6, 12))
        ttk.Button(
            btn_bar, text=_("preferences_reset_all"), style="App.TButton", command=self._reset_all_preferences
        ).pack(side="left")
        ttk.Button(
            btn_bar, text=_("preferences_ok"), style="Accent.TButton", command=lambda: self._apply_preferences(dialog)
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            btn_bar,
            text=_("preferences_cancel"),
            style="App.TButton",
            command=lambda: self._cancel_preferences(dialog),
        ).pack(side="right")

        self._register_settings_for_search()
        self._center_dialog(dialog)

    def _update_modified_indicator(self):
        if not hasattr(self, "_tabs"):
            return
        for _tab_name, tab_frame in self._tabs.items():
            for item in tab_frame.winfo_children():
                if hasattr(item, "_section_key") and hasattr(item, "_section_label"):
                    is_modified = self._section_modified.get(item._section_key, False)
                    suffix = " ● " if is_modified else " "
                    item.config(text=" " + item._section_label + suffix)

    def _mark_modified(self, section_key):
        self._section_modified[section_key] = True
        self._update_modified_indicator()

    def _on_search_change(self):
        query = self.search_var.get().strip().lower()
        if query:
            self._highlight_search_results(query)
            count = len([s for s in self._all_settings if query in s["name"].lower() or query in s["tooltip"].lower()])
            self.search_status.set(f"Found {count} setting(s)")
        else:
            self.search_status.set("")

    def _clear_search(self):
        self.search_var.set("")
        self.search_status.set("")

    def _update_color_swatch(self, color):
        try:
            self.color_swatch.config(bg=color)
        except Exception:
            pass

    def _highlight_search_results(self, query):
        matches = [
            s
            for s in getattr(self, "_all_settings", [])
            if query in s.get("name", "").lower() or query in s.get("tooltip", "").lower()
        ]
        if matches:
            tab = matches[0].get("tab")
            notebook = getattr(self, "_preferences_notebook", None)
            if tab and tab in self._tabs and notebook:
                notebook.select(self._tabs[tab])

    def _register_settings_for_search(self):
        self._all_settings = [
            {
                "name": _("accent_color"),
                "tab": "appearance",
                "tooltip": _("accent_color_help"),
                "widget_key": "accent_color",
            },
            {
                "name": _("prefs_auto_save"),
                "tab": "behavior",
                "tooltip": _("prefs_auto_save_help"),
                "widget_key": "prefs_auto_save",
            },
            {
                "name": _("prefs_remember_window"),
                "tab": "behavior",
                "tooltip": _("window_management_help"),
                "widget_key": "prefs_remember_window",
            },
            {
                "name": _("prefs_confirm_exit"),
                "tab": "behavior",
                "tooltip": _("window_management_help"),
                "widget_key": "prefs_confirm_exit",
            },
            {
                "name": _("prefs_tooltip_delay"),
                "tab": "behavior",
                "tooltip": _("tooltip_delay_help"),
                "widget_key": "prefs_tooltip_delay",
            },
        ]

    def _reset_all_preferences(self):
        if not messagebox.askyesno(_("preferences_reset"), _("preferences_reset_confirm")):
            return
        for key, default in DEFAULTS.items():
            if key in self.app.V:
                if isinstance(default, list):
                    self.app.V[key].set(json.dumps(default))
                else:
                    self.app.V[key].set(default)
        for key in self._section_modified:
            self._section_modified[key] = False
        self._update_modified_indicator()
        messagebox.showinfo(_("preferences_reset"), _("preferences_reset_done"))

    def _cancel_preferences(self, dialog):
        for key, val in self._original_values.items():
            if key in self.app.V:
                default = DEFAULTS.get(key, "")
                if isinstance(default, bool):
                    self.app.V[key].set(bool(val))
                elif isinstance(default, int):
                    self.app.V[key].set(int(val))
                elif isinstance(default, float):
                    self.app.V[key].set(float(val))
                elif isinstance(default, list):
                    self.app.V[key].set(json.dumps(val) if isinstance(val, list) else str(val))
                else:
                    self.app.V[key].set(str(val))
        dialog.destroy()

    def _apply_preferences(self, dialog):
        self.save_config()
        messagebox.showinfo(_("preferences_applied"), _("preferences_applied_msg"))
        dialog.destroy()

    # ---- help, about, onboarding & diagnostics ----
    def show_shortcuts(self):
        dialog = self._create_dialog(_("menu_shortcuts"), "440x360", resizable=False)

        grid = ttk.Frame(dialog)
        grid.pack(fill="both", expand=True, padx=16, pady=(12, 4))

        shortcuts = [
            ("Export", "Ctrl+E", "Start export"),
            ("Save Config", "Ctrl+S", "Save current configuration"),
            ("Load Properties", "Ctrl+L", "Load properties from Notion"),
            ("Refresh / Reload", "F5", "Refresh current view"),
            ("Cancel Export", "Esc", "Cancel running export"),
            ("Find in Log", "Ctrl+F", "Search in log output"),
            ("Preferences", "Ctrl+,", "Open preferences dialog"),
            ("Switch Tab", "Ctrl+1..8", "Jump to tab 1-8"),
            ("Next Tab", "Ctrl+Tab", "Go to next tab"),
            ("Previous Tab", "Ctrl+Shift+Tab", "Go to previous tab"),
        ]

        for i, (name, key, desc) in enumerate(shortcuts):
            ttk.Label(grid, text=key, font=("Consolas", 9, "bold")).grid(row=i, column=0, sticky="w", padx=(0, 12), pady=3)
            ttk.Label(grid, text=name, font=("", 9, "bold")).grid(row=i, column=1, sticky="w", padx=(0, 12), pady=3)
            ttk.Label(grid, text=desc, style="Hint.TLabel").grid(row=i, column=2, sticky="w", pady=3)

        self._dialog_buttons(dialog, [("OK", dialog.destroy, True)])
        self._center_dialog(dialog)

    def show_about(self):
        dialog = self._create_dialog(_("about_title"), resizable=False)

        body = ttk.Frame(dialog)
        body.pack(fill="both", expand=True, padx=18, pady=(16, 6))

        icon_img = getattr(self.app.root, "_icon_ref", None)
        icon_frame = ttk.Frame(body)
        icon_frame.pack(side="left", padx=(0, 16), anchor="n")
        if icon_img:
            ttk.Label(icon_frame, image=icon_img).pack()
        else:
            ttk.Label(icon_frame, text="📄", font=("Segoe UI", 32)).pack()

        content = ttk.Frame(body)
        content.pack(side="left", fill="both", expand=True)

        ttk.Label(content, text=f"{APP_NAME}  {APP_VERSION} ({APP_STAGE})", font=("", 12, "bold")).pack(
            anchor="w", pady=(0, 8)
        )
        ttk.Label(content, text=_("about_description"), font=("", 10), wraplength=340).pack(anchor="w", pady=(0, 8))
        ttk.Label(content, text=_("about_author"), style="Hint.TLabel").pack(anchor="w", pady=(0, 3))
        ttk.Label(content, text=_("about_license"), style="Hint.TLabel").pack(anchor="w", pady=(0, 3))
        ttk.Label(content, text=_("about_copyright"), style="Hint.TLabel").pack(anchor="w")

        self._dialog_buttons(dialog, [("OK", dialog.destroy, True)])
        self._center_dialog(dialog)

    def show_onboarding_wizard(self):
        if not self.app.cfg0.get("first_run_complete", False):
            dialog = self._create_dialog(_("onboarding_welcome"), "520x380", resizable=False)

            self._onboarding_step = tk.IntVar(value=1)
            self._current_dialog = dialog
            self._build_onboarding_content(dialog)

            nav_frame = ttk.Frame(dialog)
            nav_frame.pack(side="bottom", fill="x", padx=16, pady=(6, 12))

            self._back_btn = ttk.Button(
                nav_frame, text=_("onboarding_back"), style="App.TButton", command=self._onboarding_back
            )
            self._next_btn = ttk.Button(
                nav_frame, text=_("onboarding_next"), style="Accent.TButton", command=self._onboarding_next
            )
            self._finish_btn = ttk.Button(
                nav_frame, text=_("onboarding_finish"), style="Accent.TButton", command=self._onboarding_finish
            )
            self._cancel_btn = ttk.Button(
                nav_frame, text=_("onboarding_cancel"), style="App.TButton", command=dialog.destroy
            )

            self._refresh_onboarding_step()
            self._center_dialog(dialog)
        else:
            messagebox.showinfo(_("first_run_complete"), "✅ " + _("first_run_complete"))

    def _build_onboarding_content(self, dialog):
        self._content_frame = ttk.Frame(dialog)
        self._content_frame.pack(fill="both", expand=True, padx=18, pady=(16, 4))

        self._welcome_frame = ttk.Frame(self._content_frame)
        ttk.Label(self._welcome_frame, text=_("onboarding_welcome"), font=("", 14, "bold")).pack(
            anchor="w", pady=(0, 10)
        )
        ttk.Label(self._welcome_frame, text=_("onboarding_welcome_desc"), style="Hint.TLabel", wraplength=480).pack(
            anchor="w"
        )

        self._token_frame = ttk.Frame(self._content_frame)
        ttk.Label(self._token_frame, text=_("onboarding_token_label"), font=("", 11, "bold")).pack(
            anchor="w", pady=(0, 6)
        )
        self.token_entry = ttk.Entry(self._token_frame, width=45)
        self.token_entry.pack(fill="x", pady=(0, 10))
        self.token_entry.insert(0, self.app.cfg0.get("token", ""))
        ttk.Label(self._token_frame, text=_("onboarding_token_desc"), style="Hint.TLabel", wraplength=480).pack(
            anchor="w"
        )

        self._folder_frame = ttk.Frame(self._content_frame)
        ttk.Label(self._folder_frame, text=_("onboarding_output_folder"), font=("", 11, "bold")).pack(
            anchor="w", pady=(0, 6)
        )
        folder_row = ttk.Frame(self._folder_frame)
        folder_row.pack(fill="x", pady=(0, 10))
        save_dir_var = self.app.V.get("save_dir", tk.StringVar(value=""))
        self.folder_entry = ttk.Entry(folder_row, textvariable=save_dir_var, width=40)
        self.folder_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(
            folder_row, text=_("onboarding_browse"), style="App.TButton", command=self._browse_output_folder
        ).pack(side="left", padx=(6, 0))
        ttk.Label(
            self._folder_frame, text=_("onboarding_output_folder_desc"), style="Hint.TLabel", wraplength=480
        ).pack(anchor="w")

    def _refresh_onboarding_step(self):
        step = self._onboarding_step.get()
        for f in (self._welcome_frame, self._token_frame, self._folder_frame):
            f.pack_forget()

        if step == 1:
            self._welcome_frame.pack(fill="both", expand=True)
        elif step == 2:
            self._token_frame.pack(fill="both", expand=True)
        elif step == 3:
            self._folder_frame.pack(fill="both", expand=True)

        self._update_nav_buttons(step)

    def _update_nav_buttons(self, step=None):
        step = step or self._onboarding_step.get()
        for btn in (self._back_btn, self._next_btn, self._finish_btn, self._cancel_btn):
            btn.pack_forget()

        self._cancel_btn.pack(side="left")
        if step == 1:
            self._next_btn.pack(side="right")
        elif step == 2:
            self._next_btn.pack(side="right", padx=(6, 0))
            self._back_btn.pack(side="right")
        elif step == 3:
            self._finish_btn.pack(side="right", padx=(6, 0))
            self._back_btn.pack(side="right")

    def _browse_output_folder(self):
        initial = self.app.V["save_dir"].get() if "save_dir" in self.app.V else ""
        folder = filedialog.askdirectory(initialdir=initial)
        if folder and "save_dir" in self.app.V:
            self.app.V["save_dir"].set(folder)

    def _onboarding_back(self):
        current = self._onboarding_step.get()
        if current > 1:
            self._onboarding_step.set(current - 1)
            self._refresh_onboarding_step()

    def _onboarding_next(self):
        current = self._onboarding_step.get()
        if current < 3:
            self._onboarding_step.set(current + 1)
            self._refresh_onboarding_step()

    def _onboarding_finish(self):
        token = self.token_entry.get().strip()
        if token:
            self.app.V["token"].set(token)
        self.app.cfg0["token"] = token
        self.app.V["first_run_complete"].set(True)
        self.app.cfg0["first_run_complete"] = True
        save_config(self.app.collect())
        self._current_dialog.destroy()
        messagebox.showinfo("✅ " + _("first_run_complete"), _("first_run_complete"))

    def check_my_setup(self):
        dialog = self._create_dialog(_("check_setup_title"), "620x520")
        self._diagnostics_results = None

        ttk.Label(dialog, text=_("check_setup_desc"), style="Hint.TLabel").pack(anchor="w", padx=14, pady=(12, 6))

        results_frame = ttk.Frame(dialog)
        results_frame.pack(fill="both", expand=True, padx=14, pady=4)

        tree = ttk.Treeview(results_frame, columns=("status", "message", "detail"), show="tree headings", height=12)
        tree.heading("#0", text=_("Check"))
        tree.heading("#1", text="Status")
        tree.heading("#2", text=_("diag_message"))
        tree.column("#0", width=200, anchor="w")
        tree.column("#1", width=85, anchor="center")
        tree.column("#2", width=300, anchor="w")

        tree.tag_configure("ok", foreground="#16a34a")
        tree.tag_configure("warning", foreground="#d97706")
        tree.tag_configure("error", foreground="#dc2626")
        tree.tag_configure("info", foreground="#2563eb")

        vsb = ttk.Scrollbar(results_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        btn_frame = ttk.Frame(dialog)
        btn_frame.pack(side="bottom", fill="x", padx=14, pady=(6, 12))
        ttk.Button(
            btn_frame, text=_("check_setup_copy"), style="App.TButton", command=self._copy_diagnostics_to_clipboard
        ).pack(side="left")
        ttk.Button(btn_frame, text="OK", style="Accent.TButton", command=dialog.destroy).pack(side="right")

        def run_and_populate():
            if not tree.winfo_exists():
                return
            tree.delete(*tree.get_children())
            results = run_diagnostics(self.app.collect())
            self._diagnostics_results = results

            for r in results:
                status = r.get("status", "INFO")
                detail = r.get("detail", "")
                item = tree.insert(
                    "",
                    "end",
                    text=r.get("name", "Check"),
                    values=(status, r.get("message", ""), detail),
                    tags=[status.lower()],
                )
                if status in ("ERROR", "WARNING"):
                    tree.item(item, open=True)

            dialog.title(f"{_('check_setup_title')} - {_('check_setup_done')}")

        tree.insert("", "end", text=_("check_setup_running"), values=(_("check_setup_running"), "", ""))
        self._center_dialog(dialog)
        dialog.after(100, run_and_populate)

    def _copy_diagnostics_to_clipboard(self):
        results = self._diagnostics_results
        if not results:
            messagebox.showinfo(_("check_setup_copy"), _("check_setup_copy_no_data"))
            return

        token = self.app.V["token"].get() if "token" in self.app.V else self.app.cfg0.get("token", "")
        secrets = [token] if token else []

        lines = []
        for r in results:
            name = r.get("name", "Unknown")
            status = r.get("status", "INFO")
            message = r.get("message", "")
            detail = redact(r.get("detail", ""), secrets)
            lines.append(f"{name}: {status}")
            lines.append(f"  {message}")
            if detail:
                lines.append(f"  Detail: {detail}")
            lines.append("")

        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(lines))
            self.root.update()
            messagebox.showinfo(_("check_setup_copy"), _("check_setup_copy_success"))
        except Exception as e:
            messagebox.showerror(_("check_setup_copy"), f"{_('check_setup_copy')}: {e}")

    def validate_settings(self):
        try:
            c = self.app.collect()
        except Exception:
            messagebox.showerror("Invalid value", "Check the numeric fields.")
            return

        errors = []
        if not c.get("token", "").strip():
            errors.append("• Notion token is required")
        if not c.get("database", "").strip():
            errors.append("• Database/page link is required")
        if not c.get("save_dir", "").strip():
            errors.append("• Output folder is required")

        formats = [k for k in ("pdf", "html", "md", "txt", "docx", "json", "images") if c.get(f"fmt_{k}")]
        if not formats:
            errors.append("• At least one export format must be selected")

        if errors:
            messagebox.showerror("Validation Failed", "The following issues were found:\n\n" + "\n".join(errors))
        else:
            messagebox.showinfo("Validation Passed", "All settings are valid!")

    def clear_cache(self):
        cache_file = os.path.join(CONFIG_DIR, "export_cache.json")
        try:
            if os.path.exists(cache_file):
                os.remove(cache_file)
                messagebox.showinfo("Cache Cleared", "Export cache has been cleared.")
            else:
                messagebox.showinfo("Cache Cleared", "No cache file found.")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to clear cache: {e}")

    # ---- window geometry persistence ----
    def _get_geometry_file(self) -> str:
        return os.path.join(CONFIG_DIR, "window_geometry.json")

    def _save_window_geometry(self):
        rem_var = self.app.V.get("prefs_remember_window")
        if rem_var and not rem_var.get():
            return
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            geom = {
                "geometry": self.root.geometry(),
                "state": self.root.state(),
            }
            with open(self._get_geometry_file(), "w", encoding="utf-8") as f:
                json.dump(geom, f)
        except Exception:
            pass

    def _load_window_geometry(self):
        try:
            with open(self._get_geometry_file(), "r", encoding="utf-8") as f:
                self._window_geometry = json.load(f)
        except Exception:
            self._window_geometry = None

    def apply_window_geometry(self):
        if self._window_geometry:
            try:
                geom = self._window_geometry.get("geometry", "")
                if geom:
                    self.root.geometry(geom)
                if self._window_geometry.get("state", "normal") == "zoomed":
                    self.root.state("zoomed")
            except Exception:
                pass