from dataclasses import dataclass


@dataclass
class SelectionStyleSettings:
    """Settings of the visual selection style.
    Widths and dashes are given in screen pixels (for cosmetic pens).
    Colors are given as hex strings.
    """

    fixed_thickness: bool = True
    reveal_on_hover: bool = True

    default_width: float = 1.0
    selected_width: float = 2.0
    highlight_width: float = 2.0
    edge_width: float = 1.5

    dash_len_ratio: float = 3.0
    dash_gap_ratio: float = 2.0

    default_color: str = "#000000"
    selected_color: str = "#FF0000"
    highlight_color: str = "#00FF00"
    edge_color: str = "#FFD700"
    edge_routing: str = "orthogonal"
    edge_parallel_offset: float = 8.0
    edge_min_length: float = 14.0
    edge_endpoint_offset: float = 6.0
    edge_bend_offset: float = 10.0
    edge_smoothness: float = 0.65
    edge_repulsion_distance: float = 18.0
    edge_repulsion_strength: float = 10.0
    edge_repulsion_smoothing: float = 0.25
    edge_bend_stability: bool = True
