"""
Module for selecting a window and getting its HWND.
Provides a graphical interface for choosing active windows.
"""

import tkinter as tk
from tkinter import ttk
from tkinter import messagebox
import ctypes
from ctypes import wintypes
import win32gui
import win32con
import win32process
import json
import os
from ide_interaction.runtime_paths import get_trae_config_file
from screph_process.messages import translate

# Definition of constants and structures for working with the Windows API
user32 = ctypes.WinDLL("user32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

# Path to the configuration file
CONFIG_FILE = str(get_trae_config_file())


class WindowSelector:
    """
    Class for selecting a window and getting its HWND
    """

    def __init__(self):
        """Interface initialization"""
        self.root = tk.Tk()
        self.root.title(translate("CodeIntegrationMessages", "Выбор окна"))
        self.root.geometry("600x700")

        # List of windows and their HWND
        self.windows = []
        self.selected_hwnd = None
        self.selected_window_info = {}

        # Interface setup
        self.setup_ui()

        # Loading the saved configuration
        self.load_config()

    def setup_ui(self):
        """Setting up the user interface"""
        # Create the main frame
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # Title
        ttk.Label(
            main_frame,
            text=translate("CodeIntegrationMessages", "Выбор окна для взаимодействия"),
            font=("Helvetica", 14, "bold"),
        ).pack(pady=(0, 10))

        # Window list refresh button
        ttk.Button(
            main_frame, text=translate("CodeIntegrationMessages", "Обновить список окон"), command=self.refresh_window_list
        ).pack(pady=(0, 10))

        # Frame for the window list
        list_frame = ttk.LabelFrame(main_frame, text=translate(
            "CodeIntegrationMessages",
            "Доступные окна",
        ))
        list_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        # Create the window list with scrolling
        self.window_list_frame = ttk.Frame(list_frame)
        self.window_list_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Columns for the list
        columns = ("hwnd", "title", "class_name")
        self.window_tree = ttk.Treeview(
            self.window_list_frame, columns=columns, show="headings"
        )

        # Set up the headings
        self.window_tree.heading("hwnd", text="HWND")
        self.window_tree.heading("title", text=translate(
            "CodeIntegrationMessages",
            "Заголовок окна",
        ))
        self.window_tree.heading("class_name", text=translate("CodeIntegrationMessages", "Класс"))

        # Set the column widths
        self.window_tree.column("hwnd", width=80, anchor=tk.W)
        self.window_tree.column("title", width=300, anchor=tk.W)
        self.window_tree.column("class_name", width=150, anchor=tk.W)

        # Add scrolling
        scrollbar = ttk.Scrollbar(
            self.window_list_frame, orient=tk.VERTICAL, command=self.window_tree.yview
        )
        self.window_tree.configure(yscroll=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.window_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        # Window selection handler
        self.window_tree.bind("<<TreeviewSelect>>", self.on_window_selected)

        # Frame for information about the selected window
        info_frame = ttk.LabelFrame(main_frame, text=translate(
            "CodeIntegrationMessages",
            "Информация о выбранном окне",
        ))
        info_frame.pack(fill=tk.X, pady=5)

        # Show information about the selected window
        self.info_text = tk.Text(info_frame, height=4, wrap=tk.WORD)
        self.info_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.info_text.config(state=tk.DISABLED)

        # Buttons for saving the choice
        btn_frame = ttk.Frame(main_frame)
        btn_frame.pack(fill=tk.X, pady=10)

        ttk.Button(btn_frame, text=translate("CodeIntegrationMessages", "Сохранить выбор"), command=self.save_selection).pack(
            side=tk.LEFT, padx=5
        )

        ttk.Button(btn_frame, text=translate("CodeIntegrationMessages", "Выход"), command=self.root.quit).pack(
            side=tk.RIGHT, padx=5
        )

    def refresh_window_list(self):
        """Refreshes the list of available windows"""
        # Clear the current list
        self.windows = []

        # Function for enumerating windows
        def enum_windows_callback(hwnd, lParam):
            if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd):
                window_title = win32gui.GetWindowText(hwnd)
                window_class = win32gui.GetClassName(hwnd)

                # Get the window size and position
                rect = win32gui.GetWindowRect(hwnd)

                # Get the process pid
                _, pid = win32process.GetWindowThreadProcessId(hwnd)

                self.windows.append(
                    {
                        "hwnd": hwnd,
                        "title": window_title,
                        "class_name": window_class,
                        "rect": rect,
                        "pid": pid,
                    }
                )
            return True

        # Enumerate the windows
        user32.EnumWindows(WNDENUMPROC(enum_windows_callback), 0)

        # Clear and fill the list
        for item in self.window_tree.get_children():
            self.window_tree.delete(item)

        for window in self.windows:
            self.window_tree.insert(
                "",
                tk.END,
                values=(window["hwnd"], window["title"], window["class_name"]),
            )

    def on_window_selected(self, event):
        """Handler for selecting a window from the list"""
        selected_items = self.window_tree.selection()
        if not selected_items:
            return

        item = selected_items[0]
        hwnd_str = self.window_tree.item(item, "values")[0]
        hwnd = int(hwnd_str)

        # Save the selected window
        self.selected_hwnd = hwnd

        # Find information about the selected window
        for window in self.windows:
            if window["hwnd"] == hwnd:
                self.selected_window_info = window
                break

        # Update the information
        self.update_info_text()

    def update_info_text(self):
        """Updates the text field with information about the selected window"""
        if not self.selected_window_info:
            return

        # Get information about the window position
        left, top, right, bottom = self.selected_window_info["rect"]
        width = right - left
        height = bottom - top

        # Calculate the position for the input field
        input_x = right - 100
        input_y = bottom - 100

        # Build the text
        info_text = f"HWND: {self.selected_hwnd}\n"
        info_text += translate(
            "CodeIntegrationMessages",
            "Заголовок: {title}\n",
        ).format(title=self.selected_window_info['title'])
        info_text += translate(
            "CodeIntegrationMessages",
            "Размер: {width}x{height}, Позиция: ({left}, {top})\n",
        ).format(width=width, height=height, left=left, top=top)
        info_text += translate(
            "CodeIntegrationMessages",
            "Позиция для ввода: ({input_x}, {input_y})",
        ).format(input_x=input_x, input_y=input_y)

        # Update the text field
        self.info_text.config(state=tk.NORMAL)
        self.info_text.delete("1.0", tk.END)
        self.info_text.insert(tk.END, info_text)
        self.info_text.config(state=tk.DISABLED)

    def save_selection(self):
        """Saves the selected window to the configuration"""
        if not self.selected_window_info:
            return

        # Create the configuration to save
        config = {
            "hwnd": self.selected_hwnd,
            "title": self.selected_window_info["title"],
            "class_name": self.selected_window_info["class_name"],
            "rect": self.selected_window_info["rect"],
            "pid": self.selected_window_info["pid"],
        }

        # Save to a file
        try:
            with open(CONFIG_FILE, "w") as f:
                json.dump(config, f, indent=2)

            tk.messagebox.showinfo(
                translate("CodeIntegrationMessages", "Успех"), translate(
                    "CodeIntegrationMessages",
                    "Информация о выбранном окне сохранена в {config_file}",
                ).format(config_file=CONFIG_FILE)
            )
        except Exception as e:
            tk.messagebox.showerror(
                translate("CodeIntegrationMessages", "Ошибка"), translate(
                    "CodeIntegrationMessages",
                    "Не удалось сохранить конфигурацию: {e}",
                ).format(e=str(e))
            )

    def load_config(self):
        """Loads the saved configuration"""
        if not os.path.exists(CONFIG_FILE):
            return

        try:
            with open(CONFIG_FILE, "r") as f:
                config = json.load(f)

            # Check whether a window with the saved HWND exists
            if win32gui.IsWindow(config["hwnd"]):
                self.selected_hwnd = config["hwnd"]
                self.selected_window_info = config
                self.update_info_text()

                # Refresh the window list to select the saved one
                self.refresh_window_list()

                # Find the saved window in the list and select it
                for item in self.window_tree.get_children():
                    hwnd_str = self.window_tree.item(item, "values")[0]
                    if int(hwnd_str) == self.selected_hwnd:
                        self.window_tree.selection_set(item)
                        self.window_tree.see(item)
                        break
        except Exception as e:
            print(f"Error while loading the configuration: {str(e)}")

    def get_selected_hwnd(self):
        """Returns the HWND of the selected window"""
        return self.selected_hwnd

    def get_selected_window_info(self):
        """Returns information about the selected window"""
        return self.selected_window_info


# Function for running the module as a separate application
def main():
    app = WindowSelector()
    app.refresh_window_list()
    app.root.mainloop()


# Function for starting window selection from other modules
def run_window_selector():
    """Starts window selection for IDE integration

    Returns:
        bool: True if a window was selected successfully, otherwise False
    """
    try:
        app = WindowSelector()
        app.refresh_window_list()
        app.root.mainloop()

        # Check whether a window was selected
        window_info = app.get_selected_window_info()
        if window_info and "hwnd" in window_info:
            return True
        return False
    except Exception as e:
        print(f"Error while starting window selection: {str(e)}")
        return False


if __name__ == "__main__":
    main()
