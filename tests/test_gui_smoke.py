"""Real GUI smoke test - verifies all GUI pages load without crashes.

This test verifies that the GUI can be instantiated and all pages built
without any TclError from mixed pack/grid geometry managers.
"""

import tkinter as tk
from tkinter import ttk

import pytest


def test_gui_smoke_all_pages():
    """U: Verify all GUI pages can be built without Tkinter crashes.

    This is a real smoke test that instantiates the full App GUI
    and calls all build_* methods to ensure no TclError crashes
    from mixing pack() and grid() in the same container.

    The test will FAIL if ANY exception occurs during app construction.
    """
    pytest.importorskip("tkinter")

    # Create root window
    root = tk.Tk()
    root.title("PageOut Smoke Test")
    root.geometry("800x600")

    try:
        # Import App class
        from pageout.gui.app import App

        # Create app instance using the real constructor
        # This will raise an exception if anything fails during construction
        app = App()

        # Store reference to app for cleanup
        app.root = root

        # Build all pages - this should not raise any exceptions
        # The App constructor already builds pages, so we just verify it worked

        # Verify all tabs were created
        # Check that the notebook (if exists) has tabs
        if hasattr(app, "notebook") and app.notebook:
            assert app.notebook.index("end") > 0, "Notebook should have tabs"

        # Verify no exceptions occurred by checking widgets exist
        assert root.winfo_exists(), "Root window should exist"

    except Exception as e:
        # Re-raise any exception to fail the test
        pytest.fail(f"GUI construction failed with exception: {e}\n{type(e).__name__}")
    finally:
        if "root" in locals():
            root.destroy()


def test_gui_databases_tab_no_geometry_mix():
    """U: Verify Databases tab doesn't mix pack() and grid() in same container.

    This specifically tests the fix for the bug where line 1153 used pack()
    on a container that already had grid-managed children.
    """
    pytest.importorskip("tkinter")

    from pageout.core.config import DEFAULTS
    from pageout.gui.app import App

    root = tk.Tk()
    try:
        # Create app instance with all required initializations
        app = App.__new__(App)
        app.root = root
        app.cfg0 = {}
        app.timing_report = None

        # Initialize V dict
        app.V = {}
        for key, default in DEFAULTS.items():
            if key == "accent_color":
                app.V[key] = tk.StringVar(value="#37352f")
            elif isinstance(default, bool):
                app.V[key] = tk.BooleanVar(value=bool(default))
            elif isinstance(default, int):
                app.V[key] = tk.IntVar(value=int(default) if default else 0)
            elif isinstance(default, float):
                app.V[key] = tk.DoubleVar(value=float(default))
            elif isinstance(default, list):
                import json as _json

                app.V[key] = tk.StringVar(value=_json.dumps(default))
            else:
                app.V[key] = tk.StringVar(value=str(default) if default else "")

        app.installed = set()
        app.loaded_pages = []
        app.loaded_source = ""
        app.loaded_props = []
        app.source_combo = None
        app.sort_combo = None
        app.filter_combo = None
        app.filter_value = None
        app.pages_list = None
        app.props_list = None
        app.css_text = None
        app.bar = None
        app.status_var = tk.StringVar()
        app.log = lambda msg: None

        from pageout.gui.app import CheckList

        app.pages_list = CheckList(root, height=150)
        app.props_list = CheckList(root, height=150)

        # Mock methods with correct signatures
        app.font_field = lambda g, label, key, allow_same=False, hint=None: None
        app.tick = lambda g, key, text, hint=None: ttk.Checkbutton(g, text=text, variable=tk.BooleanVar())
        app.note = lambda g, text, var=None: ttk.Label(g, text=text, style="Hint.TLabel")
        app.combo = lambda parent, key, values, width=15, state="readonly": ttk.Combobox(
            parent, values=values, width=width, state=state
        )
        app.spin = lambda parent, key, lo, hi, inc=1, w=8: ttk.Spinbox(parent, from_=lo, to=hi)
        app.choose_folder = lambda: None
        app.choose_icon_file = lambda: None
        app.pick_color = lambda: None
        app.load_props = lambda: None
        app.select_pages = lambda all_: None
        app.load_pages = lambda: None
        app._on_font_selected = lambda key, name: None
        app._font_favorites = []
        app._font_recent = []

        # Mock presenter
        from pageout.gui.presenter import Presenter

        app.presenter = Presenter.__new__(Presenter)
        app.presenter.root = root
        app.presenter.app = app
        app.presenter.cfg = {}
        app.presenter.timing_report = None
        app.presenter._unsaved_changes = False
        app.presenter._last_config_save = None
        app.presenter._window_geometry = None
        app.presenter.export_queue = None

        # Create container and build databases page
        container = ttk.Frame(root)
        container.pack(fill="both", expand=True)

        # This should NOT raise TclError
        app.build_databases_page(container)

        # Verify the page structure
        children = container.winfo_children()
        assert len(children) > 0, "No widgets created in databases page"

    except Exception as e:
        pytest.fail(f"Databases tab construction failed: {e}")
    finally:
        root.destroy()


