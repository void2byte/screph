"""InfoPanel controllers.

`InfoPanelController` connects the tree, the property tabs and canvas. The actions
of the tree context menu are moved into `ElementContextMenuController` to keep
the main controller thinner and to avoid mixing Qt QAction/QMenu code with
updating the panel data.
"""

from screen_selector.selector.ui.authoring.menu.presenter import SubjectMenuPresenter
from .info_panel_controller import InfoPanelController

__all__ = ["ElementContextMenuController", "InfoPanelController"]
