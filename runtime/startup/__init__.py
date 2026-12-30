"""Steps of the program start that ``main.py`` runs in order.

- ``environment``: process settings that libraries read when they are loaded;
- ``workers``: helper processes that reuse the program's own executable;
- ``arguments``: the command line;
- ``modes``: what runs without the main window;
- ``packaged_checks``: checks that a build runs inside the compiled executable;
- ``session``: logging, crash reports and the window;
- ``diagnostics``: what is written down when the start fails.
"""