def test_gui_geometry_manager_audit():
    """U: Verify no widgets are managed by mixed geometry managers in same parent.

    After building each page, verify that no container has both pack() and grid() managed children.
    """
    pytest.importorskip("tkinter")

    from pageout.core.config import DEFAULTS
    from pageout.gui.app import App

    root = tk.Tk()
    try:
        # Create app instance with all required initializations
        app = App.__new__(App)
        app.root = root
        app.cfg0 = {}

        # Initialize V dict
        app.V = {}
        for key, default in DEFAULTS.items():
            if key == "accent_color":
                app.V[key] = tk.StringVar(value="#37352f")
            elif isinstance(default, bool):
                app.V[key] = tk.BooleanVar(value=bool(default))
            elif isinstance(default, int):
                app.V[key] = tk.IntVar(value=int(default) if default else 0)
            elif isinstance(default, float):
                app.V[key] = tk.DoubleVar(value=float(default))
            elif isinstance(default, list):
                import json as _json

                app.V[key] = tk.StringVar(value=_json.dumps(default))
            else:
                app.V[key] = tk.StringVar(value=str(default) if default else "")

        app.installed = set()
        app.loaded_pages = []
        app.loaded_source = ""
        app.loaded_props = []
        app.source_combo = None
        app.sort_combo = None
        app.filter_combo = None
        app.filter_value = None
        app.pages_list = None
        app.props_list = None
        app.css_text = None
        app.bar = None
        app.status_var = tk.StringVar()
        app.log = lambda msg: None

        from pageout.gui.app import CheckList

        app.pages_list = CheckList(root, height=150)
        app.props_list = CheckList(root, height=150)

        # Mock methods with correct signatures
        app.font_field = lambda g, label, key, allow_same=False, hint=None: None
        app.tick = lambda g, key, text, hint=None: ttk.Checkbutton(g, text=text, variable=tk.BooleanVar())
        app.note = lambda g, text, var=None: ttk.Label(g, text=text, style="Hint.TLabel")
        app.combo = lambda parent, key, values, width=15, state="readonly": ttk.Combobox(
            parent, values=values, width=width, state=state
        )
        app.spin = lambda parent, key, lo, hi, inc=1, w=8: ttk.Spinbox(parent, from_=lo, to=hi)
        app.choose_folder = lambda: None
        app.choose_icon_file = lambda: None
        app.pick_color = lambda: None
        app.load_props = lambda: None
        app.select_pages = lambda all_: None
        app.load_pages = lambda: None
        app._on_font_selected = lambda key, name: None
        app._font_favorites = []
        app._font_recent = []

        # Mock presenter
        from pageout.gui.presenter import Presenter

        app.presenter = Presenter.__new__(Presenter)
        app.presenter.root = root
        app.presenter.app = app
        app.presenter.cfg = {}
        app.presenter.timing_report = None
        app.presenter._unsaved_changes = False
        app.presenter._last_config_save = None
        app.presenter._window_geometry = None
        app.presenter.export_queue = None

        # Build each page and verify no mixed managers
        container = ttk.Frame(root)
        container.pack(fill="both", expand=True)

        build_methods = [
            ("Source", "build_source_page"),
            ("Pages", "build_pages_page"),
            ("Formats", "build_formats_page"),
            ("Design", "build_design_page"),
            ("Images", "build_images_page"),
            ("PDF", "build_pdf_page"),
            ("Output", "build_output_page"),
            ("Databases", "build_databases_page"),
        ]

        import pageout.gui.app as app_module

        for tab_id, method_name in build_methods:
            # Create a fresh container for each page
            tab = ttk.Frame(container)

            if hasattr(app_module.App, method_name):
                builder = getattr(app_module.App, method_name)
                builder(app, tab)

                # Check for mixed geometry managers in all widgets
                def check_mixed_managers(widget, path="root"):
                    children = widget.winfo_children()
                    if not children:
                        return

                    grid_children = []
                    pack_children = []

                    for child in children:
                        # Try to get grid info - might raise if not grid-managed
                        try:
                            info = child.grid_info()
                            if info.get("row") is not None:
                                grid_children.append(child)
                        except tk.TclError:
                            pass  # Not grid-managed

                        # Try to get pack info - might raise if not pack-managed
                        try:
                            info = child.pack_info()
                            if info:  # empty dict means not pack-managed
                                pack_children.append(child)
                        except tk.TclError:
                            pass  # Not pack-managed

                    # If both exist, we have a problem
                    if grid_children and pack_children:
                        pytest.fail(
                            f"Mixed geometry managers in {path}: grid={len(grid_children)}, pack={len(pack_children)}"
                        )

                    # Recurse
                    for child in children:
                        check_mixed_managers(child, f"{path}.{child.winfo_name()}")

                check_mixed_managers(tab, tab_id)

    except Exception as e:
        pytest.fail(f"Geometry manager audit failed: {e}")
    finally:
        root.destroy()
