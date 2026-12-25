"""
The canvas_mvc package (Model-View-Controller for Canvas)

This package implements the MVC architecture for managing Canvas, on which users can create,
view and interact with graphical elements and their relations.

Subpackages:
    controllers:  Contains the controllers that handle the logic of user interaction
                  with Canvas, elements and relations (for example, CanvasController,
                  ElementController, EdgeController).
    models:       Defines the data structures for elements, relations and other entities
                  used on Canvas. (Although in the current structure models such as
                  ScreenElement may be defined higher up the hierarchy, for example in
                  ui.models) This directory may be intended for models specific
                  exclusively to display on Canvas, if any appear.
    views:        Includes the classes responsible for the visual presentation of Canvas,
                  elements and relations (for example, CanvasWidgetView,
                  ElementRendererView, EdgeRendererView).

The main goal of this package is to separate the logic of data management (models),
user input (controllers) and display (views) to ensure
modularity, testability and easier further development.
"""

# The main classes from the submodules can be imported here for convenience,
# if needed, for example:
# from .controllers.canvas_controller import CanvasController
# from .views.canvas_widget_view import CanvasWidgetView
# and so on.
# However, given the current import structure of the project,
# explicit imports here may be unnecessary and lead to circular dependencies
# if not designed carefully. Left empty for now.
